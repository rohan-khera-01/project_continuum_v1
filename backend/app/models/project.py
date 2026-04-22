"""
Project Model.

Represents a registered local code repository tracked by Project Continuum.
Each project has a lifecycle: active → dormant → archived.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Project(Base):
    """
    A registered code project (local repository).

    Tracks metadata, lifecycle status, and dormancy configuration.
    Serves as the parent entity for snapshots, files, and tasks.
    """

    __tablename__ = "projects"

    # ── Primary Key ─────────────────────────────────────
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        doc="Unique project identifier",
    )

    # ── Core Fields ─────────────────────────────────────
    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        doc="Human-readable project name",
    )
    root_path: Mapped[str] = mapped_column(
        Text,
        unique=True,
        nullable=False,
        doc="Absolute filesystem path to the project root",
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default="active",
        nullable=False,
        index=True,
        doc="Lifecycle status: active | dormant | archived",
    )
    tech_stack: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        doc="Detected or user-specified technology stack",
    )
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        doc="Brief project description (auto-generated or manual)",
    )

    # ── Ignore Rules ────────────────────────────────────
    ignore_rules: Mapped[list | None] = mapped_column(
        JSONB,
        nullable=True,
        default=None,
        doc="User-defined ignore rules (JSONB array of {pattern, skip_snapshot, skip_graph, source})",
    )

    # ── Parser Configuration ────────────────────────────
    parser_config: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=None,
        doc="Dynamic parser heuristic configuration (entry_points, core_dirs, test_dirs, ignore_dirs)",
    )

    # ── Dormancy Configuration ──────────────────────────
    dormancy_threshold_days: Mapped[int] = mapped_column(
        Integer,
        default=14,
        nullable=False,
        doc="Days of inactivity before project is flagged dormant",
    )

    # ── Timestamps ──────────────────────────────────────
    last_active: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        doc="Last detected activity (file change or commit)",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # ── Relationships ───────────────────────────────────
    snapshots = relationship(
        "ProjectSnapshot",
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="ProjectSnapshot.created_at.desc()",
        lazy="selectin",
    )
    files = relationship(
        "ProjectFile",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="noload",  # Only load explicitly when needed
    )
    tasks = relationship(
        "ProjectTask",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="noload",
    )
    logs = relationship(
        "ProjectLog",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="noload",
        order_by="ProjectLog.created_at.desc()",
    )
    api_logs = relationship(
        "ApiRequestLog",
        back_populates="project",
        lazy="noload",
    )

    def __repr__(self) -> str:
        return f"<Project(name='{self.name}', status='{self.status}')>"
