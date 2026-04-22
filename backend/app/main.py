"""
Project Continuum — FastAPI Application Entry Point.

This is the main module that assembles the FastAPI application,
registers all routers, configures middleware, and sets up logging.

Run with: uvicorn app.main:app --reload
"""

import json as _json
import os
import re
import sys
import time
import uuid
from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.config import settings


# ── Logging Configuration ───────────────────────────────
# Remove default logger and configure loguru with structured output.
os.makedirs("logs", exist_ok=True)  # ensure dir exists BEFORE adding file sink

logger.remove()
logger.add(
    sys.stderr,
    format=(
        "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
        "<level>{message}</level>"
    ),
    level="DEBUG" if settings.debug else "INFO",
    colorize=True,
)
logger.add(
    "logs/project_continuum.log",
    rotation="10 MB",
    retention="7 days",
    level="DEBUG",
    format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} | {message}",
    encoding="utf-8",
    backtrace=True,
    diagnose=False,
)


# ── Application Lifespan ────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    Application startup and shutdown lifecycle.

    - Startup: Log config, start File Watcher + Dormancy Detector
    - Shutdown: Stop background services, clean up resources
    """
    from app.services.watcher import watcher
    from app.services.dormancy import dormancy_detector
    from app.services.log_service import log_service

    logger.info("=" * 60)
    logger.info(f"🚀 {settings.app_name} v{settings.app_version} starting")
    logger.info(f"   Database: {settings.database_url.split('@')[-1]}")
    logger.info(f"   Ollama:   {settings.ollama_base_url} ({settings.ollama_model})")
    logger.info(f"   Debug:    {settings.debug}")
    logger.info("=" * 60)

    # ── Recover orphaned pending snapshots from a previous crashed run ──────
    # Any snapshot still in 'pending' state after 10 minutes means the server
    # restarted mid-pipeline. Mark them failed so the UI doesn't show them as
    # stuck forever. The recovered_at timestamp distinguishes these from genuine
    # pipeline failures so the frontend can show an "Interrupted" badge.
    try:
        from datetime import datetime, timezone, timedelta
        from sqlalchemy import update as sa_update
        from app.database import async_session_factory
        from app.models.snapshot import ProjectSnapshot

        cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)
        async with async_session_factory() as db:
            result = await db.execute(
                sa_update(ProjectSnapshot)
                .where(
                    ProjectSnapshot.status == "pending",
                    ProjectSnapshot.created_at < cutoff,
                )
                .values(
                    status="failed",
                    error_message="Server restarted during pipeline execution.",
                    recovered_at=datetime.now(timezone.utc),
                )
            )
            await db.commit()
            if result.rowcount > 0:
                logger.warning(
                    f"Recovered {result.rowcount} orphaned pending snapshot(s) on startup"
                )
    except Exception as _e:
        logger.warning(f"Startup snapshot recovery skipped: {_e}")

    # ── Bootstrap LLM router — discover best models, log provider table ──────
    try:
        from app.services.llm_router import llm_router
        await llm_router.bootstrap_models()
        llm_router.log_status()
    except Exception as _e:
        logger.warning(f"LLM router bootstrap skipped: {_e}")

    # Start background services
    log_service.start_worker()
    await watcher.start()
    await dormancy_detector.start()
    logger.info("Background services started (LogService + Watcher + Dormancy Detector)")

    yield

    # Graceful shutdown
    await watcher.stop()
    await dormancy_detector.stop()
    await log_service.stop_worker()
    logger.info(f"👋 {settings.app_name} shutting down")


# ── FastAPI Application ─────────────────────────────────
app = FastAPI(
    title=settings.app_name,
    description=(
        "AI-Powered Cognitive Project Manager that eliminates the "
        "'cold start' problem for developers returning to dormant projects."
    ),
    version=settings.app_version,
    lifespan=lifespan,
)

# ── CORS Middleware ──────────────────────────────────────
# In debug mode, allow all origins for seamless local development.
_cors_origins = ["*"] if settings.debug else settings.cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=not settings.debug,  # credentials incompatible with "*"
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Request Logging Middleware ───────────────────────────
# Must be added AFTER CORSMiddleware (outer-most layer runs last).
_PROJECT_ID_RE = re.compile(
    r"/api/projects/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
    re.IGNORECASE,
)


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """
    Intercept every HTTP request and log it to api_request_logs.

    - Extracts project_id from the URL path when present
    - Measures duration in milliseconds
    - Captures request body (POST/PUT/PATCH, truncated to 2000 chars)
    - Captures response body for error (4xx/5xx) JSON responses (max 2KB)
    - Captures query params, User-Agent, and client IP
    - Writes the ApiRequestLog row in a fire-and-forget background task
      so logging never blocks the HTTP response
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        start = time.perf_counter()

        path = request.url.path
        method = request.method

        # Skip health-check, docs, and SSE streams to avoid log spam
        skip_prefixes = ("/docs", "/openapi", "/redoc", "/api/health")
        skip_exact = ("/",)
        skip_suffixes = ("/stream",)
        should_skip = (
            path in skip_exact
            or any(path.startswith(p) for p in skip_prefixes)
            or any(path.endswith(s) for s in skip_suffixes)
        )

        # ── Capture request data ─────────────────────────────
        req_body: dict | None = None
        query_params: dict | None = None
        user_agent: str | None = None
        client_ip: str | None = None

        if not should_skip:
            # Request body (mutation methods only)
            if method in ("POST", "PUT", "PATCH"):
                try:
                    raw = await request.body()
                    if raw:
                        text = raw.decode("utf-8", errors="replace")[:2000]
                        try:
                            req_body = _json.loads(text)
                        except Exception:
                            req_body = {"_raw": text[:500]}
                except Exception:
                    pass

            # Query params
            if request.query_params:
                query_params = dict(request.query_params)

            user_agent = request.headers.get("user-agent")
            client_ip = request.client.host if request.client else None

        response = await call_next(request)
        duration_ms = (time.perf_counter() - start) * 1000

        if should_skip:
            return response

        status_code = response.status_code

        # ── Capture response body (error responses only) ─────
        resp_body: dict | None = None
        content_type = response.headers.get("content-type", "")
        if status_code >= 400 and "application/json" in content_type:
            try:
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.body_iterator:
                    chunks.append(chunk)
                    total += len(chunk)
                    if total > 2048:
                        break
                body_bytes = b"".join(chunks)
                text = body_bytes.decode("utf-8", errors="replace")
                try:
                    resp_body = _json.loads(text)
                except Exception:
                    resp_body = {"_raw": text[:500]}
                # Reconstruct the response so the client still gets the body
                from starlette.responses import Response as _Resp
                response = _Resp(
                    content=body_bytes,
                    status_code=status_code,
                    media_type=response.media_type,
                )
            except Exception:
                pass

        # Extract project_id when path matches /api/projects/{id}/...
        project_id: uuid.UUID | None = None
        m = _PROJECT_ID_RE.search(path)
        if m:
            try:
                project_id = uuid.UUID(m.group(1))
            except ValueError:
                pass

        # Fire-and-forget DB write (don't await to stay non-blocking)
        import asyncio
        asyncio.create_task(
            _record_api_log(
                project_id, method, path, status_code, duration_ms,
                query_params, req_body, resp_body, user_agent, client_ip,
            )
        )

        return response


async def _record_api_log(
    project_id: uuid.UUID | None,
    method: str,
    path: str,
    status_code: int,
    duration_ms: float,
    query_params: dict | None = None,
    request_body: dict | None = None,
    response_body: dict | None = None,
    user_agent: str | None = None,
    client_ip: str | None = None,
) -> None:
    """Background coroutine — write one ApiRequestLog row."""
    try:
        from app.database import async_session_factory
        from app.models.api_log import ApiRequestLog

        async with async_session_factory() as db:
            entry = ApiRequestLog(
                project_id=project_id,
                method=method,
                path=path,
                status_code=status_code,
                duration_ms=round(duration_ms, 2),
                query_params=query_params,
                request_body=request_body,
                response_body=response_body,
                user_agent=user_agent,
                client_ip=client_ip,
            )
            db.add(entry)
            await db.commit()
    except Exception as exc:
        logger.debug(f"RequestLoggingMiddleware write failed (non-critical): {exc}")


app.add_middleware(RequestLoggingMiddleware)

# ── Register Routers ────────────────────────────────────
from app.api.projects import router as projects_router  # noqa: E402
from app.api.snapshots import router as snapshots_router  # noqa: E402
from app.api.resume import router as resume_router  # noqa: E402
from app.api.health import router as health_router  # noqa: E402
from app.api.directories import router as directories_router  # noqa: E402
from app.api.logs import router as logs_router  # noqa: E402
from app.api.chat import router as chat_router  # noqa: E402

app.include_router(projects_router)
app.include_router(snapshots_router)
app.include_router(resume_router)
app.include_router(health_router)
app.include_router(directories_router)
app.include_router(logs_router)
app.include_router(chat_router)


# ── Root Endpoint ───────────────────────────────────────
@app.get("/", tags=["Root"])
async def root() -> dict:
    """API root — returns basic service info."""
    return {
        "service": settings.app_name,
        "version": settings.app_version,
        "docs": "/docs",
        "health": "/api/health",
    }
