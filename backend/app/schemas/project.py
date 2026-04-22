"""
Project Schemas.

Pydantic models for project-related API request/response validation.
These are intentionally separate from the ORM models to decouple
the API contract from the database schema.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


# ── Request Schemas ─────────────────────────────────────


class ProjectCreate(BaseModel):
    """Schema for registering a new project."""

    name: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Human-readable project name",
        examples=["Movie Recommender AI"],
    )
    root_path: str = Field(
        ...,
        min_length=1,
        description="Absolute filesystem path to the project root",
        examples=[r"C:\RK\dev\Movie Recommender AI"],
    )
    description: str | None = Field(
        default=None,
        description="Brief project description",
    )
    tech_stack: str | None = Field(
        default=None,
        description="Technology stack (auto-detected if not provided)",
    )
    dormancy_threshold_days: int = Field(
        default=14,
        ge=1,
        le=365,
        description="Days of inactivity before flagging as dormant",
    )


class ProjectUpdate(BaseModel):
    """Schema for updating project metadata. All fields optional."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    tech_stack: str | None = None
    dormancy_threshold_days: int | None = Field(default=None, ge=1, le=365)


class StatusUpdate(BaseModel):
    """Schema for manually changing project status."""

    status: str = Field(
        ...,
        pattern="^(active|dormant|archived)$",
        description="New status: active | dormant | archived",
    )


# ── Response Schemas ────────────────────────────────────


class IgnoreRule(BaseModel):
    """A single ignore rule controlling file visibility in snapshots and the graph."""

    pattern: str
    skip_snapshot: bool = True
    skip_graph: bool = False
    source: str = "user"  # "default" or "user"


class IgnoreRulesUpdate(BaseModel):
    """Payload for replacing a project's ignore rules."""

    rules: list[IgnoreRule]


class ParserConfigItem(BaseModel):
    value: str
    source: str = "custom"  # "default" or "custom"
    exists: bool = True

class ParserConfig(BaseModel):
    """Augmented parser configuration returned to frontend."""
    entry_points: list[ParserConfigItem]
    core_dirs: list[ParserConfigItem]
    test_dirs: list[ParserConfigItem]
    ignore_dirs: list[ParserConfigItem]

class ParserConfigUpdate(BaseModel):
    """Payload for replacing a project's parser heuristcs."""
    entry_points: list[str]
    core_dirs: list[str]
    test_dirs: list[str]
    ignore_dirs: list[str]


class ProjectResponse(BaseModel):
    """Full project detail response."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    root_path: str
    status: str
    tech_stack: str | None
    description: str | None
    dormancy_threshold_days: int
    last_active: datetime
    created_at: datetime
    updated_at: datetime
    snapshot_count: int = Field(
        default=0,
        description="Number of snapshots for this project",
    )
    ignore_rules: list | None = Field(
        default=None,
        description="User-defined ignore rules for file exclusion",
    )
    parser_config: ParserConfig | None = Field(
        default=None,
        description="Rich parser configuration augmented with disk existence checks",
    )


class ProjectListResponse(BaseModel):
    """Paginated list of projects."""

    projects: list[ProjectResponse]
    total: int
