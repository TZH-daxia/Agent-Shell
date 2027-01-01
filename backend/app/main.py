"""FastAPI 应用入口：日志、路由注册、请求日志中间件、静态托管已构建的前端、本地启动。

启动方式（在 backend 目录下）：
    uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
"""

from __future__ import annotations

import time
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api.routes import chat, ops, system, tasks
from app.config import CONVERSATIONS_DIR, DIST_DIR, LOG_DIR, settings
from app.core.logging import get_logger, setup_logging

setup_logging()
log = get_logger("http")


def _mount_frontend(app: FastAPI) -> None:
    """Serve frontend/dist on the same port when it has been built."""
    if not DIST_DIR.exists():
        return
    assets = DIST_DIR / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    dist_root = DIST_DIR.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        if full_path:
            target = (DIST_DIR / full_path).resolve()
            if target.is_file() and (dist_root in target.parents):
                return FileResponse(str(target))
        return FileResponse(str(DIST_DIR / "index.html"))


def _register_request_logging(app: FastAPI) -> None:
    """Log every /api request (method, path, query, status, duration, small JSON body) to the daily log file."""

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        path = request.url.path
        if not path.startswith("/api/"):
            return await call_next(request)

        start = time.perf_counter()
        content_type = request.headers.get("content-type", "")
        try:
            content_length = int(request.headers.get("content-length") or 0)
        except ValueError:
            content_length = 0

        body_preview = ""
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if content_type.startswith("application/json") and 0 < content_length <= 16384:
                raw = await request.body()
                body_preview = raw.decode("utf-8", errors="replace")[:800]

                async def receive():
                    return {"type": "http.request", "body": raw, "more_body": False}

                request = Request(request.scope, receive)
            elif content_type:
                body_preview = f"<{content_type.split(';')[0]} {content_length} bytes>"

        query = f"?{request.url.query}" if request.url.query else ""
        try:
            response = await call_next(request)
        except Exception:
            log.exception(
                "%s %s%s -> unhandled exception after %.1fs",
                request.method,
                path,
                query,
                time.perf_counter() - start,
            )
            raise

        duration_ms = (time.perf_counter() - start) * 1000
        log.info(
            "%s %s%s -> %d %.0fms%s",
            request.method,
            path,
            query,
            response.status_code,
            duration_ms,
            f" body={body_preview}" if body_preview else "",
        )
        return response


def create_app() -> FastAPI:
    app = FastAPI(title="Agent Shell · 可配置 AI 客服壳", version=__version__)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    _register_request_logging(app)
    app.include_router(system.router)
    app.include_router(tasks.router)
    app.include_router(chat.router)
    app.include_router(ops.router)
    _mount_frontend(app)
    log.info(
        "backend initialized | model=%s llm_configured=%s | logs=%s | conversations=%s",
        settings.llm_model,
        bool(settings.llm_api_key),
        LOG_DIR,
        CONVERSATIONS_DIR,
    )
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=settings.port, reload=True)
