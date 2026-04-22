"""
Agent 3: Commit Analyzer.

Uses GitPython to extract recent commit history, then invokes
the LLM to summarize patterns, work direction, and recent focus areas.

Gracefully handles non-git repositories by returning an empty summary.
"""

import uuid
import time
from typing import TypedDict

from loguru import logger

from app.services.llm_router import llm_router
from app.services.persistence import save_agent_flow_log_independent


# ── Configuration ───────────────────────────────────────

# How many recent commits to analyze
MAX_COMMITS: int = 30

# Truncate diff stats to avoid exceeding context limits
MAX_DIFF_CHARS: int = 8_000


# ── Prompt Templates ────────────────────────────────────

SYSTEM_PROMPT = (
    "You are a senior software engineer reviewing a project's "
    "recent git commit history. You produce concise, insightful "
    "summaries that help a returning developer understand what "
    "has been happening in the project."
)

COMMIT_ANALYSIS_PROMPT = (
    "Analyze this git commit history and provide a concise brief summary "
    "Cover:\n"
    "1. The main areas of work and focus\n"
    "2. The overall direction and trajectory of development\n"
    "3. Any patterns (e.g., bug fixes, refactoring, new features)\n"
    "4. What appears to be in-progress or unfinished\n\n"
    "Commit History (most recent first):\n"
    "```\n{commit_log}\n```\n\n"
    "Respond with ONLY the summary, no headers or labels."
)


class CommitInfo(TypedDict):
    """Represents a single git commit."""
    hash: str
    author: str
    date: str
    message: str
    files_changed: int


class CommitAnalyzerResult(TypedDict):
    """Complete output of the Commit Analyzer agent."""
    is_git_repo: bool
    total_commits_analyzed: int
    commits: list[CommitInfo]
    summary: str  # LLM-generated summary of commit patterns


class CommitAnalyzer:
    """
    Extracts and analyzes recent git commit history.

    Pipeline:
    1. Open the git repo (graceful fail if not a repo)
    2. Extract last N commits with metadata
    3. Format commit log for LLM consumption
    4. Invoke LLM to summarize patterns and work direction

    Args:
        project_root: Absolute path to the project directory.
    """

    def __init__(
        self,
        project_root: str,
        persistence=None,
        project_id: uuid.UUID | None = None,
        snapshot_id: uuid.UUID | None = None,
    ):
        self.project_root = project_root
        self.persistence = persistence
        self.project_id = project_id
        self.snapshot_id = snapshot_id

    # ── Public API ──────────────────────────────────────

    async def analyze(self) -> CommitAnalyzerResult:
        """
        Analyze recent git history and produce a summary.

        Returns:
            CommitAnalyzerResult with commit list and LLM summary.
        """
        commits = self._extract_commits()

        if not commits:
            return CommitAnalyzerResult(
                is_git_repo=False,
                total_commits_analyzed=0,
                commits=[],
                summary="No git history available for this project.",
            )

        # Format commits for LLM
        commit_log = self._format_commit_log(commits)

        # Invoke LLM to analyze patterns
        summary = await self._generate_summary(commit_log)

        return CommitAnalyzerResult(
            is_git_repo=True,
            total_commits_analyzed=len(commits),
            commits=commits,
            summary=summary,
        )

    # ── Git Extraction ──────────────────────────────────

    def _extract_commits(self) -> list[CommitInfo]:
        """
        Extract recent commits using GitPython.

        Returns an empty list if the project is not a git repository
        or if any git-related error occurs.
        """
        try:
            import git

            repo = git.Repo(self.project_root, search_parent_directories=False)
            commits: list[CommitInfo] = []

            for commit in repo.iter_commits(max_count=MAX_COMMITS):
                commits.append(CommitInfo(
                    hash=commit.hexsha[:8],
                    author=str(commit.author),
                    date=commit.committed_datetime.strftime("%Y-%m-%d %H:%M"),
                    message=commit.message.strip().split("\n")[0],  # First line only
                    files_changed=commit.stats.total.get("files", 0),
                ))

            logger.info(f"Extracted {len(commits)} commits from git history")
            return commits

        except Exception as e:
            logger.info(f"Git not available for {self.project_root}: {e}")
            return []

    # ── Formatting ──────────────────────────────────────

    @staticmethod
    def _format_commit_log(commits: list[CommitInfo]) -> str:
        """Format commit list into a human-readable log for the LLM."""
        lines = []
        for c in commits:
            lines.append(
                f"[{c['hash']}] {c['date']}  {c['author']}\n"
                f"  {c['message']}  ({c['files_changed']} files)\n"
            )
        result = "\n".join(lines)

        # Truncate if too long
        if len(result) > MAX_DIFF_CHARS:
            result = result[:MAX_DIFF_CHARS] + "\n\n... [truncated]"

        return result

    # ── LLM Analysis ────────────────────────────────────

    async def _generate_summary(self, commit_log: str) -> str:
        """Invoke the LLM to summarize the commit history."""
        prompt = COMMIT_ANALYSIS_PROMPT.format(commit_log=commit_log)

        start_time = time.perf_counter()
        try:
            result = await llm_router.complete_with_info(SYSTEM_PROMPT, prompt, max_tokens=600, temperature=0.2)
            summary = result.text.strip()
            duration_ms = (time.perf_counter() - start_time) * 1000
            logger.info(f"[commit_analyzer] via {result.provider}/{result.model}")
            logger.debug(f"Commit analysis complete ({len(summary)} chars)")

            # Record agent flow log (independent session for real-time visibility)
            if self.project_id:
                await save_agent_flow_log_independent(
                    project_id=self.project_id,
                    snapshot_id=self.snapshot_id,
                    agent_name="CommitAnalyzer",
                    prompt_content=prompt,
                    response_content=summary,
                    processing_time_ms=duration_ms,
                    tokens_prompt=None,
                    tokens_completion=None,
                    llm_provider=result.provider,
                    llm_model=result.model,
                )

            return summary

        except Exception as e:
            logger.error(f"LLM commit analysis failed: {e}")
            return f"Commit analysis unavailable: {e}"
