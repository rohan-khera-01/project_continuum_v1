"""
Project Log Model.

Stores structured, per-project application logs in the database.
Each event has a level, source module, human-readable message, and
optional JSONB metadata for structured context (e.g. pipeline step output).

Similar to CloudWatch Log Events — queryable, filterable, persistent.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class ProjectLog(Base):
    """
    A structured log event scoped to a project.

    Written by the LogService whenever a significant action occurs:
    snapshot pipeline steps, project CRUD, file watcher events, etc.
    """

    __tablename__ = "project_logs"

    # ── Primary Key ─────────────────────────────────────
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    # ── Foreign Key (nullable for system-level events) ──
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        doc="Project this log belongs to (null = system-level event)",
    )

    # ── Log Fields ───────────────────────────────────────
    level: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="INFO",
        index=True,
        doc="Log level: DEBUG | INFO | WARNING | ERROR | CRITICAL",
    )
    source: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="system",
        index=True,
        doc="Source module/component: pipeline | watcher | api | dormancy | system",
    )
    message: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        doc="Human-readable log message",
    )
    log_metadata: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        doc="Optional structured metadata (step output, file paths, durations, etc.)",
    )

    # ── Timestamp ────────────────────────────────────────
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        doc="When this log event occurred",
    )

    # ── Relationships ─────────────────────────────────────
    project = relationship(
        "Project",
        back_populates="logs",
        lazy="noload",
    )

    # ── Composite Indexes ────────────────────────────────
    __table_args__ = (
        Index("ix_project_logs_project_created", "project_id", "created_at"),
        Index("ix_project_logs_level_created", "level", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<ProjectLog({self.level} | {self.source} | {self.message[:40]!r})>"
