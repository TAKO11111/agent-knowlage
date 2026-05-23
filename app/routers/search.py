"""
搜索路由 — 混合检索（关键词 + 向量 + RRF）
=============================================
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.search_service import SearchService

logger = logging.getLogger(__name__)
router = APIRouter()


class SearchRequest(BaseModel):
    """搜索请求体。"""
    query: str = Field(..., min_length=1, max_length=500, description="搜索关键词")
    limit: int = Field(10, ge=1, le=50, description="返回条数")


class SearchResultItem(BaseModel):
    """单条搜索结果。"""
    page_id: int
    slug: str
    title: str
    score: float
    snippet: str = ""
    match_type: str = ""


class SearchResponse(BaseModel):
    """搜索响应。"""
    results: list[SearchResultItem]
    total: int
    query: str


@router.post("", response_model=SearchResponse)
async def hybrid_search(
    data: SearchRequest,
    db: AsyncSession = Depends(get_db),
):
    """混合检索：FTS5 关键词 + 向量语义 + RRF 融合。

    GBrain 最核心的端点，对应 MCP 工具的 brain_query。
    使用 RRF (k=60) 融合两个检索结果。
    """
    results = await SearchService.hybrid_search(
        db, query=data.query, limit=data.limit,
    )
    items = [
        SearchResultItem(
            page_id=r.page_id,
            slug=r.slug,
            title=r.title,
            score=round(r.score, 4),
            snippet=r.snippet,
            match_type=r.match_type,
        )
        for r in results
    ]
    return SearchResponse(results=items, total=len(items), query=data.query)


@router.post("/keyword", response_model=SearchResponse)
async def keyword_search(
    data: SearchRequest,
    db: AsyncSession = Depends(get_db),
):
    """纯关键词搜索（FTS5 + bm25），不使用向量。"""
    results = await SearchService.keyword_search(
        db, query=data.query, limit=data.limit,
    )
    items = [SearchResultItem(
        page_id=r.page_id, slug=r.slug, title=r.title,
        score=round(r.score, 4), snippet=r.snippet, match_type=r.match_type,
    ) for r in results]
    return SearchResponse(results=items, total=len(items), query=data.query)
