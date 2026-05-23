"""
Pydantic 模型层 — 请求 / 响应数据契约
========================================

职责：
- 定义 API 的输入输出结构
- 自动进行数据校验和序列化
- 与 SQLAlchemy ORM 模型解耦

设计原则：
- Create 模型包含创建时必须的字段
- Update 模型所有字段为 Optional（只传需要修改的字段）
- Response 模型包含关联数据（如 timeline 列表）
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


# ======================================================================
# TimelineEntry 模型
# ======================================================================

class TimelineEntryCreate(BaseModel):
    """创建时间线条目时的请求体。"""
    date: str = Field(
        ...,
        min_length=1,
        max_length=50,
        description="事件日期，ISO 格式（如 2024-06-15）或自由文本",
    )
    summary: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="事件摘要",
    )
    source_type: Optional[str] = Field(
        None,
        max_length=50,
        description="来源类型: linkedin / crunchbase / manual",
    )


class TimelineEntryResponse(BaseModel):
    """时间线条目的响应体。"""
    id: int
    page_id: int
    date: str
    summary: str
    source_type: Optional[str] = None

    model_config = {"from_attributes": True}


# ======================================================================
# Page 模型
# ======================================================================

class PageCreate(BaseModel):
    """创建页面时的请求体。

    字段说明：
    - slug: URL 友好的唯一标识，例如 'elon-musk'
    - title: 页面标题
    - page_type: 页面类型，影响知识图谱的处理逻辑
    - compiled_truth: 初始的聚合真实信息（Markdown 格式）
    """
    slug: str = Field(
        ...,
        min_length=1,
        max_length=255,
        pattern=r'^[a-z0-9]+(-[a-z0-9]+)*$',
        description="URL 友好的唯一标识，只允许小写字母、数字和连字符",
    )
    title: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="页面标题",
    )
    page_type: str = Field(
        default="note",
        max_length=50,
        description="页面类型: note / person / company / event",
    )
    compiled_truth: Optional[str] = Field(
        None,
        description="聚合后的真实信息（Markdown 格式）",
    )
    timeline_entries: list[TimelineEntryCreate] = Field(
        default=[],
        description="初始时间线条目（可选）",
    )


class PageUpdate(BaseModel):
    """更新页面时的请求体。

    所有字段均为 Optional，只传需要修改的字段。
    不传的字段保持不变。
    """
    title: Optional[str] = Field(
        None,
        max_length=500,
        description="新的页面标题",
    )
    page_type: Optional[str] = Field(
        None,
        max_length=50,
        description="新的页面类型",
    )
    compiled_truth: Optional[str] = Field(
        None,
        description="新的 compiled_truth 内容",
    )
    timeline_entries: Optional[list[TimelineEntryCreate]] = Field(
        None,
        description="追加的时间线条目（append-only，不会覆盖已有条目）",
    )


class PageResponse(BaseModel):
    """页面详情响应体。

    包含完整的页面信息及其关联的 timeline 条目。
    """
    id: int
    slug: str
    title: str
    page_type: str
    compiled_truth: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    timeline_entries: list[TimelineEntryResponse] = []

    model_config = {"from_attributes": True}


class PageSummary(BaseModel):
    """页面列表中的摘要信息（不含 timeline 详情）。"""
    id: int
    slug: str
    title: str
    page_type: str
    compiled_truth: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class PageListResponse(BaseModel):
    """分页列表响应体。"""
    items: list[PageSummary]
    total: int
    limit: int
    offset: int


# ======================================================================
# 通用 API 响应
# ======================================================================

class MessageResponse(BaseModel):
    """通用消息响应。"""
    message: str
    detail: Optional[str] = None
