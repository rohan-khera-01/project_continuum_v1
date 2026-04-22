"""
Structural Extractor — AST + tree-sitter + regex fallback.

Extracts a structured skeleton from source files using the best available
method per language:
    * Python: stdlib `ast` module (exact class/function/import extraction)
    * JS/TS:  `tree-sitter` via `tree-sitter-languages`
    * Other:  regex-based structural extraction

Fallback chain per file:  AST → regex → raw content truncation
(never crash, always produce something)

The output skeleton is a JSON-serialisable dict stored in the DB's
`project_files.skeleton` JSONB column.
"""

import ast
import re
from typing import Any, TypedDict

from loguru import logger

# ── tree-sitter (lazy-loaded, graceful if unavailable) ──
_ts_available = False
_ts_parser = None
_ts_languages: dict[str, Any] = {}

try:
    from tree_sitter_languages import get_language, get_parser  # type: ignore[import-untyped]
    _ts_available = True
except ImportError:
    logger.warning(
        "tree-sitter-languages not installed — JS/TS AST extraction disabled. "
        "Install via: pip install tree-sitter-languages"
    )


# ── Type Definitions ────────────────────────────────────

class ClassInfo(TypedDict):
    name: str
    bases: list[str]
    methods: list[str]
    decorators: list[str]
    line: int


class FunctionInfo(TypedDict):
    name: str
    args: list[str]
    decorators: list[str]
    is_async: bool
    line: int


class ImportInfo(TypedDict):
    module: str
    names: list[str]
    line: int


class ExportInfo(TypedDict):
    name: str
    kind: str        # "function", "class", "variable", "default"
    line: int


class SkeletonResult(TypedDict):
    """Structural skeleton produced for each file."""
    classes: list[ClassInfo]
    functions: list[FunctionInfo]
    imports: list[ImportInfo]
    exports: list[ExportInfo]
    method_used: str         # "python_ast", "tree_sitter", "regex", "raw_truncation"
    line_count: int
    has_errors: bool         # True if the primary method failed and we fell back


# ── Extension → Language Mapping ─────────────────────────

_PYTHON_EXTENSIONS = frozenset({".py", ".pyw"})

_TREESITTER_LANG_MAP: dict[str, str] = {
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".rb": "ruby",
    ".java": "java",
    ".c": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".h": "c",
    ".hpp": "cpp",
    ".cs": "c_sharp",
}


class StructuralExtractor:
    """
    Extracts structural skeletons from source files.

    Usage:
        extractor = StructuralExtractor()
        skeleton = extractor.extract("app/main.py", source_code, ".py")
    """

    def extract(self, file_path: str, content: str, extension: str) -> SkeletonResult:
        """
        Extract a structural skeleton from file content.

        Selects the best method based on file extension, with automatic
        fallback on failure.

        Args:
            file_path: Relative path (for logging only).
            content: Full file content as string.
            extension: Lowercase file extension (e.g. ".py", ".ts").

        Returns:
            SkeletonResult dict — always succeeds, never raises.
        """
        line_count = content.count("\n") + 1 if content else 0

        # Python → ast module
        if extension in _PYTHON_EXTENSIONS:
            return self._extract_with_fallback(
                file_path, content, line_count,
                primary=lambda: self._extract_python_ast(content),
                primary_name="python_ast",
            )

        # JS/TS/Go/Rust/etc → tree-sitter (if available)
        ts_lang = _TREESITTER_LANG_MAP.get(extension)
        if ts_lang and _ts_available:
            return self._extract_with_fallback(
                file_path, content, line_count,
                primary=lambda: self._extract_tree_sitter(content, ts_lang),
                primary_name="tree_sitter",
            )

        # Everything else → regex
        return self._extract_with_fallback(
            file_path, content, line_count,
            primary=lambda: self._extract_regex(content, extension),
            primary_name="regex",
        )

    # ── Fallback Chain ──────────────────────────────────

    def _extract_with_fallback(
        self,
        file_path: str,
        content: str,
        line_count: int,
        primary,
        primary_name: str,
    ) -> SkeletonResult:
        """
        Try the primary extraction method, fall back to regex, then
        to raw truncation. Never raises.
        """
        # Try primary method
        try:
            result = primary()
            result["line_count"] = line_count
            result["method_used"] = primary_name
            result["has_errors"] = False
            return result
        except Exception as e:
            logger.warning(
                f"Primary extraction ({primary_name}) failed for {file_path}: {e}"
            )

        # Fallback 1: regex (if primary wasn't already regex)
        if primary_name != "regex":
            try:
                ext = file_path.rsplit(".", 1)[-1] if "." in file_path else ""
                result = self._extract_regex(content, f".{ext}")
                result["line_count"] = line_count
                result["method_used"] = "regex"
                result["has_errors"] = True
                logger.info(f"Regex fallback succeeded for {file_path}")
                return result
            except Exception as e2:
                logger.warning(f"Regex fallback also failed for {file_path}: {e2}")

        # Fallback 2: raw truncation (always succeeds)
        return SkeletonResult(
            classes=[],
            functions=[],
            imports=[],
            exports=[],
            method_used="raw_truncation",
            line_count=line_count,
            has_errors=True,
        )

    # ── Python AST Extraction ───────────────────────────

    def _extract_python_ast(self, content: str) -> SkeletonResult:
        """
        Use Python's built-in ast module for exact extraction.

        Raises SyntaxError on broken code (caught by fallback chain).
        """
        tree = ast.parse(content)

        classes: list[ClassInfo] = []
        functions: list[FunctionInfo] = []
        imports: list[ImportInfo] = []

        for node in ast.iter_child_nodes(tree):
            if isinstance(node, ast.ClassDef):
                classes.append(self._parse_python_class(node))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.append(self._parse_python_function(node))
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append(ImportInfo(
                        module=alias.name,
                        names=[alias.asname or alias.name],
                        line=node.lineno,
                    ))
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                names = [a.asname or a.name for a in node.names]
                imports.append(ImportInfo(
                    module=module,
                    names=names,
                    line=node.lineno,
                ))

        return SkeletonResult(
            classes=classes,
            functions=functions,
            imports=imports,
            exports=[],  # Python doesn't have explicit exports
            method_used="python_ast",
            line_count=0,
            has_errors=False,
        )

    def _parse_python_class(self, node: ast.ClassDef) -> ClassInfo:
        """Extract class info including methods, bases, and decorators."""
        bases = []
        for base in node.bases:
            if isinstance(base, ast.Name):
                bases.append(base.id)
            elif isinstance(base, ast.Attribute):
                bases.append(ast.unparse(base))
            else:
                bases.append(ast.unparse(base))

        methods = []
        for item in node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                methods.append(item.name)

        decorators = []
        for dec in node.decorator_list:
            if isinstance(dec, ast.Name):
                decorators.append(dec.id)
            elif isinstance(dec, ast.Attribute):
                decorators.append(ast.unparse(dec))
            elif isinstance(dec, ast.Call):
                decorators.append(ast.unparse(dec))

        return ClassInfo(
            name=node.name,
            bases=bases,
            methods=methods,
            decorators=decorators,
            line=node.lineno,
        )

    def _parse_python_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> FunctionInfo:
        """Extract function info including args and decorators."""
        args = []
        for arg in node.args.args:
            arg_str = arg.arg
            if arg.annotation:
                try:
                    arg_str += f": {ast.unparse(arg.annotation)}"
                except Exception:
                    pass
            args.append(arg_str)

        decorators = []
        for dec in node.decorator_list:
            try:
                decorators.append(ast.unparse(dec))
            except Exception:
                pass

        return FunctionInfo(
            name=node.name,
            args=args,
            decorators=decorators,
            is_async=isinstance(node, ast.AsyncFunctionDef),
            line=node.lineno,
        )

    # ── Tree-Sitter Extraction (JS/TS/etc) ──────────────

    def _extract_tree_sitter(self, content: str, language: str) -> SkeletonResult:
        """
        Use tree-sitter for language-agnostic AST extraction.

        tree-sitter is inherently more fault-tolerant — it produces partial
        ASTs for broken syntax, so this rarely fails.
        """
        parser = get_parser(language)
        tree = parser.parse(content.encode("utf-8"))
        root = tree.root_node

        classes: list[ClassInfo] = []
        functions: list[FunctionInfo] = []
        imports: list[ImportInfo] = []
        exports: list[ExportInfo] = []

        self._walk_ts_node(root, classes, functions, imports, exports, language)

        return SkeletonResult(
            classes=classes,
            functions=functions,
            imports=imports,
            exports=exports,
            method_used="tree_sitter",
            line_count=0,
            has_errors=root.has_error,
        )

    def _walk_ts_node(
        self,
        node,
        classes: list[ClassInfo],
        functions: list[FunctionInfo],
        imports: list[ImportInfo],
        exports: list[ExportInfo],
        language: str,
    ) -> None:
        """Recursively walk tree-sitter nodes extracting structural info."""
        ntype = node.type

        # ── Classes ──
        if ntype == "class_declaration":
            cls = self._parse_ts_class(node)
            if cls:
                classes.append(cls)
            return  # Don't recurse into class body for top-level scan

        # ── Functions ──
        if ntype in (
            "function_declaration",
            "method_definition",
            "arrow_function",
            "function",
        ):
            func = self._parse_ts_function(node)
            if func:
                functions.append(func)
            return

        # Variable declarations with arrow functions (const foo = () => {})
        if ntype == "lexical_declaration" or ntype == "variable_declaration":
            for child in node.children:
                if child.type == "variable_declarator":
                    name_node = child.child_by_field_name("name")
                    value_node = child.child_by_field_name("value")
                    if (
                        name_node
                        and value_node
                        and value_node.type == "arrow_function"
                    ):
                        functions.append(FunctionInfo(
                            name=name_node.text.decode("utf-8", errors="replace"),
                            args=self._ts_extract_params(value_node),
                            decorators=[],
                            is_async=any(
                                c.type == "async" for c in value_node.children
                            ),
                            line=node.start_point[0] + 1,
                        ))
            return

        # ── Imports ──
        if ntype == "import_statement" or ntype == "import_declaration":
            imp = self._parse_ts_import(node)
            if imp:
                imports.append(imp)
            return

        # ── Exports ──
        if ntype == "export_statement" or ntype == "export_declaration":
            exp = self._parse_ts_export(node)
            if exp:
                exports.append(exp)
            # Still recurse to find the exported function/class
            for child in node.children:
                self._walk_ts_node(
                    child, classes, functions, imports, exports, language
                )
            return

        # Recurse into children
        for child in node.children:
            self._walk_ts_node(
                child, classes, functions, imports, exports, language
            )

    def _parse_ts_class(self, node) -> ClassInfo | None:
        """Extract class info from a tree-sitter class_declaration node."""
        name_node = node.child_by_field_name("name")
        if not name_node:
            return None

        name = name_node.text.decode("utf-8", errors="replace")
        bases = []
        methods = []

        # Heritage / extends
        for child in node.children:
            if child.type == "class_heritage":
                for sub in child.children:
                    if sub.type == "extends_clause":
                        for val in sub.children:
                            if val.type == "identifier":
                                bases.append(
                                    val.text.decode("utf-8", errors="replace")
                                )

        # Class body → methods
        body_node = node.child_by_field_name("body")
        if body_node:
            for member in body_node.children:
                if member.type in ("method_definition", "public_field_definition"):
                    mn = member.child_by_field_name("name")
                    if mn:
                        methods.append(
                            mn.text.decode("utf-8", errors="replace")
                        )

        return ClassInfo(
            name=name,
            bases=bases,
            methods=methods,
            decorators=[],  # tree-sitter doesn't natively surface decorators
            line=node.start_point[0] + 1,
        )

    def _parse_ts_function(self, node) -> FunctionInfo | None:
        """Extract function info from a tree-sitter function node."""
        name_node = node.child_by_field_name("name")
        if not name_node:
            return None

        name = name_node.text.decode("utf-8", errors="replace")
        is_async = any(c.type == "async" for c in node.children)

        return FunctionInfo(
            name=name,
            args=self._ts_extract_params(node),
            decorators=[],
            is_async=is_async,
            line=node.start_point[0] + 1,
        )

    def _ts_extract_params(self, node) -> list[str]:
        """Extract parameter names from a tree-sitter function node."""
        params = []
        param_node = node.child_by_field_name("parameters")
        if not param_node:
            # Try formal_parameters
            for child in node.children:
                if child.type in ("formal_parameters", "required_parameter"):
                    param_node = child
                    break

        if param_node:
            for child in param_node.children:
                if child.type in (
                    "identifier",
                    "required_parameter",
                    "optional_parameter",
                    "rest_parameter",
                ):
                    text = child.text.decode("utf-8", errors="replace")
                    # Clean up TypeScript type annotations for display
                    if ":" in text:
                        text = text.split(":")[0].strip()
                    params.append(text)

        return params

    def _parse_ts_import(self, node) -> ImportInfo | None:
        """Extract import info from a tree-sitter import node."""
        source_node = node.child_by_field_name("source")
        if not source_node:
            # Fallback: look for string children
            for child in node.children:
                if child.type == "string":
                    source_node = child
                    break
        if not source_node:
            return None

        module = source_node.text.decode("utf-8", errors="replace").strip("'\"")
        names: list[str] = []

        for child in node.children:
            if child.type == "import_clause":
                for sub in child.children:
                    if sub.type == "identifier":
                        names.append(
                            sub.text.decode("utf-8", errors="replace")
                        )
                    elif sub.type == "named_imports":
                        for spec in sub.children:
                            if spec.type == "import_specifier":
                                n = spec.child_by_field_name("name")
                                if n:
                                    names.append(
                                        n.text.decode("utf-8", errors="replace")
                                    )
            elif child.type == "identifier":
                names.append(child.text.decode("utf-8", errors="replace"))

        return ImportInfo(
            module=module,
            names=names if names else ["*"],
            line=node.start_point[0] + 1,
        )

    def _parse_ts_export(self, node) -> ExportInfo | None:
        """Extract export info from a tree-sitter export node."""
        is_default = any(
            c.type == "default" or (c.type == "identifier" and c.text == b"default")
            for c in node.children
        )

        for child in node.children:
            if child.type == "function_declaration":
                name_node = child.child_by_field_name("name")
                return ExportInfo(
                    name=name_node.text.decode("utf-8", errors="replace") if name_node else "(anonymous)",
                    kind="default" if is_default else "function",
                    line=node.start_point[0] + 1,
                )
            if child.type == "class_declaration":
                name_node = child.child_by_field_name("name")
                return ExportInfo(
                    name=name_node.text.decode("utf-8", errors="replace") if name_node else "(anonymous)",
                    kind="default" if is_default else "class",
                    line=node.start_point[0] + 1,
                )
            if child.type in ("lexical_declaration", "variable_declaration"):
                for sub in child.children:
                    if sub.type == "variable_declarator":
                        name_node = sub.child_by_field_name("name")
                        if name_node:
                            return ExportInfo(
                                name=name_node.text.decode("utf-8", errors="replace"),
                                kind="variable",
                                line=node.start_point[0] + 1,
                            )

        return None

    # ── Regex Fallback Extraction ────────────────────────

    # Pre-compiled patterns for common constructs
    _RE_PY_CLASS = re.compile(
        r"^class\s+(\w+)\s*(?:\(([^)]*)\))?\s*:", re.MULTILINE
    )
    _RE_PY_FUNC = re.compile(
        r"^(?:async\s+)?def\s+(\w+)\s*\(([^)]*)\)", re.MULTILINE
    )
    _RE_PY_IMPORT = re.compile(
        r"^(?:from\s+([\w.]+)\s+)?import\s+(.+?)$", re.MULTILINE
    )
    _RE_JS_FUNC = re.compile(
        r"(?:export\s+)?(?:async\s+)?function\s+(\w+)\s*\(([^)]*)\)", re.MULTILINE
    )
    _RE_JS_CLASS = re.compile(
        r"class\s+(\w+)\s*(?:extends\s+(\w+))?\s*\{", re.MULTILINE
    )
    _RE_JS_IMPORT = re.compile(
        r"""import\s+(?:(?:\{[^}]*\}|[\w*]+)\s+from\s+)?['"]([^'"]+)['"]""",
        re.MULTILINE,
    )
    _RE_JS_ARROW = re.compile(
        r"(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s+)?\(?",
        re.MULTILINE,
    )
    _RE_GENERIC_FUNC = re.compile(
        r"(?:pub(?:lic)?\s+)?(?:static\s+)?(?:async\s+)?(?:fn|func|def|function|sub)\s+(\w+)",
        re.MULTILINE,
    )

    def _extract_regex(self, content: str, extension: str) -> SkeletonResult:
        """
        Regex-based structural extraction — works on any text file.

        Less precise than AST but never fails (even on broken syntax).
        """
        classes: list[ClassInfo] = []
        functions: list[FunctionInfo] = []
        imports: list[ImportInfo] = []

        is_python = extension in _PYTHON_EXTENSIONS
        is_js = extension in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")

        if is_python:
            # Python classes
            for m in self._RE_PY_CLASS.finditer(content):
                bases = [b.strip() for b in m.group(2).split(",")] if m.group(2) else []
                classes.append(ClassInfo(
                    name=m.group(1),
                    bases=bases,
                    methods=[],
                    decorators=[],
                    line=content[:m.start()].count("\n") + 1,
                ))

            # Python functions
            for m in self._RE_PY_FUNC.finditer(content):
                args = [a.strip() for a in m.group(2).split(",") if a.strip()]
                functions.append(FunctionInfo(
                    name=m.group(1),
                    args=args,
                    decorators=[],
                    is_async="async" in content[max(0, m.start() - 10):m.start()],
                    line=content[:m.start()].count("\n") + 1,
                ))

            # Python imports
            for m in self._RE_PY_IMPORT.finditer(content):
                module = m.group(1) or ""
                names = [n.strip().split(" as ")[0] for n in m.group(2).split(",")]
                imports.append(ImportInfo(
                    module=module,
                    names=names,
                    line=content[:m.start()].count("\n") + 1,
                ))

        elif is_js:
            # JS/TS classes
            for m in self._RE_JS_CLASS.finditer(content):
                classes.append(ClassInfo(
                    name=m.group(1),
                    bases=[m.group(2)] if m.group(2) else [],
                    methods=[],
                    decorators=[],
                    line=content[:m.start()].count("\n") + 1,
                ))

            # JS/TS functions
            for m in self._RE_JS_FUNC.finditer(content):
                args = [a.strip() for a in m.group(2).split(",") if a.strip()]
                functions.append(FunctionInfo(
                    name=m.group(1),
                    args=args,
                    decorators=[],
                    is_async="async" in content[max(0, m.start() - 10):m.start()],
                    line=content[:m.start()].count("\n") + 1,
                ))

            # JS/TS arrow function variables
            for m in self._RE_JS_ARROW.finditer(content):
                name = m.group(1)
                # Avoid duplicates with regular function matches
                if not any(f["name"] == name for f in functions):
                    functions.append(FunctionInfo(
                        name=name,
                        args=[],
                        decorators=[],
                        is_async="async" in content[max(0, m.start() - 10):m.end()],
                        line=content[:m.start()].count("\n") + 1,
                    ))

            # JS/TS imports
            for m in self._RE_JS_IMPORT.finditer(content):
                imports.append(ImportInfo(
                    module=m.group(1),
                    names=["*"],
                    line=content[:m.start()].count("\n") + 1,
                ))

        else:
            # Generic: try to find function-like definitions
            for m in self._RE_GENERIC_FUNC.finditer(content):
                functions.append(FunctionInfo(
                    name=m.group(1),
                    args=[],
                    decorators=[],
                    is_async=False,
                    line=content[:m.start()].count("\n") + 1,
                ))

        return SkeletonResult(
            classes=classes,
            functions=functions,
            imports=imports,
            exports=[],
            method_used="regex",
            line_count=0,
            has_errors=False,
        )


# ── Module-Level Singleton ──────────────────────────────
# Reuse across the pipeline — the extractor is stateless.
extractor = StructuralExtractor()
