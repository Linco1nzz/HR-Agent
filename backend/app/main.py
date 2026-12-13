"""FastAPI 应用入口：uv run uvicorn app.main:app --reload"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.exception_handlers import register_exception_handlers
from app.core.logging import get_logger, setup_logging
from app.core.middleware import RequestContextMiddleware
from app.core.redis import close_redis
from app.db.session import dispose_engine
from app.services import dify_service, email_fetch_service
from app.services.agent import task_service

setup_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """应用生命周期：启动日志 / 收尾中断任务 / 退出时释放连接池。"""
    logger.info(
        "application_startup",
        app=settings.app_name,
        environment=settings.app_env,
        debug=settings.debug,
    )
    # ADR 0005：本期不实现重启续跑，把中断的 Agent 任务标记为失败
    scheduler_task: asyncio.Task[None] | None = None
    if settings.app_env != "testing":
        try:
            await task_service.mark_stalled_tasks_failed()
        except Exception as exc:  # pragma: no cover - 启动阶段数据库可能不可用
            logger.warning("agent_task_recovery_failed", error=str(exc))
        scheduler_task = asyncio.create_task(email_fetch_service.scheduler_loop())
    yield
    if scheduler_task is not None:
        scheduler_task.cancel()
        with suppress(asyncio.CancelledError):
            await scheduler_task
    await dispose_engine()
    await close_redis()
    await dify_service.close_client()
    logger.info("application_shutdown")


def create_app() -> FastAPI:
    """工厂函数：便于测试与多实例部署。"""
    docs_enabled = not settings.is_production

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="HR Agent - AI驱动的人力资源助手",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 最后添加 → 位于用户中间件最外层，所有响应（含错误响应）都能带上 X-Request-ID
    app.add_middleware(RequestContextMiddleware)

    # 统一异常处理：自定义异常 / HTTPException / 校验 / SQLAlchemy / 未知异常
    register_exception_handlers(app)

    app.include_router(api_router, prefix=settings.api_v1_prefix)

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str]:
        return {
            "name": settings.app_name,
            "version": settings.app_version,
            "docs": "/docs",
            "health": f"{settings.api_v1_prefix}/health",
        }

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
        log_level=settings.log_level.lower(),
    )
