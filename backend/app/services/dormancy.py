"""
Dormancy Detection Service.

Monitors all active projects and transitions them to 'dormant'
status when they haven't had any activity for longer than their
configured dormancy threshold.

Runs as a periodic background task alongside the File Watcher.
Each project has its own configurable threshold
(``dormancy_threshold_days``, default 14).
"""

import asyncio
from datetime import datetime, timezone, timedelta

from loguru import logger
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session_factory
from app.models.project import Project


class DormancyDetector:
    """
    Periodically checks active projects and marks dormant ones.

    A project is considered dormant when:
    ``now - project.last_active > project.dormancy_threshold_days``

    This service does NOT affect archived projects — only active
    ones can transition to dormant. Users can always manually
    override status via the API.

    Usage:
        detector = DormancyDetector()
        asyncio.create_task(detector.start())
    """

    # Check every 10 minutes (dormancy is measured in days, so
    # high-frequency polling is unnecessary)
    CHECK_INTERVAL_SECONDS: int = 600

    def __init__(self):
        self._running = False
        self._task: asyncio.Task | None = None

    # ── Lifecycle ───────────────────────────────────────

    async def start(self) -> None:
        """Start the periodic dormancy check."""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._check_loop())
        logger.info(
            f"DormancyDetector started "
            f"(check every {self.CHECK_INTERVAL_SECONDS}s)"
        )

    async def stop(self) -> None:
        """Gracefully stop the dormancy detector."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("DormancyDetector stopped")

    # ── Check Loop ──────────────────────────────────────

    async def _check_loop(self) -> None:
        """Periodically scan for dormant projects."""
        while self._running:
            try:
                await self._detect_dormant_projects()
            except Exception as e:
                logger.error(f"Dormancy check error: {e}")

            await asyncio.sleep(self.CHECK_INTERVAL_SECONDS)

    async def _detect_dormant_projects(self) -> None:
        """
        Check all active projects against their dormancy thresholds.

        Projects that exceed their threshold are transitioned to
        'dormant' status with a log entry.
        """
        now = datetime.now(timezone.utc)

        async with async_session_factory() as db:
            result = await db.execute(
                select(Project).where(Project.status == "active")
            )
            projects = result.scalars().all()

            transitioned = 0
            for project in projects:
                threshold = timedelta(days=project.dormancy_threshold_days)
                last_active = project.last_active

                # Handle timezone-naive timestamps
                if last_active.tzinfo is None:
                    last_active = last_active.replace(tzinfo=timezone.utc)

                if now - last_active > threshold:
                    project.status = "dormant"
                    project.updated_at = now
                    transitioned += 1
                    logger.info(
                        f"Project '{project.name}' marked dormant "
                        f"(inactive for {(now - last_active).days} days, "
                        f"threshold: {project.dormancy_threshold_days} days)"
                    )

            if transitioned > 0:
                await db.commit()
                logger.info(f"Transitioned {transitioned} project(s) to dormant")


# Singleton instance
dormancy_detector = DormancyDetector()
