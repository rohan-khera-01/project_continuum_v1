"""
Logs API Router.

Provides CloudWatch-style structured log retrieval from the database,
plus the legacy file-tail endpoint for raw backend logs.

Endpoints:
    GET /api/logs/project/{project_id}        — Paginated project logs (DB)
    GET /api/logs/project/{project_id}/stats  — Log counts by level + timeline
    GET /api/logs/api                         — Paginated API request logs (DB)
    GET /api/logs/system                      — File-tail (legacy, preserved)
"""

import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.api_log import ApiRequestLog
from app.models.project_log import ProjectLog
from app.models.agent_flow_log import AgentFlowLog
from app.models.project import Project

router = APIRouter(prefix="/api/logs", tags=["Logs"])

# Relative to where uvicorn is started (backend/)
_LOG_FILE = Path("logs") / "project_continuum.log"

LEVEL_ORDER = {"DEBUG": 0, "INFO": 1, "WARNING": 2, "ERROR": 3, "CRITICAL": 4}


# ── Pydantic Schemas ──────────────────────────────────────────────────────────

class ProjectLogEntry(BaseModel):
    id: str
    project_id: str | None
    level: str
    source: str
    message: str
    log_metadata: dict | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ProjectLogsResponse(BaseModel):
    logs: list[ProjectLogEntry]
    total: int
    page: int
    limit: int
    has_more: bool


class LevelStats(BaseModel):
    level: str
    count: int


class LogStats(BaseModel):
    total: int
    by_level: list[LevelStats]
    last_24h: int


class ApiLogEntry(BaseModel):
    id: str
    project_id: str | None
    method: str
    path: str
    status_code: int
    duration_ms: float
    user_agent: str | None = None
    client_ip: str | None = None
    query_params: dict | None = None
    request_body: dict | None = None
    response_body: dict | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ApiLogsResponse(BaseModel):
    logs: list[ApiLogEntry]
    total: int
    page: int
    limit: int
    has_more: bool


class SystemLogLine(BaseModel):
    raw: str
    level: str | None = None


class SystemLogsResponse(BaseModel):
    log_file: str
    total_lines_read: int
    lines: list[SystemLogLine]


class AgentFlowLogEntry(BaseModel):
    id: str
    project_id: str
    project_name: str | None = None
    snapshot_id: str | None
    agent_name: str
    file_path: str | None
    prompt_content: str
    prompt_parameters: dict | None
    response_content: str
    tokens_prompt: int | None
    tokens_completion: int | None
    processing_time_ms: float | None
    action_chain: list | None
    rationale: str | None
    llm_provider: str | None
    llm_model: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class AgentFlowLogsResponse(BaseModel):
    logs: list[AgentFlowLogEntry]
    total: int
    page: int
    limit: int
    has_more: bool


# ── Project Logs ──────────────────────────────────────────────────────────────

@router.get(
    "/project/{project_id}",
    response_model=ProjectLogsResponse,
    summary="Get structured project logs",
)
async def get_project_logs(
    project_id: uuid.UUID,
    level: str = Query(default="", description="Filter by level (empty = all)"),
    source: str = Query(default="", description="Filter by source component"),
    search: str = Query(default="", description="Full-text search in message"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
) -> ProjectLogsResponse:
    """
    Return paginated structured logs for a project.
    Supports filtering by level, source, and full-text message search.
    """
    stmt = (
        select(ProjectLog)
        .where(ProjectLog.project_id == project_id)
        .order_by(ProjectLog.created_at.desc())
    )

    if level and level.upper() in LEVEL_ORDER:
        stmt = stmt.where(ProjectLog.level == level.upper())

    if source:
        stmt = stmt.where(ProjectLog.source == source.lower())

    if search:
        stmt = stmt.where(ProjectLog.message.ilike(f"%{search}%"))

    # Count total matching rows
    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = (await db.execute(count_stmt)).scalar_one()

    # Paginate
    offset = (page - 1) * limit
    stmt = stmt.offset(offset).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()

    return ProjectLogsResponse(
        logs=[
            ProjectLogEntry(
                id=str(r.id),
                project_id=str(r.project_id) if r.project_id else None,
                level=r.level,
                source=r.source,
                message=r.message,
                log_metadata=r.log_metadata,
                created_at=r.created_at,
            )
            for r in rows
        ],
        total=total,
        page=page,
        limit=limit,
        has_more=(offset + len(rows)) < total,
    )


@router.get(
    "/project/{project_id}/stats",
    response_model=LogStats,
    summary="Get log statistics for a project",
)
async def get_project_log_stats(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> LogStats:
    """Return log counts grouped by level, plus total in last 24 hours."""
    # Count by level
    by_level_result = await db.execute(
        select(ProjectLog.level, func.count(ProjectLog.id).label("cnt"))
        .where(ProjectLog.project_id == project_id)
        .group_by(ProjectLog.level)
        .order_by(func.count(ProjectLog.id).desc())
    )
    by_level = [
        LevelStats(level=row.level, count=row.cnt) for row in by_level_result
    ]
    total = sum(s.count for s in by_level)

    # Count last 24 h
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    last_24h_result = await db.execute(
        select(func.count(ProjectLog.id))
        .where(
            ProjectLog.project_id == project_id,
            ProjectLog.created_at >= cutoff,
        )
    )
    last_24h = last_24h_result.scalar_one()

    return LogStats(total=total, by_level=by_level, last_24h=last_24h)


# ── Agent Flow Logs ───────────────────────────────────────────────────────────

@router.get(
    "/agent-flow/{project_id}",
    response_model=AgentFlowLogsResponse,
    summary="Get detailed LLM agent flow logs",
)
async def get_agent_flow_logs(
    project_id: uuid.UUID,
    agent_name: str = Query(default="", description="Filter by agent name"),
    search: str = Query(default="", description="Regex-like search in prompt/response"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> AgentFlowLogsResponse:
    """Return paginated LLM interaction traces for a project."""
    stmt = (
        select(AgentFlowLog)
        .where(AgentFlowLog.project_id == project_id)
        .order_by(AgentFlowLog.created_at.desc())
    )

    if agent_name:
        stmt = stmt.where(AgentFlowLog.agent_name.ilike(f"%{agent_name}%"))

    if search:
        # Use OR for prompt or response
        stmt = stmt.where(
            (AgentFlowLog.prompt_content.ilike(f"%{search}%")) |
            (AgentFlowLog.response_content.ilike(f"%{search}%"))
        )

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = (await db.execute(count_stmt)).scalar_one()

    offset = (page - 1) * limit
    stmt = stmt.offset(offset).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()

    return AgentFlowLogsResponse(
        logs=[
            AgentFlowLogEntry(
                id=str(r.id),
                project_id=str(r.project_id),
                snapshot_id=str(r.snapshot_id) if r.snapshot_id else None,
                agent_name=r.agent_name,
                file_path=r.file_path,
                prompt_content=r.prompt_content,
                prompt_parameters=r.prompt_parameters,
                response_content=r.response_content,
                tokens_prompt=r.tokens_prompt,
                tokens_completion=r.tokens_completion,
                processing_time_ms=r.processing_time_ms,
                action_chain=r.action_chain,
                rationale=r.rationale,
                llm_provider=getattr(r, 'llm_provider', None),
                llm_model=getattr(r, 'llm_model', None),
                created_at=r.created_at,
            )
            for r in rows
        ],
        total=total,
        page=page,
        limit=limit,
        has_more=(offset + len(rows)) < total,
    )


# ── Agent Flow Logs (all projects) ───────────────────────────────────────────

@router.get(
    "/agent-flow",
    response_model=AgentFlowLogsResponse,
    summary="Get agent flow logs across all projects",
)
async def get_all_agent_flow_logs(
    agent_name: str = Query(default="", description="Filter by agent name"),
    search: str = Query(default="", description="Search in prompt/response"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=500, ge=1, le=2000),
    db: AsyncSession = Depends(get_db),
) -> AgentFlowLogsResponse:
    """Return paginated LLM interaction traces across ALL projects, with project name."""
    stmt = (
        select(AgentFlowLog, Project.name.label("project_name"))
        .join(Project, Project.id == AgentFlowLog.project_id, isouter=True)
        .order_by(AgentFlowLog.created_at.desc())
    )

    if agent_name:
        stmt = stmt.where(AgentFlowLog.agent_name.ilike(f"%{agent_name}%"))

    if search:
        stmt = stmt.where(
            (AgentFlowLog.prompt_content.ilike(f"%{search}%")) |
            (AgentFlowLog.response_content.ilike(f"%{search}%"))
        )

    count_stmt = select(func.count()).select_from(
        select(AgentFlowLog).order_by(None).subquery()
    )
    total = (await db.execute(count_stmt)).scalar_one()

    offset = (page - 1) * limit
    stmt = stmt.offset(offset).limit(limit)
    result = await db.execute(stmt)
    rows = result.all()  # list of Row(AgentFlowLog, project_name)

    return AgentFlowLogsResponse(
        logs=[
            AgentFlowLogEntry(
                id=str(r.AgentFlowLog.id),
                project_id=str(r.AgentFlowLog.project_id),
                project_name=r.project_name,
                snapshot_id=str(r.AgentFlowLog.snapshot_id) if r.AgentFlowLog.snapshot_id else None,
                agent_name=r.AgentFlowLog.agent_name,
                file_path=r.AgentFlowLog.file_path,
                prompt_content=r.AgentFlowLog.prompt_content,
                prompt_parameters=r.AgentFlowLog.prompt_parameters,
                response_content=r.AgentFlowLog.response_content,
                tokens_prompt=r.AgentFlowLog.tokens_prompt,
                tokens_completion=r.AgentFlowLog.tokens_completion,
                processing_time_ms=r.AgentFlowLog.processing_time_ms,
                action_chain=r.AgentFlowLog.action_chain,
                rationale=r.AgentFlowLog.rationale,
                llm_provider=getattr(r.AgentFlowLog, 'llm_provider', None),
                llm_model=getattr(r.AgentFlowLog, 'llm_model', None),
                created_at=r.AgentFlowLog.created_at,
            )
            for r in rows
        ],
        total=total,
        page=page,
        limit=limit,
        has_more=(offset + len(rows)) < total,
    )


# ── API Request Logs ──────────────────────────────────────────────────────────

@router.get(
    "/api",
    response_model=ApiLogsResponse,
    summary="Get API request logs",
)
async def get_api_logs(
    project_id: str = Query(default="", description="Filter by project UUID"),
    method: str = Query(default="", description="Filter by HTTP method"),
    status_gte: int = Query(default=0, description="Min status code"),
    status_lte: int = Query(default=599, description="Max status code"),
    errors_only: bool = Query(default=False, description="Only return 4xx/5xx responses"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
) -> ApiLogsResponse:
    """Return paginated API request log history."""
    effective_gte = max(status_gte, 400) if errors_only else status_gte
    stmt = (
        select(ApiRequestLog)
        .where(
            ApiRequestLog.status_code >= effective_gte,
            ApiRequestLog.status_code <= status_lte,
        )
        .order_by(ApiRequestLog.created_at.desc())
    )

    if project_id:
        try:
            pid = uuid.UUID(project_id)
            stmt = stmt.where(ApiRequestLog.project_id == pid)
        except ValueError:
            pass

    if method:
        stmt = stmt.where(ApiRequestLog.method == method.upper())

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = (await db.execute(count_stmt)).scalar_one()

    offset = (page - 1) * limit
    stmt = stmt.offset(offset).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()

    return ApiLogsResponse(
        logs=[
            ApiLogEntry(
                id=str(r.id),
                project_id=str(r.project_id) if r.project_id else None,
                method=r.method,
                path=r.path,
                status_code=r.status_code,
                duration_ms=r.duration_ms,
                user_agent=r.user_agent,
                client_ip=r.client_ip,
                query_params=r.query_params,
                request_body=r.request_body,
                response_body=r.response_body,
                created_at=r.created_at,
            )
            for r in rows
        ],
        total=total,
        page=page,
        limit=limit,
        has_more=(offset + len(rows)) < total,
    )


# ── System / File-Tail (Legacy) ───────────────────────────────────────────────

@router.get(
    "/system",
    response_model=SystemLogsResponse,
    summary="Tail application log file",
)
async def get_system_logs(
    lines: int = Query(default=200, ge=1, le=2000, description="Number of tail lines"),
    level: str = Query(default="DEBUG", description="Minimum log level to include"),
) -> SystemLogsResponse:
    """Return the last N entries from the rotating log file (legacy file-tail)."""
    min_level = LEVEL_ORDER.get(level.upper(), 0)

    if not _LOG_FILE.exists():
        return SystemLogsResponse(
            log_file=str(_LOG_FILE),
            total_lines_read=0,
            lines=[SystemLogLine(raw="Log file not found.", level="WARNING")],
        )

    raw_lines = _tail(_LOG_FILE, lines * 4)
    result: list[SystemLogLine] = []

    for raw in raw_lines:
        ll = _detect_level(raw)
        if LEVEL_ORDER.get(ll, 0) >= min_level:
            result.append(SystemLogLine(raw=raw.rstrip(), level=ll))

    result = result[-lines:]
    return SystemLogsResponse(
        log_file=str(_LOG_FILE),
        total_lines_read=len(raw_lines),
        lines=result,
    )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _tail(path: Path, n: int) -> list[str]:
    """Efficiently read the last n lines of a file without loading it all."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            buf = bytearray()
            found = 0
            pos = size

            while pos > 0 and found <= n:
                chunk = min(4096, pos)
                pos -= chunk
                f.seek(pos)
                data = f.read(chunk)
                buf = bytearray(data) + buf
                found = buf.count(b"\n")

            text = buf.decode("utf-8", errors="replace")
            all_lines = text.splitlines()
            return all_lines[-n:] if len(all_lines) > n else all_lines
    except OSError:
        return []


def _detect_level(line: str) -> str:
    for lvl in ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"):
        if lvl in line:
            return lvl
    return "DEBUG"
