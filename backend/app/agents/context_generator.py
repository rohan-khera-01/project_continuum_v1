"""
Agent 2: Context Generator.

Summarizes individual source files using the LLM. Supports incremental
processing — reuses cached summaries for unchanged files and only
invokes the LLM for files that have been modified since the last snapshot.

Now uses per-file token budgets based on importance scores, includes
AST skeletons and graph connections in prompts, and batches small files.
"""

import asyncio
import time
from typing import Any, TypedDict
import uuid

from loguru import logger

from app.config import settings
from app.services.llm_router import llm_router
from app.agents.file_parser import ParsedFile
from app.agents.file_chunker import FileChunker
from app.services.persistence import save_agent_flow_log_independent


# ── Prompt Templates ────────────────────────────────────

SYSTEM_PROMPT = (
    "You are a senior software engineer analyzing source code files. "
    "Produce concise, technical summaries that help a developer "
    "quickly understand a file's purpose and context."
)

FILE_SUMMARY_PROMPT = (
    "Summarize this source file in a concise brief summary. Cover:\n"
    "1. Its primary purpose\n"
    "2. How it connects to other parts of the codebase\n"
    "3. Any pending work (TODOs, FIXMEs, incomplete features)\n"
    "4. Exact names of integrations, external services, env vars, routes, "
    "phone/email/URL patterns, and config keys.\n"
    "If this file contains WhatsApp, phone, tel:, wa.me, contact, payment, "
    "auth, API route, webhook, email, or env var logic, explicitly mention it.\n\n"
    "File: {file_path}\n"
    "{skeleton_section}"
    "{graph_section}"
    "```\n{content}\n```\n\n"
    "Respond with ONLY the summary, no headers or labels. Do not make the summary to long, keep it short, biref, in points, covering all important functions, code logics, and connections to other files."
)

# Prompt for batching small files together
BATCH_SUMMARY_PROMPT = (
    "Summarize each of these small source files in a few sentences each. "
    "For each file, state its purpose and key connections.\n\n"
    "{files_block}\n\n"
    "Respond with one summary per file in this exact format:\n"
    "[file_path]: summary text\n"
)

# Files whose content exceeds this char count use full character length
# for smaller files, we can batch it together.
_LARGE_FILE_THRESHOLD: int = 20_000

# Small file threshold for batching (bytes)
_SMALL_FILE_BATCH_THRESHOLD: int = 3_000
_MAX_BATCH_SIZE: int = 4

# Prompt used to synthesize per-chunk partial summaries into one file summary
_CHUNK_SYNTHESIZE_PROMPT = (
    "You have read a large source file in {n_chunks} chunks and produced a partial "
    "summary for each chunk. Synthesize them into a single cohesive file summary "
    "(3-5 sentences). Cover the file's overall purpose, its key classes/functions, "
    "and any notable patterns or pending work.\n\n"
    "File: {file_path}\n\n"
    "Chunk summaries:\n{chunk_summaries}\n\n"
    "Respond with ONLY the final summary, no headers or labels."
)


class ChunkSummaryEntry(TypedDict):
    """Per-chunk summary entry stored in project_files.chunk_summaries."""
    chunk_id: str
    start_line: int
    end_line: int
    summary: str


class FileSummary(TypedDict, total=False):
    """Summary output for a single file."""
    file_path: str
    summary: str
    last_modified: str       # ISO format datetime string
    source: str              # "llm" or "cache" — indicates how summary was obtained
    chunk_summaries: list    # list[ChunkSummaryEntry] — only present for chunked files
    token_budget: int


class ContextGeneratorResult(TypedDict):
    """Complete output of the Context Generator agent."""
    summaries: list[FileSummary]
    files_summarized_by_llm: int
    files_reused_from_cache: int
    files_skipped: int


class ContextGenerator:
    """
    Generates per-file summaries using LLM, with incremental caching.

    For each source file from the File Parser:
    - If unchanged → reuse cached summary (no LLM call)
    - If changed → invoke LLM to generate new summary
    - If skipped (binary) → produce a brief note

    Now includes per-file token budgets, skeleton + graph context in
    prompts, and batches small files for efficiency.
    """

    def __init__(
        self,
        cached_summaries: dict[str, dict] | None = None,
        persistence=None,
        project_id: uuid.UUID | None = None,
        snapshot_id: uuid.UUID | None = None,
        graph_nodes: dict[str, Any] | None = None,
    ):
        self.cached_summaries = cached_summaries or {}
        self.persistence = persistence
        self.project_id = project_id
        self.snapshot_id = snapshot_id
        self.graph_nodes = graph_nodes or {}

    # ── Public API ──────────────────────────────────────

    async def generate(self, files: list[ParsedFile]) -> ContextGeneratorResult:
        """
        Generate summaries for all parsed files.

        Uses semaphore-controlled concurrency to avoid overwhelming
        the local Ollama instance. Small files are batched together.

        Args:
            files: List of ParsedFile dicts from the Smart File Parser.

        Returns:
            ContextGeneratorResult with all summaries and statistics.
        """
        logger.info(f"Context Generator: processing {len(files)} files")

        summaries: list[FileSummary] = []
        llm_count = 0
        cache_count = 0
        skip_count = 0

        # Compute dynamic budget and threshold
        budget = self._calculate_dynamic_budget(files)
        dynamic_threshold = self._compute_dynamic_threshold(files, budget)
        logger.debug(f"Dynamic budget set to {budget} chars. Importance threshold adjusted to {dynamic_threshold}")

        # Separate files into buckets
        llm_large: list[ParsedFile] = []      # > 20 K chars → chunked
        llm_individual: list[ParsedFile] = [] # medium files → single LLM call
        llm_batchable: list[ParsedFile] = []  # small files  → batched

        for f in files:
            if f["content"] is not None and f["is_changed"]:
                # Low-importance files (generated, vendor, trivial configs) get a
                # skeleton-only auto-summary — no LLM call needed.
                if f.get("importance_score", 30) < dynamic_threshold:
                    auto_summary = self._auto_summary_from_skeleton(f)
                    summaries.append(FileSummary(
                        file_path=f["file_path"],
                        summary=auto_summary,
                        last_modified=f["last_modified"].isoformat(),
                        source="cache",
                        token_budget=0,
                    ))
                    skip_count += 1
                    continue

                content_len = len(f["content"])
                if content_len > _LARGE_FILE_THRESHOLD:
                    llm_large.append(f)
                elif f["size_bytes"] <= _SMALL_FILE_BATCH_THRESHOLD:
                    llm_batchable.append(f)
                else:
                    llm_individual.append(f)
            elif not f["is_changed"] and f["file_path"] in self.cached_summaries:
                # Reuse cached summary
                cached = self.cached_summaries[f["file_path"]]
                summaries.append(FileSummary(
                    file_path=f["file_path"],
                    summary=cached.get("summary", "No summary available"),
                    last_modified=f["last_modified"].isoformat(),
                    source="cache",
                    token_budget=cached.get("token_budget", 0),
                ))
                cache_count += 1
            else:
                # File was skipped (binary, etc.)
                reason = f["skip_reason"] or "unknown"
                summaries.append(FileSummary(
                    file_path=f["file_path"],
                    summary=f"Skipped: {reason}",
                    last_modified=f["last_modified"].isoformat(),
                    source="cache",
                    token_budget=0,
                ))
                skip_count += 1

        total_llm = len(llm_large) + len(llm_individual) + len(llm_batchable)
        max_concurrent = settings.max_concurrent_llm_calls

        # Process individual files with concurrency control
        if llm_large or llm_individual or llm_batchable:
            logger.info(
                f"Invoking LLM for {total_llm} changed files "
                f"({len(llm_large)} chunked, {len(llm_individual)} individual, "
                f"{len(llm_batchable)} batchable, max {max_concurrent} concurrent)"
            )
            semaphore = asyncio.Semaphore(max_concurrent)

            async def _summarize_with_semaphore(
                f: ParsedFile,
            ) -> FileSummary:
                return await self._summarize_file(f, semaphore=semaphore)

            # Large and individual files — full text summarisation
            tasks = [self._summarize_file_chunked(f, semaphore=semaphore) for f in llm_large]
            tasks.extend(_summarize_with_semaphore(f) for f in llm_individual)

            # Batch tasks for small files
            for i in range(0, len(llm_batchable), _MAX_BATCH_SIZE):
                batch = llm_batchable[i:i + _MAX_BATCH_SIZE]

                async def _batch_summarize(batch_files=batch):
                    async with semaphore:
                        return await self._summarize_batch(batch_files)

                tasks.append(_batch_summarize())

            results = await asyncio.gather(*tasks, return_exceptions=True)

            for result in results:
                if isinstance(result, Exception):
                    logger.error(f"LLM summarization failed: {result}")
                    continue
                # Batch results return a list
                if isinstance(result, list):
                    for r in result:
                        summaries.append(r)
                        llm_count += 1
                else:
                    summaries.append(result)
                    llm_count += 1

        result = ContextGeneratorResult(
            summaries=summaries,
            files_summarized_by_llm=llm_count,
            files_reused_from_cache=cache_count,
            files_skipped=skip_count,
        )

        logger.info(
            f"Context Generator done: {llm_count} by LLM, "
            f"{cache_count} from cache, {skip_count} skipped"
        )
        return result

    # ── LLM Summarization ───────────────────────────────

    async def _summarize_file(
        self, file: ParsedFile, semaphore: asyncio.Semaphore | None = None,
    ) -> FileSummary:
        """
        Invoke the LLM to summarize a single source file.

        Includes skeleton + graph context in the prompt for richer summaries.
        Uses full content length for parsing.
        """
        content = file["content"] or ""

        # Build skeleton section for the prompt
        skeleton_section = self._format_skeleton_section(file)

        # Build graph section for the prompt
        graph_section = self._format_graph_section(file["file_path"])

        prompt = FILE_SUMMARY_PROMPT.format(
            file_path=file["file_path"],
            skeleton_section=skeleton_section,
            graph_section=graph_section,
            content=content,
        )

        token_budget = max(150, int(file.get("importance_score", 30) * 10))

        start_time = time.perf_counter()
        try:
            if semaphore:
                async with semaphore:
                    result = await llm_router.complete_with_info(SYSTEM_PROMPT, prompt, max_tokens=token_budget, temperature=0.1)
            else:
                result = await llm_router.complete_with_info(SYSTEM_PROMPT, prompt, max_tokens=token_budget, temperature=0.1)
            summary = result.text.strip()
            duration_ms = (time.perf_counter() - start_time) * 1000

            logger.info(f"[context_generator] via {result.provider}/{result.model}")
            logger.info(f"Summarized: {file['file_path']} ({len(summary)} chars, {duration_ms:.0f}ms)")

            # Record agent flow log (independent session for real-time visibility)
            if self.project_id:
                await save_agent_flow_log_independent(
                    project_id=self.project_id,
                    snapshot_id=self.snapshot_id,
                    agent_name="ContextGenerator",
                    file_path=file["file_path"],
                    prompt_content=prompt,
                    response_content=summary,
                    processing_time_ms=duration_ms,
                    tokens_prompt=None,
                    tokens_completion=None,
                    llm_provider=result.provider,
                    llm_model=result.model,
                )

            return FileSummary(
                file_path=file["file_path"],
                summary=summary,
                last_modified=file["last_modified"].isoformat(),
                source="llm",
                token_budget=token_budget,
            )

        except Exception as e:
            logger.error(f"LLM failed for {file['file_path']}: {e}")
            return FileSummary(
                file_path=file["file_path"],
                summary=f"Summary generation failed: {e}",
                last_modified=file["last_modified"].isoformat(),
                source="llm",
                token_budget=token_budget,
            )

    async def _summarize_file_chunked(self, file: ParsedFile, semaphore: asyncio.Semaphore | None = None) -> FileSummary:
        """
        Summarize a large file by processing it chunk-by-chunk.

        Each chunk (a top-level class or function, or a raw 8 K window) gets
        its own LLM call. The prior chunk's summary is passed as rolling context
        so the model understands accumulated state.  A final synthesize call
        merges all partial summaries into one cohesive file summary.

        Each chunk interaction is logged to agent_flow_logs under the label
        ``"<filename>::<chunk_id>"`` for traceability in the AgentFlow UI.
        """
        content = file["content"] or ""
        file_path = file["file_path"]
        filename = file_path.replace("\\", "/").split("/")[-1]

        chunks = FileChunker.chunk(
            content,
            file.get("skeleton"),
            max_chars=settings.chunk_max_chars,
        )

        logger.info(
            f"Chunked summarisation: {filename} → {len(chunks)} chunks "
            f"({len(content):,} chars)"
        )

        chunk_summaries: list[str] = []          # "[chunk_id]: summary" strings for rolling context
        chunk_summary_records: list[dict] = []   # structured records to persist in DB
        prior_context = ""
        total_start = time.perf_counter()

        for chunk in chunks:
            chunk_label = f"{filename}::{chunk['chunk_id']}"

            prior_section = (
                f"Context so far (prior chunks):\n{prior_context}\n\n"
                if prior_context else ""
            )
            chunk_prompt = (
                f"Summarize this code chunk from '{file_path}' in 2-3 sentences. "
                f"State what it does and how it relates to the rest of the file.\n\n"
                f"{prior_section}"
                f"Chunk: {chunk['chunk_id']} "
                f"(lines {chunk['start_line']}–{chunk['end_line']})\n"
                f"```\n{chunk['content']}\n```\n\n"
                f"Respond with ONLY the summary, no headers or labels."
            )

            start_time = time.perf_counter()
            try:
                if semaphore:
                    async with semaphore:
                        result = await llm_router.complete_with_info(SYSTEM_PROMPT, chunk_prompt, max_tokens=300, temperature=0.1)
                else:
                    result = await llm_router.complete_with_info(SYSTEM_PROMPT, chunk_prompt, max_tokens=300, temperature=0.1)
                chunk_summary = result.text.strip()
                duration_ms = (time.perf_counter() - start_time) * 1000
                chunk_summaries.append(f"[{chunk['chunk_id']}]: {chunk_summary}")
                prior_context = "\n".join(chunk_summaries)  # full rolling context — all prior chunks

                # Store structured record for DB persistence
                chunk_summary_records.append({
                    "chunk_id": chunk["chunk_id"],
                    "start_line": chunk["start_line"],
                    "end_line": chunk["end_line"],
                    "summary": chunk_summary,
                })

                logger.info(f"[context_generator] via {result.provider}/{result.model}")

                if self.project_id:
                    await save_agent_flow_log_independent(
                        project_id=self.project_id,
                        snapshot_id=self.snapshot_id,
                        agent_name="ContextGenerator",
                        file_path=chunk_label,
                        prompt_content=chunk_prompt,
                        response_content=chunk_summary,
                        processing_time_ms=duration_ms,
                        tokens_prompt=None,
                        tokens_completion=None,
                        llm_provider=result.provider,
                        llm_model=result.model,
                    )

            except Exception as e:
                logger.warning(f"Chunk LLM failed for {chunk_label}: {e}")
                chunk_summaries.append(f"[{chunk['chunk_id']}]: (summarisation failed)")
                chunk_summary_records.append({
                    "chunk_id": chunk["chunk_id"],
                    "start_line": chunk["start_line"],
                    "end_line": chunk["end_line"],
                    "summary": "(summarisation failed)",
                })

        # ── Final synthesize call ──────────────────────────────────
        final_summary: str
        if len(chunk_summaries) == 1:
            # Single chunk — no need for a separate synthesis call
            final_summary = chunk_summaries[0].split(": ", 1)[-1]
        else:
            synth_prompt = _CHUNK_SYNTHESIZE_PROMPT.format(
                n_chunks=len(chunk_summaries),
                file_path=file_path,
                chunk_summaries="\n".join(chunk_summaries),
            )
            try:
                synth_start = time.perf_counter()
                if semaphore:
                    async with semaphore:
                        result = await llm_router.complete_with_info(SYSTEM_PROMPT, synth_prompt, max_tokens=400, temperature=0.1)
                else:
                    result = await llm_router.complete_with_info(SYSTEM_PROMPT, synth_prompt, max_tokens=400, temperature=0.1)
                final_summary = result.text.strip()
                synth_ms = (time.perf_counter() - synth_start) * 1000

                logger.info(f"[context_generator] via {result.provider}/{result.model}")

                if self.project_id:
                    await save_agent_flow_log_independent(
                        project_id=self.project_id,
                        snapshot_id=self.snapshot_id,
                        agent_name="ContextGenerator",
                        file_path=f"{filename}::synthesize",
                        prompt_content=synth_prompt,
                        response_content=final_summary,
                        processing_time_ms=synth_ms,
                        tokens_prompt=None,
                        tokens_completion=None,
                        llm_provider=result.provider,
                        llm_model=result.model,
                    )
            except Exception as e:
                logger.error(f"Synthesis call failed for {file_path}: {e}")
                final_summary = " ".join(
                    s.split(": ", 1)[-1] for s in chunk_summaries
                )

        total_ms = (time.perf_counter() - total_start) * 1000
        logger.info(
            f"Chunked done: {filename} — {len(chunks)} chunks, "
            f"{len(final_summary)} char summary ({total_ms:.0f}ms)"
        )

        return FileSummary(
            file_path=file_path,
            summary=final_summary,
            last_modified=file["last_modified"].isoformat(),
            source="llm",
            chunk_summaries=chunk_summary_records,
        )

    async def _summarize_batch(self, files: list[ParsedFile]) -> list[FileSummary]:
        """
        Batch-summarize small files in a single LLM call.

        Reduces total LLM call count for projects with many small files.
        """
        files_block_parts = []
        for f in files:
            content = (f["content"] or "")[:2000]  # Hard cap per file in batch
            files_block_parts.append(
                f"--- {f['file_path']} ---\n```\n{content}\n```"
            )

        prompt = BATCH_SUMMARY_PROMPT.format(
            files_block="\n\n".join(files_block_parts)
        )

        start_time = time.perf_counter()
        try:
            result = await llm_router.complete_with_info(SYSTEM_PROMPT, prompt, max_tokens=600, temperature=0.1)
            raw = result.text.strip()
            duration_ms = (time.perf_counter() - start_time) * 1000

            logger.info(f"[context_generator] via {result.provider}/{result.model}")
            logger.info(
                f"Batch-summarized {len(files)} files ({len(raw)} chars, {duration_ms:.0f}ms)"
            )

            # Record agent flow log for the batch
            if self.project_id:
                await save_agent_flow_log_independent(
                    project_id=self.project_id,
                    snapshot_id=self.snapshot_id,
                    agent_name="ContextGenerator",
                    file_path=f"batch({len(files)} files)",
                    prompt_content=prompt,
                    response_content=raw,
                    processing_time_ms=duration_ms,
                    tokens_prompt=None,
                    tokens_completion=None,
                    llm_provider=result.provider,
                    llm_model=result.model,
                )

            # Parse batch response: expect "[file_path]: summary" per line
            return self._parse_batch_response(raw, files)

        except Exception as e:
            logger.error(f"Batch LLM failed: {e}")
            # Fallback: return error summaries for each file
            return [
                FileSummary(
                    file_path=f["file_path"],
                    summary=f"Batch summary failed: {e}",
                    last_modified=f["last_modified"].isoformat(),
                    source="llm",
                )
                for f in files
            ]

    @staticmethod
    def _parse_batch_response(
        raw: str, files: list[ParsedFile]
    ) -> list[FileSummary]:
        """
        Parse a batch LLM response into individual FileSummary objects.

        Expected format: "[file_path]: summary text" per line.
        Falls back to splitting evenly if format doesn't match.
        """
        results: list[FileSummary] = []
        # Build a lookup for easy matching
        file_map = {f["file_path"]: f for f in files}
        matched: set[str] = set()

        for line in raw.split("\n"):
            line = line.strip()
            if not line:
                continue
            # Try to match "[path]: summary" or "path: summary"
            for fp in file_map:
                prefixes = [f"[{fp}]:", f"{fp}:"]
                for prefix in prefixes:
                    if line.startswith(prefix):
                        summary = line[len(prefix):].strip()
                        results.append(FileSummary(
                            file_path=fp,
                            summary=summary or "Small utility file.",
                            last_modified=file_map[fp]["last_modified"].isoformat(),
                            source="llm",
                        ))
                        matched.add(fp)
                        break

        # For any files not matched in the response, use a fallback
        for fp, f in file_map.items():
            if fp not in matched:
                results.append(FileSummary(
                    file_path=fp,
                    summary="Small utility/config file.",
                    last_modified=f["last_modified"].isoformat(),
                    source="llm",
                ))

        return results

    # ── Prompt Enrichment Helpers ────────────────────────

    @staticmethod
    def _format_skeleton_section(file: ParsedFile) -> str:
        """Format skeleton data for inclusion in the prompt."""
        skeleton = file.get("skeleton")
        if not skeleton:
            return ""

        parts = []
        classes = skeleton.get("classes", [])
        functions = skeleton.get("functions", [])
        imports = skeleton.get("imports", [])

        if classes:
            cls_names = [c["name"] for c in classes[:10]]
            parts.append(f"Classes: {', '.join(cls_names)}")
        if functions:
            fn_names = [f["name"] for f in functions[:15]]
            parts.append(f"Functions: {', '.join(fn_names)}")
        if imports:
            imp_modules = list({i["module"] for i in imports if i["module"]})[:10]
            parts.append(f"Imports: {', '.join(imp_modules)}")

        if parts:
            return "Structure: " + " | ".join(parts) + "\n"
        return ""

    def _format_graph_section(self, file_path: str) -> str:
        """Format graph connection data for inclusion in the prompt."""
        node = self.graph_nodes.get(file_path)
        if not node:
            return ""

        parts = []
        imports = node.get("imports", [])
        imported_by = node.get("imported_by", [])

        if imports:
            parts.append(f"Imports: {', '.join(imports[:8])}")
        if imported_by:
            parts.append(f"Imported by: {', '.join(imported_by[:8])}")

        if parts:
            return "Graph: " + " | ".join(parts) + "\n"
        return ""

    @staticmethod
    def _auto_summary_from_skeleton(file: ParsedFile) -> str:
        """
        Produce a one-line summary without an LLM call for low-importance files.

        Used for generated/vendor/trivial files whose importance_score is below
        the dynamic threshold. Builds the summary from the skeleton so it
        is still somewhat informative.
        """
        skeleton = file.get("skeleton")
        parts: list[str] = []

        if skeleton:
            classes = [c["name"] for c in skeleton.get("classes", [])[:5]]
            functions = [f["name"] for f in skeleton.get("functions", [])[:8]]
            if classes:
                parts.append(f"Classes: {', '.join(classes)}")
            if functions:
                parts.append(f"Functions: {', '.join(functions)}")

        filename = file["file_path"].replace("\\", "/").split("/")[-1]
        base = f"Low-importance file: {filename}"
        if parts:
            return base + ". " + ". ".join(parts) + "."
        return base + " (no extractable structure)."

    @staticmethod
    def _calculate_dynamic_budget(parsed_files: list[ParsedFile]) -> int:
        """Calculate dynamic budget based on repository size."""
        total_size = sum(
            f.get("size_bytes", 0) for f in parsed_files
            if f.get("importance_score", 30) >= settings.base_importance_threshold
        )
        
        calculated_budget = int(total_size * settings.ast_compression_ratio * 1.10)
        
        # Clamp between min and max
        budget = max(settings.min_budget_chars, min(settings.max_budget_chars, calculated_budget))
        return budget

    @staticmethod
    def _compute_dynamic_threshold(parsed_files: list[ParsedFile], target_budget: int) -> int:
        """Compute the importance threshold to ensure we don't exceed the target budget."""
        sorted_files = sorted(
            parsed_files, 
            key=lambda x: x.get("importance_score", 30), 
            reverse=True
        )
        
        running_sum = 0
        for f in sorted_files:
            running_sum += f.get("size_bytes", 0)
            if running_sum > target_budget:
                return f.get("importance_score", 30)
                
        return settings.base_importance_threshold
