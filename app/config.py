"""
配置管理 — 使用 pydantic-settings 统一管理环境变量
=====================================================

用法：
    from app.config import settings
    settings.OPENAI_API_KEY  # 获取 OpenAI API 密钥

环境变量可以通过 .env 文件或在系统中设置。
"""

import warnings
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """全局配置，从环境变量或 .env 文件加载。"""

    # ---------- LLM / Embedding ----------
    # .env 中配置为 api_key / base_url（兼容千问 DashScope 格式）
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    embedding_model: str = "text-embedding-v3"  # 千问 DashScope 嵌入模型（非对话模型）
    chat_model: str = "qwen-plus"               # 千问对话模型

    # ---------- 安全 ----------
    AUTH_KEY: Optional[str] = None  # 请求头 X-API-Key 校验，与上方 api_key 不同

    # ---------- 数据库 ----------
    DATABASE_URL: str = "sqlite+aiosqlite:///./gbrain.db"

    # ---------- 服务 ----------
    DEBUG: bool = False

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()

# 如果未配置 api_key，发出提示
if not settings.api_key:
    warnings.warn(
        "api_key 未配置。嵌入生成功能将不可用。"
        "请在 .env 文件中设置 api_key=sk-...",
        UserWarning,
        stacklevel=2,
    )
