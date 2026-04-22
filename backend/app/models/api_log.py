"""
API Request Log Model.

Records every inbound HTTP request — method, path, status code,
response time, and optionally which project it relates to.

Acts as a lightweight APM (Application Performance Monitoring) layer,
giving full visibility into API usage and latency per project.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class ApiRequestLog(Base):
    """
    A recorded HTTP request processed by the FastAPI application.

    Written by RequestLoggingMiddleware on every request completion.
    project_id is extracted from the URL path when present.
    """

    __tablename__ = "api_request_logs"

    # ── Primary Key ─────────────────────────────────────
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    # ── Foreign Key (nullable — not all requests are project-scoped) ──
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        doc="Project extracted from URL path (null for non-project endpoints)",
    )

    # ── Request Fields ───────────────────────────────────
    method: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        doc="HTTP method: GET | POST | PUT | PATCH | DELETE",
    )
    path: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        doc="Request path (without query string)",
    )
    status_code: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        index=True,
        doc="HTTP response status code",
    )
    duration_ms: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        doc="Request processing time in milliseconds",
    )
    request_summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        doc="Optional brief summary of the request body",
    )
    response_summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        doc="Optional brief summary of the response",
    )
    client_ip: Mapped[str | None] = mapped_column(
        String(45),
        nullable=True,
        doc="Client IP address (IPv4/IPv6)",
    )
    user_agent: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        doc="User-Agent header from the client",
    )
    query_params: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        doc="URL query parameters as a JSON object",
    )
    request_body: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        doc="Request body for POST/PUT/PATCH requests (truncated to 2000 chars before parse)",
    )
    response_body: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        doc="Response body for error (4xx/5xx) responses (JSON only, max 2KB)",
    )

    # ── Timestamp ────────────────────────────────────────
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # ── Relationships ─────────────────────────────────────
    project = relationship(
        "Project",
        back_populates="api_logs",
        lazy="noload",
    )

    # ── Composite Indexes ────────────────────────────────
    __table_args__ = (
        Index("ix_api_logs_project_created", "project_id", "created_at"),
        Index("ix_api_logs_status_created", "status_code", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<ApiRequestLog({self.method} {self.path} → {self.status_code})>"
