"""
Pipeline Progress Store.

A lightweight in-memory store that tracks real-time progress for
running snapshot pipelines. The pipeline writes progress updates
here, and an SSE endpoint streams them to connected clients instantly.

Design:
- Pure in-memory (no DB writes for progress)
- Keyed by project_id string
- Each update pushes a JSON-serialisable event into one asyncio.Queue
  per subscribed SSE client — zero polling latency
- Step types drive icon/colour in the UI
"""

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Literal, TypedDict

# Step types — mapped to icons/colours on the frontend
StepType = Literal["init", "scan", "llm", "git", "combine", "db", "done", "error"]
EventType = Literal["progress", "booting"]


class ProgressEvent(TypedDict):
    """A single pipeline progress event (JSON-serialisable)."""
    project_id: str
    message: str
    step_type: StepType
    event_type: EventType
    meta: dict | None
    step: int           # monotonic counter
    timestamp: str      # ISO UTC
    is_running: bool
    is_done: bool
    error: str | None


class PipelineStatus(TypedDict):
    """Snapshot of a project's pipeline state (for REST fallback / initial state)."""
    project_id: str
    is_running: bool
    current_step: str
    step_type: StepType
    recent_steps: list[ProgressEvent]
    started_at: str | None
    finished_at: str | None
    error: str | None


MAX_STEPS = 20          # ring buffer size
_QUEUE_MAX = 256        # max queued events per SSE subscriber


class PipelineProgressStore:
    """
    Thread-safe in-memory pipeline progress tracker with SSE fanout.

    Singleton — one instance per server process, shared across all tasks.
    """

    def __init__(self) -> None:
        self._statuses: dict[str, PipelineStatus] = {}
        # project_id → list of asyncio.Queue (one per SSE subscriber)
        self._subscribers: dict[str, list[asyncio.Queue]] = {}
        self._step_counters: dict[str, int] = {}

    # ── Write API (called by pipeline) ──────────────────────────────────────

    def start(self, project_id: uuid.UUID) -> None:
        pid = str(project_id)
        self._step_counters[pid] = 0
        self._statuses[pid] = PipelineStatus(
            project_id=pid,
            is_running=True,
            current_step="Starting pipeline…",
            step_type="init",
            recent_steps=[],
            started_at=self._now(),
            finished_at=None,
            error=None,
        )
        self._push(pid, "Starting pipeline…", "init")

    def update(
        self,
        project_id: uuid.UUID,
        message: str,
        step_type: StepType = "init",
    ) -> None:
        pid = str(project_id)
        status = self._statuses.get(pid)
        if not status:
            return
        status["current_step"] = message
        status["step_type"] = step_type

        event = self._make_event(pid, message, step_type)
        steps = list(status["recent_steps"])
        steps.append(event)
        if len(steps) > MAX_STEPS:
            steps = steps[-MAX_STEPS:]
        status["recent_steps"] = steps

        self._push(pid, message, step_type)

    def broadcast(
        self,
        message: str,
        step_type: StepType = "llm",
        *,
        event_type: EventType = "progress",
        meta: dict | None = None,
    ) -> None:
        """Push one event to every active pipeline."""
        for pid, status in list(self._statuses.items()):
            if not status.get("is_running"):
                continue
            status["current_step"] = message
            status["step_type"] = step_type

            event = self._make_event(
                pid,
                message,
                step_type,
                event_type=event_type,
                meta=meta,
            )
            steps = list(status["recent_steps"])
            steps.append(event)
            if len(steps) > MAX_STEPS:
                steps = steps[-MAX_STEPS:]
            status["recent_steps"] = steps

            self._push(
                pid,
                message,
                step_type,
                event_type=event_type,
                meta=meta,
            )

    def finish(self, project_id: uuid.UUID) -> None:
        pid = str(project_id)
        status = self._statuses.get(pid)
        if not status:
            return
        status["is_running"] = False
        status["current_step"] = "Snapshot complete ✓"
        status["step_type"] = "done"
        status["finished_at"] = self._now()
        self._push(pid, "Snapshot complete ✓", "done", is_done=True)

    def fail(self, project_id: uuid.UUID, error: str) -> None:
        pid = str(project_id)
        status = self._statuses.get(pid)
        if not status:
            return
        status["is_running"] = False
        status["current_step"] = f"Pipeline failed: {error}"
        status["step_type"] = "error"
        status["error"] = error
        status["finished_at"] = self._now()
        self._push(pid, f"Pipeline failed: {error}", "error", error=error, is_done=True)

    # ── SSE Subscription API ─────────────────────────────────────────────────

    def subscribe(self, project_id: uuid.UUID) -> asyncio.Queue:
        """Register a new SSE subscriber. Returns a Queue to read events from."""
        pid = str(project_id)
        q: asyncio.Queue = asyncio.Queue(maxsize=_QUEUE_MAX)
        self._subscribers.setdefault(pid, []).append(q)

        # Replay current state as the first event so new subscribers aren't blank
        status = self._statuses.get(pid)
        if status:
            event = self._make_event(
                pid,
                status["current_step"],
                status.get("step_type", "init"),
                is_done=not status["is_running"],
                error=status.get("error"),
            )
            # Non-blocking put (queue is fresh)
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass
        return q

    def unsubscribe(self, project_id: uuid.UUID, q: asyncio.Queue) -> None:
        """Remove a subscriber queue."""
        pid = str(project_id)
        subs = self._subscribers.get(pid, [])
        try:
            subs.remove(q)
        except ValueError:
            pass

    # ── Read API (REST fallback) ─────────────────────────────────────────────

    def get(self, project_id: uuid.UUID) -> PipelineStatus | None:
        return self._statuses.get(str(project_id))

    def clear(self, project_id: uuid.UUID) -> None:
        pid = str(project_id)
        self._statuses.pop(pid, None)
        self._subscribers.pop(pid, None)
        self._step_counters.pop(pid, None)

    # ── Internals ────────────────────────────────────────────────────────────

    def _push(
        self,
        pid: str,
        message: str,
        step_type: StepType,
        *,
        is_done: bool = False,
        error: str | None = None,
        event_type: EventType = "progress",
        meta: dict | None = None,
    ) -> None:
        """Fanout event to all SSE subscribers for this project."""
        subs = self._subscribers.get(pid, [])
        if not subs:
            return
        event = self._make_event(
            pid,
            message,
            step_type,
            is_done=is_done,
            error=error,
            event_type=event_type,
            meta=meta,
        )
        dead: list[asyncio.Queue] = []
        for q in subs:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            try:
                subs.remove(q)
            except ValueError:
                pass

    def _make_event(
        self,
        pid: str,
        message: str,
        step_type: StepType,
        *,
        is_done: bool = False,
        error: str | None = None,
        event_type: EventType = "progress",
        meta: dict | None = None,
    ) -> ProgressEvent:
        self._step_counters[pid] = self._step_counters.get(pid, 0) + 1
        status = self._statuses.get(pid)
        return ProgressEvent(
            project_id=pid,
            message=message,
            step_type=step_type,
            event_type=event_type,
            meta=meta,
            step=self._step_counters[pid],
            timestamp=self._now(),
            is_running=bool(status and status["is_running"]),
            is_done=is_done,
            error=error,
        )

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()


# Singleton
progress_store = PipelineProgressStore()
