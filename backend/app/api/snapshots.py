"""
Snapshots API Router.

Endpoints for triggering snapshot generation, viewing snapshot history,
fetching specific snapshots, and streaming live pipeline progress via SSE.
"""

import asyncio
import json
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from pydantic import BaseModel

from app.database import get_db, async_session_factory
from app.models.project import Project
from app.models.snapshot import ProjectSnapshot
from app.schemas.snapshot import (
    SnapshotListResponse,
    SnapshotResponse,
    SnapshotTriggerResponse,
)
from app.services.progress import progress_store

router = APIRouter(prefix="/api/projects/{project_id}/snapshots", tags=["Snapshots"])


# ── Helpers ─────────────────────────────────────────────────────────────────

async def _get_project_or_404(project_id: uuid.UUID, db: AsyncSession) -> Project:
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' not found",
        )
    return project


async def _run_pipeline_background(project_id: uuid.UUID, project_root: str) -> None:
    from app.agents.pipeline import SnapshotPipeline
    try:
        async with async_session_factory() as db:
            pipeline = SnapshotPipeline(db)
            await pipeline.run(project_id=project_id, project_root=project_root)
    except Exception as e:
        logger.error(f"Background pipeline failed for {project_id}: {e}")


# ── Trigger ──────────────────────────────────────────────────────────────────

@router.post(
    "",
    response_model=SnapshotTriggerResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Trigger snapshot generation",
)
async def trigger_snapshot(
    project_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> SnapshotTriggerResponse:
    """
    Trigger AI snapshot generation for a project (202 Accepted).
    Connect to GET /stream immediately after to receive live progress via SSE.
    """
    project = await _get_project_or_404(project_id, db)
    progress_store.start(project_id)
    background_tasks.add_task(_run_pipeline_background, project_id, project.root_path)
    logger.info(f"Snapshot pipeline launched for: {project.name}")
    return SnapshotTriggerResponse(
        message="Snapshot generation started",
        project_id=project_id,
        status="processing",
    )


# ── SSE Progress Stream ──────────────────────────────────────────────────────

@router.get(
    "/stream",
    summary="Stream live pipeline progress (SSE)",
    response_class=StreamingResponse,
)
async def stream_pipeline_progress(
    project_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Server-Sent Events endpoint — stream pipeline step events in real-time.

    Connect with:
        const es = new EventSource(`/api/projects/{id}/snapshots/stream`);
        es.onmessage = (e) => console.log(JSON.parse(e.data));

    Events fire the instant each pipeline step completes.
    The stream closes automatically when the pipeline finishes or errors.
    A heartbeat ping is sent every 15 s to keep the connection alive through proxies.
    """
    await _get_project_or_404(project_id, db)

    # Register as a subscriber — get a private event queue
    q = progress_store.subscribe(project_id)

    async def event_generator():
        try:
            while True:
                # Check if client disconnected
                if await request.is_disconnected():
                    break

                try:
                    # Wait up to 15 s for the next event (heartbeat interval)
                    event = await asyncio.wait_for(q.get(), timeout=15.0)
                    payload = json.dumps(event)
                    yield f"data: {payload}\n\n"

                    # Close stream if pipeline is finished
                    if event.get("is_done"):
                        break

                except asyncio.TimeoutError:
                    # Send SSE comment as heartbeat to prevent proxy timeouts
                    yield ": heartbeat\n\n"

        finally:
            progress_store.unsubscribe(project_id, q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",   # disable nginx buffering
            "Connection": "keep-alive",
        },
    )


# ── REST Fallback (polling) ──────────────────────────────────────────────────

class PipelineProgressResponse(BaseModel):
    project_id: str
    is_running: bool
    current_step: str
    step_type: str = "init"
    recent_steps: list[dict]
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None


@router.get(
    "/pipeline-status",
    response_model=PipelineProgressResponse | dict,
    summary="Get pipeline progress (REST fallback)",
)
async def get_pipeline_status(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    """REST snapshot of current pipeline state. Prefer /stream for real-time updates."""
    await _get_project_or_404(project_id, db)
    status_data = progress_store.get(project_id)
    if not status_data:
        return {"is_running": False, "message": "No active pipeline"}
    return PipelineProgressResponse(**status_data)


# ── Snapshot CRUD ────────────────────────────────────────────────────────────

@router.get("", response_model=SnapshotListResponse, summary="List snapshot history")
async def list_snapshots(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> SnapshotListResponse:
    await _get_project_or_404(project_id, db)
    result = await db.execute(
        select(ProjectSnapshot)
        .where(ProjectSnapshot.project_id == project_id)
        .options(selectinload(ProjectSnapshot.files))
        .order_by(ProjectSnapshot.created_at.desc())
    )
    snapshots = result.scalars().all()
    return SnapshotListResponse(
        snapshots=[SnapshotResponse.model_validate(s) for s in snapshots],
        total=len(snapshots),
    )


@router.get("/latest", response_model=SnapshotResponse | None, summary="Get latest snapshot")
async def get_latest_snapshot(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> SnapshotResponse | None:
    await _get_project_or_404(project_id, db)
    result = await db.execute(
        select(ProjectSnapshot)
        .where(ProjectSnapshot.project_id == project_id)
        .options(selectinload(ProjectSnapshot.files))
        .order_by(ProjectSnapshot.created_at.desc())
        .limit(1)
    )
    snapshot = result.scalar_one_or_none()
    if not snapshot:
        return None
    return SnapshotResponse.model_validate(snapshot)


@router.get("/{snapshot_id}", response_model=SnapshotResponse, summary="Get a specific snapshot")
async def get_snapshot(
    project_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> SnapshotResponse:
    await _get_project_or_404(project_id, db)
    result = await db.execute(
        select(ProjectSnapshot)
        .where(
            ProjectSnapshot.id == snapshot_id,
            ProjectSnapshot.project_id == project_id,
        )
        .options(selectinload(ProjectSnapshot.files))
    )
    snapshot = result.scalar_one_or_none()
    if not snapshot:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Snapshot '{snapshot_id}' not found for project '{project_id}'",
        )
    return SnapshotResponse.model_validate(snapshot)
