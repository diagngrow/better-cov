"""Python source-language adapter."""

from __future__ import annotations

import ast
import hashlib
import io
import keyword
import tokenize
from collections import deque
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import cast

from better_cov.languages.base import (
    FunctionRange,
    ImportReference,
    LanguageAdapter,
    ScannedFiles,
    source_file_index,
)


def _from_import_reference(
    module: str,
    symbol: str,
    level: int,
) -> ImportReference:
    """Build a symbol or sibling-module reference from a from-import."""
    if module:
        return ImportReference(module, (symbol,), level)
    if symbol == "*":
        return ImportReference("", (symbol,), level)
    return ImportReference(symbol, level=level)


def _parse_import_module(raw_module: str) -> tuple[int, str] | None:
    """Return a relative-import level and module, or reject invalid syntax."""
    level = len(raw_module) - len(raw_module.lstrip("."))
    module = raw_module[level:]
    if not module:
        return (level, module) if level else None
    if any(
        not component.isidentifier() or keyword.iskeyword(component)
        for component in module.split(".")
    ):
        return None
    return level, module


def _clean_import_line(line: str) -> str:
    """Remove a Python comment from one import line."""
    return line.split("#", 1)[0].rstrip()


def _remove_line_continuation(line: str) -> str:
    """Remove a trailing explicit line-continuation marker."""
    return line[:-1].rstrip() if line.endswith("\\") else line


def _is_import_name(token: tokenize.TokenInfo) -> bool:
    """Return whether a token is a non-keyword Python import name."""
    return token.type == tokenize.NAME and not keyword.iskeyword(token.string)


def _parse_import_symbol(raw_symbol: str) -> str | None:
    """Return a valid imported name, alias target, or wildcard."""
    try:
        tokens = [
            token
            for token in tokenize.generate_tokens(io.StringIO(raw_symbol).readline)
            if token.type not in {tokenize.ENDMARKER, tokenize.NEWLINE, tokenize.NL}
        ]
    except (IndentationError, tokenize.TokenError):
        return None
    if len(tokens) == 1:
        token = tokens[0]
        if token.type == tokenize.OP and token.string == "*":
            return "*"
        return token.string if _is_import_name(token) else None
    if (
        len(tokens) == 3
        and _is_import_name(tokens[0])
        and tokens[1].type == tokenize.NAME
        and tokens[1].string == "as"
        and _is_import_name(tokens[2])
    ):
        return tokens[0].string
    return None


def _consume_import_continuation(
    lines: list[str],
    line_index: int,
    raw_symbols: str,
) -> tuple[str, int, bool]:
    """Consume continued import symbols and report whether they are complete."""
    continued = raw_symbols.endswith("\\")
    raw_symbols = _remove_line_continuation(raw_symbols)
    balance = raw_symbols.count("(") - raw_symbols.count(")")
    while (balance > 0 or continued) and line_index + 1 < len(lines):
        line_index += 1
        continuation = _clean_import_line(lines[line_index])
        continued = continuation.endswith("\\")
        continuation = _remove_line_continuation(continuation)
        raw_symbols = f"{raw_symbols} {continuation}"
        balance += continuation.count("(") - continuation.count(")")
    return raw_symbols, line_index, balance <= 0 and not continued


def _fallback_import_references(
    lines: list[str], line_index: int
) -> tuple[int, list[ImportReference]] | None:
    """Parse one fallback from-import and return its final line index."""
    line = _clean_import_line(lines[line_index])
    parts = line.lstrip().split(None, 3)
    if len(parts) != 4 or parts[0] != "from" or parts[2] != "import":
        return None
    parsed_module = _parse_import_module(parts[1])
    raw_symbols, end_line, complete = _consume_import_continuation(
        lines, line_index, parts[3]
    )
    if parsed_module is None or not complete:
        return end_line, []
    level, module = parsed_module
    symbols = raw_symbols.strip()
    if symbols.startswith("(") and symbols.endswith(")"):
        symbols = symbols[1:-1]
    references = []
    for raw_symbol in symbols.split(","):
        symbol = _parse_import_symbol(raw_symbol.strip())
        if symbol is not None:
            references.append(_from_import_reference(module, symbol, level))
    return end_line, references


def _extract_import_pairs_fallback(source: str) -> list[ImportReference]:
    """Extract from-import references from syntax-invalid source."""
    references: list[ImportReference] = []
    lines = source.splitlines()
    line_index = 0
    while line_index < len(lines):
        parsed = _fallback_import_references(lines, line_index)
        if parsed is None:
            line_index += 1
            continue
        end_line, import_references = parsed
        references.extend(import_references)
        line_index = end_line + 1
    return references


def _extract_import_pairs(source: str) -> list[ImportReference]:
    """Extract import references using the AST or line-based fallback."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _extract_import_pairs_fallback(source)
    return _tree_imports(tree)


_Extraction = tuple[tuple[FunctionRange, ...], tuple[ImportReference, ...]]
#: Ranges and imports of recently parsed sources, by digest: a file is parsed once
#: for both (the coverage report asks for its ranges after the scan asked for imports).
_EXTRACTIONS: dict[bytes, _Extraction] = {}
_EXTRACTIONS_LIMIT = 4096


def _digest(source: str) -> bytes:
    return hashlib.blake2b(source.encode("utf-8", "surrogatepass"), digest_size=16).digest()


def _remember(key: bytes, extraction: _Extraction) -> None:
    if len(_EXTRACTIONS) >= _EXTRACTIONS_LIMIT:
        _EXTRACTIONS.clear()
    _EXTRACTIONS[key] = extraction


def _extraction(source: str) -> _Extraction:
    key = _digest(source)
    cached = _EXTRACTIONS.get(key)
    if cached is not None:
        return cached
    try:
        tree = ast.parse(source)
    except SyntaxError:
        extraction: _Extraction = ((), tuple(_extract_import_pairs_fallback(source)))
    else:
        extraction = _scan(tree)
    _remember(key, extraction)
    return extraction


def _scan(tree: ast.AST) -> _Extraction:
    """Function ranges and imports in one breadth-first pass over the tree.

    Same results as ``_FunctionRangeVisitor`` (ranges sorted by start line) and as
    ``ast.walk`` for imports (breadth-first order), without walking the tree twice.
    """
    ranges: list[FunctionRange] = []
    references: list[ImportReference] = []
    pending: deque[tuple[ast.AST, str | None]] = deque([(tree, None)])
    while pending:
        node, owner = pending.popleft()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = f"{owner}.{node.name}" if owner else node.name
            ranges.append(FunctionRange(name, node.lineno, getattr(node, "end_lineno", node.lineno)))
            child_owner: str | None = None
        elif isinstance(node, ast.ClassDef):
            child_owner = node.name
        else:
            child_owner = owner
            if isinstance(node, ast.Import):
                references.extend(ImportReference(alias.name) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                references.extend(
                    _from_import_reference(module, alias.name, node.level) for alias in node.names
                )
        pending.extend((child, child_owner) for child in ast.iter_child_nodes(node))
    ranges.sort(key=lambda item: item.start)
    return tuple(ranges), tuple(references)


def _tree_imports(tree: ast.AST) -> list[ImportReference]:
    references: list[ImportReference] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            references.extend(ImportReference(alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            references.extend(
                _from_import_reference(module, alias.name, node.level)
                for alias in node.names
            )
    return references


class PythonLanguageAdapter(LanguageAdapter):

    extracts_in_one_parse = True
    @property
    def name(self) -> str:
        """Return the adapter's language name."""
        return "python"

    @property
    def extensions(self) -> frozenset[str]:
        """Return file extensions supported by the adapter."""
        return frozenset({".py"})

    def extract_function_ranges(self, source: str, suffix: str) -> list[FunctionRange]:
        """Extract function ranges from valid Python source."""
        return list(_extraction(source)[0])

    def extract_imports(self, source: str, suffix: str) -> list[ImportReference]:
        """Extract imported symbols from Python source."""
        return list(_extraction(source)[1])

    def analysis_snapshot(self, source: str, suffix: str) -> object | None:
        """Share the single-parse extraction of ``source`` with the main process."""
        key = _digest(source)
        extraction = _EXTRACTIONS.get(key)
        return None if extraction is None else (key, extraction)

    def restore_analysis(self, snapshot: object) -> None:
        """Store an extraction computed by a worker process."""
        key, extraction = cast(tuple[bytes, _Extraction], snapshot)
        _remember(key, extraction)

    def resolve_import(
        self,
        module: str,
        importer: Path,
        source_files: list[Path],
        source_dirs: list[Path],
    ) -> Path | None:
        """Resolve a Python module against the scanned source files."""
        relative_level = len(module) - len(module.lstrip("."))
        module_name = module[relative_level:]
        if relative_level:
            target = importer.parent
            for _ in range(relative_level - 1):
                target = target.parent
            if module_name:
                target = target.joinpath(*module_name.split("."))
            files = source_file_index(source_files)
            candidates = (
                (target.with_suffix(".py"), target / "__init__.py")
                if module_name
                else (target / "__init__.py",)
            )
            return next(
                (
                    files[normalized]
                    for candidate in candidates
                    if (normalized := candidate.resolve(strict=False)) in files
                ),
                None,
            )
        candidates = (
            f"{module_name.replace('.', '/')}.py",
            f"{module_name.replace('.', '/')}/__init__.py",
        )
        if isinstance(source_files, ScannedFiles):
            index = source_files.derived(
                "python_path_suffix_index", lambda: _build_path_suffix_index(source_files)
            )
        else:
            index = _path_suffix_index(tuple(source_files))
        return next((index[candidate] for candidate in candidates if candidate in index), None)


@lru_cache(maxsize=32)
def _path_suffix_index(source_files: tuple[Path, ...]) -> dict[str, Path]:
    """Map every path suffix to the first scanned file ending with it, built once per scan."""
    return _build_path_suffix_index(source_files)


def _build_path_suffix_index(source_files: Iterable[Path]) -> dict[str, Path]:
    index: dict[str, Path] = {}
    for source_file in source_files:
        parts = str(source_file).replace("\\", "/").split("/")
        for position in range(len(parts)):
            index.setdefault("/".join(parts[position:]), source_file)
    return index
