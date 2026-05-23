"""
GBrain Lite API — FastAPI 主入口
=================================

启动方式：
    # 开发模式（热重载）
    uvicorn app.main:app --reload --port 8000

    # 生产模式
    uvicorn app.main:app --workers 4 --host 0.0.0.0 --port 8000
"""

import logging
import time
from collections import defaultdict
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse

from app.config import settings
from app.database import engine, init_db
from app.routers import graph, pages, search, stats

# ---------------------------------------------------------------------------
# 日志配置
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("gbrain.api")

# ---------------------------------------------------------------------------
# FastAPI 应用
# ---------------------------------------------------------------------------

app = FastAPI(
    title="GBrain Lite API",
    version="1.0.0",
    description="轻量级知识图谱引擎 — 混合检索 + 实体提取 + 图谱遍历",
    docs_url="/docs",
    redoc_url="/redoc",
)

# ======================================================================
# 中间件 1: CORS
# ======================================================================
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ======================================================================
# 中间件 2: 请求日志
# ======================================================================

@app.middleware("http")
async def log_requests(request: Request, call_next):
    """记录每个请求的 method、path、状态码、耗时。"""
    start = time.time()
    response = await call_next(request)
    duration = time.time() - start
    logger.info(
        f"{request.method} {request.url.path} "
        f"→ {response.status_code} ({duration:.3f}s)"
    )
    return response

# ======================================================================
# 中间件 3: API Key 认证
# ======================================================================

# 不需要认证的路径
PUBLIC_PATHS = {"/docs", "/redoc", "/openapi.json", "/favicon.ico", "/health"}


@app.middleware("http")
async def api_key_auth(request: Request, call_next):
    """
    API Key 认证中间件。

    从 X-API-Key 请求头读取密钥。
    如果未配置 API_KEY，则跳过认证（开发模式）。
    """
    if request.url.path in PUBLIC_PATHS:
        return await call_next(request)

    if settings.AUTH_KEY:
        api_key = request.headers.get("X-API-Key")
        if not api_key or api_key != settings.AUTH_KEY:
            return JSONResponse(
                status_code=401,
                content={"detail": "无效或缺失 X-API-Key"},
            )

    return await call_next(request)

# ======================================================================
# 中间件 4: 速率限制（每 IP 60 次/分钟）
# ======================================================================

class RateLimiter:
    """
    简易内存速率限制器。

    使用滑动窗口（1 分钟）计数。
    注意：单机部署适用，分布式需改用 Redis。
    """

    def __init__(self, max_requests: int = 60, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window = window_seconds
        self._requests: dict[str, list[float]] = defaultdict(list)

    def is_allowed(self, client_ip: str) -> bool:
        now = time.time()
        cutoff = now - self.window
        # 清理过期记录
        self._requests[client_ip] = [
            t for t in self._requests[client_ip] if t > cutoff
        ]
        count = len(self._requests[client_ip])
        if count >= self.max_requests:
            return False
        self._requests[client_ip].append(now)
        return True


rate_limiter = RateLimiter(max_requests=60, window_seconds=60)


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    """每 IP 60 次/分钟 限流。"""
    if request.url.path in PUBLIC_PATHS:
        return await call_next(request)

    client_ip = request.client.host if request.client else "unknown"
    if not rate_limiter.is_allowed(client_ip):
        return JSONResponse(
            status_code=429,
            content={"detail": "请求过于频繁，请稍后再试", "retry_after": 60},
        )

    return await call_next(request)

# ======================================================================
# 启动事件
# ======================================================================

@app.on_event("startup")
async def on_startup():
    """应用启动时初始化数据库。"""
    logger.info("GBrain Lite API 启动中...")
    await init_db()
    logger.info("数据库初始化完成，API 就绪。")

    if settings.AUTH_KEY:
        logger.info(f"API Key 认证已启用")
    else:
        logger.warning("AUTH_KEY 未配置，认证已禁用（开发模式）")


@app.on_event("shutdown")
async def on_shutdown():
    """应用关闭时释放资源。"""
    await engine.dispose()
    logger.info("数据库连接已关闭。")


# ======================================================================
# 健康检查
# ======================================================================

@app.get("/health")
async def health_check():
    """健康检查端点。"""
    return {"status": "ok", "version": "1.0.0"}

# ======================================================================
# 注册路由
# ======================================================================

app.include_router(pages.router, prefix="/api/pages", tags=["Pages"])
app.include_router(search.router, prefix="/api/search", tags=["Search"])
app.include_router(graph.router, prefix="/api/graph", tags=["Graph"])
app.include_router(stats.router, prefix="/api/stats", tags=["Stats"])

# ======================================================================
# 自定义 OpenAPI 文档
# ======================================================================

def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title="GBrain Lite API",
        version="1.0.0",
        description="轻量级知识图谱引擎\n\n"
                    "## 核心能力\n"
                    "- **混合检索**：FTS5 关键词 + 向量语义 + RRF 融合\n"
                    "- **知识图谱**：5 种固定关系（works_at/invested_in/founded/advises/attended）\n"
                    "- **实体提取**：零 LLM 调用，纯字符串匹配\n"
                    "- **时间线**：append-only 证据链\n\n"
                    "### 认证\n"
                    "在请求头中添加 `X-API-Key`（如已配置）。",
        routes=app.routes,
    )
    schema["info"]["x-logo"] = {
        "url": "https://img.icons8.com/fluency/96/brain.png"
    }
    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = custom_openapi
