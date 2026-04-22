"""
File Chunker.

Splits large source files into semantically-bounded chunks using the
structural skeleton produced by StructuralExtractor.

Each chunk corresponds to a single top-level class or function, with
line boundaries inferred by sorting skeleton items by start_line and
treating the next item's start as the current item's end.

A ``module_header`` chunk is always prepended for file-level code
(imports, module docstring, constants) that appears before the first
class or function.

If no skeleton is available the file is split into raw 8 K-char windows
so very large files still get summarised in pieces.
"""

from typing import TypedDict

from app.agents.structural_extractor import SkeletonResult


# ── Public types ─────────────────────────────────────────

class ChunkUnit(TypedDict):
    """A single summarisable slice of a source file."""
    chunk_id: str       # "module_header" | function/class name
    kind: str           # "module_header" | "function" | "class"
    start_line: int     # 1-based, inclusive
    end_line: int       # 1-based, inclusive
    content: str        # the actual source text for this chunk


# ── Constants ────────────────────────────────────────────

_RAW_FALLBACK_CHARS: int = 8_000


# ── Main class ───────────────────────────────────────────

class FileChunker:
    """
    Splits a source file into chunks for sequential LLM summarisation.

    Usage::

        chunks = FileChunker.chunk(content, skeleton)
        for chunk in chunks:
            summary = await llm_call(chunk["content"])

    All methods are static — no instance state needed.
    """

    @staticmethod
    def chunk(
        content: str,
        skeleton: SkeletonResult | None,
        max_chars: int = _RAW_FALLBACK_CHARS,
    ) -> list[ChunkUnit]:
        """
        Split *content* into a list of ChunkUnit dicts.

        Strategy:
        1. Collect all top-level classes and functions from *skeleton*,
           sorted by start_line.
        2. Infer each item's end_line as the line before the next item
           (or the last line for the final item).
        3. Emit a ``module_header`` chunk for everything before the first
           class/function (imports, module docstring, constants).
        4. Fallback: if *skeleton* is None or contains no classes/functions,
           split raw content into *max_chars*-sized windows.

        Args:
            content:   Full source text of the file.
            skeleton:  SkeletonResult from StructuralExtractor, or None.
            max_chars: Character cap per raw-fallback chunk (default 8 K).

        Returns:
            Ordered list of ChunkUnit dicts.  Never empty — at minimum one
            chunk containing the full (or truncated) content is returned.
        """
        lines = content.splitlines(keepends=True)
        total_lines = len(lines)

        if not lines:
            return [ChunkUnit(
                chunk_id="module_header",
                kind="module_header",
                start_line=1,
                end_line=1,
                content="",
            )]

        items = FileChunker._collect_items(skeleton)

        if not items:
            return FileChunker._raw_fallback(content, max_chars)

        return FileChunker._skeleton_chunks(lines, items, total_lines)

    # ── Internals ────────────────────────────────────────

    @staticmethod
    def _collect_items(
        skeleton: SkeletonResult | None,
    ) -> list[dict]:
        """
        Merge classes and functions into one list sorted by start_line.

        Returns dicts with keys: ``name``, ``kind``, ``line``.
        """
        if not skeleton:
            return []

        items: list[dict] = []

        for cls in skeleton.get("classes", []):
            if cls.get("line"):
                items.append({
                    "name": cls["name"],
                    "kind": "class",
                    "line": cls["line"],
                })

        for fn in skeleton.get("functions", []):
            if fn.get("line"):
                items.append({
                    "name": fn["name"],
                    "kind": "function",
                    "line": fn["line"],
                })

        items.sort(key=lambda x: x["line"])
        return items

    @staticmethod
    def _skeleton_chunks(
        lines: list[str],
        items: list[dict],
        total_lines: int,
    ) -> list[ChunkUnit]:
        """Build chunks using inferred line boundaries from skeleton items."""
        chunks: list[ChunkUnit] = []

        # Module header: lines before the first item
        first_line = items[0]["line"]
        if first_line > 1:
            header_content = "".join(lines[: first_line - 1])
            if header_content.strip():
                chunks.append(ChunkUnit(
                    chunk_id="module_header",
                    kind="module_header",
                    start_line=1,
                    end_line=first_line - 1,
                    content=header_content,
                ))

        # One chunk per skeleton item
        for idx, item in enumerate(items):
            start = item["line"]  # 1-based
            # End = line before next item, or last line
            if idx + 1 < len(items):
                end = items[idx + 1]["line"] - 1
            else:
                end = total_lines

            # Guard against degenerate ranges (e.g. two items on the same line)
            end = max(start, end)

            chunk_content = "".join(lines[start - 1: end])
            chunks.append(ChunkUnit(
                chunk_id=item["name"],
                kind=item["kind"],
                start_line=start,
                end_line=end,
                content=chunk_content,
            ))

        return chunks

    @staticmethod
    def _raw_fallback(content: str, max_chars: int) -> list[ChunkUnit]:
        """
        Split content into fixed-size char windows when no skeleton exists.

        Each window is labelled ``chunk_N`` to make agent_flow_logs
        traceable.
        """
        if len(content) <= max_chars:
            return [ChunkUnit(
                chunk_id="module_header",
                kind="module_header",
                start_line=1,
                end_line=content.count("\n") + 1,
                content=content,
            )]

        chunks: list[ChunkUnit] = []
        offset = 0
        idx = 0
        while offset < len(content):
            window = content[offset: offset + max_chars]
            start_line = content[:offset].count("\n") + 1
            end_line = start_line + window.count("\n")
            chunks.append(ChunkUnit(
                chunk_id=f"chunk_{idx}",
                kind="module_header",
                start_line=start_line,
                end_line=end_line,
                content=window,
            ))
            offset += max_chars
            idx += 1

        return chunks
