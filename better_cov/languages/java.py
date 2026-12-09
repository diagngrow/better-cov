"""Java source analysis with Tree-sitter.

Functions are named after their enclosing classes (``Outer.Inner.method``); constructors
are named ``<init>`` like in JaCoCo reports. Importing a class, statically or not, counts
for the whole file that declares it: imports produce file-level references.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

from tree_sitter import Language, Node, Parser

from better_cov.languages.base import FunctionRange, ImportReference, LanguageAdapter


@lru_cache(maxsize=1)
def _java_language() -> Language:
    # Loaded on first use: ``auto`` declares every adapter, most runs never parse this language.
    import tree_sitter_java

    return Language(tree_sitter_java.language())
_JAVA_SUFFIX = ".java"
_TYPE_DECLARATIONS = {
    "annotation_type_declaration",
    "class_declaration",
    "enum_declaration",
    "interface_declaration",
    "record_declaration",
}
_TYPE_BODIES = {
    "annotation_type_body",
    "class_body",
    "enum_body",
    "enum_body_declarations",
    "interface_body",
}
_CONSTRUCTORS = {"compact_constructor_declaration", "constructor_declaration"}
_CONSTRUCTOR_NAME = "<init>"


def _parse(source: str) -> tuple[Node, bytes]:
    data = source.encode("utf-8")
    return Parser(_java_language()).parse(data).root_node, data


def _text(node: Node | None, data: bytes) -> str:
    return "" if node is None else data[node.start_byte : node.end_byte].decode("utf-8")


def _members(body: Node) -> Iterator[Node]:
    """Yield the declarations of a type body, enum bodies' declarations included."""
    for child in body.named_children:
        if child.type == "enum_body_declarations":
            yield from child.named_children
        else:
            yield child


def _type_functions(declaration: Node, owner: str, data: bytes) -> Iterator[FunctionRange]:
    """Yield the methods of a type declaration and of its nested types."""
    name = _text(declaration.child_by_field_name("name"), data)
    qualified = f"{owner}.{name}" if owner else name
    body = declaration.child_by_field_name("body")
    if body is None or body.type not in _TYPE_BODIES:
        return
    for member in _members(body):
        if member.type in _TYPE_DECLARATIONS:
            yield from _type_functions(member, qualified, data)
        elif member.type in _CONSTRUCTORS or (
            member.type == "method_declaration" and member.child_by_field_name("body")
        ):
            method = (
                _CONSTRUCTOR_NAME
                if member.type in _CONSTRUCTORS
                else _text(member.child_by_field_name("name"), data)
            )
            yield FunctionRange(
                f"{qualified}.{method}",
                member.start_point[0] + 1,
                member.end_point[0] + 1,
            )


def _identifiers(node: Node, data: bytes) -> Iterator[str]:
    """Yield the identifiers of a (scoped) name in source order, comments excluded."""
    if node.type == "identifier":
        yield _text(node, data)
        return
    for child in node.named_children:
        yield from _identifiers(child, data)


def _imported_class(declaration: Node, data: bytes) -> str | None:
    """Return the class targeted by an import, or ``None`` for a package wildcard."""
    path = next(
        (child for child in declaration.named_children if child.type in {"identifier", "scoped_identifier"}),
        None,
    )
    if path is None:
        return None
    is_static = any(child.type == "static" for child in declaration.children)
    is_wildcard = any(child.type == "asterisk" for child in declaration.named_children)
    # Rebuilt from its identifiers: ``import p . Pricing;`` names ``p.Pricing``.
    qualified = ".".join(_identifiers(path, data))
    if is_static and not is_wildcard:
        # ``import static a.b.C.member;`` targets class ``a.b.C``.
        qualified = qualified.rpartition(".")[0]
    elif not is_static and is_wildcard:
        # ``import a.b.*;`` names a package, not one file.
        return None
    return qualified or None


def _path_suffix_index(source_files: list[Path]) -> dict[str, tuple[Path, ...]]:
    """Map every path suffix of the scanned ``.java`` files to all the files ending with it."""
    index: dict[str, list[Path]] = {}
    for source_file in source_files:
        if source_file.suffix != _JAVA_SUFFIX:
            continue
        parts = str(source_file).replace("\\", "/").split("/")
        for position in range(len(parts)):
            index.setdefault("/".join(parts[position:]), []).append(source_file)
    return {suffix: tuple(sorted(files)) for suffix, files in index.items()}


def _shared_prefix_length(left: tuple[str, ...], right: tuple[str, ...]) -> int:
    length = 0
    while length < min(len(left), len(right)) and left[length] == right[length]:
        length += 1
    return length


def _nearest(candidates: tuple[Path, ...], importer: Path) -> Path:
    """Pick the candidate closest to the importer: its own module before the others.

    Candidates are sorted, so equally close files resolve to the same one on every run.
    """
    if len(candidates) == 1:
        return candidates[0]
    parts = importer.parts
    return max(candidates, key=lambda candidate: _shared_prefix_length(parts, candidate.parts))


class JavaLanguageAdapter(LanguageAdapter):
    """Java adapter: class-qualified methods, class imports, source-root-agnostic resolution."""

    def __init__(self) -> None:
        # Suffix index of the last scanned file list, built once per scan and reused by
        # every resolution of that scan: ``(files, file count, index)``.
        self._index_cache: tuple[list[Path], int, dict[str, tuple[Path, ...]]] | None = None

    def _index(self, source_files: list[Path]) -> dict[str, tuple[Path, ...]]:
        cached = self._index_cache
        if cached is not None and cached[0] is source_files and cached[1] == len(source_files):
            return cached[2]
        index = _path_suffix_index(source_files)
        self._index_cache = (source_files, len(source_files), index)
        return index

    @property
    def name(self) -> str:
        return "java"

    @property
    def extensions(self) -> frozenset[str]:
        return frozenset({_JAVA_SUFFIX})

    def extract_function_ranges(self, source: str, suffix: str) -> list[FunctionRange]:
        root, data = _parse(source)
        ranges: list[FunctionRange] = []
        for node in root.named_children:
            if node.type in _TYPE_DECLARATIONS:
                ranges.extend(_type_functions(node, "", data))
        return ranges

    def extract_imports(self, source: str, suffix: str) -> list[ImportReference]:
        root, data = _parse(source)
        modules = (
            _imported_class(node, data)
            for node in root.named_children
            if node.type == "import_declaration"
        )
        return [ImportReference(module) for module in dict.fromkeys(m for m in modules if m)]

    def resolve_import(
        self,
        module: str,
        importer: Path,
        source_files: list[Path],
        source_dirs: list[Path],
    ) -> Path | None:
        """Find ``<package path>/<Class>.java`` under any source root of any module.

        A nested class (``a.b.Outer.Inner``) resolves to the file of its outermost class
        (``a/b/Outer.java``): the longest existing prefix file. When several modules hold
        the same class file, the one closest to the importer wins. Classes outside the
        scanned files do not resolve.
        """
        parts = module.split(".")
        index = self._index(source_files)
        while len(parts) >= 2:
            candidates = index.get("/".join(parts) + _JAVA_SUFFIX)
            if candidates:
                return _nearest(candidates, importer)
            parts = parts[:-1]
        return None
