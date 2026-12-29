"""C# analysis with Tree-sitter.

C# namespaces do not map to files: a type used in a file counts for the file that
*defines* it, whether a ``using`` directive makes it visible or it belongs to the same
(or a parent) namespace, across every project of the scanned tree (decision H-5: one
file-level reference per distinct target file, never a reference to the file itself).

The import pipeline extracts imports from source text alone, then resolves each module
string. Since the defining files are only known once every scanned file is indexed,
``extract_imports`` emits one placeholder reference ``cs:<digest>`` per file that uses
types, where ``<digest>`` hashes the file text. ``resolve_targets`` indexes the
declarations of every scanned ``.cs`` file once and returns every distinct file defining
a type used by the text with that digest, sorted: all the parts of a partial type, however
many files and folders of one project declare them. A module string thus depends on the
file text only, and the resolution on the importer's directory only (where a full name is
declared by several projects, the importer's project, or else the nearest one, wins),
which keeps the resolution cache of the indicator correct. ``global using`` directives
apply to the project (the nearest ``.csproj`` directory) that declares them, never to the
other projects of the scan.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import cast

from tree_sitter import Language, Node, Parser

from better_cov.languages.base import FunctionRange, ImportReference, LanguageAdapter

_EXTENSION = ".cs"
_MODULE_PREFIX = "cs:"
_TYPE_DECLARATIONS = frozenset(
    {
        "class_declaration",
        "delegate_declaration",
        "enum_declaration",
        "interface_declaration",
        "record_declaration",
        "record_struct_declaration",
        "struct_declaration",
    }
)
_CHAINABLE = frozenset(
    {"alias_qualified_name", "generic_name", "identifier", "member_access_expression", "qualified_name"}
)
_ACCESSOR_KINDS = frozenset({"add", "get", "init", "remove", "set"})
_MEMBER_CONTAINERS = frozenset(
    {
        "ERROR",
        "accessor_list",
        "compilation_unit",
        "declaration_list",
        "event_declaration",
        "indexer_declaration",
        "namespace_declaration",
        "property_declaration",
    }
)
_MAX_CACHED_MODELS = 65536
_PROJECT_FILE = ".csproj"
# Parents whose ``type`` (or ``returns``, ``right``) child, or every child, names a type.
_TYPE_FIELDS = ("type", "returns")
_TYPE_LISTS = frozenset({"attribute", "base_list", "type_argument_list"})


@dataclass(frozen=True)
class _Scope:
    """Names visible from a position: enclosing types and namespaces, innermost first,
    then the namespaces imported by ``using`` directives."""

    types: tuple[str, ...] = ()
    namespaces: tuple[str, ...] = ()
    usings: tuple[str, ...] = ()

    @property
    def container(self) -> str:
        """Full name of the innermost enclosing type or namespace."""
        if self.types:
            return self.types[0]
        return self.namespaces[0] if self.namespaces else ""


_ABSOLUTE = _Scope()


@dataclass(frozen=True)
class _FileModel:
    """Declarations and type usages of one C# file."""

    declared: frozenset[str]
    uses: tuple[tuple[_Scope, tuple[str, ...]], ...]
    global_usings: tuple[str, ...]


def _text(node: Node | None, data: bytes) -> str:
    return "" if node is None else data[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _dotted(node: Node | None, data: bytes) -> str:
    """Return a namespace or type name without whitespace nor ``global::``."""
    name = "".join(_text(node, data).split())
    return name.removeprefix("global::")


def _prefixes(namespace: str) -> tuple[str, ...]:
    """``A.B.C`` -> ``("A.B.C", "A.B", "A")``."""
    parts = namespace.split(".") if namespace else []
    return tuple(".".join(parts[:end]) for end in range(len(parts), 0, -1))


def _digest(source: str) -> str:
    return hashlib.blake2b(source.encode("utf-8", "replace"), digest_size=12).hexdigest()


def _segments(node: Node, data: bytes) -> list[str] | None:
    """Flatten a dotted name or member access, or ``None`` when it starts with an
    expression (``this.X``, ``Call().X``)."""
    kind = node.type
    if kind == "identifier":
        return [_text(node, data)]
    if kind == "generic_name":
        name = next((child for child in node.named_children if child.type == "identifier"), None)
        return [_text(name, data)] if name is not None else None
    if kind == "alias_qualified_name":
        name = node.child_by_field_name("name")
        return _segments(name, data) if name is not None else None
    if kind == "qualified_name":
        return _joined_segments(
            node.child_by_field_name("qualifier"), node.child_by_field_name("name"), data
        )
    if kind == "member_access_expression":
        expression = node.child_by_field_name("expression")
        if expression is not None and expression.type not in _CHAINABLE:
            return None
        return _joined_segments(expression, node.child_by_field_name("name"), data)
    return None


def _joined_segments(head: Node | None, tail: Node | None, data: bytes) -> list[str] | None:
    """Segments of ``head`` followed by those of ``tail``, or ``None`` if either fails."""
    if head is None or tail is None:
        return None
    left, right = _segments(head, data), _segments(tail, data)
    return left + right if left is not None and right is not None else None


def _is_chain_member(node: Node) -> bool:
    """Tell whether a node is a part of a larger dotted name."""
    parent = node.parent
    if parent is None:
        return False
    if parent.type in {"qualified_name", "alias_qualified_name", "member_access_expression"}:
        return True
    return parent.type == "generic_name" and node.type == "identifier"


def _is_type_position(node: Node, parent: Node | None) -> bool:
    """Tell whether a name stands where only a type can (``new X()``, ``X x``,
    ``(X)o``, ``o as X``, ``List<X>``, base lists, attributes...)."""
    if parent is None:
        return False
    if parent.type in _TYPE_LISTS:
        return True
    if parent.type == "as_expression":
        return parent.child_by_field_name("right") == node
    return any(parent.child_by_field_name(name) == node for name in _TYPE_FIELDS)


def _is_declared_name(node: Node, parent: Node | None) -> bool:
    """Tell whether a node names a declaration (type, member, parameter, variable)."""
    if parent is None or parent.type == "attribute":
        return False
    return parent.child_by_field_name("name") == node


@dataclass
class _ModelBuilder:
    """Collect the declarations and type usages of one parsed file."""

    data: bytes
    declared: list[str] = field(default_factory=list)
    uses: dict[tuple[_Scope, tuple[str, ...]], None] = field(default_factory=dict)
    global_usings: list[str] = field(default_factory=list)

    def build(self, root: Node) -> _FileModel:
        children = root.named_children
        namespace = next(
            (
                _dotted(child.child_by_field_name("name"), self.data)
                for child in children
                if child.type == "file_scoped_namespace_declaration"
            ),
            "",
        )
        scope = _Scope(namespaces=_prefixes(namespace), usings=self._usings(children))
        self._walk([(child, scope) for child in reversed(children)])
        return _FileModel(
            declared=frozenset(self.declared),
            uses=tuple(self.uses),
            global_usings=tuple(dict.fromkeys(self.global_usings)),
        )

    def _usings(self, children: Iterable[Node]) -> tuple[str, ...]:
        """Return imported namespaces; aliased and static imports are direct uses."""
        namespaces: list[str] = []
        for node in children:
            if node.type != "using_directive" or not node.named_children:
                continue
            target = _dotted(node.named_children[-1], self.data)
            tokens = {child.type for child in node.children if not child.is_named}
            if node.child_by_field_name("name") is not None or "static" in tokens:
                self._use(_ABSOLUTE, tuple(target.split(".")), typed=True)
            elif "global" in tokens:
                self.global_usings.append(target)
            else:
                namespaces.append(target)
        return tuple(namespaces)

    def _use(self, scope: _Scope, chain: tuple[str, ...], typed: bool = False) -> None:
        """Record a possible type usage. Names in a type position count whatever their
        case; elsewhere (``X.Member``, ``X`` alone) a lowercase name is a variable or a
        member far more often than a type, and is left out."""
        if chain and (typed or chain[0][:1].isupper()):
            self.uses.setdefault((scope, chain))

    def _walk(self, stack: list[tuple[Node, _Scope]]) -> None:
        while stack:
            node, scope = stack.pop()
            kind = node.type
            if kind in {"using_directive", "file_scoped_namespace_declaration"}:
                continue
            if kind == "namespace_declaration":
                stack.extend(self._namespace_children(node, scope))
                continue
            if kind in _TYPE_DECLARATIONS:
                scope = self._declare(node, scope)
            elif kind in _CHAINABLE and not _is_chain_member(node):
                self._chain(node, scope)
            stack.extend((child, scope) for child in reversed(node.named_children))

    def _namespace_children(self, node: Node, scope: _Scope) -> Iterator[tuple[Node, _Scope]]:
        name = _dotted(node.child_by_field_name("name"), self.data)
        outer = scope.namespaces[0] if scope.namespaces else ""
        body = node.child_by_field_name("body")
        children = body.named_children if body is not None else []
        inner = _Scope(
            namespaces=_prefixes(f"{outer}.{name}" if outer else name),
            usings=self._usings(children) + scope.usings,
        )
        return ((child, inner) for child in reversed(children))

    def _declare(self, node: Node, scope: _Scope) -> _Scope:
        name = _text(node.child_by_field_name("name"), self.data)
        if not name:
            return scope
        owner = scope.container
        full = f"{owner}.{name}" if owner else name
        self.declared.append(full)
        return cast(_Scope, replace(scope, types=(full, *scope.types)))

    def _chain(self, node: Node, scope: _Scope) -> None:
        parent = node.parent
        if _is_declared_name(node, parent):
            return
        segments = _segments(node, self.data)
        if not segments or not all(segments):
            return
        typed = _is_type_position(node, parent)
        self._use(scope, tuple(segments), typed)
        if parent is not None and parent.type == "attribute":
            self._use(scope, (*segments[:-1], f"{segments[-1]}Attribute"), typed)


@lru_cache(maxsize=1)
def _parser() -> Parser:
    # Loaded on first use: ``auto`` declares every adapter, most runs never parse this language.
    import tree_sitter_c_sharp

    return Parser(Language(tree_sitter_c_sharp.language()))
_MODELS: dict[str, _FileModel] = {}


def _file_model(source: str, digest: str | None = None) -> _FileModel:
    """Analyse a file once per text (shared by extraction and the project index)."""
    key = digest or _digest(source)
    model = _MODELS.get(key)
    if model is None:
        data = source.encode("utf-8", "replace")
        model = _ModelBuilder(data).build(_parser().parse(data).root_node)
        if len(_MODELS) >= _MAX_CACHED_MODELS:
            _MODELS.clear()
        _MODELS[key] = model
    return model


def _shared_depth(left: tuple[str, ...], right: tuple[str, ...]) -> int:
    depth = 0
    for left_part, right_part in zip(left, right, strict=False):
        if left_part != right_part:
            break
        depth += 1
    return depth


@dataclass
class _Project:
    """Declarations of every scanned C# file, indexed by fully qualified type name."""

    types: dict[str, list[Path]] = field(default_factory=dict)
    files_by_digest: dict[str, list[Path]] = field(default_factory=dict)
    models: dict[str, _FileModel] = field(default_factory=dict)
    # ``global using`` directives per project directory (``None``: outside any project).
    global_usings: dict[Path | None, dict[str, None]] = field(default_factory=dict)
    _targets: dict[tuple[str, Path], tuple[Path, ...]] = field(default_factory=dict)
    _folders: dict[Path, tuple[str, ...]] = field(default_factory=dict)
    _project_dirs: dict[Path, Path | None] = field(default_factory=dict)

    @classmethod
    def scan(cls, source_files: Iterable[Path]) -> _Project:
        project = cls()
        for path in dict.fromkeys(source_files):
            if path.suffix.lower() != _EXTENSION:
                continue
            try:
                source = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            project._add(path, source)
        return project

    def _add(self, path: Path, source: str) -> None:
        digest = _digest(source)
        model = _file_model(source, digest)
        self.files_by_digest.setdefault(digest, []).append(path)
        self.models[digest] = model
        if model.global_usings:
            usings = self.global_usings.setdefault(self._project_dir(path.parent), {})
            usings.update(dict.fromkeys(model.global_usings))
        for name in model.declared:
            files = self.types.setdefault(name, [])
            if path not in files:
                files.append(path)

    def _project_dir(self, directory: Path) -> Path | None:
        """Nearest directory, ``directory`` included, holding a ``.csproj`` file."""
        if directory not in self._project_dirs:
            parent = directory.parent
            if _holds_project_file(directory):
                self._project_dirs[directory] = directory
            else:
                self._project_dirs[directory] = (
                    None if parent == directory else self._project_dir(parent)
                )
        return self._project_dirs[directory]

    def targets(self, digest: str, directory: Path) -> tuple[Path, ...]:
        """Return the distinct files defining a type used by that text, sorted, for an
        importer of ``directory``."""
        key = (digest, directory)
        if key not in self._targets:
            self._targets[key] = tuple(sorted(self._compute_targets(digest, directory)))
        return self._targets[key]

    def _compute_targets(self, digest: str, directory: Path) -> tuple[Path, ...]:
        model = self.models.get(digest)
        if model is None:
            return ()
        own = set(self.files_by_digest[digest])
        global_usings = tuple(self.global_usings.get(self._project_dir(directory), ()))
        found: dict[Path, None] = {}
        for scope, chain in model.uses:
            name = self._lookup(scope, chain, global_usings)
            if name is None or name in model.declared:
                continue
            candidates = [path for path in self.types[name] if path not in own]
            found.update(dict.fromkeys(self._nearest(candidates, directory)))
        return tuple(found)

    def _nearest(self, candidates: list[Path], directory: Path) -> list[Path]:
        """Keep the files declaring the type in the project nearest to the importer.

        Files are grouped by project (nearest ``.csproj`` directory, files outside any
        project forming one group): every part of a partial type belongs to the same
        group, whatever its folder, and is kept. Only when several projects declare the
        same full name does the importer's own project win, or else the project whose
        files share the longest folder prefix with the importer (ties keep them all).
        """
        groups: dict[Path | None, list[Path]] = {}
        for path in candidates:
            groups.setdefault(self._project_dir(path.parent), []).append(path)
        if len(groups) <= 1:
            return candidates
        own = self._project_dir(directory)
        if own is not None and own in groups:
            return groups[own]
        parts = directory.parts
        depths = {
            key: max(_shared_depth(self._folder(path), parts) for path in files)
            for key, files in groups.items()
        }
        best = max(depths.values())
        return [path for key, files in groups.items() if depths[key] == best for path in files]

    def _folder(self, path: Path) -> tuple[str, ...]:
        if path not in self._folders:
            self._folders[path] = path.parent.parts
        return self._folders[path]

    def _lookup(
        self, scope: _Scope, chain: tuple[str, ...], global_usings: tuple[str, ...]
    ) -> str | None:
        """Find the longest prefix of a dotted name that is a type visible from a scope,
        given the ``global using`` directives of the importer's project."""
        prefixes = (*scope.types, *scope.namespaces, "", *scope.usings, *global_usings)
        for end in range(len(chain), 0, -1):
            head = ".".join(chain[:end])
            for prefix in prefixes:
                name = f"{prefix}.{head}" if prefix else head
                if name in self.types:
                    return name
        return None


def _holds_project_file(directory: Path) -> bool:
    try:
        return any(
            entry.suffix.lower() == _PROJECT_FILE and entry.is_file()
            for entry in directory.iterdir()
        )
    except OSError:
        return False


def _owner_name(node: Node, data: bytes) -> str:
    """Dotted names of the types enclosing a member, outermost first."""
    names: list[str] = []
    parent = node.parent
    while parent is not None:
        if parent.type in _TYPE_DECLARATIONS:
            names.append(_text(parent.child_by_field_name("name"), data))
        parent = parent.parent
    return ".".join(reversed(names))


def _accessor_name(node: Node, data: bytes) -> str:
    kind = next((child.type for child in node.children if child.type in _ACCESSOR_KINDS), "get")
    owner = node.parent.parent if node.parent is not None else None
    if owner is None:
        return ""
    member = "Item" if owner.type == "indexer_declaration" else _text(owner.child_by_field_name("name"), data)
    return f"{kind}_{member}"


def _member_name(node: Node, data: bytes) -> str | None:
    """Name of an executable member, or ``None`` when it has no body."""
    kind = node.type
    if kind == "accessor_declaration":
        return _accessor_name(node, data) if node.child_by_field_name("body") else None
    if kind in {"property_declaration", "indexer_declaration"}:
        # ``value`` is also the initializer of ``{ get; } = 5``, which has no getter body.
        value = node.child_by_field_name("value")
        if value is None or value.type != "arrow_expression_clause":
            return None
        member = "Item" if kind == "indexer_declaration" else _text(node.child_by_field_name("name"), data)
        return f"get_{member}"
    if node.child_by_field_name("body") is None:
        return None
    if kind in {"method_declaration", "constructor_declaration"}:
        return _text(node.child_by_field_name("name"), data)
    if kind == "destructor_declaration":
        return "Finalize"
    if kind in {"operator_declaration", "conversion_operator_declaration"}:
        return "operator"
    return None


def _function_ranges(source: str) -> list[FunctionRange]:
    data = source.encode("utf-8", "replace")
    ranges: list[FunctionRange] = []
    stack = [_parser().parse(data).root_node]
    while stack:
        node = stack.pop()
        name = _member_name(node, data)
        if name:
            owner = _owner_name(node, data)
            ranges.append(
                FunctionRange(
                    f"{owner}.{name}" if owner else name,
                    node.start_point[0] + 1,
                    node.end_point[0] + 1,
                )
            )
        if _holds_members(node):
            stack.extend(reversed(node.named_children))
    return ranges


@dataclass(frozen=True)
class MethodSignature:
    """A method of the source with its parameter types, as written."""

    name: str
    start: int
    end: int
    parameters: tuple[str, ...]
    """Simple types: ``int``, ``List`` (generic arguments and namespaces dropped)."""
    written: tuple[str, ...]
    """Types as written, ``ref`` included: ``ref int``, ``List<string>``."""


def _simple_type(written: str) -> str:
    """``List<string>`` → ``List``; ``System.Int32`` → ``Int32``; ``int[]`` kept."""
    suffix = ""
    while written.endswith("[]"):
        suffix += "[]"
        written = written[:-2]
    return written.split("<", 1)[0].rsplit(".", 1)[-1].strip() + suffix


def method_signatures(source: str) -> list[MethodSignature]:
    """Methods of a C# source with their parameter types.

    Coverlet lists an ``async`` or iterator method only through its state machine,
    whose ``MoveNext()`` carries no parameter: two such overloads are told apart by
    the parameters written in the source.
    """
    data = source.encode("utf-8", "replace")
    result: list[MethodSignature] = []
    stack = [_parser().parse(data).root_node]
    while stack:
        node = stack.pop()
        if node.type == "method_declaration" and node.child_by_field_name("body") is not None:
            written: list[str] = []
            simple: list[str] = []
            parameters_node = node.child_by_field_name("parameters")
            children = parameters_node.children if parameters_node is not None else []
            for index, parameter in enumerate(children):
                if parameter.type == "parameter":
                    type_node = parameter.child_by_field_name("type")
                    modifiers = [_text(child, data) for child in parameter.children if child.type == "modifier"]
                elif parameter.type == "params":
                    # ``params string[] rest``: Tree-sitter writes the type and the name in
                    # the list itself, after the keyword, not in a ``parameter`` node.
                    type_node = next((child for child in children[index + 1 :] if child.is_named), None)
                    modifiers = []  # Coverlet's signature does not write ``params`` either.
                else:
                    continue
                type_text = " ".join(_text(type_node, data).split())
                written.append(" ".join([*modifiers, type_text]))
                simple.append(_simple_type(type_text))
            result.append(
                MethodSignature(
                    _text(node.child_by_field_name("name"), data),
                    node.start_point[0] + 1,
                    node.end_point[0] + 1,
                    tuple(simple),
                    tuple(written),
                )
            )
        if _holds_members(node):
            stack.extend(reversed(node.named_children))
    return result


def _holds_members(node: Node) -> bool:
    """Tell whether executable members may be nested in a node (never in a body)."""
    kind = node.type
    return kind in _MEMBER_CONTAINERS or kind in _TYPE_DECLARATIONS or kind.startswith("preproc")


class CSharpLanguageAdapter(LanguageAdapter):
    """C# analysis: ``Class.Method`` ranges and type usages resolved to defining files."""

    locates_report_files = True

    def __init__(self) -> None:
        self._files: list[Path] | None = None
        self._files_count = 0
        self._project = _Project()

    @property
    def name(self) -> str:
        """Stable language name exposed by the CLI."""
        return "csharp"

    @property
    def extensions(self) -> frozenset[str]:
        """File suffixes supported by this adapter."""
        return frozenset({_EXTENSION})

    def extract_function_ranges(self, source: str, suffix: str) -> list[FunctionRange]:
        """Extract methods, constructors, operators and accessors as ``Class.Member``."""
        return _function_ranges(source)

    def extract_imports(self, source: str, suffix: str) -> list[ImportReference]:
        """Emit one placeholder reference for the types the file uses (see module doc)."""
        digest = _digest(source)
        if not _file_model(source, digest).uses:
            return []
        return [ImportReference(f"{_MODULE_PREFIX}{digest}")]

    def resolve_import(
        self,
        module: str,
        importer: Path,
        source_files: list[Path],
        source_dirs: list[Path],
    ) -> Path | None:
        """Resolve a placeholder reference to the first file defining a used type."""
        targets = self.resolve_targets(module, importer, source_files, source_dirs)
        return targets[0] if targets else None

    def resolve_targets(
        self,
        module: str,
        importer: Path,
        source_files: list[Path],
        source_dirs: list[Path],
    ) -> list[Path]:
        """Resolve a placeholder reference to every file defining a used type, sorted."""
        digest = module.removeprefix(_MODULE_PREFIX)
        if digest == module or not digest:
            return []
        return list(self._project_for(source_files).targets(digest, importer.parent))

    def _project_for(self, source_files: list[Path]) -> _Project:
        """Index the scanned files once per file list.

        The indicator passes the same list to every call: keeping a reference to it makes
        the identity check safe (its id cannot be reused while it is held).
        """
        if self._files is not source_files or self._files_count != len(source_files):
            self._files = source_files
            self._files_count = len(source_files)
            self._project = _Project.scan(source_files)
        return self._project
