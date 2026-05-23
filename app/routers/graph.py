"""
图谱路由 — 关系检测、图谱遍历、反向链接
=========================================
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Entity, get_db
from app.services.graph_service import GraphService

logger = logging.getLogger(__name__)
router = APIRouter()


class EntityInfo(BaseModel):
    slug: str
    name: str
    entity_type: str


class RelatedEntity(BaseModel):
    slug: str
    name: str
    entity_type: str
    relation_type: str
    depth: int
    path: str = ""


class BacklinkItem(BaseModel):
    relation_type: str
    source_slug: str
    source_name: str
    source_type: str


class EntityGraphResponse(BaseModel):
    entity: Optional[EntityInfo] = None
    outgoing: list[RelatedEntity] = []
    incoming: list[RelatedEntity] = []
    backlinks: list[BacklinkItem] = []


class RelationResponse(BaseModel):
    relation_type: str
    source_slug: str
    target_slug: str
    created: bool


@router.get("/entity/{slug}", response_model=EntityGraphResponse)
async def get_entity_graph(
    slug: str,
    depth: int = Query(2, ge=1, le=5),
    db: AsyncSession = Depends(get_db),
):
    """获取实体的完整图谱（含出边、入边、反向链接）。"""
    graph = GraphService(db)
    result = await graph.get_entity_graph(slug, depth=depth)
    if result["entity"] is None:
        raise HTTPException(status_code=404, detail=f"实体 '{slug}' 不存在")
    return result


@router.get("/related/{slug}", response_model=list[RelatedEntity])
async def get_related(
    slug: str,
    relation_type: str = Query(None, description="过滤关系类型"),
    direction: str = Query("outgoing", pattern="^(outgoing|incoming)$"),
    depth: int = Query(2, ge=1, le=5),
    db: AsyncSession = Depends(get_db),
):
    """查询与实体关联的其他实体（支持多层级遍历）。"""
    graph = GraphService(db)
    results = await graph.get_related_entities(
        slug=slug,
        relation_type=relation_type,
        direction=direction,
        depth=depth,
    )
    return results


@router.get("/backlinks/{slug}", response_model=list[BacklinkItem])
async def get_backlinks(
    slug: str,
    db: AsyncSession = Depends(get_db),
):
    """查询指向该实体的所有其他实体（反向链接）。"""
    graph = GraphService(db)
    results = await graph.get_backlinks(slug)
    if not results:
        # 检查实体是否存在
        entity = await db.get(Entity, slug)
        if not entity:
            raise HTTPException(status_code=404, detail=f"实体 '{slug}' 不存在")
    return results


@router.post("/relation", response_model=RelationResponse)
async def add_relation(
    source_slug: str = Query(..., description="源实体 slug"),
    target_slug: str = Query(..., description="目标实体 slug"),
    relation_type: str = Query(..., description="关系类型: works_at/invested_in/founded/advises/attended"),
    db: AsyncSession = Depends(get_db),
):
    """手动添加一条关系。"""
    graph = GraphService(db)
    try:
        result = await graph.add_relation(source_slug, target_slug, relation_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if result is None:
        raise HTTPException(status_code=404, detail=f"源实体 '{source_slug}' 不存在")
    return result
