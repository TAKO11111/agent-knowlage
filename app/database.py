"""
数据库核心模块 — SQLAlchemy 异步模式 + FTS5 全文检索
=====================================================

设计思路：
- 使用 SQLAlchemy 2.0 异步 API（create_async_engine + AsyncSession）
- 使用 aiosqlite 作为异步 SQLite 驱动
- 利用 SQLite FTS5 扩展实现全文搜索，通过触发器自动同步 pages 表
"""

import json
import logging
from datetime import datetime
from typing import AsyncGenerator, Optional

import numpy as np
from sqlalchemy import (
    BLOB,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
    select,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 1. 数据库连接配置
# ---------------------------------------------------------------------------

# 数据库文件路径（相对于工作目录）
DATABASE_URL = "sqlite+aiosqlite:///./gbrain.db"

# 创建异步引擎
# - echo=True 会在控制台打印 SQL 语句（开发时方便调试，生产环境建议关闭）
# - poolclass=StaticPool 是 SQLite 的推荐设置，因为 SQLite 是单文件数据库
engine = create_async_engine(
    DATABASE_URL,
    echo=True,
    # SQLite 特定配置：启用 WAL 模式提升并发性能
    connect_args={"check_same_thread": False},
)

# 创建异步会话工厂
# expire_on_commit=False：提交后不自动过期，避免在事务外访问属性时报错
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# ---------------------------------------------------------------------------
# 2. ORM 基类
# ---------------------------------------------------------------------------

class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""
    pass


# ---------------------------------------------------------------------------
# 3. 核心 ORM 模型
# ---------------------------------------------------------------------------

class Page(Base):
    """
    页面表 — 存储所有知识页面。

    这是最核心的表，FTS5 全文检索也基于此表的内容。
    """
    __tablename__ = "pages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True, comment="URL 友好的唯一标识")
    title: Mapped[str] = mapped_column(String(500), nullable=False, comment="页面标题")
    page_type: Mapped[str] = mapped_column(String(50), nullable=False, default="note", comment="页面类型: note / person / company / event")
    compiled_truth: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="聚合后的真实信息（Markdown 格式）")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        onupdate=datetime.now,  # Python 侧计算，避免 server-side 不回读问题
        nullable=False,
    )

    # 关系
    timeline_entries = relationship("TimelineEntry", back_populates="page", cascade="all, delete-orphan")
    embeddings = relationship("PageEmbedding", back_populates="page", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<Page(id={self.id}, slug='{self.slug}', title='{self.title}')>"


class TimelineEntry(Base):
    """
    时间线条目表 — 存储与页面相关的时间线事件。

    例如：某人的入职日期、某公司的融资事件等。
    """
    __tablename__ = "timeline_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    page_id: Mapped[int] = mapped_column(Integer, ForeignKey("pages.id", ondelete="CASCADE"), nullable=False, index=True)
    date: Mapped[str] = mapped_column(String(50), nullable=False, comment="事件日期（ISO 格式或自由文本）")
    summary: Mapped[str] = mapped_column(String(1000), nullable=False, comment="事件摘要")
    source_type: Mapped[str] = mapped_column(String(50), nullable=True, comment="来源类型: linkedin / crunchbase / manual")

    # 关系
    page = relationship("Page", back_populates="timeline_entries")

    def __repr__(self) -> str:
        return f"<TimelineEntry(id={self.id}, date='{self.date}', summary='{self.summary[:30]}...')>"


class Entity(Base):
    """
    实体表 — 存储知识图谱中的节点（人、公司、概念等）。

    这是知识图谱的顶点。
    """
    __tablename__ = "entities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(500), nullable=False, comment="实体名称")
    slug: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True, comment="URL 友好的唯一标识")
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False, comment="实体类型: person / company / concept / event")

    # 关系 — 作为源实体
    source_relations = relationship(
        "Relation", foreign_keys="Relation.source_entity_id",
        back_populates="source_entity", cascade="all, delete-orphan",
    )
    # 关系 — 作为目标实体
    target_relations = relationship(
        "Relation", foreign_keys="Relation.target_entity_id",
        back_populates="target_entity", cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<Entity(id={self.id}, name='{self.name}', type='{self.entity_type}')>"


class Relation(Base):
    """
    关系表 — 存储实体之间的边（知识图谱的连线）。

    例如：person A "works_at" company B
    """
    __tablename__ = "relations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_entity_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    target_entity_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    relation_type: Mapped[str] = mapped_column(
        String(100), nullable=False, comment="关系类型: works_at / invested_in / founded_by / acquired",
    )

    # 关系
    source_entity = relationship("Entity", foreign_keys=[source_entity_id], back_populates="source_relations")
    target_entity = relationship("Entity", foreign_keys=[target_entity_id], back_populates="target_relations")

    def __repr__(self) -> str:
        return f"<Relation(id={self.id}, {self.relation_type})>"


class PageEmbedding(Base):
    """
    页面嵌入表 — 存储页面的向量嵌入（用于语义搜索）。

    embedding_blob 以 BLOB 形式存储 numpy 数组（float32）。
    每条记录对应页面文本的一个 chunk。
    """
    __tablename__ = "page_embeddings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    page_id: Mapped[int] = mapped_column(Integer, ForeignKey("pages.id", ondelete="CASCADE"), nullable=False, index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, comment="文本块在页面内的序号")
    embedding_blob: Mapped[bytes] = mapped_column(BLOB, nullable=False, comment="向量嵌入的二进制数据（float32 数组）")

    # 关系
    page = relationship("Page", back_populates="embeddings")

    def __repr__(self) -> str:
        return f"<PageEmbedding(page_id={self.page_id}, chunk={self.chunk_index})>"

    # ------------------------------------------------------------------
    # 辅助方法：序列化 / 反序列化向量
    # ------------------------------------------------------------------

    def set_embedding(self, vector: np.ndarray) -> None:
        """将 numpy 向量转为 BLOB 存储。"""
        self.embedding_blob = vector.astype(np.float32).tobytes()

    def get_embedding(self) -> np.ndarray:
        """从 BLOB 恢复为 numpy 向量。"""
        return np.frombuffer(self.embedding_blob, dtype=np.float32)


# ---------------------------------------------------------------------------
# 4. FTS5 全文检索 — 虚拟表 + 触发器
# ---------------------------------------------------------------------------
#
# 【知识点】FTS5 是什么？
# FTS5 是 SQLite 内置的全文检索引擎扩展（Virtual Table Module）。
# 它会在后台为文本内容建立倒排索引，支持：
#   - MATCH 语法进行关键词搜索
#   - 按相关性排序（bm25 算法）
#   - 前缀搜索、短语搜索、NEAR 搜索等
#
# 【知识点】content= 选项
# 创建 FTS5 表时指定 content=pages，表示 FTS5 不复制数据，
# 而是在外部表 pages 上建立索引。这样节省存储空间，
# 但需要触发器手动保持同步。
#
# 【知识点】content_rowid=
# 指定外部表的 rowid 映射，FTS5 通过这个值关联到 pages 表的主键。
#
# ---------------------------------------------------------------------------

# FTS5 建表 SQL
SQL_CREATE_FTS5 = """
CREATE VIRTUAL TABLE IF NOT EXISTS page_fts USING fts5(
    title,
    compiled_truth,
    content=pages,
    content_rowid=id,
    tokenize='unicode61 remove_diacritics 2'
);
"""

# FTS5 同步触发器定义列表（每条一条完整 SQL）
# 注意：每一条必须是一个完整的 CREATE TRIGGER 语句，不能拆分。
# 因为触发器中可能包含多个 INSERT 语句，用 ;\n 拆分会导致错误。
SQL_FTS5_TRIGGERS = [
    """
    CREATE TRIGGER IF NOT EXISTS pages_ai AFTER INSERT ON pages BEGIN
        INSERT INTO page_fts(rowid, title, compiled_truth)
        VALUES (new.id, new.title, new.compiled_truth);
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS pages_ad AFTER DELETE ON pages BEGIN
        INSERT INTO page_fts(page_fts, rowid, title, compiled_truth)
        VALUES ('delete', old.id, old.title, old.compiled_truth);
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS pages_au AFTER UPDATE ON pages BEGIN
        INSERT INTO page_fts(page_fts, rowid, title, compiled_truth)
        VALUES ('delete', old.id, old.title, old.compiled_truth);
        INSERT INTO page_fts(rowid, title, compiled_truth)
        VALUES (new.id, new.title, new.compiled_truth);
    END;
    """,
]


async def create_fts5_table() -> None:
    """
    创建 FTS5 虚拟表和触发器。

    必须在 Base.metadata.create_all() 之后调用，因为 FTS5 依赖 pages 表。
    """
    async with engine.begin() as conn:
        # 开启 WAL 模式（提升并发性能）
        await conn.execute(text("PRAGMA journal_mode=WAL;"))

        # 创建 FTS5 虚拟表
        await conn.execute(text(SQL_CREATE_FTS5))

        # 逐条执行触发器（每条是完整独立的 CREATE TRIGGER 语句）
        for trigger in SQL_FTS5_TRIGGERS:
            await conn.execute(text(trigger))


async def rebuild_fts5_index() -> None:
    """
    重建 FTS5 索引（当需要批量重新索引时使用）。
    此操作会扫描整个 pages 表重新建立全文索引。
    """
    async with engine.begin() as conn:
        await conn.execute(text("INSERT INTO page_fts(page_fts) VALUES ('rebuild');"))
    logger.info("FTS5 索引重建完成。")


# ---------------------------------------------------------------------------
# 5. 数据库初始化和依赖注入
# ---------------------------------------------------------------------------

async def init_db() -> None:
    """
    初始化数据库：
    1. 创建所有 ORM 表
    2. 创建 FTS5 虚拟表和触发器
    """
    # 创建 ORM 表（Base.metadata 中包含所有继承 Base 的模型）
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # 创建 FTS5 虚拟表
    await create_fts5_table()

    logger.info("数据库初始化完成。")


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI 依赖注入函数。
    每个请求获得一个独立 session，请求结束时提交或回滚。
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


# ---------------------------------------------------------------------------
# 6. 便捷查询方法
# ---------------------------------------------------------------------------

async def search_pages_fts(db: AsyncSession, query: str, limit: int = 10) -> list[tuple[Page, float]]:
    """
    使用 FTS5 进行全文搜索，返回 (Page, 相关性分数) 列表。

    【知识点】FTS5 的 MATCH 语法
    - query 中的关键词用空格分隔，FTS5 默认进行 AND 搜索
    - 使用 bm25() 函数计算相关性分数（分数越低越相关）
    - 分数为 0.0 表示完美匹配
    """
    # 使用 FTS5 的 bm25 排序（分数越低越相关）
    stmt = text("""
        SELECT p.*, bm25(page_fts) AS rank
        FROM page_fts
        JOIN pages p ON p.id = page_fts.rowid
        WHERE page_fts MATCH :query
        ORDER BY rank
        LIMIT :limit
    """)

    result = await db.execute(stmt, {"query": query, "limit": limit})
    rows = result.fetchall()

    # 手动映射到 Page 对象
    pages = []
    for row in rows:
        page = Page(
            id=row.id,
            slug=row.slug,
            title=row.title,
            page_type=row.page_type,
            compiled_truth=row.compiled_truth,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
        pages.append((page, row.rank))

    return pages


async def find_similar_pages(
    db: AsyncSession,
    query_vector: np.ndarray,
    top_k: int = 5,
) -> list[tuple[Page, float]]:
    """
    语义搜索：根据向量嵌入查找最相似的页面。

    使用余弦相似度（cosine similarity）进行比较。
    注意：这里使用 Python 层计算，适合数据量不大的场景。
    如果数据量很大（>10万条），建议改用 pgvector 或专门的向量数据库。

    Args:
        db: 数据库会话
        query_vector: 查询向量（由 OpenAI Embedding API 生成）
        top_k: 返回前 K 个结果

    Returns:
        [(Page, similarity_score), ...] 按相似度降序排列
    """
    # 查询所有嵌入
    stmt = select(PageEmbedding)
    result = await db.execute(stmt)
    all_embeddings = result.scalars().all()

    # 计算余弦相似度
    scores: list[tuple[int, float]] = []  # (page_id, score)
    for emb in all_embeddings:
        vec = emb.get_embedding()
        # 余弦相似度
        dot = np.dot(query_vector, vec)
        norm = np.linalg.norm(query_vector) * np.linalg.norm(vec)
        score = dot / norm if norm > 0 else 0.0
        scores.append((emb.page_id, float(score)))

    # 按分数降序排序，取 top_k
    scores.sort(key=lambda x: x[1], reverse=True)
    top_scores = scores[:top_k]

    # 查询对应的 Page 对象
    if not top_scores:
        return []

    page_ids = [ps[0] for ps in top_scores]
    stmt = select(Page).where(Page.id.in_(page_ids))
    result = await db.execute(stmt)
    pages = {p.id: p for p in result.scalars().all()}

    return [(pages[pid], score) for pid, score in top_scores if pid in pages]


# ---------------------------------------------------------------------------
# 7. 使用示例（可直接运行测试）
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import asyncio

    async def demo() -> None:
        """演示异步数据库操作。"""
        await init_db()

        async with AsyncSessionLocal() as session:
            # 创建页面
            page = Page(
                slug="elon-musk",
                title="Elon Musk",
                page_type="person",
                compiled_truth="## 概述\nElon Musk 是 Tesla 和 SpaceX 的 CEO。\n\n## 教育\n曾就读于宾夕法尼亚大学。",
            )
            session.add(page)
            await session.commit()
            await session.refresh(page)
            print(f"创建页面: {page}")

            # FTS5 搜索测试
            results = await search_pages_fts(session, "Musk")
            print(f"FTS5 搜索结果: {len(results)} 条")
            for p, rank in results:
                print(f"  - {p.title} (score: {rank:.4f})")

            # 创建时间线
            entry = TimelineEntry(
                page_id=page.id,
                date="2022-10-27",
                summary="完成对 Twitter 的收购",
                source_type="manual",
            )
            session.add(entry)
            await session.commit()
            print(f"创建时间线条目: {entry}")

            # 创建实体和关系
            elon = Entity(name="Elon Musk", slug="elon-musk", entity_type="person")
            tesla = Entity(name="Tesla", slug="tesla", entity_type="company")
            session.add_all([elon, tesla])
            await session.commit()

            rel = Relation(
                source_entity_id=elon.id,
                target_entity_id=tesla.id,
                relation_type="works_at",
            )
            session.add(rel)
            await session.commit()
            print(f"创建关系: {elon.name} --{rel.relation_type}--> {tesla.name}")

    asyncio.run(demo())
