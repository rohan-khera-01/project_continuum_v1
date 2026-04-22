"""
Agent 6: File Tree Agent.

Analyzes the project structure and file contents to build a detailed,
connected file tree that maps dependencies and relationships between files.

This agent uses the LLM to identify how files are connected (imports, 
function calls, data flows) and produces a JSON-serializable map.
"""

import uuid
import time
from typing import TypedDict
import json

from loguru import logger

from app.services.llm_router import llm_router
from app.agents.context_generator import FileSummary
from app.services.persistence import save_agent_flow_log_independent


# ── Prompt Templates ────────────────────────────────────

SYSTEM_PROMPT = (
    "You are a senior architect who specializes in codebase dependency analysis. "
    "Your goal is to identify how different files in a project are connected. "
    "Focus on imports, shared data structures, and key function calls."
)

DEPENDENCY_ANALYSIS_PROMPT = (
    "Analyze the following file summaries and identify the connections between them. "
    "For each file, list which other files it depends on or interacts with. "
    "Return a JSON object where keys are file paths and values are lists of connected file paths.\n\n"
    "File Summaries:\n{summaries}\n\n"
    "Respond with ONLY the JSON object, no markdown formatting or explanations."
)


class FileTreeResult(TypedDict):
    """Output of the File Tree Agent."""
    connected_tree: dict  # Map of file_path -> list of connected file_paths
    dependency_graph: dict # Detailed dependency information


class FileTreeAgent:
    """
    Analyzes file relationships to build a connected project map.

    Args:
        file_summaries: List of FileSummary dicts from the Context Generator.
    """

    def __init__(
        self,
        file_summaries: list[FileSummary],
        persistence=None,
        project_id: uuid.UUID | None = None,
        snapshot_id: uuid.UUID | None = None,
    ):
        self.file_summaries = file_summaries
        self.persistence = persistence
        self.project_id = project_id
        self.snapshot_id = snapshot_id

    async def analyze(self) -> FileTreeResult:
        """
        Perform the dependency analysis across all files.

        Returns a dict mapping file_path → list[connected_file_path].
        Handles LLM returning a JSON array (instead of dict) or invalid JSON
        gracefully — never crashes, always returns a valid FileTreeResult.
        """
        logger.info(f"File Tree Agent: analyzing connections for {len(self.file_summaries)} files")

        # Prepare summaries for the LLM (skip already-skipped files)
        summaries_text = "\n".join([
            f"File: {s['file_path']}\nSummary: {s['summary']}"
            for s in self.file_summaries
            if not s["summary"].startswith("Skipped:")
        ])

        prompt = DEPENDENCY_ANALYSIS_PROMPT.format(summaries=summaries_text)

        start_time = time.perf_counter()
        try:
            result = await llm_router.complete_with_info(SYSTEM_PROMPT, prompt, max_tokens=600, temperature=0.1)
            duration_ms = (time.perf_counter() - start_time) * 1000

            logger.info(f"[file_tree_agent] via {result.provider}/{result.model}")

            # Strip markdown fences if present
            raw_content = result.text.strip()
            if raw_content.startswith("```json"):
                raw_content = raw_content[7:]
            if raw_content.startswith("```"):
                raw_content = raw_content[3:]
            if raw_content.endswith("```"):
                raw_content = raw_content[:-3]
            raw_content = raw_content.strip()

            # ── Safe JSON parse ──────────────────────────────
            connections: dict = {}
            try:
                parsed = json.loads(raw_content)
                if isinstance(parsed, dict):
                    # Expected format: {file_path: [connected_paths]}
                    # Ensure values are always lists
                    connections = {
                        k: (v if isinstance(v, list) else [])
                        for k, v in parsed.items()
                    }
                elif isinstance(parsed, list):
                    # LLM returned an array instead of object — convert gracefully
                    logger.warning(
                        "FileTreeAgent: LLM returned JSON array instead of object — "
                        "converting to empty connection map"
                    )
                    connections = {
                        item: []
                        for item in parsed
                        if isinstance(item, str)
                    }
                else:
                    logger.warning(
                        f"FileTreeAgent: unexpected JSON type {type(parsed).__name__} — "
                        "using empty connection map"
                    )
            except json.JSONDecodeError as json_err:
                logger.warning(
                    f"FileTreeAgent: JSON parse failed ({json_err}) — "
                    "returning empty connection map"
                )

            # Log the agent interaction
            if self.project_id:
                await save_agent_flow_log_independent(
                    project_id=self.project_id,
                    snapshot_id=self.snapshot_id,
                    agent_name="FileTreeAgent",
                    prompt_content=prompt,
                    response_content=raw_content,
                    processing_time_ms=duration_ms,
                    tokens_prompt=None,
                    tokens_completion=None,
                    llm_provider=result.provider,
                    llm_model=result.model,
                )

            logger.info(
                f"File Tree Agent done: {len(connections)} file connections mapped "
                f"({duration_ms:.0f}ms)"
            )
            return FileTreeResult(connected_tree=connections, dependency_graph=connections)

        except Exception as e:
            logger.error(f"File Tree Agent failed with unexpected error: {e}")
            return FileTreeResult(connected_tree={}, dependency_graph={})
