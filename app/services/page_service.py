"""
页面业务逻辑服务 — GBrain 的核心数据操作层
=============================================

设计理念 — compiled_truth + timeline 双段结构
----------------------------------------------
GBrain 的核心创新在于将「知识」分为两个层次：

1. compiled_truth（聚合真相）:
   - 这是 AI 或用户手动合成的"最佳答案"
   - 可被新信息推翻、修正、重写
   - 类似于 Wikipedia 的"条目正文"

2. timeline（时间线证据）:
   - 记录每条原始证据，按时间排序
   - ⚠️ 严格 APPEND-ONLY（只增不改）
   - 类似于 Wikipedia 的"编辑历史 + 参考文献"

为什么这样设计？
- 可溯源：compiled_truth 永远可以从 timeline 重建
- 抗污染：即使 compiled_truth 被错误修改，原始证据依然完整
- 增量演进：新信息只需追加到 timeline，AI 自动重新合成 compiled_truth

为什么 timeline 必须是 append-only？
- 如果允许删除/修改 timeline，就失去了"原始证据链"
- 知识发现的过程是渐进式的，旧证据不能被擦除
- 例如：2024-01 说"某公司估值 10亿"，2024-06 说"某公司估值 20亿"
  两条都应保留，compiled_truth 使用最新信息，但历史记录仍在
"""

import logging
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import (
    Entity,
    Page,
    PageEmbedding,
    Relation,
    TimelineEntry,
)
from app.models import (
    PageCreate,
    PageUpdate,
    TimelineEntryCreate,
)
from app.services.embedding_service import EmbeddingService
from app.services.entity_extractor import EntityDict, EntityExtractor
from app.services.graph_service import GraphService

logger = logging.getLogger(__name__)


# ======================================================================
# PageService — 核心业务逻辑
# ======================================================================

class PageService:
    """
    页面服务 — 封装所有页面相关的业务逻辑。

    每个方法接收独立的 AsyncSession，由调用方管理事务。
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    # ------------------------------------------------------------------
    # 创建页面
    # ------------------------------------------------------------------

    async def create_page(self, data: PageCreate) -> Page:
        """
        创建新页面。

        流程：
        1. 插入 Page 记录
        2. 追加 timeline 条目（如有）
        3. 提取实体并建立关系
        4. 生成并存储向量嵌入

        Args:
            data: 页面创建请求

        Returns:
            已创建的 Page 对象（含关联的 timeline 条目）

        Raises:
            ValueError: slug 已存在
        """
        # 检查 slug 唯一性
        existing = await self.db.execute(
            select(Page).where(Page.slug == data.slug)
        )
        if existing.scalar_one_or_none():
            raise ValueError(f"slug '{data.slug}' 已存在。")

        # 1. 插入页面
        page = Page(
            slug=data.slug,
            title=data.title,
            page_type=data.page_type,
            compiled_truth=data.compiled_truth,
        )
        self.db.add(page)
        await self.db.flush()  # 获取 page.id

        # 2. 追加 timeline 条目
        for entry_data in data.timeline_entries:
            entry = TimelineEntry(
                page_id=page.id,
                date=entry_data.date,
                summary=entry_data.summary,
                source_type=entry_data.source_type,
            )
            self.db.add(entry)

        await self.db.flush()

        # 3. 实体提取（使用 savepoint 隔离，失败不影响主事务）
        try:
            async with self.db.begin_nested():
                await self._extract_and_create_entities(page)
        except Exception as e:
            logger.warning(f"实体提取失败（不影响页面创建）: {e}")

        # 4. 嵌入生成（非阻塞，失败不影响页面创建）
        try:
            await self._generate_and_store_embeddings(page)
        except Exception as e:
            logger.warning(f"嵌入生成失败（不影响页面创建）: {e}")

        # 重新查询以加载完整的 relationship
        # 使用 populate_existing=True 强制从数据库读取，避免 identity map 缓存
        result = await self.db.execute(
            select(Page)
            .where(Page.id == page.id)
            .options(selectinload(Page.timeline_entries))
            .execution_options(populate_existing=True)
        )
        return result.scalar_one()

    # ------------------------------------------------------------------
    # 读取页面
    # ------------------------------------------------------------------

    async def get_page(self, slug: str) -> Optional[Page]:
        """
        根据 slug 获取页面及其关联的 timeline 条目。

        使用 selectinload 预先加载 relationship，避免异步环境下的懒加载问题。

        Args:
            slug: 页面唯一标识

        Returns:
            Page 对象（已预加载 timeline_entries），不存在返回 None
        """
        result = await self.db.execute(
            select(Page)
            .where(Page.slug == slug)
            .options(selectinload(Page.timeline_entries))
        )
        page = result.scalar_one_or_none()

        if page is None:
            return None

        # timeline_entries 已被 selectinload 预加载
        # 但在异步环境下，SQLAlchemy 可能不会自动排序，这里手动排序
        if page.timeline_entries:
            page.timeline_entries.sort(key=lambda e: e.date)

        return page

    # ------------------------------------------------------------------
    # 更新页面
    # ------------------------------------------------------------------

    async def update_page(self, slug: str, data: PageUpdate) -> Optional[Page]:
        """
        更新页面。

        更新规则：
        - title / page_type / compiled_truth: 直接覆盖
        - timeline_entries: ⚠️ APPEND-ONLY（只追加，不修改已有条目）
            这是 GBrain 的核心约束：
            - 旧证据不可删除，保证溯源能力
            - compiled_truth 可以被新信息"修正"
            - 但产生矛盾的信息仍然保留在 timeline 中

        Args:
            slug: 页面唯一标识
            data: 需要更新的字段

        Returns:
            更新后的 Page 对象，不存在返回 None
        """
        page = await self.get_page(slug)
        if page is None:
            return None

        # 更新标量字段
        if data.title is not None:
            page.title = data.title
        if data.page_type is not None:
            page.page_type = data.page_type
        if data.compiled_truth is not None:
            page.compiled_truth = data.compiled_truth

        # 追加 timeline（append-only！）
        if data.timeline_entries is not None:
            for entry_data in data.timeline_entries:
                entry = TimelineEntry(
                    page_id=page.id,
                    date=entry_data.date,
                    summary=entry_data.summary,
                    source_type=entry_data.source_type,
                )
                self.db.add(entry)

        await self.db.flush()

        # 如果 compiled_truth 更新了，重新提取实体和生成嵌入
        if data.compiled_truth is not None or data.title is not None:
            try:
                async with self.db.begin_nested():
                    await self._extract_and_create_entities(page)
            except Exception as e:
                logger.warning(f"实体提取失败（不影响更新）: {e}")

            try:
                await self._generate_and_store_embeddings(page)
            except Exception as e:
                logger.warning(f"嵌入生成失败（不影响更新）: {e}")

        # 手动查询 timeline 条目（避免 identity map 导致的 relationship 缓存问题）
        tl_result = await self.db.execute(
            select(TimelineEntry)
            .where(TimelineEntry.page_id == page.id)
            .order_by(TimelineEntry.date)
        )
        page.timeline_entries = list(tl_result.scalars().all())

        # 刷新 updated_at（onupdate 是 server-side，flush 后不会自动回读）
        await self.db.refresh(page, ["updated_at"])

        return page

    # ------------------------------------------------------------------
    # 分页列表
    # ------------------------------------------------------------------

    async def list_pages(
        self,
        page_type: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Page], int]:
        """
        分页查询页面列表。

        Args:
            page_type: 按类型过滤（None 表示全部）
            limit: 每页数量
            offset: 偏移量

        Returns:
            (pages_list, total_count)
        """
        query = select(Page)

        if page_type:
            query = query.where(Page.page_type == page_type)

        # 获取总数
        count_query = select(func.count()).select_from(query.subquery())
        total = await self.db.scalar(count_query) or 0

        # 分页查询（按 updated_at 降序）
        query = query.order_by(Page.updated_at.desc()).offset(offset).limit(limit)
        result = await self.db.execute(query)
        pages = list(result.scalars().all())

        return pages, total

    # ------------------------------------------------------------------
    # 删除页面
    # ------------------------------------------------------------------

    async def delete_page(self, slug: str) -> bool:
        """
        硬删除页面及其关联的所有数据。

        级联删除（由数据库 ON DELETE CASCADE 保证）：
        - timeline_entries
        - page_embeddings

        Args:
            slug: 页面唯一标识

        Returns:
            True 删除成功，False 页面不存在
        """
        page = await self.get_page(slug)
        if page is None:
            return False

        await self.db.delete(page)
        await self.db.flush()
        logger.info(f"已删除页面: slug='{slug}'")
        return True

    # ==================================================================
    # 内部辅助方法
    # ==================================================================

    async def _extract_and_create_entities(self, page: Page) -> None:
        """
        从页面文本中提取实体并建立关系。

        使用 SQLAlchemy savepoint (begin_nested) 隔离事务影响：
        - 实体提取失败时只回滚 savepoint，不影响主事务
        - 主事务（页面创建/更新）仍可正常提交
        """
        text_to_scan = f"{page.title}\n{page.compiled_truth or ''}"
        if not text_to_scan.strip():
            return

        try:
            async with self.db.begin_nested():
                await self._do_extract(text_to_scan, page)
        except Exception as e:
            logger.warning(f"实体提取失败（已回滚，不影响主事务）: {e}")

    async def _do_extract(self, text_to_scan: str, page: Page) -> None:
        """实体提取核心逻辑，运行在 savepoint 内。"""
        # 1. 使用 entity_extractor 提取实体
        candidates = await EntityExtractor.extract(self.db, text_to_scan)

        # 2. 确保页面对应的 Entity 存在（作为图谱的源节点）
        page_entity = await self._ensure_page_entity(page)

        # 3. 确保所有候选实体已存入数据库
        for cand in candidates:
            slug = cand["slug"]
            name = cand["name"]
            # 如果实体已通过 EntityDict 缓存存在，跳过
            cached = EntityDict.lookup(slug)
            if cached:
                continue
            # 检查数据库
            existing = await self.db.execute(
                select(Entity).where(
                    (Entity.slug == slug) | (Entity.name == name)
                )
            )
            if existing.scalar_one_or_none():
                continue
            # 创建新实体
            entity = Entity(
                name=name,
                slug=slug,
                entity_type=cand.get("entity_type", "concept"),
            )
            self.db.add(entity)
            await self.db.flush()
            # 加入缓存
            EntityDict.add_to_cache(entity)

        # 4. 使用 GraphService 检测关系
        graph = GraphService(self.db)
        detected = await graph.detect_relations(text_to_scan, page.slug)
        if detected:
            logger.info(f"为页面 '{page.slug}' 检测到 {len(detected)} 条关系。")

        # 5. 如果没有检测到关系，fallback：为每个候选实体创建默认关系
        if not detected and candidates:
            page_entity_id = (await self.db.execute(
                select(Entity).where(Entity.slug == page.slug)
            )).scalar_one_or_none()
            if page_entity_id:
                for cand in candidates:
                    target = EntityDict.lookup(cand["slug"])
                    if target is None:
                        continue
                    # 检查关系是否已存在
                    existing_rel = await self.db.execute(
                        select(Relation).where(
                            Relation.source_entity_id == page_entity_id.id,
                            Relation.target_entity_id == target["id"],
                        )
                    )
                    if existing_rel.scalar_one_or_none() is None:
                        rel_type = self._infer_default_relation(page.page_type)
                        rel = Relation(
                            source_entity_id=page_entity_id.id,
                            target_entity_id=target["id"],
                            relation_type=rel_type,
                        )
                        self.db.add(rel)
                await self.db.flush()

    async def _ensure_page_entity(self, page: Page) -> Entity:
        """
        确保页面对应的 Entity 存在，不存在则创建。
        """
        existing = await self.db.execute(
            select(Entity).where(Entity.slug == page.slug)
        )
        page_entity = existing.scalar_one_or_none()

        if page_entity is None:
            page_entity = Entity(
                name=page.title,
                slug=page.slug,
                entity_type=page.page_type if page.page_type != "note" else "concept",
            )
            self.db.add(page_entity)
            await self.db.flush()
            EntityDict.add_to_cache(page_entity)

        return page_entity

    @staticmethod
    def _infer_default_relation(page_type: str) -> str:
        """根据页面类型推断默认关系类型（fallback）。"""
        mapping = {
            "person": "works_at",
            "company": "invested_in",
            "event": "attended",
        }
        return mapping.get(page_type, "related_to")

    async def _generate_and_store_embeddings(self, page: Page) -> None:
        """
        生成页面文本的向量嵌入并存储。

        策略：
        - 将 compiled_truth 按段落分块（chunk）
        - 每个 chunk 生成一个嵌入向量
        - 覆盖写入：先删除旧嵌入，再写入新嵌入
        """
        texts_for_embedding = []
        chunks = []

        # 准备文本块
        if page.compiled_truth:
            # 按段落分割
            paragraphs = [p.strip() for p in page.compiled_truth.split("\n\n") if p.strip()]
            for i, para in enumerate(paragraphs):
                chunks.append(para)
                texts_for_embedding.append(f"{page.title}\n{para}")

        # 如果内容太短，使用标题 + 摘要
        if not texts_for_embedding:
            chunks.append(page.title)
            texts_for_embedding.append(page.title)

        # 生成嵌入
        vectors = await EmbeddingService.generate_embeddings(texts_for_embedding)
        if vectors is None:
            return

        # 删除旧的嵌入（覆盖写入）
        from sqlalchemy import delete
        await self.db.execute(
            delete(PageEmbedding).where(PageEmbedding.page_id == page.id)
        )

        # 存储新嵌入
        for i, (chunk, vector) in enumerate(zip(chunks, vectors)):
            emb = PageEmbedding(
                page_id=page.id,
                chunk_index=i,
            )
            emb.set_embedding(vector)
            self.db.add(emb)

        logger.info(f"为页面 '{page.slug}' 存储了 {len(vectors)} 条嵌入。")
