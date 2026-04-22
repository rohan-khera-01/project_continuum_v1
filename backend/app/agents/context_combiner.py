"""
Agent 4: Context Combiner.

Takes per-file summaries from the Context Generator and combines
them into a single, hierarchical project context.

Now uses graph-aware grouping (connected subgraphs instead of
directory-based) and streaming-aware traversal for small projects.
Recency weighting and LLM condensing are preserved.
"""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, TypedDict

from loguru import logger

from app.config import settings
from app.services.llm_router import llm_router
from app.agents.context_generator import FileSummary


# ── Configuration ───────────────────────────────────────

# Max chars for the combined context sent to the Explainer
MAX_COMBINED_CONTEXT_CHARS: int = 20_000

# Recency window — files changed within this many days get boosted
RECENCY_BOOST_DAYS: int = 7


# ── Prompt Templates ────────────────────────────────────

SYSTEM_PROMPT = (
    "You are a senior software architect synthesizing file-level "
    "summaries into a cohesive, hierarchical project overview. "
    "Your output helps developers quickly understand the full "
    "codebase structure and relationships."
)

GROUP_SUMMARY_PROMPT = (
    "Condense these file summaries for the '{directory}' directory "
    "into one coherent paragraph. Preserve key details "
    "about purpose, relationships, and any pending work.\n\n"
    "{file_summaries}\n\n"
    "Respond with ONLY the condensed, brief summary covering all key points."
)


class DirectoryGroup(TypedDict):
    """A group of file summaries under a directory."""
    directory: str
    file_count: int
    summaries: list[FileSummary]
    condensed_summary: str     # LLM-condensed summary of this group
    has_recent_changes: bool   # True if any file was recently modified


class ContextCombinerResult(TypedDict):
    """Complete output of the Context Combiner agent."""
    directory_groups: list[DirectoryGroup]
    combined_context: str    # Final hierarchical context for the Explainer
    total_files: int
    total_directories: int


class ContextCombiner:
    """
    Combines per-file summaries into a hierarchical project context.

    Pipeline:
    1. Group file summaries by graph connectivity (or directory fallback)
    2. Apply recency weighting (boost recently-changed groups)
    3. Condense each group via LLM
    4. Assemble the final combined context

    For small projects (< small_project_threshold files), uses
    dependency-order traversal for richer cross-file context.
    """

    def __init__(
        self,
        file_summaries: list[FileSummary],
        commit_summary: str = "",
        graph_nodes: dict[str, Any] | None = None,
    ):
        self.file_summaries = file_summaries
        self.commit_summary = commit_summary
        self.graph_nodes = graph_nodes or {}

    # ── Public API ──────────────────────────────────────

    async def combine(self) -> ContextCombinerResult:
        """
        Execute the full context combining pipeline.

        Uses graph-aware grouping when graph data is available,
        falls back to directory-based grouping otherwise.

        Returns:
            ContextCombinerResult with hierarchical context.
        """
        logger.info(
            f"Context Combiner: processing {len(self.file_summaries)} "
            f"file summaries"
        )

        # 1. Group by graph connectivity (or directory fallback)
        if self.graph_nodes:
            groups = self._group_by_graph()
            logger.info(f"  Using graph-aware grouping: {len(groups)} groups")
        else:
            groups = self._group_by_directory()
            logger.info(f"  Using directory-based grouping: {len(groups)} groups")

        # 2. Sort groups by recency (recently changed dirs first)
        groups.sort(key=lambda g: g["has_recent_changes"], reverse=True)

        # 3. Condense each group via LLM
        is_small_project = len(self.file_summaries) < settings.small_project_threshold
        if is_small_project:
            # Small project: streaming-aware sequential traversal
            # Each group's condensation can reference prior groups
            logger.info("  Small project: using sequential traversal for richer context")
            prior_context = ""
            for group in groups:
                group["condensed_summary"] = await self._condense_group(
                    group, prior_context=prior_context
                )
                prior_context += f"\n{group['directory']}: {group['condensed_summary']}"
        else:
            # Large project: parallel condensation
            for group in groups:
                group["condensed_summary"] = await self._condense_group(group)

        # 4. Assemble final context
        combined_context = self._assemble_context(groups)

        result = ContextCombinerResult(
            directory_groups=groups,
            combined_context=combined_context,
            total_files=len(self.file_summaries),
            total_directories=len(groups),
        )

        logger.info(
            f"Context Combiner done: {len(groups)} groups, "
            f"{len(combined_context):,} chars combined context"
        )
        return result

    # ── Graph-Aware Grouping ──────────────────────────

    def _group_by_graph(self) -> list[DirectoryGroup]:
        """
        Group file summaries by graph connectivity.

        Files that form a connected subgraph (e.g. all API routers +
        their shared models) are grouped together.

        Uses a simple union-find over import relationships.
        """
        # Build summary lookup
        summary_map: dict[str, FileSummary] = {
            s["file_path"]: s for s in self.file_summaries
        }

        # Union-Find
        parent: dict[str, str] = {fp: fp for fp in summary_map}

        def find(x: str) -> str:
            while parent.get(x, x) != x:
                parent[x] = parent.get(parent[x], parent[x])
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb

        # Union files that import each other
        for fp, node in self.graph_nodes.items():
            if fp not in summary_map:
                continue
            for imported in node.get("imports", []):
                if imported in summary_map:
                    union(fp, imported)

        # Group by root
        groups_map: dict[str, list[FileSummary]] = defaultdict(list)
        for fp, summary in summary_map.items():
            root = find(fp)
            groups_map[root].append(summary)

        # Convert to DirectoryGroup format
        now = datetime.now(timezone.utc)
        groups: list[DirectoryGroup] = []

        for root, summaries in groups_map.items():
            # Derive a group name from the most common directory prefix
            dirs = [s["file_path"].rsplit("/", 1)[0] if "/" in s["file_path"] else "(root)"
                    for s in summaries]
            # Most common directory as the group name
            dir_counts: dict[str, int] = defaultdict(int)
            for d in dirs:
                dir_counts[d] += 1
            group_name = max(dir_counts, key=dir_counts.get) if dir_counts else "(root)"

            has_recent = any(
                self._is_recent(s.get("last_modified", ""), now)
                for s in summaries
            )

            groups.append(DirectoryGroup(
                directory=group_name,
                file_count=len(summaries),
                summaries=summaries,
                condensed_summary="",
                has_recent_changes=has_recent,
            ))

        return groups

    # ── Directory Grouping ──────────────────────────────

    def _group_by_directory(self) -> list[DirectoryGroup]:
        """
        Group file summaries by their top-level directory.

        Root-level files are grouped under "(root)".
        """
        buckets: dict[str, list[FileSummary]] = defaultdict(list)

        for summary in self.file_summaries:
            parts = summary["file_path"].split("/")
            # Use top-level directory, or "(root)" for root-level files
            directory = parts[0] if len(parts) > 1 else "(root)"
            buckets[directory].append(summary)

        now = datetime.now(timezone.utc)
        groups: list[DirectoryGroup] = []

        for directory, summaries in buckets.items():
            # Check if any file was recently modified
            has_recent = any(
                self._is_recent(s.get("last_modified", ""), now)
                for s in summaries
            )
            groups.append(DirectoryGroup(
                directory=directory,
                file_count=len(summaries),
                summaries=summaries,
                condensed_summary="",  # Set later by LLM
                has_recent_changes=has_recent,
            ))

        return groups

    @staticmethod
    def _is_recent(last_modified_iso: str, now: datetime) -> bool:
        """Check if a file's modification date is within the recency window."""
        try:
            mtime = datetime.fromisoformat(last_modified_iso)
            if mtime.tzinfo is None:
                mtime = mtime.replace(tzinfo=timezone.utc)
            delta = now - mtime
            return delta.days <= RECENCY_BOOST_DAYS
        except (ValueError, TypeError):
            return False

    # ── LLM Condensing ──────────────────────────────────

    async def _condense_group(
        self, group: DirectoryGroup, prior_context: str = "",
    ) -> str:
        """
        Use the LLM to condense a group's file summaries
        into a single cohesive paragraph.

        For small groups (≤ 2 files), skip LLM and just join summaries.
        If prior_context is provided (streaming traversal), it's included
        to help the LLM understand cross-group relationships.
        """
        if group["file_count"] <= 2:
            # Not worth an LLM call — just concatenate
            return " ".join(
                f"[{s['file_path']}] {s['summary']}"
                for s in group["summaries"]
            )

        # Format file summaries for the prompt
        formatted = "\n".join(
            f"- **{s['file_path']}**: {s['summary']}"
            for s in group["summaries"]
        )

        prompt = GROUP_SUMMARY_PROMPT.format(
            directory=group["directory"],
            file_summaries=formatted,
        )

        # For streaming traversal, include prior group context
        if prior_context:
            prompt += (
                f"\n\nPrior codebase context (already summarized groups):\n"
                f"{prior_context[:3000]}\n"
            )

        try:
            result_text = await llm_router.complete(SYSTEM_PROMPT, prompt, max_tokens=800, temperature=0.2)
            condensed = result_text.strip()
            logger.debug(
                f"Condensed '{group['directory']}' "
                f"({group['file_count']} files → {len(condensed)} chars)"
            )
            return condensed

        except Exception as e:
            logger.error(f"LLM condensing failed for '{group['directory']}': {e}")
            # Fallback: join summaries without LLM
            return " ".join(
                f"[{s['file_path']}] {s['summary']}"
                for s in group["summaries"]
            )

    # ── Context Assembly ────────────────────────────────

    def _assemble_context(self, groups: list[DirectoryGroup]) -> str:
        """
        Assemble the final combined context from directory summaries.

        Structure:
        - Recent git activity (from Commit Analyzer)
        - Per-directory summaries (recent-first)
        - Truncated if exceeding the token budget
        """
        parts: list[str] = []

        # Include commit summary if available
        if self.commit_summary:
            parts.append(f"## Recent Git Activity\n{self.commit_summary}")

        # Add directory summaries
        parts.append("\n## Codebase Overview by Directory")
        for group in groups:
            recency_tag = " 🔥" if group["has_recent_changes"] else ""
            parts.append(
                f"\n### {group['directory']}/ "
                f"({group['file_count']} files){recency_tag}\n"
                f"{group['condensed_summary']}"
            )

        combined = "\n".join(parts)

        # Truncate if too long
        if len(combined) > MAX_COMBINED_CONTEXT_CHARS:
            combined = (
                combined[:MAX_COMBINED_CONTEXT_CHARS]
                + "\n\n... [context truncated to fit token budget]"
            )
            logger.warning(
                f"Combined context truncated to {MAX_COMBINED_CONTEXT_CHARS:,} chars"
            )

        return combined
