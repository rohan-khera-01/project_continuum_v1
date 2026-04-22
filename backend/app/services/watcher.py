"""
File Watcher + Git Ref Polling Service.

Monitors registered projects for git activity by polling
``.git/refs/heads/`` for changes. When a new commit is detected,
the snapshot is debounced (5-min cooldown) and then the AI
pipeline is triggered automatically.

This is a non-invasive approach — no git hooks, no filesystem
watchers on individual files. Just lightweight polling of the
git ref files which change on every commit/push.

The watcher runs as a background asyncio task within the FastAPI
application lifespan.
"""

import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import async_session_factory
from app.models.project import Project


class FileWatcher:
    """
    Background service that polls git refs for registered projects
    and triggers snapshot pipelines on commit detection.

    Architecture:
    - Polls every 30 seconds for git ref changes
    - Debounces commits (configurable, default 5 minutes)
    - Triggers SnapshotPipeline asynchronously via a queue
    - Tracks per-project state (last known ref, last trigger time)

    Usage:
        watcher = FileWatcher()
        asyncio.create_task(watcher.start())  # In lifespan startup
        await watcher.stop()                   # In lifespan shutdown
    """

    POLL_INTERVAL_SECONDS: int = 30

    def __init__(self):
        self._running = False
        self._task: asyncio.Task | None = None
        # Per-project state: {project_id: {"last_ref": str, "last_trigger": datetime}}
        self._project_state: dict[str, dict] = {}
        # Queue for snapshot requests (processed by the pipeline worker)
        self._snapshot_queue: asyncio.Queue = asyncio.Queue()

    # ── Lifecycle ───────────────────────────────────────

    async def start(self) -> None:
        """Start the watcher and pipeline worker as background tasks."""
        if self._running:
            logger.warning("FileWatcher already running")
            return

        self._running = True
        logger.info(
            f"FileWatcher starting "
            f"(poll={self.POLL_INTERVAL_SECONDS}s, "
            f"debounce={settings.commit_debounce_seconds}s)"
        )
        self._task = asyncio.create_task(self._poll_loop())
        asyncio.create_task(self._pipeline_worker())

    async def stop(self) -> None:
        """Gracefully stop the watcher."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("FileWatcher stopped")

    @property
    def is_running(self) -> bool:
        """Whether the watcher is actively polling."""
        return self._running

    # ── Polling Loop ────────────────────────────────────

    async def _poll_loop(self) -> None:
        """
        Main polling loop. Checks all registered projects
        for git ref changes at the configured interval.
        """
        while self._running:
            try:
                await self._check_all_projects()
            except Exception as e:
                logger.error(f"Poll loop error: {e}")

            await asyncio.sleep(self.POLL_INTERVAL_SECONDS)

    async def _check_all_projects(self) -> None:
        """Load all active projects and check their git refs."""
        async with async_session_factory() as db:
            result = await db.execute(
                select(Project).where(Project.status == "active")
            )
            projects = result.scalars().all()

        for project in projects:
            self._check_project_refs(project)

    def _check_project_refs(self, project: Project) -> None:
        """
        Check if a project's git refs have changed since last poll.

        Reads the main branch ref file (HEAD target) and compares
        against the last known value.
        """
        project_id = str(project.id)
        root_path = Path(project.root_path)
        git_dir = root_path / ".git"

        if not git_dir.is_dir():
            return  # Not a git repo, skip silently

        # Read the current HEAD commit hash
        current_ref = self._read_head_ref(git_dir)
        if not current_ref:
            return

        # Compare with last known ref
        state = self._project_state.get(project_id, {})
        last_ref = state.get("last_ref")

        if current_ref != last_ref:
            # Ref changed — new commit detected
            logger.info(
                f"New commit detected for '{project.name}': "
                f"{last_ref[:8] if last_ref else 'initial'} → {current_ref[:8]}"
            )

            # Check debounce — don't trigger too frequently
            now = datetime.now(timezone.utc)
            last_trigger = state.get("last_trigger")

            if last_trigger:
                elapsed = (now - last_trigger).total_seconds()
                if elapsed < settings.commit_debounce_seconds:
                    logger.debug(
                        f"Debouncing '{project.name}' "
                        f"({elapsed:.0f}s < {settings.commit_debounce_seconds}s)"
                    )
                    # Update ref but don't trigger yet
                    self._project_state[project_id] = {
                        "last_ref": current_ref,
                        "last_trigger": last_trigger,
                    }
                    return

            # Queue a snapshot
            self._project_state[project_id] = {
                "last_ref": current_ref,
                "last_trigger": now,
            }
            self._snapshot_queue.put_nowait({
                "project_id": project.id,
                "project_root": project.root_path,
                "project_name": project.name,
            })
            logger.info(f"Snapshot queued for '{project.name}'")

        elif not last_ref:
            # First poll — record the current ref without triggering
            self._project_state[project_id] = {
                "last_ref": current_ref,
                "last_trigger": None,
            }

    @staticmethod
    def _read_head_ref(git_dir: Path) -> str | None:
        """
        Read the current HEAD commit hash from .git/HEAD.

        Handles both direct refs and symbolic refs (most common).
        """
        try:
            head_path = git_dir / "HEAD"
            head_content = head_path.read_text(encoding="utf-8").strip()

            if head_content.startswith("ref:"):
                # Symbolic ref — resolve it
                ref_path = git_dir / head_content[5:].strip()
                if ref_path.exists():
                    return ref_path.read_text(encoding="utf-8").strip()
                return None
            else:
                # Detached HEAD — direct commit hash
                return head_content

        except Exception:
            return None

    # ── Pipeline Worker ─────────────────────────────────

    async def _pipeline_worker(self) -> None:
        """
        Background worker that processes queued snapshot requests.

        Runs the full AI pipeline for each request. Failures are
        logged but do not crash the worker.
        """
        from app.agents.pipeline import SnapshotPipeline

        while self._running:
            try:
                # Wait for a snapshot request (with timeout to check _running)
                try:
                    request = await asyncio.wait_for(
                        self._snapshot_queue.get(), timeout=5.0
                    )
                except asyncio.TimeoutError:
                    continue

                logger.info(
                    f"Pipeline worker processing: {request['project_name']}"
                )

                async with async_session_factory() as db:
                    pipeline = SnapshotPipeline(db)
                    await pipeline.run(
                        project_id=request["project_id"],
                        project_root=request["project_root"],
                    )

                logger.info(
                    f"Pipeline worker done: {request['project_name']}"
                )

            except Exception as e:
                logger.error(f"Pipeline worker error: {e}")
                # Don't crash — continue processing queue


# Singleton instance — shared across the application
watcher = FileWatcher()
