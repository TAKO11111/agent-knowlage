"""
嵌入服务 — 向量生成、存储与相似度计算
=======================================

职责：
1. 调用外部 Embedding API（OpenAI 兼容接口，适用于千问 DashScope）
2. NumPy 实现余弦相似度
3. 向 page_embeddings 表存取向量

与 SearchService 的分工：
- EmbeddingService：负责 生成 + 存储 向量
- SearchService：负责 检索 + 排序
"""

import logging
from typing import Optional

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import Page, PageEmbedding

logger = logging.getLogger(__name__)


# ======================================================================
# EmbeddingService
# ======================================================================

class EmbeddingService:
    """
    嵌入服务。

    用法：
        emb = EmbeddingService()
        vector = await emb.generate_embedding("Hello world")
        await emb.store_embedding(db, page_id=1, chunk_text="...")
    """

    # ------------------------------------------------------------------
    # 向量生成（调用外部 API）
    # ------------------------------------------------------------------

    @staticmethod
    async def generate_embedding(text: str) -> Optional[np.ndarray]:
        """
        生成单条文本的嵌入向量。

        使用 OpenAI 兼容接口，适用于：
        - OpenAI text-embedding-3-small
        - 千问 DashScope text-embedding-v3
        - 任何 OpenAI 兼容的 Embedding API

        Args:
            text: 输入文本

        Returns:
            float32 numpy 向量，失败返回 None
        """
        if not text.strip():
            return None

        vectors = await EmbeddingService.generate_embeddings([text])
        return vectors[0] if vectors else None

    @staticmethod
    async def generate_embeddings(texts: list[str]) -> Optional[list[np.ndarray]]:
        """
        批量生成嵌入向量（推荐复用连接）。

        Args:
            texts: 文本列表

        Returns:
            [np.ndarray, ...] 失败返回 None
        """
        if not texts:
            return None

        if not settings.api_key:
            logger.warning("api_key 未配置，跳过嵌入生成。")
            return None

        try:
            from openai import AsyncOpenAI

            client = AsyncOpenAI(
                api_key=settings.api_key,
                base_url=settings.base_url,
            )

            # 过滤空文本
            valid_texts = [t for t in texts if t.strip()]
            if not valid_texts:
                return None

            response = await client.embeddings.create(
                model=settings.embedding_model,
                input=valid_texts,
            )

            vectors = [
                np.array(item.embedding, dtype=np.float32)
                for item in response.data
            ]
            logger.info(
                f"生成了 {len(vectors)} 条嵌入向量 "
                f"(模型={settings.embedding_model}, 维度={len(vectors[0]) if vectors else 0})"
            )
            return vectors

        except Exception as e:
            logger.error(f"嵌入生成失败: {e}")
            return None

    # ------------------------------------------------------------------
    # 相似度计算
    # ------------------------------------------------------------------

    @staticmethod
    def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
        """
        计算两个向量的余弦相似度。

        公式：
            cos(θ) = (A · B) / (||A|| × ||B||)

        结果范围：[-1, 1]
        - 1.0   → 完全相同方向
        - 0.0   → 正交（不相关）
        - (-1)  → 完全相反

        Args:
            a: 向量 A（float32）
            b: 向量 B（float32）

        Returns:
            余弦相似度，范围 [-1, 1]
        """
        # 防御性检查
        if a.size == 0 or b.size == 0:
            return 0.0

        dot = np.dot(a, b)
        norm_a = np.linalg.norm(a)
        norm_b = np.linalg.norm(b)

        if norm_a == 0.0 or norm_b == 0.0:
            return 0.0

        return float(dot / (norm_a * norm_b))

    @staticmethod
    def cosine_similarity_batch(
        query: np.ndarray,
        candidates: list[np.ndarray],
    ) -> np.ndarray:
        """
        批量计算查询向量与候选向量的余弦相似度。

        Args:
            query: 查询向量 (dim,)
            candidates: 候选向量列表 [(dim,), ...]

        Returns:
            相似度分数数组 (n_candidates,)
        """
        if not candidates:
            return np.array([], dtype=np.float32)

        stack = np.stack(candidates, axis=0)  # (n, dim)
        query_norm = query / (np.linalg.norm(query) + 1e-10)
        stack_norm = stack / (np.linalg.norm(stack, axis=1, keepdims=True) + 1e-10)
        return np.dot(stack_norm, query_norm)  # (n,)

    # ------------------------------------------------------------------
    # 存储 / 读取
    # ------------------------------------------------------------------

    @staticmethod
    async def store_embedding(
        db: AsyncSession,
        page_id: int,
        chunk_text: str,
        chunk_index: int = 0,
    ) -> Optional[PageEmbedding]:
        """
        为页面的一段文本生成并存储嵌入向量。

        Args:
            db: 数据库会话
            page_id: 页面 ID
            chunk_text: 文本块内容
            chunk_index: 文本块序号

        Returns:
            PageEmbedding 记录，失败返回 None
        """
        vector = await EmbeddingService.generate_embedding(chunk_text)
        if vector is None:
            return None

        # 先检查是否已存在同 page_id + chunk_index 的嵌入（覆盖写入）
        existing = await db.execute(
            select(PageEmbedding).where(
                PageEmbedding.page_id == page_id,
                PageEmbedding.chunk_index == chunk_index,
            )
        )
        emb = existing.scalar_one_or_none()

        if emb is None:
            emb = PageEmbedding(
                page_id=page_id,
                chunk_index=chunk_index,
            )
            db.add(emb)

        emb.set_embedding(vector)
        await db.flush()
        logger.debug(f"已存储 page={page_id} chunk={chunk_index} 的嵌入向量。")
        return emb

    @staticmethod
    async def store_page_embeddings(
        db: AsyncSession,
        page_id: int,
        chunks: list[str],
    ) -> int:
        """
        为一个页面的多个文本块批量生成并存储嵌入。

        Args:
            db: 数据库会话
            page_id: 页面 ID
            chunks: 文本块列表

        Returns:
            成功存储的嵌入数量
        """
        if not chunks:
            return 0

        vectors = await EmbeddingService.generate_embeddings(chunks)
        if vectors is None:
            return 0

        count = 0
        for i, (chunk, vector) in enumerate(zip(chunks, vectors)):
            emb = PageEmbedding(
                page_id=page_id,
                chunk_index=i,
            )
            emb.set_embedding(vector)
            db.add(emb)
            count += 1

        await db.flush()
        logger.info(f"为页面 {page_id} 存储了 {count} 条嵌入。")
        return count

    @staticmethod
    async def get_page_embeddings(
        db: AsyncSession,
        page_id: int,
    ) -> list[PageEmbedding]:
        """
        获取一个页面的所有嵌入向量。

        Args:
            db: 数据库会话
            page_id: 页面 ID

        Returns:
            PageEmbedding 列表
        """
        result = await db.execute(
            select(PageEmbedding)
            .where(PageEmbedding.page_id == page_id)
            .order_by(PageEmbedding.chunk_index)
        )
        return list(result.scalars().all())

    @staticmethod
    async def delete_page_embeddings(
        db: AsyncSession,
        page_id: int,
    ) -> None:
        """
        删除一个页面的所有嵌入（覆盖写入前调用）。

        Args:
            db: 数据库会话
            page_id: 页面 ID
        """
        from sqlalchemy import delete

        await db.execute(
            delete(PageEmbedding).where(PageEmbedding.page_id == page_id)
        )
        await db.flush()
