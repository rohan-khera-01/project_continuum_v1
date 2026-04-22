"""
Agent 1: Smart File Parser.

Walks a project's directory tree, respects .gitignore rules and a
hard-skip list, and produces a structured file manifest. Supports
incremental mode by comparing file modification times against the
previous snapshot's cached timestamps.

Now also runs structural extraction (AST/tree-sitter/regex) on each
file and computes importance scores for downstream token budgeting.
"""

import fnmatch
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import TypedDict

from loguru import logger

from app.agents.structural_extractor import SkeletonResult, extractor as structural_extractor


# ── Hard-skip directories and extensions ────────────────
# These are NEVER scanned, regardless of .gitignore rules.
HARD_SKIP_DIRS: frozenset[str] = frozenset({
    ".git", "__pycache__", "node_modules", ".venv", "venv",
    "env", ".env", ".tox", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", "dist", "build", ".next", ".nuxt",
    "coverage", ".coverage", "htmlcov", ".idea", ".vscode",
    ".vs", "eggs", "*.egg-info", ".eggs",
})

HARD_SKIP_EXTENSIONS: frozenset[str] = frozenset({
    ".pyc", ".pyo", ".so", ".dll", ".exe", ".bin",
    ".class", ".jar", ".war", ".o", ".obj",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svg",
    ".mp3", ".mp4", ".wav", ".avi", ".mov",
    ".zip", ".tar", ".gz", ".rar", ".7z",
    ".woff", ".woff2", ".ttf", ".eot",
    ".db", ".sqlite",
    ".map",                  # Source maps — never useful for LLM
    ".d.ts",                 # TypeScript declaration files — type stubs only
    ".min.js", ".min.css",  # Minified — unreadable
    ".lock",                 # Lockfiles — generated, never summarised
})

# Specific filenames to always skip entirely (lockfiles, generated configs)
HARD_SKIP_FILES: frozenset[str] = frozenset({
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb",
    "Gemfile.lock", "poetry.lock", "composer.lock", "Cargo.lock",
    "go.sum",
    # Formatter/linter configs — no logic, auto-summarise later
    ".prettierrc", ".prettierrc.json", ".prettierrc.js",
    ".eslintrc", ".eslintrc.json", ".eslintrc.js", ".eslintrc.cjs",
    ".babelrc", ".babelrc.json",
    "tsconfig.json", "tsconfig.node.json", "jsconfig.json",
    "postcss.config.js", "postcss.config.cjs", "postcss.config.mjs",
    "tailwind.config.js", "tailwind.config.ts", "tailwind.config.cjs",
    "next.config.js", "next.config.ts", "next.config.mjs",
    "vite.config.ts", "vite.config.js",
    "jest.config.js", "jest.config.ts",
    "vitest.config.ts", "vitest.config.js",
})

# Path patterns where files get a skeleton-only auto-summary (no LLM call)
# These are generated/library UI components — the LLM doesn't need to read the body.
SKELETON_ONLY_PATH_PATTERNS: tuple[str, ...] = (
    "components/ui/",        # shadcn/ui generated
    "components/magicui/",   # magic-ui generated
    "src/components/ui/",
    "src/ui/",
    "lib/utils",             # common utility re-exports
    "__generated__/",        # GraphQL / codegen output
    "generated/",
    ".storybook/",
)

# Files smaller than this with zero functions/classes get a canned summary
_AUTO_SUMMARY_MAX_BYTES: int = 300

# Files with importance below this threshold skip the LLM entirely
# (skeleton-only auto-summary produced instead)

# ── Default ignore rules (mirrors api/projects.py DEFAULT_IGNORE_RULES) ────
# These are pre-populated on project creation; kept here for reference only.
# The actual user rules come from the DB (project.ignore_rules).
DEFAULT_IGNORE_RULES: list[dict] = [
    {"pattern": "node_modules/**",      "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "dist/**",              "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "build/**",             "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": ".git/**",              "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "**/__pycache__/**",    "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "**/*.pyc",             "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "**/*.min.js",          "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "**/*.min.css",         "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "**/*.lock",            "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "coverage/**",          "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": ".next/**",             "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "src/components/ui/**", "skip_snapshot": True,  "skip_graph": False, "source": "default"},
    {"pattern": "**/__generated__/**",  "skip_snapshot": True,  "skip_graph": False, "source": "default"},
]


def _matches_pattern(rel_path: str, pattern: str) -> bool:
    """
    Match rel_path (forward-slash) against a glob pattern supporting **.

    Handles:
    - Direct fnmatch (e.g. ``**/*.pyc``)
    - ``foo/**`` prefix matching
    - ``**/foo/**`` segment matching
    """
    # Normalize separators
    path = rel_path.replace("\\", "/")
    pat = pattern.replace("\\", "/")

    # Direct fnmatch first
    if fnmatch.fnmatch(path, pat):
        return True

    # Handle ** patterns
    if "**" in pat:
        # Simplify ** → * for broad match
        simple = pat.replace("**/", "*/").replace("/**", "/*")
        if fnmatch.fnmatch(path, simple):
            return True

        # "foo/**" — path starts with "foo/"
        if pat.endswith("/**"):
            prefix = pat[:-3]
            if path == prefix or path.startswith(prefix + "/"):
                return True

        # "**/foo/**" — any sub-path segment matches
        parts_pat = pat.split("/**/")
        if len(parts_pat) == 2:
            if fnmatch.fnmatch(path, f"*/{parts_pat[1]}") or fnmatch.fnmatch(path, parts_pat[1]):
                return True

        # "**/*.ext" — match basename only
        if pat.startswith("**/"):
            basename_pat = pat[3:]
            if fnmatch.fnmatch(path.split("/")[-1], basename_pat):
                return True

    return False


# ── Entry-point detection ───────────────────────────────
_ENTRY_POINT_NAMES: frozenset[str] = frozenset({
    "main.py", "app.py", "index.ts", "index.js", "index.tsx", "index.jsx",
    "server.py", "manage.py", "__main__.py", "wsgi.py", "asgi.py",
    "server.ts", "server.js", "main.ts", "main.js",
})

# Directories that indicate core source code
_CORE_DIRS: frozenset[str] = frozenset({
    "app", "src", "lib", "core", "pkg", "internal",
    "backend", "frontend",
})

# Directories / patterns that indicate test/support files
_TEST_DIRS: frozenset[str] = frozenset({
    "test", "tests", "__tests__", "spec", "specs",
    "e2e", "fixtures", "mocks", "testdata",
})


class ParsedFile(TypedDict):
    """Represents a single file discovered by the parser."""
    file_path: str              # Relative path from project root (forward slashes)
    content: str | None         # File content (None if binary/skipped)
    last_modified: datetime     # Last modification timestamp (UTC)
    size_bytes: int             # File size in bytes
    is_changed: bool            # True if file was modified since last snapshot
    skip_reason: str | None     # Reason if content is None (e.g., "binary")
    skeleton: SkeletonResult | None  # Structural skeleton (AST/tree-sitter/regex)
    importance_score: int       # 0-100, higher = more important
    is_entry_point: bool        # True if this is an entry-point file


class FileParserResult(TypedDict):
    """Complete output of the Smart File Parser agent."""
    project_root: str
    total_files_found: int
    files_to_process: int       # Changed files that need LLM summarization
    files_cached: int           # Unchanged files (reuse cached summary)
    files_skipped: int          # Binary/dependency files
    file_tree: dict             # Nested dict representing the directory tree
    files: list[ParsedFile]     # All discovered source files (sorted by importance)


class SmartFileParser:
    """
    Scans a project directory tree and produces a structured manifest.

    Responsibilities:
    - Walk directory tree, respecting .gitignore and hard-skip list
    - Compare modification times with cached summaries (incremental)
    - Read source file contents for changed files only
    - Build a hierarchical file tree for the snapshot

    Args:
        project_root: Absolute path to the project directory.
        cached_summaries: Dict of {file_path: {summary, last_modified}}
                          from the previous snapshot (hot cache).
    """

    def __init__(
        self,
        project_root: str,
        cached_summaries: dict[str, dict] | None = None,
        user_ignore_rules: list[dict] | None = None,
        parser_config: dict | None = None,
    ):
        self.project_root = Path(project_root).resolve()
        self.cached_summaries = cached_summaries or {}
        self._user_ignore_rules: list[dict] = user_ignore_rules or []
        self.parser_config = parser_config or {}
        self._gitignore_patterns: list[str] = []
        self._load_gitignore()

    # ── Public API ──────────────────────────────────────

    def parse(self) -> FileParserResult:
        """
        Execute the full file parsing pipeline.

        Returns:
            FileParserResult with file manifest, tree, and statistics.
        """
        logger.info(f"Parsing project: {self.project_root}")

        files: list[ParsedFile] = []
        file_tree: dict = {}

        for file_path in self._walk_directory():
            parsed = self._process_file(file_path)
            if parsed:
                files.append(parsed)
                self._add_to_tree(file_tree, parsed["file_path"])

        # Compute base importance scores (before graph — graph boosts later)
        self._compute_importance_scores(files)

        # Sort by importance descending (entry points first)
        files.sort(key=lambda f: f["importance_score"], reverse=True)

        # Compute statistics
        files_to_process = sum(1 for f in files if f["is_changed"] and f["content"] is not None)
        files_cached = sum(1 for f in files if not f["is_changed"])
        files_skipped = sum(1 for f in files if f["skip_reason"] is not None)

        result = FileParserResult(
            project_root=str(self.project_root),
            total_files_found=len(files),
            files_to_process=files_to_process,
            files_cached=files_cached,
            files_skipped=files_skipped,
            file_tree=file_tree,
            files=files,
        )

        logger.info(
            f"Parse complete: {result['total_files_found']} files found, "
            f"{result['files_to_process']} to process, "
            f"{result['files_cached']} cached, "
            f"{result['files_skipped']} skipped"
        )
        return result

    # ── User Ignore Rules ───────────────────────────────

    def _is_user_ignored(self, rel_path: str) -> tuple[bool, bool]:
        """
        Check whether a file path matches any user-defined ignore rule.

        Returns:
            (skip_graph, skip_snapshot) — skip_graph implies skip_snapshot.
        """
        skip_graph = False
        skip_snapshot = False
        for rule in self._user_ignore_rules:
            if _matches_pattern(rel_path, rule.get("pattern", "")):
                if rule.get("skip_graph"):
                    skip_graph = True
                    skip_snapshot = True
                elif rule.get("skip_snapshot"):
                    skip_snapshot = True
        return skip_graph, skip_snapshot

    def _is_dir_user_ignored(self, rel_dir: str) -> bool:
        """
        Return True if a directory should be skipped (skip_graph=True rule matches).

        Uses a trailing-slash variant so ``foo/**`` matches the ``foo`` dir.
        """
        rel_slash = rel_dir.replace("\\", "/").rstrip("/") + "/"
        for rule in self._user_ignore_rules:
            if not rule.get("skip_graph"):
                continue
            pattern = rule.get("pattern", "")
            # Match the dir path itself or treat it as prefix
            if _matches_pattern(rel_slash.rstrip("/"), pattern):
                return True
            if _matches_pattern(rel_slash, pattern):
                return True
            # "foo/**" → check if rel_slash starts with "foo/"
            pat_norm = pattern.replace("\\", "/")
            if pat_norm.endswith("/**"):
                prefix = pat_norm[:-3]
                if rel_slash.rstrip("/") == prefix or rel_slash.startswith(prefix + "/"):
                    return True
        return False

    # ── Directory Walking ───────────────────────────────

    def _walk_directory(self):
        """
        Walk the project directory, yielding absolute Path objects
        for each file that passes the filter checks.
        """
        # Use parser_config.ignore_dirs if provided, otherwise fallback to HARD_SKIP_DIRS
        ignore_dirs = set(self.parser_config.get("ignore_dirs", HARD_SKIP_DIRS))

        for dirpath, dirnames, filenames in os.walk(self.project_root):
            # Filter out hard-skip directories (modifies in-place for os.walk)
            dirnames[:] = [
                d for d in dirnames
                if d not in ignore_dirs
                and not d.endswith(".egg-info")
                and not self._is_gitignored(
                    os.path.relpath(os.path.join(dirpath, d), self.project_root)
                )
                and not self._is_dir_user_ignored(
                    os.path.relpath(os.path.join(dirpath, d), self.project_root)
                )
            ]

            for filename in filenames:
                filepath = Path(dirpath) / filename

                # Skip by extension
                if filepath.suffix.lower() in HARD_SKIP_EXTENSIONS:
                    continue

                # Skip gitignored files
                rel_path = filepath.relative_to(self.project_root).as_posix()
                if self._is_gitignored(rel_path):
                    continue

                # Skip files matched by user skip_graph rules
                skip_graph, _ = self._is_user_ignored(rel_path)
                if skip_graph:
                    continue

                yield filepath

    # ── File Processing ─────────────────────────────────

    def _process_file(self, filepath: Path) -> ParsedFile | None:
        """
        Process a single file: check modification time, read content,
        run structural extraction.

        Files on SKELETON_ONLY_PATH_PATTERNS get a 'skeleton_only' skip_reason;
        ContextGenerator will auto-summarise them without an LLM call.
        """
        try:
            stat = filepath.stat()
            size_bytes = stat.st_size
            last_modified = datetime.fromtimestamp(
                stat.st_mtime, tz=timezone.utc
            )
            rel_path = filepath.relative_to(self.project_root).as_posix()
            filename = filepath.name
            extension = filepath.suffix.lower()

            # ── Hard-skip specific filenames (lockfiles, etc.) ──
            if filename in HARD_SKIP_FILES:
                return None  # Don't even create a ParsedFile entry

            # ── Check incremental cache ──
            cached = self.cached_summaries.get(rel_path)
            is_changed = True
            if cached and cached.get("last_modified"):
                cached_mtime = cached["last_modified"]
                if cached_mtime.tzinfo is None:
                    cached_mtime = cached_mtime.replace(tzinfo=timezone.utc)
                is_changed = last_modified > cached_mtime

            content = None
            skip_reason = None
            skeleton = None

            # ── User skip_snapshot rule check ──
            _, skip_snapshot_user = self._is_user_ignored(rel_path)

            if not is_changed:
                skip_reason = "unchanged"
            elif skip_snapshot_user:
                skip_reason = "user_skip_snapshot"
            else:
                # ── Skeleton-only path patterns ──
                rel_lower = rel_path.replace("\\", "/").lower()
                is_skeleton_only = any(
                    pat in rel_lower for pat in SKELETON_ONLY_PATH_PATTERNS
                )

                # Attempt to read content
                try:
                    content = filepath.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    skip_reason = "unreadable"

                if content and is_skeleton_only:
                    skip_reason = "skeleton_only"  # ContextGenerator will auto-summarise

            # Run structural extraction on readable files
            if content:
                try:
                    skeleton = structural_extractor.extract(
                        rel_path, content, extension
                    )
                except Exception as e:
                    logger.warning(f"Skeleton extraction failed for {rel_path}: {e}")

                # ── Tiny file with zero structure → auto-summarise ──
                if (
                    skip_reason is None
                    and size_bytes <= _AUTO_SUMMARY_MAX_BYTES
                    and skeleton is not None
                    and not skeleton["functions"]
                    and not skeleton["classes"]
                ):
                    skip_reason = "tiny_no_structure"

            # Entry-point detection
            entry_points = set(self.parser_config.get("entry_points", _ENTRY_POINT_NAMES))
            is_entry = filename in entry_points

            return ParsedFile(
                file_path=rel_path,
                content=content,
                last_modified=last_modified,
                size_bytes=size_bytes,
                is_changed=is_changed,
                skip_reason=skip_reason,
                skeleton=skeleton,
                importance_score=0,
                is_entry_point=is_entry,
            )

        except PermissionError:
            logger.warning(f"Permission denied: {filepath}")
            return None
        except Exception as e:
            logger.warning(f"Error processing {filepath}: {e}")
            return None

    # ── Importance Scoring ──────────────────────────────

    def _compute_importance_scores(self, files: list[ParsedFile]) -> None:
        """
        Compute importance scores (0-100) for all parsed files.

        Scoring tiers:
        - 100: Entry points (main.py, index.ts, etc.)
        -  60: Core source files in app/, src/, lib/
        -  40: Config files (config.*, settings.*, .env*)
        -  20: Tests, docs, scripts
        -  10: Generated / vendor / other

        Connection count from the import graph boosts scores later
        in the pipeline (not here — graph isn't built yet).
        """
        # Use parser_config if provided, otherwise fallback to defaults
        core_dirs = set(self.parser_config.get("core_dirs", _CORE_DIRS))
        test_dirs = set(self.parser_config.get("test_dirs", _TEST_DIRS))

        for f in files:
            path = f["file_path"]
            parts = path.replace("\\", "/").split("/")
            filename = parts[-1] if parts else ""
            filename_lower = filename.lower()

            # Entry points get top score
            if f["is_entry_point"]:
                f["importance_score"] = 100
                continue

            # Check directory context
            dir_parts_lower = [p.lower() for p in parts[:-1]]

            # Tests / fixtures
            if any(d in test_dirs for d in dir_parts_lower):
                f["importance_score"] = 20
                continue

            # Config files
            if (
                filename_lower.startswith("config")
                or filename_lower.startswith("settings")
                or filename_lower.startswith(".env")
                or filename_lower in (
                    "setup.py", "setup.cfg", "pyproject.toml",
                    "package.json", "tsconfig.json", "vite.config.ts",
                    "webpack.config.js", "Makefile", "Dockerfile",
                )
            ):
                f["importance_score"] = 40
                continue

            # Core source directories
            if any(d in core_dirs for d in dir_parts_lower):
                f["importance_score"] = 60
                continue

            # Generated / vendor / low-value
            if any(
                d in ("vendor", "generated", "migrations", "alembic")
                for d in dir_parts_lower
            ):
                f["importance_score"] = 10
                continue

            # Default: moderate importance
            f["importance_score"] = 30

    # ── .gitignore Handling ─────────────────────────────

    def _load_gitignore(self) -> None:
        """Load .gitignore patterns from the project root."""
        gitignore_path = self.project_root / ".gitignore"
        if not gitignore_path.exists():
            return

        try:
            raw = gitignore_path.read_text(encoding="utf-8")
            for line in raw.splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    self._gitignore_patterns.append(line)
            logger.debug(
                f"Loaded {len(self._gitignore_patterns)} .gitignore patterns"
            )
        except Exception as e:
            logger.warning(f"Failed to read .gitignore: {e}")

    def _is_gitignored(self, rel_path: str) -> bool:
        """
        Simple .gitignore pattern matching.

        Handles common patterns:
        - Exact directory names (e.g., ``node_modules``)
        - Wildcard extensions (e.g., ``*.log``)
        - Path prefixes (e.g., ``dist/``)

        This is a simplified implementation — does not handle negation
        or complex glob patterns. For V1, this covers the vast majority
        of real-world .gitignore files.
        """
        parts = rel_path.replace("\\", "/").split("/")

        for pattern in self._gitignore_patterns:
            # Directory match (e.g., "node_modules" or "node_modules/")
            clean_pattern = pattern.rstrip("/")
            if clean_pattern in parts:
                return True

            # Extension match (e.g., "*.log")
            if pattern.startswith("*."):
                ext = pattern[1:]  # e.g., ".log"
                if rel_path.endswith(ext):
                    return True

            # Path prefix match (e.g., "dist/" or "build/")
            if pattern.endswith("/") and rel_path.startswith(clean_pattern + "/"):
                return True

            # Exact filename match
            if pattern == rel_path.split("/")[-1]:
                return True

        return False

    # ── File Tree Builder ───────────────────────────────

    @staticmethod
    def _add_to_tree(tree: dict, file_path: str) -> None:
        """
        Add a file path to the nested tree dictionary.

        Example:
            ``src/main.py`` → ``{"src": {"main.py": {}}}``
        """
        parts = file_path.split("/")
        current = tree
        for part in parts:
            if part not in current:
                current[part] = {}
            current = current[part]
