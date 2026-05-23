"""
统计路由 — 系统概览信息
=========================
"""
import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Entity, Page, PageEmbedding, Relation, TimelineEntry, get_db

logger = logging.getLogger(__name__)
router = APIRouter()


class StatsResponse(BaseModel):
    """系统统计信息响应。"""
    total_pages: int
    total_entities: int
    total_relations: int
    total_timeline_entries: int
    total_embeddings: int
    pages_by_type: dict[str, int]
    relations_by_type: dict[str, int]


@router.get("", response_model=StatsResponse)
async def get_stats(
    db: AsyncSession = Depends(get_db),
):
    """获取系统统计信息。"""
    # 总数
    total_pages = await db.scalar(select(func.count(Page.id))) or 0
    total_entities = await db.scalar(select(func.count(Entity.id))) or 0
    total_relations = await db.scalar(select(func.count(Relation.id))) or 0
    total_timeline = await db.scalar(select(func.count(TimelineEntry.id))) or 0
    total_embeddings = await db.scalar(select(func.count(PageEmbedding.id))) or 0

    # 按 page_type 分组
    rows = await db.execute(
        select(Page.page_type, func.count(Page.id))
        .group_by(Page.page_type)
    )
    pages_by_type = dict(rows.fetchall())

    # 按 relation_type 分组
    rows = await db.execute(
        select(Relation.relation_type, func.count(Relation.id))
        .group_by(Relation.relation_type)
    )
    relations_by_type = dict(rows.fetchall())

    return StatsResponse(
        total_pages=total_pages,
        total_entities=total_entities,
        total_relations=total_relations,
        total_timeline_entries=total_timeline,
        total_embeddings=total_embeddings,
        pages_by_type=pages_by_type,
        relations_by_type=relations_by_type,
    )
