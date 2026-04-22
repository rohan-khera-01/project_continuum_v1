"""
Import Graph Builder — Deterministic code dependency graph.

Builds a directed import/reference graph from the structural skeletons
produced by the FileParser. Entirely deterministic — no LLM calls.

Runs early in the pipeline (after FileParser, before ContextGenerator)
so downstream agents can leverage graph data for importance scoring,
token budgets, and context ordering.

Output format:
    {
        "nodes": {
            "app/main.py": {
                "imports": ["app/config", "app/database"],
                "imported_by": ["app/api/routes"],
                "connection_count": 3
            }
        },
        "edges": [
            {"from": "app/main.py", "to": "app/config.py", "kind": "import"}
        ]
    }
"""

import os
from typing import TypedDict

from loguru import logger

from app.agents.file_parser import ParsedFile


# ── Type Definitions ────────────────────────────────────

class GraphNode(TypedDict):
    """A single node in the import graph."""
    file_path: str
    imports: list[str]          # Files this node imports
    imported_by: list[str]      # Files that import this node
    connection_count: int       # len(imports) + len(imported_by)


class GraphEdge(TypedDict):
    """A directed edge in the import graph."""
    source: str                 # Importing file
    target: str                 # Imported file
    kind: str                   # "import", "from_import", "require"


class ImportGraphResult(TypedDict):
    """Complete output of the ImportGraphBuilder."""
    nodes: dict[str, GraphNode]      # file_path → node data
    edges: list[GraphEdge]
    total_nodes: int
    total_edges: int
    entry_points: list[str]          # Files with 0 inbound edges or marked as entry


class ImportGraphBuilder:
    """
    Builds a deterministic code dependency graph from parsed files.

    Uses the import statements extracted by StructuralExtractor to build
    a directed graph with connection counts per node.

    Usage:
        builder = ImportGraphBuilder(parsed_files, project_root)
        graph = builder.build()
    """

    def __init__(
        self,
        files: list[ParsedFile],
        project_root: str,
    ):
        self.files = files
        self.project_root = project_root
        # Build a lookup: normalised file path → actual relative path
        self._path_lookup: dict[str, str] = {}
        self._build_path_lookup()

    def build(self) -> ImportGraphResult:
        """
        Build the import graph from parsed file skeletons.

        Returns:
            ImportGraphResult with nodes, edges, and statistics.
        """
        logger.info(f"ImportGraphBuilder: processing {len(self.files)} files")

        nodes: dict[str, GraphNode] = {}
        edges: list[GraphEdge] = []

        # Initialise nodes for all files
        for f in self.files:
            fp = f["file_path"]
            nodes[fp] = GraphNode(
                file_path=fp,
                imports=[],
                imported_by=[],
                connection_count=0,
            )

        # Process each file's imports from skeleton
        for f in self.files:
            skeleton = f.get("skeleton")
            if not skeleton:
                continue

            source_path = f["file_path"]
            seen_targets: set[str] = set()

            for imp in skeleton.get("imports", []):
                module = imp.get("module", "")
                if not module:
                    continue

                # Resolve the import to a file in the project
                resolved = self._resolve_import(module, source_path)
                if resolved and resolved != source_path and resolved not in seen_targets:
                    seen_targets.add(resolved)

                    # Add edge
                    edges.append(GraphEdge(
                        source=source_path,
                        target=resolved,
                        kind="import",
                    ))

                    # Update node connections
                    if source_path in nodes:
                        nodes[source_path]["imports"].append(resolved)
                    if resolved in nodes:
                        nodes[resolved]["imported_by"].append(source_path)

        # Compute connection counts
        for node in nodes.values():
            node["connection_count"] = len(node["imports"]) + len(node["imported_by"])

        # Identify entry points (marked or zero inbound edges)
        entry_points = [
            fp for fp, node in nodes.items()
            if len(node["imported_by"]) == 0 or any(
                f["file_path"] == fp and f.get("is_entry_point", False)
                for f in self.files
            )
        ]

        result = ImportGraphResult(
            nodes=nodes,
            edges=edges,
            total_nodes=len(nodes),
            total_edges=len(edges),
            entry_points=entry_points,
        )

        logger.info(
            f"ImportGraphBuilder done: {len(nodes)} nodes, {len(edges)} edges, "
            f"{len(entry_points)} entry points"
        )
        return result

    # ── Path Lookup ─────────────────────────────────────

    def _build_path_lookup(self) -> None:
        """
        Build a normalised path lookup for fast import resolution.

        Maps multiple key variants to the actual file path:
        - "app/main" → "app/main.py"
        - "app.main" → "app/main.py"
        - "main" → "app/main.py" (basename match, lower priority)
        """
        for f in self.files:
            fp = f["file_path"]  # e.g. "backend/app/main.py"

            # Exact path (without extension)
            base, _ext = os.path.splitext(fp)
            self._path_lookup[base] = fp

            # Dot-notation (Python-style: app.main → app/main)
            dot_key = base.replace("/", ".")
            self._path_lookup[dot_key] = fp

            # Also store with extension for exact matches
            self._path_lookup[fp] = fp

            # Basename without extension for loose matching
            # Only if not already taken (first file wins)
            basename = os.path.basename(base)
            if basename not in self._path_lookup:
                self._path_lookup[basename] = fp

    def _resolve_import(self, module: str, source_path: str) -> str | None:
        """
        Resolve an import module string to a project file path.

        Handles:
        - Python: "app.config" → "app/config.py"
        - JS/TS:  "./utils" → "src/utils.ts"  (relative)
        - JS/TS:  "../config" → "config.ts" (parent-relative)

        Returns None if the import can't be resolved to a project file
        (e.g. stdlib, third-party packages).
        """
        if not module:
            return None

        # Skip obvious third-party / stdlib imports
        if self._is_external_import(module):
            return None

        # Try relative path resolution (./foo, ../foo)
        if module.startswith("."):
            resolved = self._resolve_relative_import(module, source_path)
            if resolved:
                return resolved

        # Handle @/ path alias (Next.js / TypeScript tsconfig paths)
        # e.g. "@/components/Button" → look for "components/Button" in various roots
        if module.startswith("@/"):
            alias_path = module[2:]  # strip "@/"
            resolved = self._resolve_alias_import(alias_path)
            if resolved:
                return resolved

        # Try dot-notation (Python: app.config)
        dot_key = module
        if dot_key in self._path_lookup:
            return self._path_lookup[dot_key]

        # Try as path with forward slashes
        slash_key = module.replace(".", "/")
        if slash_key in self._path_lookup:
            return self._path_lookup[slash_key]

        # Try basename match (loose)
        basename = module.rsplit(".", 1)[-1] if "." in module else module
        basename = basename.rsplit("/", 1)[-1] if "/" in basename else basename
        if basename in self._path_lookup:
            return self._path_lookup[basename]

        return None

    def _resolve_relative_import(self, module: str, source_path: str) -> str | None:
        """Resolve a relative import like ./foo or ../bar."""
        source_dir = os.path.dirname(source_path)

        # Remove leading ./ or count ../ levels
        clean = module
        while clean.startswith("./"):
            clean = clean[2:]

        levels_up = 0
        while clean.startswith("../"):
            levels_up += 1
            clean = clean[3:]

        if clean.startswith("."):
            # Single dot prefix (e.g. ".config")
            clean = clean[1:]

        # Navigate up
        base_dir = source_dir
        for _ in range(levels_up):
            base_dir = os.path.dirname(base_dir)

        # Build candidate path
        candidate = os.path.join(base_dir, clean).replace("\\", "/") if base_dir else clean

        # Try with various extensions
        if candidate in self._path_lookup:
            return self._path_lookup[candidate]

        # Try common JS/TS patterns: ./foo → foo/index.ts
        index_candidate = f"{candidate}/index"
        if index_candidate in self._path_lookup:
            return self._path_lookup[index_candidate]

        return None

    def _resolve_alias_import(self, alias_path: str) -> str | None:
        """
        Resolve a TypeScript/Next.js @/ path alias to a project file.

        "@/" typically maps to the project src root. We try common
        root prefixes (src/, frontend/, frontend/src/, app/, etc.)
        before falling back to a bare basename match.
        """
        _COMMON_ROOTS = [
            "",             # bare: "components/Button" → components/Button.tsx
            "src/",
            "frontend/",
            "frontend/src/",
            "app/",
            "client/",
        ]

        for root in _COMMON_ROOTS:
            candidate = f"{root}{alias_path}"
            if candidate in self._path_lookup:
                return self._path_lookup[candidate]
            # Also try with trailing /index
            index_candidate = f"{candidate}/index"
            if index_candidate in self._path_lookup:
                return self._path_lookup[index_candidate]

        # Basename fallback — catches cases where the exact path root differs
        basename = alias_path.rsplit("/", 1)[-1]
        if basename in self._path_lookup:
            return self._path_lookup[basename]

        return None

    @staticmethod
    def _is_external_import(module: str) -> bool:
        """
        Heuristic: is this import from an external package?

        Returns True for stdlib, node_modules, pip packages.
        Returns False for relative imports or internal path aliases.
        """
        # Relative imports are always internal
        if module.startswith("."):
            return False

        # "@/" is a TypeScript/Next.js path alias (e.g. @/components/Button)
        # These are INTERNAL imports, not npm packages — treat as resolvable.
        if module.startswith("@/"):
            return False

        # Common Python stdlib / third-party indicators
        _KNOWN_EXTERNAL_PREFIXES = (
            "os", "sys", "re", "json", "typing", "pathlib", "datetime",
            "collections", "functools", "itertools", "abc", "io", "math",
            "hashlib", "uuid", "logging", "unittest", "asyncio", "time",
            "subprocess", "shutil", "copy", "enum", "dataclasses",
            # Common third-party
            "fastapi", "pydantic", "sqlalchemy", "alembic", "langchain",
            "langchain_core", "langchain_ollama", "loguru", "httpx",
            "uvicorn", "starlette", "git", "watchdog",
            # JS/TS third-party
            "react", "next", "express", "vue", "angular",
            "axios", "lodash", "moment", "dayjs",
            "node:", "fs", "path", "http", "https", "url",
        )

        first_part = module.split(".")[0].split("/")[0]

        # Scoped npm packages like @radix-ui/react-dialog, @tanstack/react-query
        # These start with "@" but NOT "@/" (which we handled above)
        if first_part.startswith("@"):
            return True

        return first_part in _KNOWN_EXTERNAL_PREFIXES


def boost_importance_from_graph(
    files: list[ParsedFile],
    graph: ImportGraphResult,
) -> None:
    """
    Boost file importance scores based on graph connectivity.

    Files imported by many others get a proportional boost.
    Called after graph building to refine the initial heuristic scores.
    """
    if not graph["nodes"]:
        return

    max_connections = max(
        (n["connection_count"] for n in graph["nodes"].values()),
        default=1,
    )
    if max_connections == 0:
        return

    for f in files:
        fp = f["file_path"]
        node = graph["nodes"].get(fp)
        if not node:
            continue

        # Boost: files with high connectivity get up to +20 points
        # (capped at 100)
        conn = node["connection_count"]
        boost = int((conn / max_connections) * 20)

        # Files with many importers are especially important
        imported_by_count = len(node["imported_by"])
        if imported_by_count >= 5:
            boost += 10
        elif imported_by_count >= 3:
            boost += 5

        new_score = min(100, f["importance_score"] + boost)
        if new_score != f["importance_score"]:
            f["importance_score"] = new_score
