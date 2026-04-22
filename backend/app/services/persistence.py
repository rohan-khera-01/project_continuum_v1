"""
Snapshot Persistence Service.

Deterministic database writer — NOT an LLM agent.
Receives structured output from the AI pipeline and writes it
to PostgreSQL using Pydantic validation and SQLAlchemy.

This is intentionally a plain Python service, not a LangChain agent,
because database writes must be deterministic and reliable.
"""

import uuid
from datetime import datetime, timezone

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import Project
from app.models.project_file import ProjectFile
from app.models.snapshot import ProjectSnapshot
from app.models.agent_flow_log import AgentFlowLog


async def create_snapshot_independent(project_id: uuid.UUID) -> uuid.UUID:
    """
    Create a skeleton snapshot in its own session and commit immediately.

    Unlike create_empty_snapshot() (which only flushes), this function
    commits the row so it survives a rollback of the main pipeline session.
    The error handler and save_file_summaries_independent() both rely on
    this committed snapshot_id.

    Returns the new snapshot's UUID.
    """
    from app.database import async_session_factory

    async with async_session_factory() as db:
        snapshot = ProjectSnapshot(
            project_id=project_id,
            status="pending",
            architecture_summary="Generation in progress...",
            file_tree={},
        )
        db.add(snapshot)
        await db.flush()
        snapshot_id = snapshot.id
        await db.commit()
        logger.debug(f"Snapshot created (independent): {snapshot_id}")
        return snapshot_id


async def save_file_summaries_independent(
    project_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    file_summaries: list[dict],
) -> None:
    """
    Save file summaries in an independent session and commit immediately.

    Called mid-pipeline (after LLM summarisation, before final explainer)
    so that summaries survive a later rollback of the main pipeline session.
    On subsequent runs, get_partial_snapshot_summaries() can retrieve these
    as a resume cache.

    snapshot_id must already be committed (use create_snapshot_independent).
    """
    from app.database import async_session_factory

    try:
        async with async_session_factory() as db:
            svc = PersistenceService(db)
            await svc._save_file_summaries(project_id, snapshot_id, file_summaries)
            await db.commit()
            logger.debug(
                f"File summaries saved independently: {len(file_summaries)} files "
                f"(snapshot {snapshot_id})"
            )
    except Exception as e:
        logger.error(f"Failed to save file summaries independently: {e}")


async def save_agent_flow_log_independent(
    project_id: uuid.UUID,
    agent_name: str,
    prompt_content: str,
    response_content: str,
    snapshot_id: uuid.UUID | None = None,
    file_path: str | None = None,
    prompt_parameters: dict | None = None,
    tokens_prompt: int | None = None,
    tokens_completion: int | None = None,
    processing_time_ms: float | None = None,
    action_chain: list | None = None,
    rationale: str | None = None,
    llm_provider: str | None = None,
    llm_model: str | None = None,
) -> None:
    """
    Persist an agent flow log in its own independent session.

    This commits immediately so the Agent Flow UI can see logs
    while the pipeline is still running (the main pipeline session
    only commits at the very end).

    NOTE: snapshot_id is intentionally set to NULL because the
    snapshot row only exists inside the pipeline's uncommitted
    transaction — the FK constraint would fail in this independent
    session.  The snapshot_id passed by callers is ignored here.
    """
    from app.database import async_session_factory

    try:
        async with async_session_factory() as db:
            log = AgentFlowLog(
                project_id=project_id,
                snapshot_id=None,  # FK would fail — snapshot not committed yet
                agent_name=agent_name,
                file_path=file_path,
                prompt_content=prompt_content,
                prompt_parameters=prompt_parameters,
                response_content=response_content,
                tokens_prompt=tokens_prompt,
                tokens_completion=tokens_completion,
                processing_time_ms=processing_time_ms,
                action_chain=action_chain,
                rationale=rationale,
                llm_provider=llm_provider,
                llm_model=llm_model,
            )
            db.add(log)
            await db.commit()
            logger.debug(f"Agent flow log saved: {agent_name} ({file_path or 'N/A'})")
    except Exception as e:
        logger.error(f"Failed to save agent flow log independently: {e}")


class PersistenceService:
    """
    Writes AI pipeline output to the database.

    Responsibilities:
    - Insert new project_snapshots
    - Upsert project_files (versioned per snapshot)
    - Update project timestamps
    - Log agent flow interactions
    - Log any write failures
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_empty_snapshot(self, project_id: uuid.UUID) -> ProjectSnapshot:
        """Create a skeleton snapshot to link files to during processing."""
        snapshot = ProjectSnapshot(
            project_id=project_id,
            status="pending",
            architecture_summary="Generation in progress...",
            file_tree={},
        )
        self.db.add(snapshot)
        await self.db.flush()
        return snapshot

    async def update_snapshot(
        self,
        snapshot_id: uuid.UUID,
        **kwargs
    ) -> None:
        """Update an existing snapshot with final results."""
        result = await self.db.execute(
            select(ProjectSnapshot).where(ProjectSnapshot.id == snapshot_id)
        )
        snapshot = result.scalar_one_or_none()
        if snapshot:
            for key, value in kwargs.items():
                if hasattr(snapshot, key):
                    setattr(snapshot, key, value)
            # Default to completed if we are updating with architecture_summary
            if "architecture_summary" in kwargs and snapshot.status == "pending":
                snapshot.status = "completed"
            await self.db.flush()

    async def fail_snapshot(self, snapshot_id: uuid.UUID, error_message: str) -> None:
        """Mark a snapshot as failed."""
        result = await self.db.execute(
            select(ProjectSnapshot).where(ProjectSnapshot.id == snapshot_id)
        )
        snapshot = result.scalar_one_or_none()
        if snapshot:
            snapshot.status = "failed"
            snapshot.error_message = error_message
            await self.db.flush()

    async def save_file_summaries_only(
        self,
        project_id: uuid.UUID,
        snapshot_id: uuid.UUID,
        file_summaries: list[dict],
    ) -> None:
        """Just save file summaries, flush to DB but don't commit yet."""
        await self._save_file_summaries(project_id, snapshot_id, file_summaries)
        await self.db.flush()

    async def save_agent_flow_log(
        self,
        project_id: uuid.UUID,
        agent_name: str,
        prompt_content: str,
        response_content: str,
        snapshot_id: uuid.UUID | None = None,
        file_path: str | None = None,
        prompt_parameters: dict | None = None,
        tokens_prompt: int | None = None,
        tokens_completion: int | None = None,
        processing_time_ms: float | None = None,
        action_chain: list | None = None,
        rationale: str | None = None,
    ) -> AgentFlowLog:
        """Persist a single LLM interaction trace."""
        log = AgentFlowLog(
            project_id=project_id,
            snapshot_id=snapshot_id,
            agent_name=agent_name,
            file_path=file_path,
            prompt_content=prompt_content,
            prompt_parameters=prompt_parameters,
            response_content=response_content,
            tokens_prompt=tokens_prompt,
            tokens_completion=tokens_completion,
            processing_time_ms=processing_time_ms,
            action_chain=action_chain,
            rationale=rationale,
        )
        self.db.add(log)
        await self.db.flush()
        return log

    async def save_snapshot(
        self,
        project_id: uuid.UUID,
        architecture_summary: str | None = None,
        file_tree: dict | None = None,
        dependency_list: dict | None = None,
        commit_summary: str | None = None,
        open_todos: list | None = None,
        known_issues: str | None = None,
        next_logical_step: str | None = None,
        file_summaries: list[dict] | None = None,
    ) -> ProjectSnapshot:
        """
        Save a complete snapshot to the database.

        Args:
            project_id: The project this snapshot belongs to.
            architecture_summary: High-level architecture overview.
            file_tree: Hierarchical file tree (JSON).
            dependency_list: Detected dependencies (JSON).
            commit_summary: Summary of recent commits.
            open_todos: List of detected TODOs (JSON array).
            known_issues: Known problems or warnings.
            next_logical_step: AI-suggested next action.
            file_summaries: Per-file summaries from the Context Generator.

        Returns:
            The created ProjectSnapshot ORM instance.
        """
        try:
            # 1. Create the snapshot record
            snapshot = ProjectSnapshot(
                project_id=project_id,
                architecture_summary=architecture_summary,
                file_tree=file_tree,
                dependency_list=dependency_list,
                commit_summary=commit_summary,
                open_todos=open_todos,
                known_issues=known_issues,
                next_logical_step=next_logical_step,
            )
            self.db.add(snapshot)
            await self.db.flush()  # Get the snapshot.id

            logger.info(
                f"Snapshot created: {snapshot.id} for project {project_id}"
            )

            # 2. Insert per-file summaries linked to this snapshot
            if file_summaries:
                await self._save_file_summaries(
                    project_id=project_id,
                    snapshot_id=snapshot.id,
                    file_summaries=file_summaries,
                )

            # 3. Update the project's last_active and updated_at
            await self._update_project_timestamps(project_id)

            logger.info(
                f"Snapshot {snapshot.id} persisted with "
                f"{len(file_summaries or [])} file summaries"
            )
            return snapshot

        except Exception as e:
            await self.db.rollback()
            logger.error(
                f"Failed to persist snapshot for project {project_id}: {e}"
            )
            raise

    async def _save_file_summaries(
        self,
        project_id: uuid.UUID,
        snapshot_id: uuid.UUID,
        file_summaries: list[dict],
    ) -> None:
        """
        Update or insert file summaries for a project.
        Links them to the latest snapshot.
        """
        for entry in file_summaries:
            raw_mtime = entry.get("last_modified")
            if isinstance(raw_mtime, str):
                raw_mtime = datetime.fromisoformat(raw_mtime)

            # Check if this file already exists for this project.
            # ORDER BY + LIMIT 1 guards against duplicate rows that can
            # accumulate when a previous pipeline run failed mid-write
            # (no unique constraint on project_id + file_path yet).
            result = await self.db.execute(
                select(ProjectFile)
                .where(
                    ProjectFile.project_id == project_id,
                    ProjectFile.file_path == entry["file_path"],
                )
                .order_by(ProjectFile.created_at.desc())
                .limit(1)
            )
            existing_file = result.scalar_one_or_none()

            if existing_file:
                # Update existing entry
                existing_file.snapshot_id = snapshot_id
                existing_file.summary = entry.get("summary")
                existing_file.last_modified = raw_mtime
                if "skeleton" in entry:
                    existing_file.skeleton = entry["skeleton"]
                if "importance_score" in entry:
                    existing_file.importance_score = entry["importance_score"]
                if "file_contexts" in entry:
                    existing_file.file_contexts = entry["file_contexts"]
                if "chunk_summaries" in entry:
                    existing_file.chunk_summaries = entry["chunk_summaries"]
                logger.debug(f"Updated file entry: {entry['file_path']}")
            else:
                # Create new entry
                file_record = ProjectFile(
                    project_id=project_id,
                    snapshot_id=snapshot_id,
                    file_path=entry["file_path"],
                    summary=entry.get("summary"),
                    last_modified=raw_mtime,
                    skeleton=entry.get("skeleton"),
                    importance_score=entry.get("importance_score"),
                    file_contexts=entry.get("file_contexts"),
                    chunk_summaries=entry.get("chunk_summaries"),
                )
                self.db.add(file_record)
                logger.debug(f"Created new file entry: {entry['file_path']}")

        await self.db.flush()

    async def _update_project_timestamps(
        self,
        project_id: uuid.UUID,
    ) -> None:
        """Update the project's last_active and updated_at."""
        result = await self.db.execute(
            select(Project).where(Project.id == project_id)
        )
        project = result.scalar_one_or_none()
        if project:
            now = datetime.now(timezone.utc)
            project.last_active = now
            project.updated_at = now

    async def get_cached_summaries(
        self,
        project_id: uuid.UUID,
    ) -> dict[str, dict]:
        """
        Load file summaries from the most recent *completed* snapshot.

        Returns a dict keyed by file_path for O(1) lookups during
        incremental processing:
            {
                "src/main.py": {
                    "summary": "...",
                    "last_modified": datetime(...)
                },
                ...
            }

        Only "completed" snapshots are used here. Summaries from failed
        runs are retrieved separately via get_partial_snapshot_summaries().
        """
        result = await self.db.execute(
            select(ProjectSnapshot.id)
            .where(
                ProjectSnapshot.project_id == project_id,
                ProjectSnapshot.status == "completed",
            )
            .order_by(ProjectSnapshot.created_at.desc())
            .limit(1)
        )
        latest_snapshot_id = result.scalar_one_or_none()

        if not latest_snapshot_id:
            return {}

        result = await self.db.execute(
            select(ProjectFile).where(
                ProjectFile.snapshot_id == latest_snapshot_id
            )
        )
        files = result.scalars().all()

        return {
            f.file_path: {
                "summary": f.summary,
                "last_modified": f.last_modified,
                "skeleton": f.skeleton,
                "importance_score": f.importance_score,
                "chunk_summaries": f.chunk_summaries,
            }
            for f in files
        }

    async def get_partial_snapshot_summaries(
        self,
        project_id: uuid.UUID,
    ) -> dict[str, dict]:
        """
        Load file summaries from the most recent *failed* snapshot.

        Used at pipeline start to resume from a prior partial run —
        files already summarised in the failed run are reused as cache,
        avoiding redundant LLM calls.

        Returns an empty dict if no failed snapshot with files exists.
        """
        result = await self.db.execute(
            select(ProjectSnapshot.id)
            .where(
                ProjectSnapshot.project_id == project_id,
                ProjectSnapshot.status == "failed",
            )
            .order_by(ProjectSnapshot.created_at.desc())
            .limit(1)
        )
        failed_snapshot_id = result.scalar_one_or_none()

        if not failed_snapshot_id:
            return {}

        result = await self.db.execute(
            select(ProjectFile).where(
                ProjectFile.snapshot_id == failed_snapshot_id
            )
        )
        files = result.scalars().all()

        return {
            f.file_path: {
                "summary": f.summary,
                "last_modified": f.last_modified,
                "skeleton": f.skeleton,
                "importance_score": f.importance_score,
                "chunk_summaries": f.chunk_summaries,
            }
            for f in files
            if f.summary
        }
