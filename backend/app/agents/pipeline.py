"""
Agent Pipeline Orchestrator.

Coordinates the enhanced AI snapshot pipeline:

    FileParser → ImportGraphBuilder → [ContextGen ‖ CommitAnalyzer]
                                            ↓
                                   ContextCombiner → ProjectExplainer
                                            ↓
                                    Persistence (DB write)

Key improvements over V0:
- ImportGraphBuilder runs deterministically before LLM agents
- ContextGenerator and CommitAnalyzer run in parallel
- Graph data feeds into prompts, grouping, and token budgets
- Skeleton + importance data saved per file

Progress is streamed to SSE subscribers via PipelineProgressStore at every step.
"""

import asyncio
import uuid
import time
from datetime import datetime, timezone

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.file_parser import SmartFileParser
from app.agents.context_generator import ContextGenerator
from app.agents.commit_analyzer import CommitAnalyzer
from app.agents.context_combiner import ContextCombiner
from app.agents.project_explainer import ProjectExplainer
from app.agents.file_tree_agent import FileTreeAgent
from app.agents.import_graph_builder import ImportGraphBuilder, boost_importance_from_graph
from app.services.persistence import (
    PersistenceService,
    create_snapshot_independent,
    save_file_summaries_independent,
)
from app.services.progress import progress_store
from app.services.log_service import log_service
from app.models.snapshot import ProjectSnapshot


class SnapshotPipeline:
    """
    Orchestrates the full AI snapshot pipeline.

    Usage:
        async with get_db_session() as db:
            pipeline = SnapshotPipeline(db)
            snapshot = await pipeline.run(project_id, project_root)
    """

    def __init__(self, db: AsyncSession):
        self.db = db
        self.persistence = PersistenceService(db)

    # ── Public API ────────────────────────────────────────

    async def run(
        self,
        project_id: uuid.UUID,
        project_root: str,
    ) -> ProjectSnapshot:
        logger.info(f"═══ Pipeline START for project {project_id} ═══")
        logger.info(f"    Root: {project_root}")
        start_time = time.perf_counter()

        progress_store.start(project_id)

        snapshot_id: uuid.UUID | None = None
        try:
            snapshot, snapshot_id = await self._execute(project_id, project_root)

            # Final commit: persist duration_ms on the snapshot row
            duration_ms = (time.perf_counter() - start_time) * 1000
            snapshot.duration_ms = duration_ms
            await self.db.commit()

            progress_store.finish(project_id)
            return snapshot
        except Exception as e:
            await self.db.rollback()
            logger.exception(f"Pipeline failed for {project_id}: {e}")

            # The snapshot was created by create_snapshot_independent() and is
            # always committed — mark it failed in a fresh session.
            from app.database import async_session_factory
            async with async_session_factory() as fail_db:
                fail_persistence = PersistenceService(fail_db)
                if snapshot_id is not None:
                    await fail_persistence.fail_snapshot(snapshot_id, str(e))
                else:
                    # create_snapshot_independent failed — try to find any pending snapshot
                    result = await fail_db.execute(
                        select(ProjectSnapshot)
                        .where(
                            ProjectSnapshot.project_id == project_id,
                            ProjectSnapshot.status == "pending",
                        )
                        .order_by(ProjectSnapshot.created_at.desc())
                        .limit(1)
                    )
                    pending = result.scalar_one_or_none()
                    if pending:
                        await fail_persistence.fail_snapshot(pending.id, str(e))
                await fail_db.commit()

            progress_store.fail(project_id, str(e)[:180])
            raise

    async def _execute(
        self,
        project_id: uuid.UUID,
        project_root: str,
    ) -> tuple[ProjectSnapshot, uuid.UUID]:

        timings: dict[str, float] = {}  # step_name -> elapsed_ms
        llm_call_count = 0
        cache_hit_count = 0

        # ── Step 1: Create Skeleton Snapshot ──────────────
        # Committed immediately in its own session so the snapshot_id is
        # always valid — survives any later rollback of self.db.
        step_start = time.perf_counter()
        progress_store.update(project_id, "Initializing snapshot record…", "init")
        snapshot_id = await create_snapshot_independent(project_id)
        timings["init"] = (time.perf_counter() - step_start) * 1000
        logger.info(f"Step 1/7: Skeleton snapshot created: {snapshot_id} ({timings['init']:.0f}ms)")

        # ── Step 1.5: Load Hot Cache ──────────────────────
        # Merge completed-snapshot cache with any summaries saved during a
        # prior failed run (partial summaries survive pipeline rollback).
        step_start = time.perf_counter()
        progress_store.update(project_id, "Loading cached file summaries…", "init")
        logger.info("Step 1.5/7: Loading cached summaries…")
        completed_summaries = await self.persistence.get_cached_summaries(project_id)
        partial_summaries = await self.persistence.get_partial_snapshot_summaries(project_id)
        # Merge: completed (fully validated) takes priority over partial
        cached_summaries = {**partial_summaries, **completed_summaries}
        timings["cache_load"] = (time.perf_counter() - step_start) * 1000
        logger.info(
            f"  → {len(cached_summaries)} cached file summaries loaded "
            f"({len(completed_summaries)} completed + {len(partial_summaries)} partial, "
            f"{timings['cache_load']:.0f}ms)"
        )
        await log_service.debug(
            self.db, project_id, "pipeline",
            f"Step 1/7 — Loaded {len(cached_summaries)} cached file summaries "
            f"({len(partial_summaries)} from prior failed run)",
        )

        # ── Step 2: Smart File Parser + Structural Extraction ─
        step_start = time.perf_counter()
        progress_store.update(project_id, "Scanning & parsing project files…", "scan")
        logger.info("Step 2/7: Parsing project files + structural extraction…")

        # Fetch user ignore rules from the project record
        from app.models.project import Project as ProjectModel
        proj_result = await self.db.execute(
            select(ProjectModel).where(ProjectModel.id == project_id)
        )
        proj_obj = proj_result.scalar_one_or_none()
        user_ignore_rules = (proj_obj.ignore_rules or []) if proj_obj else []

        parser = SmartFileParser(
            project_root=project_root,
            cached_summaries=cached_summaries,
            user_ignore_rules=user_ignore_rules,
            parser_config=proj_obj.parser_config if proj_obj else None,
        )
        parse_result = parser.parse()
        timings["file_parser"] = (time.perf_counter() - step_start) * 1000
        to_process = parse_result["files_to_process"]
        cached_count = parse_result["files_cached"]

        progress_store.update(
            project_id,
            f"Found {parse_result['total_files_found']} files "
            f"— {to_process} changed, {cached_count} cached",
            "scan",
        )
        logger.info(
            f"  → {parse_result['total_files_found']} files found, "
            f"{to_process} need processing"
        )
        await log_service.info(
            self.db, project_id, "pipeline",
            f"Step 2/7 — Scanned project: {parse_result['total_files_found']} files found",
            {
                "total_files": parse_result["total_files_found"],
                "files_to_process": to_process,
                "files_cached": cached_count,
            },
        )

        # Log per-file details (what was found, sizes, entry points)
        file_details = []
        for f in parse_result["files"]:
            detail = {
                "path": f["file_path"],
                "size": f["size_bytes"],
                "importance": f["importance_score"],
                "status": "changed" if f["is_changed"] else ("cached" if f["file_path"] in cached_summaries else "skipped"),
            }
            if f["is_entry_point"]:
                detail["entry_point"] = True
            if f["skeleton"]:
                skel = f["skeleton"]
                funcs = len(skel.get("functions", []))
                classes = len(skel.get("classes", []))
                if funcs or classes:
                    detail["structure"] = f"{classes} classes, {funcs} functions"
            file_details.append(detail)

        await log_service.info(
            self.db, project_id, "pipeline",
            f"Files discovered: {len(file_details)} source files",
            {"files": file_details},
        )

        # ── Step 3: Import Graph Builder (deterministic) ────
        step_start = time.perf_counter()
        progress_store.update(project_id, "Building import dependency graph…", "scan")
        logger.info("Step 3/7: Building import graph…")
        graph_builder = ImportGraphBuilder(
            files=parse_result["files"],
            project_root=project_root,
        )
        graph_result = graph_builder.build()

        # Boost importance scores from graph connectivity
        boost_importance_from_graph(parse_result["files"], graph_result)
        # Re-sort files by boosted importance
        parse_result["files"].sort(key=lambda f: f["importance_score"], reverse=True)

        timings["import_graph"] = (time.perf_counter() - step_start) * 1000
        logger.info(
            f"  → {graph_result['total_nodes']} nodes, {graph_result['total_edges']} edges "
            f"({timings['import_graph']:.0f}ms)"
        )
        # Build edge list and entry points for detailed logging
        edge_list = []
        for e in graph_result.get("edges", [])[:20]:  # cap at 20 for log size
            src = e.get('source') or e.get('from', '?')
            tgt = e.get('target') or e.get('to', '?')
            edge_list.append(f"{src} → {tgt}")
        await log_service.info(
            self.db, project_id, "pipeline",
            f"Step 3/7 — Import graph: {graph_result['total_nodes']} nodes, {graph_result['total_edges']} edges",
            {
                "nodes": graph_result["total_nodes"],
                "edges": graph_result["total_edges"],
                "entry_points": graph_result["entry_points"],
                "connections": edge_list if edge_list else "no cross-file imports detected",
            },
        )

        # ── Step 4: Context Generator ‖ Commit Analyzer (parallel) ─
        step_start = time.perf_counter()
        progress_store.update(
            project_id,
            f"LLM summarisation + git analysis ({to_process} files)…",
            "llm",
        )
        logger.info("Step 4/7: ContextGenerator + CommitAnalyzer (parallel)…")

        context_gen = _TrackedContextGenerator(
            cached_summaries=cached_summaries,
            project_id=project_id,
            persistence=self.persistence,
            snapshot_id=snapshot_id,
            graph_nodes=graph_result["nodes"],
        )

        commit_analyzer = CommitAnalyzer(
            project_root=project_root,
            persistence=self.persistence,
            project_id=project_id,
            snapshot_id=snapshot_id,
        )

        # Run both in parallel
        context_task = asyncio.create_task(context_gen.generate(parse_result["files"]))
        commit_task = asyncio.create_task(commit_analyzer.analyze())

        context_result, commit_result = await asyncio.gather(
            context_task, commit_task,
        )

        timings["context_gen_and_commit"] = (time.perf_counter() - step_start) * 1000
        llm_call_count += context_result["files_summarized_by_llm"]
        cache_hit_count += context_result["files_reused_from_cache"]
        if commit_result["is_git_repo"]:
            llm_call_count += 1

        logger.info(
            f"  → Context: {context_result['files_summarized_by_llm']} by LLM, "
            f"{context_result['files_reused_from_cache']} from cache"
        )
        logger.info(
            f"  → Commits: {commit_result['total_commits_analyzed']} analysed "
            f"({timings['context_gen_and_commit']:.0f}ms total)"
        )
        # Build per-file summary details
        summary_details = []
        for s in context_result["summaries"]:
            entry = {"path": s["file_path"], "source": s["source"]}
            if s["source"] == "llm":
                entry["summary_preview"] = s["summary"][:120]
            summary_details.append(entry)

        await log_service.info(
            self.db, project_id, "pipeline",
            f"Step 4/7 — LLM summarisation: {context_result['files_summarized_by_llm']} files processed",
            {
                "files_by_llm": context_result["files_summarized_by_llm"],
                "files_from_cache": context_result["files_reused_from_cache"],
                "files_skipped": context_result["files_skipped"],
                "duration_ms": round(timings["context_gen_and_commit"]),
                "summaries": summary_details,
            },
        )
        if commit_result["is_git_repo"]:
            await log_service.info(
                self.db, project_id, "pipeline",
                f"Git analysis: {commit_result['total_commits_analyzed']} commits analysed",
                {
                    "commits_analyzed": commit_result["total_commits_analyzed"],
                    "summary_preview": commit_result["summary"][:200],
                },
            )

        # ── Dynamic DB Update: Save summaries + skeletons early ─
        # Uses an independent session so these writes survive any later
        # pipeline error + rollback.  The snapshot_id is already committed
        # (created by create_snapshot_independent in Step 1), so the FK is valid.
        if context_result["summaries"]:
            logger.info("Dynamic DB Update: Saving file summaries + skeletons (independent)…")
            file_data_map = {
                f["file_path"]: f for f in parse_result["files"]
            }
            file_summaries_for_db = []
            for s in context_result["summaries"]:
                if s["summary"] and not s["summary"].startswith("Skipped:"):
                    parsed = file_data_map.get(s["file_path"])
                    entry = {
                        "file_path": s["file_path"],
                        "summary": s["summary"],
                        "last_modified": s.get("last_modified"),
                    }
                    if s.get("chunk_summaries"):
                        entry["chunk_summaries"] = s["chunk_summaries"]
                    if parsed:
                        skeleton = parsed.get("skeleton")
                        if skeleton:
                            entry["skeleton"] = dict(skeleton)
                        entry["importance_score"] = parsed.get("importance_score", 0)
                    file_summaries_for_db.append(entry)

            await save_file_summaries_independent(
                project_id=project_id,
                snapshot_id=snapshot_id,
                file_summaries=file_summaries_for_db,
            )
            logger.info(f"  → {len(file_summaries_for_db)} files saved independently")

        # ── Step 5: File Tree Agent (LLM dependency mapping) ─
        step_start = time.perf_counter()
        progress_store.update(project_id, "Mapping file dependencies (LLM)…", "scan")
        logger.info("Step 5/7: File Tree Agent…")
        tree_agent = FileTreeAgent(
            file_summaries=context_result["summaries"],
            persistence=self.persistence,
            project_id=project_id,
            snapshot_id=snapshot_id,
        )
        tree_result = await tree_agent.analyze()
        timings["file_tree"] = (time.perf_counter() - step_start) * 1000
        llm_call_count += 1
        logger.info(f"  → {len(tree_result['connected_tree'])} connections identified ({timings['file_tree']:.0f}ms)")
        # Log dependency connections
        dep_preview = {}
        for fpath, deps in list(tree_result["connected_tree"].items())[:10]:
            short = fpath.replace("\\", "/").split("/")[-1]
            if isinstance(deps, list):
                dep_preview[short] = deps[:5]
            elif isinstance(deps, dict):
                dep_preview[short] = list(deps.keys())[:5]
            else:
                dep_preview[short] = [str(deps)]
        await log_service.info(
            self.db, project_id, "pipeline",
            f"Step 5/7 — File dependencies: {len(tree_result['connected_tree'])} files mapped",
            {
                "connections_found": len(tree_result["connected_tree"]),
                "dependency_preview": dep_preview,
                "duration_ms": round(timings["file_tree"]),
            },
        )

        # ── Step 6: Context Combiner (graph-aware) ─────────
        step_start = time.perf_counter()
        progress_store.update(project_id, "Combining context (graph-aware)…", "combine")
        logger.info("Step 6/7: Combining context (graph-aware)…")
        combiner = ContextCombiner(
            file_summaries=context_result["summaries"],
            commit_summary=commit_result["summary"],
            graph_nodes=graph_result["nodes"],
        )
        combined_result = await combiner.combine()
        progress_store.update(
            project_id,
            f"Context combined across {combined_result['total_directories']} groups",
            "combine",
        )
        timings["context_combiner"] = (time.perf_counter() - step_start) * 1000
        logger.info(f"  → {combined_result['total_directories']} groups ({timings['context_combiner']:.0f}ms)")
        await log_service.info(
            self.db, project_id, "pipeline",
            f"Step 6/7 — Context combined across {combined_result['total_directories']} groups",
            {
                "groups": combined_result["total_directories"],
                "context_length": len(combined_result["combined_context"]),
                "duration_ms": round(timings["context_combiner"]),
            },
        )

        # ── Step 7: Project Explainer ─────────────────────
        step_start = time.perf_counter()
        progress_store.update(
            project_id,
            "Generating architecture summary & next steps…",
            "llm",
        )
        logger.info("Step 7/7: Generating snapshot outputs…")
        explainer = ProjectExplainer(
            combined_context=combined_result["combined_context"],
            persistence=self.persistence,
            project_id=project_id,
            snapshot_id=snapshot_id,
        )
        explainer_result = await explainer.explain()
        timings["explainer"] = (time.perf_counter() - step_start) * 1000
        llm_call_count += 3  # Architecture + TODOs + NextStep
        logger.info(
            f"  → Architecture: {len(explainer_result['architecture_summary'])} chars, "
            f"TODOs: {len(explainer_result['open_todos'])} "
            f"({timings['explainer']:.0f}ms)"
        )

        # ── Update Database Snapshot ──────────────────────
        progress_store.update(project_id, "Saving snapshot results…", "db")
        logger.info("Updating snapshot results in database…")

        # Merge deterministic graph into dependency_list alongside LLM tree.
        # Save ALL nodes — including isolated ones (connection_count == 0) —
        # so the graph tab always renders the full file list.
        # Previously filtering by connection_count > 0 caused an empty
        # dependency_list.nodes whenever the import resolver couldn't match
        # any internal imports (all nodes come back with count=0 in that case).
        graph_for_db = {
            "nodes": {
                fp: {
                    "imports": node["imports"],
                    "imported_by": node["imported_by"],
                    "connection_count": node["connection_count"],
                }
                for fp, node in graph_result["nodes"].items()
            },
            "edges": graph_result["edges"],
            "entry_points": graph_result["entry_points"],
        }

        await self.persistence.update_snapshot(
            snapshot_id=snapshot_id,
            architecture_summary=explainer_result["architecture_summary"],
            file_tree=tree_result["connected_tree"],
            dependency_list=graph_for_db,
            commit_summary=commit_result["summary"],
            open_todos=explainer_result["open_todos"],
            known_issues=explainer_result["known_issues"],
            next_logical_step=explainer_result["next_logical_step"],
        )
        
        # Removed intermediate commit here - handled by run()

        await log_service.info(
            self.db, project_id, "pipeline",
            "Step 7/7 — Snapshot generation complete ✔️",
            {
                "snapshot_id": str(snapshot_id),
                "architecture_length": len(explainer_result["architecture_summary"]),
                "todos_count": len(explainer_result["open_todos"]),
                "next_step": explainer_result["next_logical_step"][:200],
                "todos": explainer_result["open_todos"][:5],
            },
        )

        # Final timing summary log
        await log_service.info(
            self.db, project_id, "pipeline",
            f"Pipeline timing breakdown (total {sum(timings.values()):.0f}ms)",
            {
                "timings_ms": {k: round(v) for k, v in timings.items()},
                "llm_calls": llm_call_count,
                "cache_hits": cache_hit_count,
                "total_files": parse_result["total_files_found"],
            },
        )
        total_ms = sum(timings.values())
        timing_breakdown = ", ".join(f"{k}={v:.0f}ms" for k, v in timings.items())
        logger.info(
            f"═══ Pipeline COMPLETE ═══\n"
            f"    Snapshot ID:   {snapshot_id}\n"
            f"    Files:         {parse_result['total_files_found']} found, {to_process} processed, {cached_count} cached\n"
            f"    Graph:         {graph_result['total_nodes']} nodes, {graph_result['total_edges']} edges\n"
            f"    LLM calls:     {llm_call_count}\n"
            f"    Cache hits:    {cache_hit_count}\n"
            f"    Timing:        {timing_breakdown}\n"
            f"    Total steps:   {total_ms:.0f}ms\n"
            f"    Next Step:     {explainer_result['next_logical_step'][:100]}"
        )
        
        # Re-fetch the full snapshot object to return alongside snapshot_id
        result = await self.db.execute(
            select(ProjectSnapshot).where(ProjectSnapshot.id == snapshot_id)
        )
        return result.scalar_one(), snapshot_id


class _TrackedContextGenerator(ContextGenerator):
    """
    ContextGenerator subclass that emits per-file progress events with LLM step type.
    """

    def __init__(
        self,
        cached_summaries: dict,
        project_id: uuid.UUID,
        persistence=None,
        snapshot_id: uuid.UUID | None = None,
        graph_nodes: dict | None = None,
    ):
        super().__init__(
            cached_summaries=cached_summaries,
            persistence=persistence,
            project_id=project_id,
            snapshot_id=snapshot_id,
            graph_nodes=graph_nodes,
        )
        self._project_id = project_id

    async def _summarize_file(self, file, semaphore=None, **kwargs):
        progress_store.update(
            self._project_id,
            f"Summarising: {file['file_path'].replace(chr(92), '/')}",
            "llm",
        )
        return await super()._summarize_file(file, semaphore=semaphore, **kwargs)

    async def _summarize_file_chunked(self, file, semaphore=None, **kwargs):
        progress_store.update(
            self._project_id,
            f"Chunked Summarising: {file['file_path'].replace(chr(92), '/')}",
            "llm",
        )
        return await super()._summarize_file_chunked(file, semaphore=semaphore, **kwargs)
