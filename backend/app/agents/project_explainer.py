"""
Agent 5: Project Explainer.

The final agent in the pipeline. Takes the combined hierarchical
context from the Context Combiner and generates the three key
outputs that form the snapshot:

1. Architecture Summary — high-level system overview
2. Open TODOs — actionable items found across the codebase
3. Next Logical Step — AI-suggested priority action

This produces the human-readable, actionable output that helps
a developer instantly resume work on a dormant project.
"""

import uuid
import time
from typing import TypedDict

from loguru import logger

from app.services.llm_router import llm_router
from app.services.persistence import save_agent_flow_log_independent


# ── Prompt Templates ────────────────────────────────────

SYSTEM_PROMPT = (
    "You are a senior engineering lead who writes clear, actionable "
    "project documentation. Your summaries help developers quickly "
    "resume work on projects they haven't touched in weeks. "
    "Be specific, technical, and concise."
)

ARCHITECTURE_PROMPT = (
    "Based on this project context, write a clear architecture summary "
    ". Cover:\n"
    "- What this project does and its core purpose\n"
    "- Major components and how they connect\n"
    "- Key technologies and patterns used\n"
    "- Current state of development\n\n"
    "Project Context:\n{context}\n\n"
    "Respond with ONLY the architecture summary, no headers."
)

TODOS_PROMPT = (
    "Based on this project context, identify the open TODOs and "
    "pending work items. Return a JSON array of objects, each with:\n"
    "- \"task\": Brief description of what needs to be done\n"
    "- \"priority\": \"high\", \"medium\", or \"low\"\n"
    "- \"location\": File or area where the work is needed\n\n"
    "Include TODOs from code comments, incomplete features, "
    "known issues, and obvious gaps.\n\n"
    "Project Context:\n{context}\n\n"
    "Respond with ONLY the JSON array, no markdown formatting."
)

NEXT_STEP_PROMPT = (
    "Based on this project context and the current state of "
    "development, what is the single most important next action "
    "a developer should take? Be specific and actionable.\n\n"
    "Write a clear, concise, actionable next step that "
    "tells the developer exactly what to do next. Example:\n"
    "\"Connect the UserProfile component to the /api/users endpoint "
    "and add form validation for the email field.\"\n\n"
    "Project Context:\n{context}\n\n"
    "Respond with ONLY the next step, no headers or labels. Keep it short and to the point."
)


class ExplainerResult(TypedDict):
    """Complete output of the Project Explainer agent."""
    architecture_summary: str
    open_todos: list[dict]
    known_issues: str
    next_logical_step: str


class ProjectExplainer:
    """
    Generates the three core snapshot outputs: architecture summary,
    open TODOs, and the next logical step.

    This is the "output layer" of the AI pipeline — it transforms
    raw LLM context into structured, actionable documentation.

    Args:
        combined_context: Hierarchical context from the Context Combiner.
    """

    def __init__(
        self,
        combined_context: str,
        persistence=None,
        project_id: uuid.UUID | None = None,
        snapshot_id: uuid.UUID | None = None,
    ):
        self.combined_context = combined_context
        self.persistence = persistence
        self.project_id = project_id
        self.snapshot_id = snapshot_id

    # ── LLM Interaction Helper ──────────────────────────

    async def _call_llm(self, prompt: str, agent_label: str) -> str:
        """Invoke LLM and record flow log."""
        start_time = time.perf_counter()
        try:
            result = await llm_router.complete_with_info(SYSTEM_PROMPT, prompt, max_tokens=800, temperature=0.2)
            content = result.text.strip()
            duration_ms = (time.perf_counter() - start_time) * 1000

            logger.info(f"[project_explainer] via {result.provider}/{result.model}")

            if self.project_id:
                await save_agent_flow_log_independent(
                    project_id=self.project_id,
                    snapshot_id=self.snapshot_id,
                    agent_name=f"ProjectExplainer:{agent_label}",
                    prompt_content=prompt,
                    response_content=content,
                    processing_time_ms=duration_ms,
                    tokens_prompt=None,
                    tokens_completion=None,
                    llm_provider=result.provider,
                    llm_model=result.model,
                )
            return content
        except Exception as e:
            logger.error(f"{agent_label} LLM call failed: {e}")
            raise

    # ── Public API ──────────────────────────────────────

    async def explain(self) -> ExplainerResult:
        """
        Generate all three snapshot outputs.

        Runs the three LLM calls concurrently for speed since
        they are independent of each other.

        Returns:
            ExplainerResult with architecture, TODOs, and next step.
        """
        import asyncio

        logger.info("Project Explainer: generating snapshot outputs")

        # Run all three prompts concurrently
        architecture_task = self._generate_architecture()
        todos_task = self._generate_todos()
        next_step_task = self._generate_next_step()

        architecture, todos, next_step = await asyncio.gather(
            architecture_task,
            todos_task,
            next_step_task,
            return_exceptions=True,
        )

        # Handle any failures gracefully
        if isinstance(architecture, Exception):
            logger.error(f"Architecture generation failed: {architecture}")
            architecture = "Architecture summary unavailable."
        if isinstance(todos, Exception):
            logger.error(f"TODOs generation failed: {todos}")
            todos = []
        if isinstance(next_step, Exception):
            logger.error(f"Next step generation failed: {next_step}")
            next_step = "Review the project context and identify priorities."

        # Extract known issues from TODOs
        known_issues = self._extract_known_issues(todos)

        result = ExplainerResult(
            architecture_summary=architecture,
            open_todos=todos,
            known_issues=known_issues,
            next_logical_step=next_step,
        )

        logger.info(
            f"Explainer done: {len(architecture)} char architecture, "
            f"{len(todos)} TODOs, next step defined"
        )
        return result

    # ── Architecture Summary ────────────────────────────

    async def _generate_architecture(self) -> str:
        """Generate the high-level architecture summary."""
        prompt = ARCHITECTURE_PROMPT.format(context=self.combined_context)
        return await self._call_llm(prompt, "Architecture")

    # ── Open TODOs ──────────────────────────────────────

    async def _generate_todos(self) -> list[dict]:
        """Generate the list of open TODOs and pending work."""
        prompt = TODOS_PROMPT.format(context=self.combined_context)
        content = await self._call_llm(prompt, "TODOs")
        return self._parse_todos_json(content)

    @staticmethod
    def _parse_todos_json(raw: str) -> list[dict]:
        """
        Parse the LLM's TODO response into structured data.

        Handles common LLM output quirks like markdown fences
        around the JSON.
        """
        import json

        # Strip markdown code fences if present
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            # Remove first and last lines (fences)
            lines = [l for l in lines if not l.strip().startswith("```")]
            cleaned = "\n".join(lines)

        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, list):
                return parsed
            return []
        except json.JSONDecodeError:
            logger.warning(f"Failed to parse TODOs JSON, returning raw text")
            return [{"task": raw, "priority": "medium", "location": "unknown"}]

    # ── Next Logical Step ───────────────────────────────

    async def _generate_next_step(self) -> str:
        """Generate the AI-suggested next action."""
        prompt = NEXT_STEP_PROMPT.format(context=self.combined_context)
        return await self._call_llm(prompt, "NextStep")

    # ── Known Issues Extraction ─────────────────────────

    @staticmethod
    def _extract_known_issues(todos: list[dict]) -> str:
        """
        Extract high-priority items from TODOs as known issues.

        Known issues are a text summary of the most urgent problems.
        """
        high_priority = [
            t for t in todos
            if t.get("priority") == "high"
        ]
        if not high_priority:
            return ""

        issues = "; ".join(t.get("task", "") for t in high_priority)
        return f"High-priority items: {issues}"
