"""
页面路由 — Page CRUD + Timeline 追加
======================================
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import (
    MessageResponse,
    PageCreate,
    PageListResponse,
    PageResponse,
    PageSummary,
    PageUpdate,
    TimelineEntryCreate,
    TimelineEntryResponse,
)
from app.services.page_service import PageService

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("", response_model=PageListResponse)
async def list_pages(
    page_type: str = Query(None, description="按类型过滤"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """分页获取页面列表。"""
    service = PageService(db)
    pages, total = await service.list_pages(
        page_type=page_type, limit=limit, offset=offset,
    )
    items = [PageSummary.model_validate(p) for p in pages]
    return PageListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post("", response_model=PageResponse, status_code=201)
async def create_page(
    data: PageCreate,
    db: AsyncSession = Depends(get_db),
):
    """创建新页面。"""
    service = PageService(db)
    try:
        page = await service.create_page(data)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return PageResponse.model_validate(page)


@router.get("/{slug}", response_model=PageResponse)
async def get_page(
    slug: str,
    db: AsyncSession = Depends(get_db),
):
    """获取单个页面详情（含 timeline）。"""
    service = PageService(db)
    page = await service.get_page(slug)
    if page is None:
        raise HTTPException(status_code=404, detail=f"页面 '{slug}' 不存在")
    return PageResponse.model_validate(page)


@router.put("/{slug}", response_model=PageResponse)
async def update_page(
    slug: str,
    data: PageUpdate,
    db: AsyncSession = Depends(get_db),
):
    """更新页面（compiled_truth 覆盖，timeline append-only）。"""
    service = PageService(db)
    page = await service.update_page(slug, data)
    if page is None:
        raise HTTPException(status_code=404, detail=f"页面 '{slug}' 不存在")
    return PageResponse.model_validate(page)


@router.delete("/{slug}", response_model=MessageResponse)
async def delete_page(
    slug: str,
    db: AsyncSession = Depends(get_db),
):
    """删除页面及所有关联数据。"""
    service = PageService(db)
    deleted = await service.delete_page(slug)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"页面 '{slug}' 不存在")
    return MessageResponse(message=f"页面 '{slug}' 已删除")


@router.post("/{slug}/timeline", response_model=list[TimelineEntryResponse])
async def add_timeline(
    slug: str,
    entries: list[TimelineEntryCreate],
    db: AsyncSession = Depends(get_db),
):
    """向页面追加时间线条目（append-only）。"""
    service = PageService(db)
    update = PageUpdate(timeline_entries=entries)
    page = await service.update_page(slug, update)
    if page is None:
        raise HTTPException(status_code=404, detail=f"页面 '{slug}' 不存在")
    return [TimelineEntryResponse.model_validate(e) for e in page.timeline_entries]
