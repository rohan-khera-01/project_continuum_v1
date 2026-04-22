"""
Log Service.

Provides a thin async helper for writing structured ProjectLog entries
to the database while simultaneously mirroring to loguru (file + stderr).

Usage:
    from app.services.log_service import log_service

    # In any async context with a DB session:
    await log_service.info(db, project_id, "pipeline", "Snapshot step started")
    await log_service.error(db, project_id, "api", "Trigger failed", {"error": str(e)})
"""

import uuid
import asyncio
from typing import Any

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project_log import ProjectLog


class LogService:
    """
    Async structured logging service.

    Uses an internal queue for reliable, non-blocking log persistence.
    """

    def __init__(self):
        self._queue = asyncio.Queue()
        self._worker_task = None

    def start_worker(self):
        """Start the background worker to process logs."""
        if self._worker_task is None:
            self._worker_task = asyncio.create_task(self._process_logs())
            logger.info("LogService: background worker started")

    async def stop_worker(self):
        """Stop the background worker."""
        if self._worker_task:
            # Add a sentinel to stop the worker
            await self._queue.put(None)
            await self._worker_task
            self._worker_task = None
            logger.info("LogService: background worker stopped")

    async def delete_old_logs(self, days: int = 30):
        """Delete logs older than the specified number of days."""
        from app.database import async_session_factory
        from datetime import datetime, timedelta, timezone
        from sqlalchemy import delete
        
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        try:
            async with async_session_factory() as db:
                # Delete project logs
                await db.execute(delete(ProjectLog).where(ProjectLog.created_at < cutoff))
                
                # Delete agent flow logs
                from app.models.agent_flow_log import AgentFlowLog
                await db.execute(delete(AgentFlowLog).where(AgentFlowLog.created_at < cutoff))
                
                # Delete api request logs
                from app.models.api_log import ApiRequestLog
                await db.execute(delete(ApiRequestLog).where(ApiRequestLog.created_at < cutoff))
                
                await db.commit()
                logger.info(f"LogService: deleted logs older than {days} days")
        except Exception as e:
            logger.error(f"LogService: failed to delete old logs: {e}")

    async def _process_logs(self):
        """Background worker that persists logs to the database."""
        from app.database import async_session_factory
        
        # Periodic cleanup: run once on start and then every 24h
        last_cleanup = 0
        
        while True:
            # Check if we should run cleanup
            now = asyncio.get_event_loop().time()
            if now - last_cleanup > 86400: # 24 hours
                await self.delete_old_logs(30)
                last_cleanup = now
                
            try:
                # Wait for next log entry with timeout for periodic cleanup
                try:
                    entry_data = await asyncio.wait_for(self._queue.get(), timeout=3600)
                except asyncio.TimeoutError:
                    continue # Go back to loop to check for cleanup

                if entry_data is None: # Sentinel
                    break
                
                from app.services.anonymizer import anonymize_text, anonymize_metadata
                
                try:
                    # GDPR Anonymization before persistence
                    message = anonymize_text(entry_data["message"])
                    metadata = anonymize_metadata(entry_data["metadata"]) if entry_data["metadata"] else None

                    async with async_session_factory() as db:
                        entry = ProjectLog(
                            project_id=entry_data["project_id"],
                            level=entry_data["level"],
                            source=entry_data["source"],
                            message=message,
                            log_metadata=metadata,
                        )
                        db.add(entry)
                        await db.commit()
                except Exception as e:
                    logger.error(f"LogService: failed to persist log: {e}")
                finally:
                    self._queue.task_done()
            except Exception as e:
                logger.error(f"LogService worker error: {e}")
                await asyncio.sleep(1) # Backoff

    # ── Core logger ─────────────────────────────────────

    async def log(
        self,
        db: AsyncSession | None,
        project_id: uuid.UUID | str | None,
        level: str,
        source: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """
        Queue a log event for persistence and mirror to loguru.
        """
        if isinstance(project_id, str) and project_id:
            try:
                project_id = uuid.UUID(project_id)
            except ValueError:
                project_id = None

        level = level.upper()
        
        # Mirror to loguru immediately
        _log_fn = {
            "DEBUG": logger.debug,
            "INFO": logger.info,
            "WARNING": logger.warning,
            "ERROR": logger.error,
            "CRITICAL": logger.critical,
        }.get(level, logger.info)

        _log_fn(f"[{source}] {message}" + (f" | meta={metadata}" if metadata else ""))

        # Queue for DB persistence
        await self._queue.put({
            "project_id": project_id,
            "level": level,
            "source": source,
            "message": message,
            "metadata": metadata,
        })

    # ── Convenience shortcuts ────────────────────────────

    async def debug(
        self,
        db: AsyncSession | None,
        project_id: uuid.UUID | str | None,
        source: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        return await self.log(db, project_id, "DEBUG", source, message, metadata)

    async def info(
        self,
        db: AsyncSession | None,
        project_id: uuid.UUID | str | None,
        source: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        return await self.log(db, project_id, "INFO", source, message, metadata)

    async def warning(
        self,
        db: AsyncSession | None,
        project_id: uuid.UUID | str | None,
        source: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        return await self.log(db, project_id, "WARNING", source, message, metadata)

    async def error(
        self,
        db: AsyncSession | None,
        project_id: uuid.UUID | str | None,
        source: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        return await self.log(db, project_id, "ERROR", source, message, metadata)

    async def critical(
        self,
        db: AsyncSession | None,
        project_id: uuid.UUID | str | None,
        source: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        return await self.log(db, project_id, "CRITICAL", source, message, metadata)


# ── Module-level singleton ────────────────────────────────
log_service = LogService()
