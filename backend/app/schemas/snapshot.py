"""
Snapshot Schemas.

Pydantic models for snapshot-related API responses.
Snapshots are read-only from the API perspective — they are
created by the AI pipeline, not directly via user input.
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


# ── Response Schemas ────────────────────────────────────


class SnapshotFileResponse(BaseModel):
    """Summary of a single file within a snapshot."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    file_path: str
    summary: str | None
    last_modified: datetime | None
    skeleton: dict[str, Any] | None = None
    importance_score: int | None = None
    token_budget: int | None = None


class SnapshotResponse(BaseModel):
    """Full snapshot detail response."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    status: str                          # "pending" | "completed" | "failed"
    error_message: str | None
    recovered_at: datetime | None
    architecture_summary: str | None
    file_tree: dict[str, Any] | None
    dependency_list: dict[str, Any] | None
    commit_summary: str | None
    open_todos: list[dict[str, Any]] | None
    known_issues: str | None
    next_logical_step: str | None
    created_at: datetime
    files: list[SnapshotFileResponse] = Field(
        default_factory=list,
        description="Per-file AI summaries linked to this snapshot",
    )


class SnapshotListResponse(BaseModel):
    """List of snapshots for a project (history view)."""

    snapshots: list[SnapshotResponse]
    total: int


class SnapshotTriggerResponse(BaseModel):
    """Response when a snapshot generation is triggered."""

    message: str = "Snapshot generation started"
    project_id: uuid.UUID
    status: str = "processing"
