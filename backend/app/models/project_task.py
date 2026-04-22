"""
Project Task Model.

Placeholder for V1 — tracks task-based progress within a project.
Full task management features are planned for future versions.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class ProjectTask(Base):
    """
    A task or action item within a project.

    V1: Basic task tracking (description, status, priority).
    Future: AI-detected tasks, milestone linking, progress bars.
    """

    __tablename__ = "project_tasks"

    # ── Primary Key ─────────────────────────────────────
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    # ── Foreign Key ─────────────────────────────────────
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # ── Task Data ───────────────────────────────────────
    task_description: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        doc="What needs to be done",
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
        nullable=False,
        doc="Task status: pending | in_progress | done",
    )
    priority: Mapped[str] = mapped_column(
        String(10),
        default="medium",
        nullable=False,
        doc="Priority level: low | medium | high",
    )

    # ── Timestamp ───────────────────────────────────────
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # ── Relationships ───────────────────────────────────
    project = relationship(
        "Project",
        back_populates="tasks",
    )

    def __repr__(self) -> str:
        return f"<ProjectTask(status='{self.status}', priority='{self.priority}')>"
