"""PHP adapter: Tree-sitter extraction and Composer PSR-4 import resolution.

Using a class counts for its whole file (no symbols): a PHP file declares one class. A
class is used through ``use``, but also without it: from the same namespace, by its
fully qualified name, as a trait pulled into a class body.

Every ``composer.json`` under the source roots and in their parent directories gives its
PSR-4 rules (``vendor/``, ``node_modules/`` and ``.git/`` excluded). Among the rules whose
prefix matches a class and whose target file is scanned, the longest prefix wins, then
the ``composer.json`` of the importer or of its nearest parent directory, then the
shallowest one, then the alphabetical path.
"""

from __future__ import annotations

import hashlib
import json
import os
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import cast

from tree_sitter import Language, Node, Parser, Query, QueryCursor

from better_cov.languages.base import (
    FunctionRange,
    ImportReference,
    LanguageAdapter,
    source_file_index,
)


@lru_cache(maxsize=1)
def _php_language() -> Language:
    # Loaded on first use: ``auto`` declares every adapter, most runs never parse this language.
    import tree_sitter_php

    return Language(tree_sitter_php.language_php())
_CLASS_LIKE = {
    "class_declaration",
    "interface_declaration",
    "trait_declaration",
    "enum_declaration",
}
_COMPOSER_FILE = "composer.json"
_AUTOLOAD_SECTIONS = ("autoload", "autoload-dev")
_COMPOSER_IGNORED_DIRS = frozenset({"vendor", "node_modules", ".git"})
#: Names that never designate a class of the project.
_NOT_CLASSES = frozenset(
    {
        "self", "static", "parent", "array", "callable", "iterable", "object", "mixed",
        "void", "null", "never", "bool", "false", "true", "int", "float", "string",
    }
)
#: Nodes whose ``name``/``qualified_name`` children are class names.
_CLASS_LISTS = {"base_clause", "class_interface_clause", "use_declaration", "named_type"}
_SCOPED = {
    "scoped_call_expression",
    "class_constant_access_expression",
    "scoped_property_access_expression",
}
#: ``relative_name`` is ``namespace\Sub\X``: relative to the current namespace.
_NAMES = {"name", "qualified_name", "relative_name"}


@dataclass(frozen=True)
class Psr4Rule:
    """One PSR-4 namespace prefix mapped to a base directory."""

    prefix: str
    directory: Path


@dataclass(frozen=True)
class _ComposerRule:
    """A PSR-4 rule with the ``composer.json`` declaring it and its rank in the file."""

    rule: Psr4Rule
    composer_dir: Path
    position: int


def _parse(source: str) -> tuple[Node, bytes]:
    data = source.encode("utf-8")
    return Parser(_php_language()).parse(data).root_node, data


def _text(node: Node | None, data: bytes) -> str:
    return "" if node is None else data[node.start_byte : node.end_byte].decode("utf-8")


def _nodes(root: Node) -> Iterator[Node]:
    """Iterate over named nodes in source order."""
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def _owner_name(method: Node, data: bytes) -> str:
    """Name of the class, interface, trait or enum declaring a method."""
    owner = method.parent.parent if method.parent is not None else None
    if owner is None or owner.type not in _CLASS_LIKE:
        return ""
    return _text(owner.child_by_field_name("name"), data)


def _function_name(node: Node, data: bytes) -> str:
    name = _text(node.child_by_field_name("name"), data)
    if node.type == "method_declaration":
        owner = _owner_name(node, data)
        return f"{owner}.{name}" if owner and name else name
    return name


def _join(*parts: str) -> str:
    return "\\".join(part.strip("\\") for part in parts if part.strip("\\"))


def _imported_classes(declaration: Node, data: bytes) -> list[str]:
    """Fully qualified class names imported by one ``use`` declaration."""
    return [name for name, _ in _imported_aliases(declaration, data)]


def _imported_aliases(declaration: Node, data: bytes) -> list[tuple[str, str]]:
    """``(fully qualified class name, local alias)`` pairs of one ``use`` declaration."""
    if any(child.type in {"function", "const"} for child in declaration.children):
        return []  # ``use function`` / ``use const`` do not import classes.
    group = declaration.child_by_field_name("body")
    if group is None:
        clauses = [child for child in declaration.named_children if child.type == "namespace_use_clause"]
        prefix = ""
    else:
        clauses = [child for child in group.named_children if child.type == "namespace_use_clause"]
        prefix = next(
            (_text(child, data) for child in declaration.named_children if child.type == "namespace_name"),
            "",
        )
    names: list[tuple[str, str]] = []
    for clause in clauses:
        if clause.child_by_field_name("type") is not None:
            continue  # ``function`` / ``const`` item inside a grouped class ``use``.
        parts = [child for child in clause.named_children if child.type in {"qualified_name", "name"}]
        if parts:
            name = _join(prefix, _text(parts[0], data))
            alias = _text(parts[1], data) if len(parts) > 1 else name.rpartition("\\")[2]
            names.append((name, alias))
    return names


def _first_named(node: Node) -> Node | None:
    """The first named child that is not a comment (``new /* why */ Money()``)."""
    return next((child for child in node.named_children if not child.is_extra), None)


def _class_name_nodes(node: Node) -> Iterator[Node]:
    """Yield the nodes of ``node`` itself that name a class (not its descendants)."""
    if node.type in _CLASS_LISTS:
        yield from (child for child in node.named_children if child.type in _NAMES)
    elif node.type == "object_creation_expression":
        first = _first_named(node)
        if first is not None and first.type in _NAMES:
            yield first
    elif node.type in _SCOPED:
        scope = node.child_by_field_name("scope") or _first_named(node)
        if scope is not None and scope.type in _NAMES:
            yield scope
    elif node.type == "binary_expression":
        operator = node.child_by_field_name("operator")
        right = node.child_by_field_name("right")
        if (
            operator is not None
            and operator.type == "instanceof"
            and right is not None
            and right.type in _NAMES
        ):
            yield right
    elif node.type == "attribute":
        first = _first_named(node)
        if first is not None and first.type in _NAMES:
            yield first


def _qualify(written: str, namespace: str, aliases: dict[str, str]) -> str | None:
    """Fully qualified class name of a name written in the code, ``None`` if not a class."""
    if written.startswith("\\"):
        return written.strip("\\") or None
    if written.lower().startswith("namespace\\"):
        # ``namespace\Sub\X``: never an alias, always below the current namespace.
        return _join(namespace, written[len("namespace\\") :]) or None
    head, _, rest = written.partition("\\")
    if not rest and head.lower() in _NOT_CLASSES:
        return None
    imported = aliases.get(head.lower())
    if imported is not None:
        return _join(imported, rest)
    return _join(namespace, written)


_FUNCTIONS = frozenset({"function_definition", "method_declaration"})
#: Every node type read by the extraction: found by one Tree-sitter query, in C.
_SEARCHED = frozenset(
    {
        *_FUNCTIONS,
        "namespace_use_declaration",
        *_CLASS_LISTS,
        "object_creation_expression",
        *_SCOPED,
        "binary_expression",
        "attribute",
    }
)
_Extraction = tuple[tuple[FunctionRange, ...], tuple[ImportReference, ...]]
#: Ranges and imports of recently parsed sources, by digest: one parse for both.
_EXTRACTIONS: dict[bytes, _Extraction] = {}
_EXTRACTIONS_LIMIT = 4096


@lru_cache(maxsize=1)
def _query() -> Query:
    return Query(_php_language(), " ".join(f"({kind}) @node" for kind in sorted(_SEARCHED)))


def _digest(source: str) -> bytes:
    return hashlib.blake2b(source.encode("utf-8", "surrogatepass"), digest_size=16).digest()


def _remember(key: bytes, extraction: _Extraction) -> None:
    if len(_EXTRACTIONS) >= _EXTRACTIONS_LIMIT:
        _EXTRACTIONS.clear()
    _EXTRACTIONS[key] = extraction


def _namespaces(root: Node, data: bytes) -> list[tuple[int, int, str, int]]:
    """``(start byte, end byte, namespace, block)`` of each top-level statement, in
    order: a ``namespace X;`` statement applies to the statements after it, a bracketed
    one to its body. ``block`` numbers the namespace declarations: ``use`` imports only
    apply within their own block."""
    spans: list[tuple[int, int, str, int]] = []
    namespace = ""
    block = 0
    for child in root.named_children:
        if child.type == "namespace_definition":
            block += 1
            name = _text(child.child_by_field_name("name"), data)
            body = child.child_by_field_name("body")
            if body is None:
                namespace = name
            else:
                spans.append((body.start_byte, body.end_byte, name, block))
                # Statements after a bracketed block are global code: a new block.
                namespace = ""
                block += 1
            continue
        spans.append((child.start_byte, child.end_byte, namespace, block))
    return spans


def _extraction(source: str) -> _Extraction:
    """Function ranges and used classes of a file, from one parse and one query."""
    key = _digest(source)
    cached = _EXTRACTIONS.get(key)
    if cached is not None:
        return cached
    root, data = _parse(source)
    found = QueryCursor(_query()).captures(root).get("node", [])
    nodes = sorted(found, key=lambda node: (node.start_byte, -node.end_byte))
    spans = _namespaces(root, data)
    starts = [start for start, _, _, _ in spans]
    ranges: list[FunctionRange] = []
    names: list[str] = []
    aliases_by_block: dict[int, dict[str, str]] = {}
    for node in nodes:
        if node.type in _FUNCTIONS:
            if node.child_by_field_name("body") is None:
                continue  # abstract or interface method
            name = _function_name(node, data)
            if name:
                ranges.append(FunctionRange(name, node.start_point.row + 1, node.end_point.row + 1))
            continue
        position = bisect_right(starts, node.start_byte) - 1
        if position < 0 or node.end_byte > spans[position][1]:
            continue  # outside any statement (the name of a ``namespace`` line)
        _, _, namespace, block = spans[position]
        aliases = aliases_by_block.setdefault(block, {})
        if node.type == "namespace_use_declaration":
            for name, alias in _imported_aliases(node, data):
                names.append(name)
                aliases[alias.lower()] = name
            continue
        for name_node in _class_name_nodes(node):
            qualified = _qualify(_text(name_node, data), namespace, aliases)
            if qualified:
                names.append(qualified)
    extraction = (tuple(ranges), tuple(ImportReference(name) for name in dict.fromkeys(names)))
    _remember(key, extraction)
    return extraction


def _composer_files(roots: list[Path]) -> list[Path]:
    """``composer.json`` files below the roots and in their parent directories, sorted."""
    found: set[Path] = set()
    for root in roots:
        for parent in (root, *root.parents):
            candidate = parent / _COMPOSER_FILE
            if candidate.is_file():
                found.add(candidate)
        if not root.is_dir():
            continue
        for current, directories, names in os.walk(root):
            directories[:] = sorted(d for d in directories if d not in _COMPOSER_IGNORED_DIRS)
            if _COMPOSER_FILE in names:
                found.add(Path(current, _COMPOSER_FILE))
    return sorted(found, key=str)


def _composer_rules(roots: list[Path]) -> tuple[_ComposerRule, ...]:
    rules: list[_ComposerRule] = []
    for composer in _composer_files(roots):
        try:
            mtime = composer.stat().st_mtime_ns
        except OSError:
            continue
        for position, rule in enumerate(_psr4_rules(composer, mtime)):
            rules.append(_ComposerRule(rule, composer.parent, position))
    return tuple(rules)


def _matches(class_name: str, prefix: str) -> bool:
    return not prefix or class_name == prefix or class_name.startswith(prefix + "\\")


def _rank(rule: _ComposerRule, importer_dir: Path) -> tuple[int, int, int, int, str, int]:
    """Sort key of a matching rule: longest prefix, nearest parent ``composer.json``,
    shallowest, alphabetical, then its order in its file."""
    directory = rule.composer_dir
    near = directory == importer_dir or directory in importer_dir.parents
    return (
        -len(rule.rule.prefix),
        0 if near else 1,
        -len(directory.parts) if near else 0,
        len(directory.parts),
        str(directory),
        rule.position,
    )


@lru_cache(maxsize=64)
def _psr4_rules(composer: Path, mtime_ns: int) -> tuple[Psr4Rule, ...]:
    """PSR-4 rules of a ``composer.json``, longest prefix first (cached per version)."""
    try:
        config = json.loads(composer.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ()
    rules: list[Psr4Rule] = []
    for section in _AUTOLOAD_SECTIONS:
        autoload = config.get(section) if isinstance(config, dict) else None
        mapping = autoload.get("psr-4") if isinstance(autoload, dict) else None
        if isinstance(mapping, dict):
            rules.extend(_mapping_rules(composer.parent, mapping))
    return tuple(sorted(rules, key=lambda rule: len(rule.prefix), reverse=True))


def _mapping_rules(project: Path, mapping: dict[object, object]) -> list[Psr4Rule]:
    """Rules of one ``psr-4`` mapping: a prefix maps to one directory or a list of them."""
    rules: list[Psr4Rule] = []
    for prefix, directories in mapping.items():
        if not isinstance(prefix, str):
            continue
        listed = [directories] if isinstance(directories, str) else directories or []
        for directory in listed if isinstance(listed, list) else []:
            if isinstance(directory, str):
                rules.append(Psr4Rule(prefix.strip("\\"), project / directory))
    return rules


def _candidates(class_name: str, rules: tuple[Psr4Rule, ...]) -> Iterator[Path]:
    """Files that PSR-4 maps a fully qualified class name to, best rule first."""
    for rule in rules:
        if rule.prefix and not (class_name == rule.prefix or class_name.startswith(rule.prefix + "\\")):
            continue
        relative = class_name[len(rule.prefix) :].strip("\\")
        if relative:
            yield rule.directory.joinpath(*relative.split("\\")).with_suffix(".php")


class PhpLanguageAdapter(LanguageAdapter):
    """PHP source analysis resolved with the project's Composer PSR-4 autoload rules."""

    # PHPUnit usually runs in a container: report paths are relative to its own root.
    locates_report_files = True
    extracts_in_one_parse = True

    @property
    def name(self) -> str:
        return "php"

    @property
    def extensions(self) -> frozenset[str]:
        return frozenset({".php"})

    def extract_function_ranges(self, source: str, suffix: str) -> list[FunctionRange]:
        return list(_extraction(source)[0])

    def analysis_snapshot(self, source: str, suffix: str) -> object | None:
        """Share the single-parse extraction of ``source`` with the main process."""
        key = _digest(source)
        extraction = _EXTRACTIONS.get(key)
        return None if extraction is None else (key, extraction)

    def restore_analysis(self, snapshot: object) -> None:
        """Store an extraction computed by a worker process."""
        key, extraction = cast(tuple[bytes, _Extraction], snapshot)
        _remember(key, extraction)

    def __init__(self) -> None:
        # Composer rules of the last scan: ``(files, file count, roots, rules)``.
        self._rules_cache: tuple[list[Path], int, tuple[Path, ...], tuple[_ComposerRule, ...]] | None = None

    def extract_imports(self, source: str, suffix: str) -> list[ImportReference]:
        """Return the classes the file uses: ``use`` imports, then every class name
        written in the code (types, ``new``, ``extends``, ``implements``, static access,
        ``instanceof``, traits, attributes), qualified by the ``use`` aliases or by the
        current namespace. One reference per class."""
        return list(_extraction(source)[1])

    def _rules(self, source_files: list[Path], source_dirs: list[Path]) -> tuple[_ComposerRule, ...]:
        roots = tuple(Path(d).expanduser().resolve(strict=False) for d in source_dirs)
        cached = self._rules_cache
        if (
            cached is not None
            and cached[0] is source_files
            and cached[1] == len(source_files)
            and cached[2] == roots
        ):
            return cached[3]
        rules = _composer_rules(list(roots))
        self._rules_cache = (source_files, len(source_files), roots, rules)
        return rules

    def resolve_import(
        self,
        module: str,
        importer: Path,
        source_files: list[Path],
        source_dirs: list[Path],
    ) -> Path | None:
        importer_dir = importer.expanduser().resolve(strict=False).parent
        roots = list(source_dirs) or [importer_dir]
        files = source_file_index(source_files)
        class_name = module.strip("\\")
        matching = sorted(
            (rule for rule in self._rules(source_files, roots) if _matches(class_name, rule.rule.prefix)),
            key=lambda rule: _rank(rule, importer_dir),
        )
        for rule in matching:
            for candidate in _candidates(class_name, (rule.rule,)):
                match = files.get(candidate.resolve(strict=False))
                if match is not None:
                    return match
        return None
