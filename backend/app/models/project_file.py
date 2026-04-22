"""
Project File Model.

Represents an individual source file within a project, along with its
AI-generated summary. Each record is linked to a specific snapshot,
enabling versioned per-file context (time-travel through summaries).

This table also serves as the persistent cache for incremental processing —
unchanged files reuse their existing summary instead of re-querying the LLM.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class ProjectFile(Base):
    """
    A source file tracked within a project, with its AI summary.

    Linked to both a project (ownership) and a snapshot (version).
    The `last_modified` timestamp enables incremental cache invalidation:
    if a file hasn't changed, its summary is reused from the previous snapshot.
    """

    __tablename__ = "project_files"

    # ── Primary Key ─────────────────────────────────────
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    # ── Foreign Keys ────────────────────────────────────
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        doc="Parent project this file belongs to",
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("project_snapshots.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        doc="Snapshot this file summary is associated with (versioning)",
    )

    # ── File Data ───────────────────────────────────────
    file_path: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        doc="Relative path to the file from the project root",
    )
    summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        doc="AI-generated summary: purpose, links, pending work",
    )

    # ── Structural Extraction Data ────────────────────────
    skeleton: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        doc="AST/structural skeleton: classes, functions, imports (JSON)",
    )
    file_contexts: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        doc="Per-file LLM-generated context (temp storage for Layer 2→3 handoff)",
    )
    chunk_summaries: Mapped[list | None] = mapped_column(
        JSONB,
        nullable=True,
        doc="Per-chunk summaries for large files: [{chunk_id, start_line, end_line, summary}]",
    )
    importance_score: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        default=0,
        doc="Importance score 0-100: entry points=100, core=60, tests=20, etc.",
    )
    token_budget: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        default=0,
        doc="Token budget allocated for summarizing this file based on importance score.",
    )

    # ── Cache Metadata ────────────────────────────────────
    last_modified: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        doc="File's last modification time — used for cache invalidation",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # ── Relationships ───────────────────────────────────
    project = relationship(
        "Project",
        back_populates="files",
    )
    snapshot = relationship(
        "ProjectSnapshot",
        back_populates="files",
    )

    def __repr__(self) -> str:
        return f"<ProjectFile(path='{self.file_path}', project_id='{self.project_id}')>"
