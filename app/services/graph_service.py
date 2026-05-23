"""
图服务 — 知识图谱的关系检测与查询
====================================

功能：
1. detect_relations：从文本中检测 5 种固定关系
2. add_relation：存储关系到数据库
3. get_related_entities：多层级图谱遍历（递归 CTE）
4. get_backlinks：反向链接查询

设计原则 — 零 LLM 调用
-------------------------
所有关系检测基于关键词字符串匹配，原因：
- ✅ 确定性：同一文本永远产生同一结果
- ✅ 低成本：无 API 调用费用
- ✅ 低延迟：微秒级完成
- ❌ 低召回：只能识别预设模式
- ❌ 无语义：无法理解 "苹果公司" 和 "Apple Inc." 是同一实体
"""

import logging
import re
from typing import Optional

from sqlalchemy import and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Entity, Relation

logger = logging.getLogger(__name__)


# ======================================================================
# 1. 五种固定关系类型
# ======================================================================

RELATION_TYPES = {
    "works_at": "就职",
    "invested_in": "投资",
    "founded": "创立",
    "advises": "顾问",
    "attended": "参会/就读",
}

# 关系关键词模式
# 每条：(pattern, relation_type, capture_group_for_target)
# 匹配成功 → source_entity 与提取到的 target 建立指定关系
DETECT_PATTERNS: list[tuple[re.Pattern, str, int]] = [
    # ---- works_at ----
    (re.compile(r"(?:是|现任|担任)\s*(.+?)\s*(?:的)?\s*CEO", re.IGNORECASE), "works_at", 1),
    (re.compile(r"CEO\s*(?:of|at|兼)\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "works_at", 1),
    (re.compile(r"(?:工作|任职|就职)\s*(?:于|在|at)\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "works_at", 1),
    (re.compile(r"入职\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "works_at", 1),
    (re.compile(r",\s*(\w+(?:\s+\w+)?)\s*(?:公司的)?\s*(?:CEO|CTO|CFO)", re.IGNORECASE), "works_at", 1),
    (re.compile(r"(?:works?|employed)\s*at\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "works_at", 1),
    (re.compile(r"(?:is|are)\s+(?:the\s+)?(?:CEO|CTO|CFO|VP|director|manager)\s+(?:of|at)\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "works_at", 1),
    (re.compile(r"(@\w+)\s*[：:]\s*(?:CEO|CTO|CFO|VP|director|manager)\s+(?:of|at)\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "works_at", 2),

    # ---- invested_in ----
    (re.compile(r"投资\s*(?:了)?\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "invested_in", 1),
    (re.compile(r"(?:领投|跟投|参投)\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "invested_in", 1),
    (re.compile(r"invested?\s*in\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "invested_in", 1),
    (re.compile(r"(?:investor|investment)\s+in\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "invested_in", 1),

    # ---- founded ----
    (re.compile(r"(?:创立|创建|创办|成立)\s*(?:了)?\s*(?:的)?\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "founded", 1),
    (re.compile(r"(?:联合)?(?:创始人|创立者|创办人)\s*(?:of|兼|于)?\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "founded", 1),
    (re.compile(r"found(?:ed)?\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "founded", 1),
    (re.compile(r"co-founded\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "founded", 1),

    # ---- advises ----
    (re.compile(r"(?:担任|作为)\s*(.+?)\s*(?:的)?\s*(?:顾问|董事)", re.IGNORECASE), "advises", 1),
    (re.compile(r"(?:顾问|董事)\s*(?:于|of|at)\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "advises", 1),
    (re.compile(r"advises?\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "advises", 1),
    (re.compile(r"(?:advisor|board\s*member)\s+(?:of|at)\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "advises", 1),

    # ---- attended ----
    (re.compile(r"毕业于\s*(.+?(?:大学|学院|学校))", re.IGNORECASE), "attended", 1),
    (re.compile(r"就读\s*(?:于|at)\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "attended", 1),
    (re.compile(r"(?:参加|参与|出席)\s*(?:了)?\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "attended", 1),
    (re.compile(r"studied?\s+at\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "attended", 1),
    (re.compile(r"attended?\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "attended", 1),
]


def _clean_name(raw: str) -> str:
    """清洗实体名称。"""
    name = raw.strip()
    name = name.rstrip(".,;:!?、，。；：！？）)】〕》」』】　　 ")
    if len(name) > 100:
        name = name[:100]
    return name


def _name_to_slug(name: str) -> str:
    """将名称转为 slug。"""
    slug = re.sub(r'[^a-z0-9\u4e00-\u9fff]+', '-', name.lower()).strip('-')
    if not slug:
        slug = f"entity-{abs(hash(name)) & 0xffffff}"
    return slug


# ======================================================================
# 2. GraphService
# ======================================================================

class GraphService:
    """
    知识图谱服务。

    所有方法需要 AsyncSession 参数。
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    # ------------------------------------------------------------------
    # 2a. 关系检测：从文本中提取关系
    # ------------------------------------------------------------------

    async def detect_relations(
        self,
        text: str,
        source_slug: str,
    ) -> list[dict]:
        """
        从文本中检测关系。

        流程:
        1. 对每条关系模式进行正则匹配
        2. 匹配成功的 → 提取目标实体名 → 在实体字典中查找或创建
        3. 存入 relations 表

        Args:
            text: 待检测的文本（通常为 compiled_truth）
            source_slug: 源实体 slug（通常是页面对应的实体）

        Returns:
            [{"relation_type", "source_slug", "target_slug", "target_name"}, ...]
        """
        if not text:
            return []

        # 查找源实体
        source_result = await self.db.execute(
            select(Entity).where(Entity.slug == source_slug)
        )
        source_entity = source_result.scalar_one_or_none()
        if source_entity is None:
            logger.warning(f"源实体未找到: {source_slug}")
            return []

        detected = []

        for pattern, rel_type, group_idx in DETECT_PATTERNS:
            for match in pattern.finditer(text):
                raw_name = _clean_name(match.group(group_idx))
                if not raw_name:
                    continue

                target_name = raw_name
                target_slug = _name_to_slug(target_name)

                # 查找目标实体
                target_result = await self.db.execute(
                    select(Entity).where(
                        (Entity.slug == target_slug) | (Entity.name == target_name)
                    )
                )
                target_entity = target_result.scalar_one_or_none()

                # 如果不存在，创建目标实体
                if target_entity is None:
                    target_entity = Entity(
                        name=target_name,
                        slug=target_slug,
                        entity_type=self._infer_type(rel_type),
                    )
                    self.db.add(target_entity)
                    await self.db.flush()

                # 创建关系（如果不存在）
                existing = await self.db.execute(
                    select(Relation).where(
                        Relation.source_entity_id == source_entity.id,
                        Relation.target_entity_id == target_entity.id,
                        Relation.relation_type == rel_type,
                    )
                )
                if existing.scalar_one_or_none() is None:
                    rel = Relation(
                        source_entity_id=source_entity.id,
                        target_entity_id=target_entity.id,
                        relation_type=rel_type,
                    )
                    self.db.add(rel)

                detected.append({
                    "relation_type": rel_type,
                    "source_slug": source_slug,
                    "target_slug": target_slug,
                    "target_name": target_name,
                })

        if detected:
            await self.db.flush()
            logger.info(f"检测到 {len(detected)} 条关系: {source_slug}")

        return detected

    @staticmethod
    def _infer_type(relation_type: str) -> str:
        """根据关系类型推断目标实体类型。"""
        type_map = {
            "works_at": "company",
            "invested_in": "company",
            "founded": "company",
            "advises": "organization",
            "attended": "organization",
        }
        return type_map.get(relation_type, "concept")

    # ------------------------------------------------------------------
    # 2b. 手动添加关系
    # ------------------------------------------------------------------

    async def add_relation(
        self,
        source_slug: str,
        target_slug: str,
        relation_type: str,
    ) -> Optional[dict]:
        """
        手动添加一条关系。

        如果关系已存在则忽略（幂等操作）。

        Args:
            source_slug: 源实体 slug
            target_slug: 目标实体 slug
            relation_type: 关系类型（必须为 5 种之一）

        Returns:
            关系字典，如果实体不存在返回 None

        Raises:
            ValueError: relation_type 不合法
        """
        if relation_type not in RELATION_TYPES:
            raise ValueError(
                f"不支持的关系类型: '{relation_type}'。"
                f"可选: {list(RELATION_TYPES.keys())}"
            )

        # 查找源实体
        source = await self.db.execute(
            select(Entity).where(Entity.slug == source_slug)
        )
        source_entity = source.scalar_one_or_none()
        if not source_entity:
            logger.warning(f"源实体未找到: {source_slug}")
            return None

        # 查找或创建目标实体
        target = await self.db.execute(
            select(Entity).where(Entity.slug == target_slug)
        )
        target_entity = target.scalar_one_or_none()
        if not target_entity:
            # 用 slug 反推名称（slug → name）
            target_name = target_slug.replace("-", " ").title()
            target_entity = Entity(
                name=target_name,
                slug=target_slug,
                entity_type=self._infer_type(relation_type),
            )
            self.db.add(target_entity)
            await self.db.flush()

        # 检查是否已存在
        existing = await self.db.execute(
            select(Relation).where(
                Relation.source_entity_id == source_entity.id,
                Relation.target_entity_id == target_entity.id,
                Relation.relation_type == relation_type,
            )
        )
        if existing.scalar_one_or_none():
            logger.info(f"关系已存在: {source_slug} --{relation_type}--> {target_slug}")
            return {
                "relation_type": relation_type,
                "source_slug": source_slug,
                "target_slug": target_slug,
                "created": False,
            }

        # 创建关系
        rel = Relation(
            source_entity_id=source_entity.id,
            target_entity_id=target_entity.id,
            relation_type=relation_type,
        )
        self.db.add(rel)
        await self.db.flush()

        logger.info(f"关系已创建: {source_slug} --{relation_type}--> {target_slug}")
        return {
            "relation_type": relation_type,
            "source_slug": source_slug,
            "target_slug": target_slug,
            "created": True,
        }

    # ------------------------------------------------------------------
    # 2c. 多层级图谱遍历
    # ------------------------------------------------------------------

    async def get_related_entities(
        self,
        slug: str,
        relation_type: Optional[str] = None,
        direction: str = "outgoing",
        depth: int = 1,
    ) -> list[dict]:
        """
        图谱遍历：查询与指定实体相关的其他实体。

        使用 SQLite 递归 CTE（Common Table Expression）实现多层级遍历。

        Args:
            slug: 起始实体 slug
            relation_type: 过滤关系类型（None 表示全部）
            direction: "outgoing"（出边）或 "incoming"（入边）
            depth: 遍历深度（1 = 直接关联，2 = 隔一层，最大 5）

        Returns:
            [{"slug", "name", "entity_type", "relation_type", "depth", "path"}, ...]
        """
        # 限制最大深度，防止无限递归
        depth = min(max(depth, 1), 5)

        # 查找起始实体
        start = await self.db.execute(
            select(Entity).where(Entity.slug == slug)
        )
        start_entity = start.scalar_one_or_none()
        if not start_entity:
            return []

        if direction == "outgoing":
            # 出边：source -> target
            cte_sql = """
            WITH RECURSIVE graph_traversal AS (
                -- 初始行：起始实体的直接关系
                SELECT
                    e.id,
                    e.slug,
                    e.name,
                    e.entity_type,
                    r.relation_type,
                    1 AS depth,
                    CAST(e.name AS TEXT) AS path
                FROM relations r
                JOIN entities e ON e.id = r.target_entity_id
                WHERE r.source_entity_id = :start_id
                {rel_filter}

                UNION ALL

                -- 递归：继续延伸
                SELECT
                    e.id,
                    e.slug,
                    e.name,
                    e.entity_type,
                    r.relation_type,
                    gt.depth + 1,
                    gt.path || ' -> ' || e.name
                FROM graph_traversal gt
                JOIN relations r ON r.source_entity_id = (
                    SELECT id FROM entities WHERE slug = gt.slug
                )
                JOIN entities e ON e.id = r.target_entity_id
                WHERE gt.depth < :max_depth
                {rel_filter_recursive}
            )
            SELECT DISTINCT slug, name, entity_type, relation_type, depth, path
            FROM graph_traversal
            ORDER BY depth, name
            """
        else:
            # 入边：target <- source（谁指向了我）
            cte_sql = """
            WITH RECURSIVE graph_traversal AS (
                SELECT
                    e.id,
                    e.slug,
                    e.name,
                    e.entity_type,
                    r.relation_type,
                    1 AS depth,
                    CAST(e.name AS TEXT) AS path
                FROM relations r
                JOIN entities e ON e.id = r.source_entity_id
                WHERE r.target_entity_id = :start_id
                {rel_filter}

                UNION ALL

                SELECT
                    e.id,
                    e.slug,
                    e.name,
                    e.entity_type,
                    r.relation_type,
                    gt.depth + 1,
                    gt.path || ' <- ' || e.name
                FROM graph_traversal gt
                JOIN relations r ON r.target_entity_id = (
                    SELECT id FROM entities WHERE slug = gt.slug
                )
                JOIN entities e ON e.id = r.source_entity_id
                WHERE gt.depth < :max_depth
                {rel_filter_recursive}
            )
            SELECT DISTINCT slug, name, entity_type, relation_type, depth, path
            FROM graph_traversal
            ORDER BY depth, name
            """

        # 关系类型过滤
        rel_filter = ""
        rel_filter_recursive = ""
        if relation_type:
            rel_filter = f"AND r.relation_type = '{relation_type}'"
            rel_filter_recursive = f"AND r.relation_type = '{relation_type}'"

        sql = cte_sql.format(
            rel_filter=rel_filter,
            rel_filter_recursive=rel_filter_recursive,
        )

        result = await self.db.execute(
            text(sql),
            {
                "start_id": start_entity.id,
                "max_depth": depth,
            },
        )
        rows = result.fetchall()

        return [
            {
                "slug": row.slug,
                "name": row.name,
                "entity_type": row.entity_type,
                "relation_type": row.relation_type,
                "depth": row.depth,
                "path": row.path,
            }
            for row in rows
        ]

    # ------------------------------------------------------------------
    # 2d. 反向链接查询
    # ------------------------------------------------------------------

    async def get_backlinks(self, slug: str) -> list[dict]:
        """
        反向链接：查询所有指向该实体的其他实体。

        类似于 Wikipedia 的 "链入页面" 功能。

        Args:
            slug: 目标实体的 slug

        Returns:
            [{"slug", "name", "entity_type", "relation_type", "source_slug", "source_name"}, ...]
        """
        # 查找目标实体
        target = await self.db.execute(
            select(Entity).where(Entity.slug == slug)
        )
        target_entity = target.scalar_one_or_none()
        if not target_entity:
            return []

        # 查询所有指向该实体的关系
        stmt = select(
            Relation.relation_type,
            Entity.id,
            Entity.slug,
            Entity.name,
            Entity.entity_type,
        ).join(
            Entity, Relation.source_entity_id == Entity.id,
        ).where(
            Relation.target_entity_id == target_entity.id,
        )

        result = await self.db.execute(stmt)
        rows = result.fetchall()

        return [
            {
                "relation_type": row.relation_type,
                "source_slug": row.slug,
                "source_name": row.name,
                "source_type": row.entity_type,
            }
            for row in rows
        ]

    # ------------------------------------------------------------------
    # 2e. 获取实体完整图谱
    # ------------------------------------------------------------------

    async def get_entity_graph(
        self,
        slug: str,
        depth: int = 2,
    ) -> dict:
        """
        获取一个实体的完整图谱信息。

        Args:
            slug: 实体 slug
            depth: 遍历深度

        Returns:
            {
                "entity": {"slug", "name", "entity_type"},
                "outgoing": [...],  # 该实体指向的实体
                "incoming": [...],  # 指向该实体的实体
                "backlinks": [...], # 所有反向链接
            }
        """
        # 获取实体基本信息
        entity_result = await self.db.execute(
            select(Entity).where(Entity.slug == slug)
        )
        entity = entity_result.scalar_one_or_none()
        if not entity:
            return {"entity": None, "outgoing": [], "incoming": [], "backlinks": []}

        outgoing = await self.get_related_entities(
            slug=slug, direction="outgoing", depth=depth,
        )
        incoming = await self.get_related_entities(
            slug=slug, direction="incoming", depth=depth,
        )
        backlinks = await self.get_backlinks(slug=slug)

        return {
            "entity": {
                "slug": entity.slug,
                "name": entity.name,
                "entity_type": entity.entity_type,
            },
            "outgoing": outgoing,
            "incoming": incoming,
            "backlinks": backlinks,
        }
