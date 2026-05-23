"""
混合检索服务 — FTS5 全文搜索 + 向量语义搜索 + RRF 融合
========================================================

GBrain 最核心的检索模块，整合三种搜索能力：

┌────────────────────────────────────────────────────────┐
│                    hybrid_search()                      │
│  ┌─────────────────┐    ┌──────────────────────────┐   │
│  │ keyword_search() │    │     vector_search()      │   │
│  │  SQLite FTS5     │    │  余弦相似度 top-k        │   │
│  │  bm25() 排序     │    │  遍历所有 embedding      │   │
│  └────────┬────────┘    └───────────┬──────────────┘   │
│           └──────────┬──────────────┘                   │
│                      ▼                                  │
│              RRF (Reciprocal Rank Fusion)               │
│         score = Σ 1/(k + rank_i),  k = 60              │
│                      ▼                                  │
│              排序去重 → 返回 top-N                       │
└────────────────────────────────────────────────────────┘

RRF 为什么比加权平均更适合混合检索？
─────────────────────────────────────
1. 分数不可比：FTS5 的 bm25() 是负分（越接近 0 越相关），
   而余弦相似度是 [0, 1]。加权平均需要先做 min-max 归一化，
   但归一化对离群值敏感。

2. RRF 只关心排名：不管原始分数分布如何，RRF 只看
   每个文档在各自方法中的排序位置，天然跨方法可比。

3. 鲁棒性：即使某个方法完全失效（返回不相关结果），
   RRF 会给它很低权重，不会污染最终结果。

k=60 这个参数怎么来的？
───────────────────────
- 来自 Cormack et al. 2019 年的 RRF 原始论文
- k=60 是一个"保守但有效"的默认值
- k 越大，低排名结果获得的权重越高
  → k→∞ 时 RRF 退化为简单 rank 求和
- k 越小，只有 top 结果才有显著权重
  → k→0 时 RRF 等价于只取每个结果的最佳排名
- 经验表明 k=60 在绝大多数场景下都能取得最佳平衡
"""

import asyncio
import logging
import re
from typing import Optional

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Page, PageEmbedding

logger = logging.getLogger(__name__)


# ======================================================================
# 搜索结果的统一数据结构
# ======================================================================

class SearchResult:
    """单条搜索结果。"""

    def __init__(
        self,
        page_id: int,
        slug: str,
        title: str,
        score: float = 0.0,
        snippet: str = "",
        match_type: str = "",
    ):
        self.page_id = page_id
        self.slug = slug
        self.title = title
        self.score = score          # RRF 融合后分数
        self.snippet = snippet      # 匹配片段摘要
        self.match_type = match_type  # "keyword" / "vector" / "hybrid"

    def to_dict(self) -> dict:
        return {
            "page_id": self.page_id,
            "slug": self.slug,
            "title": self.title,
            "score": round(self.score, 4),
            "snippet": self.snippet,
            "match_type": self.match_type,
        }

    def __repr__(self) -> str:
        return f"<SearchResult(slug='{self.slug}', score={self.score:.4f})>"


# ======================================================================
# FTS5 查询构建
# ======================================================================

# FTS5 特殊字符（需要转义）
FTS5_SPECIAL_CHARS = re.compile(r'[+\-*()"~^]')


def _build_fts5_query(raw: str) -> str:
    """
    将用户输入转为 FTS5 安全查询。

    FTS5 的 MATCH 语法支持：
    - 简单词：   MATCH 'tesla'
    - AND 搜索： MATCH 'tesla musk'  （空格 = AND）
    - 短语搜索： MATCH '"elon musk"'
    - 前缀搜索： MATCH 'tes*'
    - OR 搜索：  MATCH 'tesla OR spacex'

    策略：对用户输入做安全处理，去除特殊字符，按空格分词后
    用 AND 连接，支持前缀匹配。
    """
    # 移除 FTS5 特殊字符
    safe = FTS5_SPECIAL_CHARS.sub(" ", raw)
    # 分词，过滤空词和过短的词
    tokens = [t for t in safe.split() if len(t) > 1]
    if not tokens:
        # 如果分词后为空（如单个字符），用原词加前缀匹配
        return f'"{raw}"*' if len(raw) > 1 else raw
    # 每个词加前缀匹配（更宽容）
    return " AND ".join(f'"{t}"*' for t in tokens)


# ======================================================================
# SearchService
# ======================================================================

class SearchService:
    """
    混合检索服务。

    所有方法需要 AsyncSession 参数。
    使用 @classmethod 以便直接调用，无需实例化。
    """

    # RRF 常数（GBrain 标准值）
    RRF_K = 60

    # ------------------------------------------------------------------
    # 1. 关键词搜索（FTS5 + bm25）
    # ------------------------------------------------------------------

    @classmethod
    async def keyword_search(
        cls,
        db: AsyncSession,
        query: str,
        limit: int = 10,
    ) -> list[SearchResult]:
        """
        使用 SQLite FTS5 进行全文关键词搜索。

        利用 FTS5 的 bm25() 函数进行相关性排序。
        分数越低越相关（bm25 特性），但此处取绝对值便于理解。

        Args:
            db: 数据库会话
            query: 用户查询（自动构建 FTS5 安全查询）
            limit: 返回条数

        Returns:
            [SearchResult, ...] 按 bm25 分数升序（最相关在前）
        """
        if not query or not query.strip():
            return []

        fts5_query = _build_fts5_query(query)

        sql = """
        SELECT
            p.id,
            p.slug,
            p.title,
            bm25(page_fts, 0.0, 1.0) AS rank,
            snippet(page_fts, 1, '<b>', '</b>', '...', 32) AS snippet_text
        FROM page_fts
        JOIN pages p ON p.id = page_fts.rowid
        WHERE page_fts MATCH :query
        ORDER BY rank
        LIMIT :limit
        """

        try:
            result = await db.execute(text(sql), {"query": fts5_query, "limit": limit})
            rows = result.fetchall()
        except Exception as e:
            logger.warning(f"FTS5 搜索失败 (query={fts5_query}): {e}")
            # 如果 FTS5 语法有误，退化为 LIKE 搜索
            return await cls._fallback_like_search(db, query, limit)

        results = []
        for row in rows:
            # bm25 分数是越小越相关，转为越大越相关（取负值）方便融合
            score = -float(row.rank) if row.rank is not None else 0.0
            results.append(SearchResult(
                page_id=row.id,
                slug=row.slug,
                title=row.title,
                score=score,
                snippet=row.snippet_text or "",
                match_type="keyword",
            ))

        logger.info(f"FTS5 搜索: query='{query}' → {len(results)} 条结果")
        return results

    @classmethod
    async def _fallback_like_search(
        cls,
        db: AsyncSession,
        query: str,
        limit: int = 10,
    ) -> list[SearchResult]:
        """
        FTS5 搜索失败时的降级方案：使用 LIKE 模糊匹配。
        """
        pattern = f"%{query}%"
        stmt = (
            select(Page)
            .where(
                (Page.title.ilike(pattern)) | (Page.compiled_truth.ilike(pattern))
            )
            .limit(limit)
        )
        result = await db.execute(stmt)
        pages = result.scalars().all()

        return [
            SearchResult(
                page_id=p.id,
                slug=p.slug,
                title=p.title,
                score=1.0,
                match_type="keyword_fallback",
            )
            for p in pages
        ]

    # ------------------------------------------------------------------
    # 2. 向量语义搜索
    # ------------------------------------------------------------------

    @classmethod
    async def vector_search(
        cls,
        db: AsyncSession,
        query_embedding: np.ndarray,
        limit: int = 10,
    ) -> list[SearchResult]:
        """
        向量语义搜索：余弦相似度 top-k。

        遍历所有 embedding，计算余弦相似度，取 top-k。
        数据量小时（<500 页面）直接在 Python 中计算即可。
        数据量大时应改用 Faiss / usearch 等 ANN 库。

        Args:
            db: 数据库会话
            query_embedding: 查询向量（float32）
            limit: 返回条数

        Returns:
            [SearchResult, ...] 按相似度降序
        """
        if query_embedding is None or query_embedding.size == 0:
            return []

        # 查询所有 embedding
        result = await db.execute(
            select(PageEmbedding)
        )
        all_embeddings = list(result.scalars().all())

        if not all_embeddings:
            return []

        # 计算相似度
        # 按 page_id 聚合：一个页面可能有多个 chunk，取最高分
        page_scores: dict[int, float] = {}
        for emb in all_embeddings:
            vec = emb.get_embedding()
            score = EmbeddingService.cosine_similarity(query_embedding, vec)
            # 取每个页面的最高分（max pooling over chunks）
            if emb.page_id not in page_scores or score > page_scores[emb.page_id]:
                page_scores[emb.page_id] = score

        if not page_scores:
            return []

        # 排序取 top-k
        sorted_pages = sorted(
            page_scores.items(), key=lambda x: x[1], reverse=True
        )[:limit]

        page_ids = [pid for pid, _ in sorted_pages]
        score_map = dict(sorted_pages)

        # 查询 Page 信息
        pages_result = await db.execute(
            select(Page).where(Page.id.in_(page_ids))
        )
        pages = {p.id: p for p in pages_result.scalars().all()}

        results = []
        for pid in page_ids:
            page = pages.get(pid)
            if page:
                results.append(SearchResult(
                    page_id=pid,
                    slug=page.slug,
                    title=page.title,
                    score=score_map[pid],
                    match_type="vector",
                ))

        logger.info(f"向量搜索: top-k 结果 {len(results)} 条")
        return results

    # ------------------------------------------------------------------
    # 3. 混合检索（RRF 融合）
    # ------------------------------------------------------------------

    @classmethod
    async def hybrid_search(
        cls,
        db: AsyncSession,
        query: str,
        limit: int = 10,
        keyword_limit: int = 20,
        vector_limit: int = 20,
    ) -> list[SearchResult]:
        """
        混合检索：关键词 + 向量并行搜索，RRF 融合排序。

        流程：
        1. 并行执行 keyword_search 和 vector_search
        2. 对每一条结果，计算其在不同方法中的排名位置
        3. RRF 融合：score = Σ 1/(k + rank)
        4. 按 RRF 分数降序排列，去重，返回 top-N

        Args:
            db: 数据库会话
            query: 用户查询
            limit: 最终返回条数
            keyword_limit: 关键词搜索的候选数（需 > limit）
            vector_limit: 向量搜索的候选数（需 > limit）

        Returns:
            [SearchResult, ...] 按 RRF 分数降序
        """
        if not query or not query.strip():
            return []

        # 确保候选数足够
        candidate_limit = max(keyword_limit, vector_limit, limit * 2)

        # 1. 获取查询向量（用于 vector_search）
        query_embedding = await EmbeddingService.generate_embedding(query)

        # 2. 并行执行关键词搜索和向量搜索
        keyword_task = cls.keyword_search(db, query, limit=candidate_limit)

        vector_task = None
        if query_embedding is not None:
            vector_task = cls.vector_search(db, query_embedding, limit=candidate_limit)

        # 等待所有任务完成
        if vector_task is not None:
            keyword_results, vector_results = await asyncio.gather(
                keyword_task, vector_task,
            )
        else:
            keyword_results = await keyword_task
            vector_results = []

        logger.info(
            f"混合检索: keyword={len(keyword_results)} 条, "
            f"vector={len(vector_results)} 条"
        )

        # 3. RRF 融合
        fused = cls._rrf_fuse(
            [keyword_results, vector_results],
            k=cls.RRF_K,
        )

        # 4. 取 top-N
        return fused[:limit]

    # ------------------------------------------------------------------
    # 4. RRF 融合核心算法
    # ------------------------------------------------------------------

    @classmethod
    def _rrf_fuse(
        cls,
        rank_lists: list[list[SearchResult]],
        k: int = 60,
    ) -> list[SearchResult]:
        """
        Reciprocal Rank Fusion (RRF) 融合算法。

        公式：
            score(d) = Σ_{m ∈ methods} 1 / (k + rank_m(d))

        其中 rank_m(d) 是文档 d 在方法 m 中的排序位置（从 1 开始）。

        流程：
        1. 为每个方法的结果列表建立 {page_id → rank} 映射
        2. 收集所有出现过的 page_id
        3. 对每个 page_id，累加所有方法中的 1/(k+rank)
        4. 按总分排序

        Args:
            rank_lists: 多个排序结果列表
            k: RRF 常数（默认 60）

        Returns:
            按 RRF 分数降序排列的 SearchResult 列表
        """
        # 为每个方法建立 rank 映射
        method_ranks: list[dict[int, int]] = []
        all_ids: set[int] = set()

        for rank_list in rank_lists:
            rank_map: dict[int, int] = {}
            for pos, result in enumerate(rank_list):
                rank = pos + 1  # 排名从 1 开始
                rank_map[result.page_id] = rank
                all_ids.add(result.page_id)
            method_ranks.append(rank_map)

        # 保留每个 page_id 的详细信息（slug, title等）
        best_info: dict[int, SearchResult] = {}
        for rank_list in rank_lists:
            for r in rank_list:
                if r.page_id not in best_info:
                    best_info[r.page_id] = r

        # 计算每条结果的 RRF 分数
        rrf_scores: list[tuple[int, float]] = []
        for pid in all_ids:
            score = 0.0
            for rank_map in method_ranks:
                rank = rank_map.get(pid)
                if rank is not None:
                    score += 1.0 / (k + rank)
            rrf_scores.append((pid, score))

        # 按 RRF 分数降序排列
        rrf_scores.sort(key=lambda x: x[1], reverse=True)

        # 组装最终结果
        results = []
        for pid, score in rrf_scores:
            info = best_info.get(pid)
            if info:
                result = SearchResult(
                    page_id=pid,
                    slug=info.slug,
                    title=info.title,
                    score=score,
                    snippet=info.snippet or "",
                    match_type="hybrid",
                )
                results.append(result)

        return results


# 循环导入回避：在 embedding_service 和 search_service 互相引用时
# 需要延迟导入。将 import 放在调用点。
from app.services.embedding_service import EmbeddingService
