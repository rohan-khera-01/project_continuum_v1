"""
Agent Flow Log Model.

Captures detailed traces of LLM agent interactions, including prompts,
responses, token usage, and internal reasoning.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func, Float, Integer
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class AgentFlowLog(Base):
    """
    Trace of a single LLM interaction within an agent pipeline.
    """

    __tablename__ = "agent_flow_logs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("project_snapshots.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    agent_name: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
        doc="Name of the agent (e.g., ContextGenerator, CommitAnalyzer)",
    )

    # ── Provider / Model Used ────────────────────────────
    llm_provider: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
        index=True,
        doc="Provider that handled this call (groq, gemini, ollama, …)",
    )
    llm_model: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        doc="Exact model ID (e.g. llama-3.3-70b-versatile, qwen2.5-coder:3b)",
    )

    # ── Interaction Details ─────────────────────────────
    file_path: Mapped[str | None] = mapped_column(
        String(1024),
        nullable=True,
        doc="File path triggering this request (if applicable)",
    )

    prompt_content: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        doc="Full prompt sent to the LLM",
    )

    prompt_parameters: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        doc="Input variables/parameters used to format the prompt",
    )

    response_content: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        doc="Full response received from the LLM",
    )

    # ── Performance & Metadata ──────────────────────────
    tokens_prompt: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    tokens_completion: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    processing_time_ms: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    action_chain: Mapped[list | None] = mapped_column(
        JSONB,
        nullable=True,
        doc="Sequence of internal decisions or tool calls",
    )

    rationale: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        doc="AI's stated reason for this specific output",
    )

    # ── Timestamp ────────────────────────────────────────
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        doc="Exact timestamp of LLM interaction",
    )

    # ── Relationships ─────────────────────────────────────
    project = relationship("Project", lazy="noload")
    snapshot = relationship("ProjectSnapshot", lazy="noload")

    __table_args__ = (
        Index("ix_agent_flow_project_created", "project_id", "created_at"),
        Index("ix_agent_flow_agent_created", "agent_name", "created_at"),
        Index("ix_agent_flow_snapshot_created", "snapshot_id", "created_at"),
        Index("ix_agent_flow_file_created", "file_path", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<AgentFlowLog({self.agent_name} | {self.created_at})>"
