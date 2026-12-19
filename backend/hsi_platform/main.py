from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from .services.worker_lock import acquire_worker_lock, release_worker_lock

from .api import agent, auth, audit, benchmarks, comparisons, datasets, files, groups, knowledge, mcp, model_assets, models, orca_proxy, papers, runs, search, split_presets, system, visualization
from .api import observability as observability_api
from . import db as _db_module
from .config import get_settings
from .db import get_session_factory, init_db
from .services import object_store as _object_store_module
from .services import observability as _observability_module
from .services.audit import record_request, request_meta, should_audit
from .services.auth import require_editor_for_write
from .services.model_registry import sync_all_models
from .services.observability import (
    ObservabilityMiddleware,
    configure_logging,
    get_request_id,
    start_alert_worker,
    stop_alert_worker,
)
from .services.rate_limit import RateLimitMiddleware
from .services.split_presets import ensure_builtin_presets
from .services.object_store import get_object_store
from .services.retention import start_retention_worker, stop_retention_worker
from .services.run_queue import get_scheduler

_ORIGINAL_GET_SESSION_FACTORY = get_session_factory
_ORIGINAL_GET_OBJECT_STORE = get_object_store


def _resolve_injected_getter(original, current, *candidates):
    if current is not original:
        return current
    for candidate in candidates:
        if candidate is not None and candidate is not original:
            return candidate
    return current

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
for _root_handler in logging.getLogger().handlers:
    # 标记默认文本 handler，log_json 模式下用于跳过重复输出。
    setattr(_root_handler, "_hsi_default_handler", True)
logger = logging.getLogger(__name__)


class ApiVersionAliasMiddleware:
    """把 /api/v1/... 透明别名到 /api/...，并返回 X-API-Version: v1。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            path = str(scope.get("path") or "")
            if path == "/api/v1" or path.startswith("/api/v1/"):
                rewritten = "/api" + path[len("/api/v1"):]
                scope = dict(scope)
                scope["path"] = rewritten or "/api"
                raw_path = scope.get("raw_path")
                if isinstance(raw_path, (bytes, bytearray)) and raw_path.startswith(b"/api/v1"):
                    scope["raw_path"] = b"/api" + bytes(raw_path[7:])

                async def send_wrapper(message):
                    if message.get("type") == "http.response.start":
                        headers = list(message.get("headers") or [])
                        if not any(key.lower() == b"x-api-version" for key, _ in headers):
                            headers.append((b"x-api-version", b"v1"))
                        message = dict(message)
                        message["headers"] = headers
                    await send(message)

                await self.app(scope, receive, send_wrapper)
                return
        await self.app(scope, receive, send)


def create_app(start_scheduler: bool = True, start_orca: bool | None = None) -> FastAPI:
    settings = get_settings()
    configure_logging(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db()
        try:
            store = get_object_store()
            logger.info("Object storage: %s", store.health())
        except Exception:
            logger.exception("Object storage initialization failed")
        session = get_session_factory()()
        try:
            sync_all_models(session)
            ensure_builtin_presets(session)
            logger.info("Model registry and split presets synchronized")
        except Exception:
            logger.exception("Model registry sync failed")
            session.rollback()
        finally:
            session.close()
        try:
            from .services.agent.literature import schedule_missing_metadata_enrichment

            schedule_missing_metadata_enrichment()
        except Exception:
            logger.exception("Paper metadata enrichment scheduler failed")
        from .services.agent.task_queue import get_agent_task_worker
        from .services.agent.orca_runtime import get_orca_manager
        from .services.app_settings import get_setting

        db = get_session_factory()()
        try:
            autopilot_enabled = bool(get_setting(db, "autopilot.enabled"))
            orca_autostart = bool(get_setting(db, "orca.autostart"))
            stop_orca = bool(get_setting(db, "orca.stop_with_platform"))
        finally:
            db.close()
        worker = get_agent_task_worker()
        scheduler = get_scheduler()
        scheduler_enabled = bool(
            start_scheduler and getattr(settings, "embedded_scheduler", True)
        )
        scheduler_lock_acquired = False
        if scheduler_enabled:
            scheduler_lock_acquired = acquire_worker_lock()
            if not scheduler_lock_acquired:
                logger.warning(
                    "检测到独立 Worker 已持有调度锁 var/worker.lock，"
                    "API 不启动内置调度器/自动任务/保留清理"
                )
                scheduler_enabled = False
        if scheduler_enabled and autopilot_enabled:
            worker.start()
        if scheduler_enabled:
            scheduler.start()
            start_retention_worker()
            start_alert_worker()
        orca = get_orca_manager()
        if (start_orca if start_orca is not None else orca_autostart) and start_scheduler:
            orca.start()
        try:
            yield
        finally:
            if scheduler_enabled:
                worker.stop()
            if scheduler_enabled:
                stop_alert_worker()
            if scheduler_enabled:
                stop_retention_worker()
            if scheduler_enabled:
                scheduler.stop()
            if scheduler_lock_acquired:
                release_worker_lock()
            if start_scheduler and stop_orca:
                try:
                    orca.stop()
                except Exception:
                    logger.exception("Orca shutdown failed")

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    # 注意：Starlette 的 add_middleware 采用 insert(0)，后添加的位于更外层。
    # 最终请求顺序（外 -> 内）：
    #   可观测性/安全响应头/可信代理 -> CORS -> 通用限流 -> 审计 -> 路由
    # 可信客户端 IP 解析发生在最外层，因此限流与审计都能看到真实 IP。
    @app.middleware("http")
    async def audit_writes(request: Request, call_next):
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            if should_audit(request.method, request.url.path):
                meta = request_meta(request)
                await asyncio.to_thread(
                    record_request,
                    method=meta["method"],
                    path=meta["path"],
                    query=meta["query"],
                    status_code=500,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    cookie_header=meta["cookie_header"],
                    authorization=meta["authorization"],
                    ip_address=meta["ip_address"],
                    user_agent=meta["user_agent"],
                )
            raise
        if should_audit(request.method, request.url.path):
            meta = request_meta(request)
            await asyncio.to_thread(
                record_request,
                method=meta["method"],
                path=meta["path"],
                query=meta["query"],
                status_code=response.status_code,
                duration_ms=int((time.perf_counter() - started) * 1000),
                cookie_header=meta["cookie_header"],
                authorization=meta["authorization"],
                ip_address=meta["ip_address"],
                user_agent=meta["user_agent"],
            )
        return response

    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=bool(settings.cors_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(ObservabilityMiddleware)
    # 最外层：/api/v1 别名重写到 /api（对客户端透明，兼容后续版本化）。
    app.add_middleware(ApiVersionAliasMiddleware)

    @app.get("/api/health", tags=["system"])
    def health():
        return {
            "ok": True,
            "app": settings.app_name,
            "version": settings.app_version,
            "request_id": get_request_id(),
        }

    @app.get("/api/health/live", include_in_schema=False)
    @app.get("/livez", include_in_schema=False)
    def health_live():
        """Liveness probe: process is up and able to serve HTTP."""
        return {
            "ok": True,
            "status": "alive",
            "app": settings.app_name,
            "version": settings.app_version,
            "request_id": get_request_id(),
        }

    @app.get("/api/health/ready", include_in_schema=False)
    @app.get("/readyz", include_in_schema=False)
    def health_ready():
        """Readiness probe: DB query and object store health must be ready."""
        db_ok = False
        session = None
        try:
            session_getter = _resolve_injected_getter(
                _ORIGINAL_GET_SESSION_FACTORY,
                get_session_factory,
                getattr(_db_module, "get_session_factory", None),
                getattr(_observability_module, "get_session_factory", None),
            )
            session = session_getter()()
            session.execute(text("SELECT 1"))
            db_ok = True
        except Exception:
            db_ok = False
            if session is not None:
                try:
                    session.rollback()
                except Exception:
                    pass
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:
                    pass

        store_ok = False
        store_backend = "unknown"
        try:
            store_getter = _resolve_injected_getter(
                _ORIGINAL_GET_OBJECT_STORE,
                get_object_store,
                getattr(_object_store_module, "get_object_store", None),
                getattr(_observability_module, "get_object_store", None),
            )
            health_payload = store_getter().health()
            if isinstance(health_payload, dict):
                store_ok = bool(health_payload.get("ready"))
                store_backend = str(health_payload.get("backend") or "unknown")[:64]
            else:
                store_ok = bool(health_payload)
        except Exception:
            store_ok = False

        ready = bool(db_ok and store_ok)
        payload = {
            "ok": ready,
            "status": "ready" if ready else "not_ready",
            "app": settings.app_name,
            "version": settings.app_version,
            "request_id": get_request_id(),
            "checks": {
                "database": {
                    "ok": db_ok,
                    "detail": "ok" if db_ok else "error",
                },
                "object_store": {
                    "ok": store_ok,
                    "backend": store_backend,
                    "detail": "ok" if store_ok else "unavailable",
                },
            },
        }
        return JSONResponse(payload, status_code=200 if ready else 503)

    # 指标、详细健康检查和客户端错误上报不要求登录/编辑权限。
    app.include_router(observability_api.router)
    app.include_router(auth.router)
    app.include_router(orca_proxy.router)
    # MCP 端点自行校验 agent 权限与每个工具的读写 scope/角色，因此不套用
    # require_editor_for_write（viewer 仍可调用只读工具）。
    app.include_router(mcp.router)
    for router in (
        agent.router,
        system.router,
        datasets.router,
        models.router,
        runs.router,
        benchmarks.router,
        visualization.router,
        groups.router,
        model_assets.router,
        comparisons.router,
        papers.router,
        knowledge.router,
        files.router,
        search.router,
        split_presets.router,
        audit.router,
    ):
        app.include_router(router, dependencies=[Depends(require_editor_for_write)])

    dist = settings.frontend_dist
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")
    fonts = dist / "fonts"
    if fonts.is_dir():
        app.mount("/fonts", StaticFiles(directory=str(fonts)), name="fonts")
    literature = settings.data_dir / "literature"
    if literature.is_dir():
        app.mount("/literature", StaticFiles(directory=str(literature)), name="literature")

    @app.get("/favicon.svg", include_in_schema=False)
    def favicon():
        path = dist / "favicon.svg"
        if path.is_file():
            return FileResponse(path)
        return JSONResponse({"detail": "Not Found"}, status_code=404)

    @app.get("/", include_in_schema=False)
    def index():
        index_path = dist / "index.html"
        if index_path.is_file():
            return FileResponse(index_path)
        return JSONResponse(
            {
                "name": settings.app_name,
                "version": settings.app_version,
                "message": "Frontend not built. Run: cd frontend && npm run build",
                "docs": "/api/docs",
            }
        )

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        index_path = dist / "index.html"
        if index_path.is_file():
            return FileResponse(index_path)
        return JSONResponse({"detail": "Frontend not built"}, status_code=404)

    return app


app = create_app()


def run() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "hsi_platform.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=False,
    )


if __name__ == "__main__":
    run()
