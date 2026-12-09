"""PHP adapter: Tree-sitter extraction and Composer PSR-4 import resolution.

Importing a class counts for its whole file (no symbols): a PHP file declares one class.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from tree_sitter import Language, Node, Parser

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


@dataclass(frozen=True)
class Psr4Rule:
    """One PSR-4 namespace prefix mapped to a base directory."""

    prefix: str
    directory: Path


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
    names: list[str] = []
    for clause in clauses:
        if clause.child_by_field_name("type") is not None:
            continue  # ``function`` / ``const`` item inside a grouped class ``use``.
        target = next(
            (child for child in clause.named_children if child.type in {"qualified_name", "name"}),
            None,
        )
        if target is not None:
            names.append(_join(prefix, _text(target, data)))
    return names


def _nearest_composer_file(directory: Path) -> Path | None:
    for candidate in (directory, *directory.parents):
        composer = candidate / _COMPOSER_FILE
        if composer.is_file():
            return composer
    return None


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

    @property
    def name(self) -> str:
        return "php"

    @property
    def extensions(self) -> frozenset[str]:
        return frozenset({".php"})

    def extract_function_ranges(self, source: str, suffix: str) -> list[FunctionRange]:
        root, data = _parse(source)
        ranges: list[FunctionRange] = []
        for node in _nodes(root):
            if node.type not in {"function_definition", "method_declaration"}:
                continue
            if node.child_by_field_name("body") is None:
                continue  # abstract or interface method
            name = _function_name(node, data)
            if name:
                ranges.append(
                    FunctionRange(name, node.start_point.row + 1, node.end_point.row + 1)
                )
        return ranges

    def extract_imports(self, source: str, suffix: str) -> list[ImportReference]:
        root, data = _parse(source)
        return [
            ImportReference(class_name)
            for node in _nodes(root)
            if node.type == "namespace_use_declaration"
            for class_name in _imported_classes(node, data)
        ]

    def resolve_import(
        self,
        module: str,
        importer: Path,
        source_files: list[Path],
        source_dirs: list[Path],
    ) -> Path | None:
        composer = _nearest_composer_file(importer.expanduser().resolve(strict=False).parent)
        if composer is None:
            return None
        rules = _psr4_rules(composer, composer.stat().st_mtime_ns)
        files = source_file_index(source_files)
        class_name = module.strip("\\")
        for candidate in _candidates(class_name, rules):
            match = files.get(candidate.resolve(strict=False))
            if match is not None:
                return match
        return None
