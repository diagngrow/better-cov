"""Java source analysis with Tree-sitter.

Functions are named after their enclosing classes (``Outer.Inner.method``); constructors
are named after their class (``Outer.Inner.Inner``), like the JaCoCo parser names them. Using a class counts for the whole file that
declares it: imports produce file-level references, and so do the classes used without an
import (same package, fully qualified name, on-demand ``import a.b.*``).
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TypeVar
from xml.etree import ElementTree

from tree_sitter import Language, Node, Parser, Query, QueryCursor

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
                name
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


#: Separates the candidates of an implicit reference, tried in order (see ``resolve_import``).
_ALTERNATIVES = "|"


def _package(root: Node, data: bytes) -> str:
    declaration = next((n for n in root.named_children if n.type == "package_declaration"), None)
    if declaration is None:
        return ""
    path = next(
        (c for c in declaration.named_children if c.type in {"identifier", "scoped_identifier"}),
        None,
    )
    return "" if path is None else ".".join(_identifiers(path, data))


def _walk(root: Node) -> Iterator[Node]:
    """Yield every named node below ``root``, in source order."""
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def _segments(node: Node, data: bytes) -> list[str]:
    """Identifiers of a (scoped) type name, ``a.b.C`` → ``["a", "b", "C"]``."""
    if node.type in {"type_identifier", "identifier"}:
        return [_text(node, data)]
    return [segment for child in node.named_children for segment in _segments(child, data)]


def _name_chain(node: Node | None, data: bytes) -> list[str]:
    """Names of a chain of plain names, ``a.b.C`` → ``["a", "b", "C"]``; empty when
    anything else takes part in it (``this``, a call, an array access)."""
    if node is None:
        return []
    if node.type == "identifier":
        return [_text(node, data)]
    if node.type == "field_access":
        target = _name_chain(node.child_by_field_name("object"), data)
        field = node.child_by_field_name("field")
        if target and field is not None and field.type == "identifier":
            return [*target, _text(field, data)]
    return []


def _is_class_name(name: str) -> bool:
    return name[:1].isupper()


#: Nodes declaring a variable, a field or a parameter in their ``name`` field.
_VARIABLE_NODES = frozenset(
    {
        "variable_declarator",
        "formal_parameter",
        "catch_formal_parameter",
        "enhanced_for_statement",
        "resource",
        "instanceof_expression",  # ``o instanceof Config config``
    }
)

#: Pattern nodes declaring a variable in their last child: ``case Settings s``,
#: ``case Pair(Foo a, var b)``.
_PATTERN_VARIABLE_NODES = frozenset({"type_pattern", "record_pattern_component"})

_USED_NAME_NODES = frozenset(
    {
        *_TYPE_DECLARATIONS,
        "type_parameter",
        "type_identifier",
        "scoped_type_identifier",
        "method_invocation",
        "field_access",
        "method_reference",
        "marker_annotation",
        "annotation",
        *_VARIABLE_NODES,
        *_PATTERN_VARIABLE_NODES,
        "lambda_expression",
        "inferred_parameters",
    }
)


@lru_cache(maxsize=1)
def _used_names_query() -> Query:
    """Every node ``_used_names`` reads, found by one Tree-sitter query, in C."""
    return Query(_java_language(), " ".join(f"({kind}) @node" for kind in sorted(_USED_NAME_NODES)))


def _used_names(root: Node, data: bytes) -> tuple[list[str], list[str], set[str]]:
    """Return the simple class names used, the qualified names written, and the names the
    file declares itself (its types and type parameters), in source order.

    In an expression, a name is a variable before being a package (JLS 6.4.2): the chain
    ``config.Defaults.load()`` on a variable ``config`` of the file names no class. Every
    variable, field and parameter of the file counts, whatever its scope.
    """
    simple: list[str] = []
    qualified: list[str] = []
    # Qualified names read in expressions, with their first segment: kept at the end
    # unless that segment is a variable (it may be declared after its use: a field).
    expression_chains: list[tuple[int, str]] = []
    variables: set[str] = set()
    declared: set[str] = set()

    def chain_usage(chain: list[str]) -> None:
        first_class = next((i for i, name in enumerate(chain) if _is_class_name(name)), None)
        if first_class == 0:
            simple.append(chain[0])  # ``Rates.rate()``, ``Helper::run``: a static access.
        elif first_class is not None:
            # ``com.acme.core.Rates.rate()``, ``com.acme.core.Limits.MAX``.
            expression_chains.append((len(qualified), chain[0]))
            qualified.append(".".join(chain[: first_class + 1]))

    found = QueryCursor(_used_names_query()).captures(root).get("node", [])
    # Sorted by start, then by decreasing end: the pre-order of ``_walk``.
    for node in sorted(found, key=lambda item: (item.start_byte, -item.end_byte)):
        parent = node.parent
        if node.type in _TYPE_DECLARATIONS:
            declared.add(_text(node.child_by_field_name("name"), data))
        elif node.type == "type_parameter":
            first = next(iter(node.named_children), None)
            if first is not None:
                declared.add(_text(first, data))
        elif node.type in _VARIABLE_NODES:
            name = node.child_by_field_name("name")
            if name is not None and name.type == "identifier":
                variables.add(_text(name, data))
        elif node.type in _PATTERN_VARIABLE_NODES:
            name = node.named_children[-1] if node.named_children else None
            if name is not None and name.type == "identifier":
                variables.add(_text(name, data))
        elif node.type == "lambda_expression":
            parameters = node.child_by_field_name("parameters")
            if parameters is not None and parameters.type == "identifier":
                variables.add(_text(parameters, data))  # ``q -> q.run()``
        elif node.type == "inferred_parameters":
            variables.update(_text(child, data) for child in node.named_children if child.type == "identifier")
        elif node.type == "type_identifier":
            if parent is not None and parent.type in {"scoped_type_identifier", "type_parameter"}:
                continue
            simple.append(_text(node, data))
        elif node.type == "scoped_type_identifier":
            if parent is not None and parent.type == "scoped_type_identifier":
                continue
            segments = _segments(node, data)
            if _is_class_name(segments[0]):
                simple.append(segments[0])  # ``Outer.Inner``: the file of ``Outer``.
            else:
                qualified.append(".".join(segments))
        elif node.type in {"method_invocation", "field_access"}:
            chain_usage(_name_chain(node.child_by_field_name("object"), data))
        elif node.type == "method_reference":
            # ``Helper::run``, ``com.acme.Util::go``; ``this::m``, ``String[]::new`` give no
            # chain (an array type is read through its ``type_identifier``).
            chain_usage(_name_chain(next(iter(node.named_children), None), data))
        elif node.type in {"marker_annotation", "annotation"}:
            name = node.child_by_field_name("name")
            if name is not None and name.type == "identifier":
                simple.append(_text(name, data))
            elif name is not None and name.type == "scoped_identifier":
                segments = list(_identifiers(name, data))
                if _is_class_name(segments[0]):
                    simple.append(segments[0])  # ``@Outer.Ann``: the file of ``Outer``.
                else:
                    qualified.append(".".join(segments))  # ``@com.acme.Ann``
    if variables:
        dropped = {position for position, head in expression_chains if head in variables}
        qualified = [name for position, name in enumerate(qualified) if position not in dropped]
    return simple, qualified, declared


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


def _declared_type_paths(declaration: Node, owner: str, data: bytes) -> Iterator[str]:
    """Yield the dotted path of a type declaration and of every type nested in it."""
    name = _text(declaration.child_by_field_name("name"), data)
    qualified = f"{owner}.{name}" if owner else name
    yield qualified
    body = declaration.child_by_field_name("body")
    if body is None or body.type not in _TYPE_BODIES:
        return
    for member in _members(body):
        if member.type in _TYPE_DECLARATIONS:
            yield from _declared_type_paths(member, qualified, data)


def _file_type_paths(source_file: Path) -> frozenset[str] | None:
    """Return the type paths declared by a file (``Outer``, ``Outer.Inner``), ``None`` if unreadable."""
    try:
        source = source_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    root, data = _parse(source)
    return frozenset(
        path
        for node in root.named_children
        if node.type in _TYPE_DECLARATIONS
        for path in _declared_type_paths(node, "", data)
    )


#: Comments, removed before reading a file's ``package`` declaration.
_COMMENTS = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
#: The ``package`` declaration, after the comments and any annotation.
_PACKAGE_DECLARATION = re.compile(
    r"\A\s*(?:@[\w.]+(?:\s*\([^)]*\))?\s*)*package\s+([\w.\s]+?)\s*;"
)


def _file_package(source_file: Path) -> str | None:
    """The package a file declares (``""``: the default package), ``None`` if unreadable.

    Read with a regular expression rather than a parse: it is looked up for every
    candidate of a qualified name, so it must stay cheap.
    """
    try:
        source = source_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    found = _PACKAGE_DECLARATION.match(_COMMENTS.sub(" ", source.lstrip("\ufeff")))
    return "".join(found.group(1).split()) if found else ""


def _file_signature(source_file: Path) -> tuple[int, int] | None:
    try:
        status = source_file.stat()
    except OSError:
        return None
    return status.st_mtime_ns, status.st_size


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


# --- Module visibility from Maven and Gradle build files -------------------------------
#
# A module is a directory holding ``pom.xml`` (Maven) or ``build.gradle(.kts)`` (Gradle).
# Its identity is ``("maven", groupId, artifactId)`` or ``("gradle", settings dir, project
# path)``; the identities of its dependencies are read from the same build file. Literal
# Gradle paths (``project(':core-lib')``) match exactly; only type-safe accessors
# (``projects.coreLib``) ignore case, ``-`` and ``_``.

_POM = "pom.xml"
_GRADLE_BUILDS = ("build.gradle", "build.gradle.kts")
_GRADLE_SETTINGS = ("settings.gradle", "settings.gradle.kts")
#: A string (kept: a glob such as ``'**/*.txt'`` is not a comment) or a comment (removed).
_GRADLE_TOKEN = re.compile(
    r'"""[\s\S]*?(?:"""|\Z)'
    r'|"(?:\\.|[^"\\\n])*"'
    r"|'(?:\\.|[^'\\\n])*'"
    r"|/\*[\s\S]*?(?:\*/|\Z)|//[^\n]*"
)
_GRADLE_STRING = re.compile(r"""['"]([^'"\n]+)['"]""")
_GRADLE_INCLUDE = re.compile(r"""\binclude\s*\(?((?:\s*['"][^'"\n]+['"]\s*,?)+)""")
_GRADLE_PROJECT_DIR = re.compile(
    r"""\bproject\s*\(\s*['"]([^'"\n]+)['"]\s*\)\s*\.\s*projectDir\s*=\s*"""
    r"""(?:file|(?:new\s+)?File)\s*\(\s*(?:(?:settingsDir|rootDir)\s*,\s*)?['"]([^'"\n]+)['"]"""
)
_GRADLE_PROJECT_DEPENDENCY = re.compile(r"""\bproject\s*\(\s*(?:path\s*[:=]\s*)?['"]([^'"\n]*)['"]""")
_GRADLE_ACCESSOR = re.compile(r"\bprojects((?:\.[A-Za-z_]\w*)+)")

ModuleKey = tuple[str, ...]
_Parsed = TypeVar("_Parsed")


@dataclass(frozen=True)
class _MavenPom:
    """Identity, in-tree dependency candidates and aggregated modules of a ``pom.xml``."""

    group_id: str | None
    artifact_id: str | None
    dependencies: tuple[tuple[str, str], ...]
    modules: tuple[str, ...] = ()


@dataclass(frozen=True)
class _GradleReference:
    """A ``project(':x')`` path, or a ``projects.x`` accessor converted to a path."""

    path: str
    accessor: bool


@dataclass(frozen=True)
class _GradleSettings:
    """Project paths of a Gradle build, keyed by the directory of each project."""

    project_paths: dict[Path, str]


def _local_name(tag: object) -> str:
    return tag.rpartition("}")[2] if isinstance(tag, str) else ""


def _child_text(element: ElementTree.Element, name: str) -> str | None:
    """Return the stripped text of the first direct child named ``name``, namespace ignored."""
    for child in element:
        if _local_name(child.tag) == name:
            return (child.text or "").strip() or None
    return None


def _child(element: ElementTree.Element, name: str) -> ElementTree.Element | None:
    return next((child for child in element if _local_name(child.tag) == name), None)


def _expand_group(value: str | None, own: str | None, parent: str | None) -> str | None:
    """Replace the group properties Maven modules commonly use for their siblings."""
    if value in {"${project.groupId}", "${pom.groupId}", "${groupId}"}:
        return own
    if value == "${project.parent.groupId}":
        return parent
    return value


def _parse_pom(pom: Path) -> _MavenPom | None:
    """Read a ``pom.xml``; ``None`` when it is unreadable or malformed."""
    try:
        root = ElementTree.parse(pom).getroot()
    except (OSError, ElementTree.ParseError):
        return None
    parent = _child(root, "parent")
    parent_group = None if parent is None else _child_text(parent, "groupId")
    group = _child_text(root, "groupId") or parent_group
    dependencies: list[tuple[str, str]] = []
    block = _child(root, "dependencies")
    for dependency in () if block is None else block:
        if _local_name(dependency.tag) != "dependency":
            continue
        dependency_group = _expand_group(_child_text(dependency, "groupId"), group, parent_group)
        artifact = _child_text(dependency, "artifactId")
        if dependency_group and artifact:
            dependencies.append((dependency_group, artifact))
    block = _child(root, "modules")
    modules = tuple(
        (module.text or "").strip()
        for module in (() if block is None else block)
        if _local_name(module.tag) == "module" and (module.text or "").strip()
    )
    return _MavenPom(group, _child_text(root, "artifactId"), tuple(dependencies), modules)


def _aggregated_module(pom_dir: Path, entry: str) -> Path:
    """Return the directory of a ``<module>`` entry, which may also name a POM file."""
    candidate = Path(os.path.normpath(pom_dir / entry))
    # Only a file names a POM: a directory called ``mid.xml`` is the module itself.
    return candidate.parent if candidate.is_file() else candidate


def _gradle_source(path: Path) -> str | None:
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return _GRADLE_TOKEN.sub(_keep_strings, source)


def _keep_strings(token: re.Match[str]) -> str:
    """Keep a string token; replace a comment by its line breaks."""
    text = token.group()
    return text if text[0] in "'\"" else "\n" * text.count("\n")


def _absolute_project_path(path: str, current: str = ":") -> str:
    """Make a Gradle project path absolute (``b`` from ``:app`` is ``:app:b``)."""
    if path.startswith(":"):
        return path
    return f"{current.rstrip(':')}:{path}"


def _gradle_key(path: str) -> str:
    """Normalise an accessor path so that ``projects.myLib`` matches ``:my-lib``."""
    return path.replace("-", "").replace("_", "").lower()


def _parse_gradle_settings(settings: Path) -> _GradleSettings | None:
    source = _gradle_source(settings)
    if source is None:
        return None
    base = settings.parent
    directories: dict[str, Path] = {}
    for statement in _GRADLE_INCLUDE.finditer(source):
        for included in _GRADLE_STRING.findall(statement.group(1)):
            path = _absolute_project_path(included)
            directories[path] = base.joinpath(*path.strip(":").split(":"))
    for path, directory in _GRADLE_PROJECT_DIR.findall(source):
        directories[_absolute_project_path(path)] = (base / directory).resolve()
    return _GradleSettings({directory: path for path, directory in sorted(directories.items())})


def _parse_gradle_dependencies(build: Path) -> tuple[_GradleReference, ...] | None:
    """Return the raw ``project(...)`` paths and ``projects.x`` accessors of a build file."""
    source = _gradle_source(build)
    if source is None:
        return None
    references = [_GradleReference(path, False) for path in _GRADLE_PROJECT_DEPENDENCY.findall(source)]
    references.extend(
        _GradleReference(":" + accessor.strip(".").replace(".", ":"), True)
        for accessor in _GRADLE_ACCESSOR.findall(source)
    )
    return tuple(references)


class _SignatureCache:
    """Parse results keyed by path, reused while the file keeps its ``(mtime, size)``."""

    def __init__(self) -> None:
        self._entries: dict[Path, tuple[tuple[int, int] | None, object]] = {}

    def get(self, path: Path, parse: Callable[[Path], _Parsed]) -> _Parsed | None:
        signature = _file_signature(path)
        cached = self._entries.get(path)
        if cached is not None and signature is not None and cached[0] == signature:
            return cached[1]  # type: ignore[return-value]
        parsed = parse(path) if signature is not None else None
        self._entries[path] = (signature, parsed)
        return parsed


class _BuildFiles:
    """Parsed build files, kept across scans and invalidated when a file changes."""

    def __init__(self) -> None:
        self._poms = _SignatureCache()
        self._settings = _SignatureCache()
        self._gradle_builds = _SignatureCache()

    def pom(self, path: Path) -> _MavenPom | None:
        return self._poms.get(path, _parse_pom)

    def settings(self, path: Path) -> _GradleSettings | None:
        return self._settings.get(path, _parse_gradle_settings)

    def gradle_dependencies(self, path: Path) -> tuple[_GradleReference, ...]:
        return self._gradle_builds.get(path, _parse_gradle_dependencies) or ()


def _build_file(directory: Path) -> Path | None:
    """Return the module build file of a directory, Maven first."""
    for name in (_POM, *_GRADLE_BUILDS):
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


class _ModuleGraph:
    """Modules of one scan and their visibility, from the build files above the sources.

    Directory lookups are cached for the scan only: build files may appear between scans.
    """

    def __init__(self, source_files: list[Path], build_files: _BuildFiles) -> None:
        self._source_files = source_files
        self._build_files = build_files
        self._modules: dict[Path, Path | None] = {}
        self._settings_dirs: dict[Path, Path | None] = {}
        self._by_identity: dict[ModuleKey, tuple[Path, ...]] | None = None
        self._by_accessor: dict[ModuleKey, tuple[Path, ...]] = {}
        self._reachable: dict[Path, frozenset[Path]] = {}

    def module_of(self, directory: Path) -> Path | None:
        """Return the closest directory, ``directory`` included, holding a build file."""
        if directory in self._modules:
            return self._modules[directory]
        if _build_file(directory) is not None:
            module = directory
        elif directory.parent == directory:
            module = None
        else:
            module = self.module_of(directory.parent)
        self._modules[directory] = module
        return module

    def _settings_dir(self, directory: Path) -> Path | None:
        if directory in self._settings_dirs:
            return self._settings_dirs[directory]
        if any((directory / name).is_file() for name in _GRADLE_SETTINGS):
            found: Path | None = directory
        elif directory.parent == directory:
            found = None
        else:
            found = self._settings_dir(directory.parent)
        self._settings_dirs[directory] = found
        return found

    def _gradle_settings(self, base: Path) -> _GradleSettings | None:
        settings_file = next((base / name for name in _GRADLE_SETTINGS if (base / name).is_file()), None)
        return None if settings_file is None else self._build_files.settings(settings_file)

    def _gradle_project(self, module: Path) -> tuple[Path, str]:
        """Return the settings directory and project path of a Gradle module."""
        base = self._settings_dir(module) or module
        settings = self._gradle_settings(base)
        if settings is not None and module in settings.project_paths:
            return base, settings.project_paths[module]
        relative = module.relative_to(base).parts
        return base, ":" + ":".join(relative)

    def _gradle_directory(self, base: Path, reference: _GradleReference) -> Path:
        """Return the directory of a Gradle project reference, declared or conventional."""
        normalise: Callable[[str], str] = _gradle_key if reference.accessor else str
        key = normalise(reference.path)
        settings = self._gradle_settings(base)
        for directory, declared in () if settings is None else settings.project_paths.items():
            if normalise(declared) == key:
                return directory
        return base.joinpath(*reference.path.strip(":").split(":"))

    def identity(self, module: Path) -> ModuleKey | None:
        build = _build_file(module)
        if build is None:
            return None
        if build.name == _POM:
            pom = self._build_files.pom(build)
            if pom is None or not pom.group_id or not pom.artifact_id:
                return None
            return ("maven", pom.group_id, pom.artifact_id)
        base, path = self._gradle_project(module)
        return ("gradle", str(base), path)

    def _dependencies(self, module: Path) -> Iterator[Path]:
        """Yield the module directories a module depends on directly."""
        build = _build_file(module)
        if build is None:
            return
        identities = self._identities()
        if build.name == _POM:
            pom = self._build_files.pom(build)
            for group, artifact in () if pom is None else pom.dependencies:
                yield from identities.get(("maven", group, artifact), ())
            return
        base, current = self._gradle_project(module)
        for raw in self._build_files.gradle_dependencies(build):
            reference = _GradleReference(_absolute_project_path(raw.path, current), raw.accessor)
            if reference.accessor:
                yield from self._by_accessor.get(("gradle", str(base), _gradle_key(reference.path)), ())
            else:
                yield from identities.get(("gradle", str(base), reference.path), ())
            # A project without scanned sources still passes its dependencies on.
            directory = self._gradle_directory(base, reference)
            if _build_file(directory) is not None:
                yield directory

    def _aggregators(self, modules: set[Path]) -> list[Path]:
        """Return the scanned modules and every ancestor directory holding a ``pom.xml``."""
        seen: set[Path] = set()
        found: list[Path] = []
        for module in modules:
            directory = module
            while directory not in seen:
                seen.add(directory)
                if (directory / _POM).is_file():
                    found.append(directory)
                if directory.parent == directory:
                    break
                directory = directory.parent
        return found

    def _with_maven_modules(self, modules: set[Path]) -> set[Path]:
        """Add the Maven modules aggregated above or below the scanned ones, sources or not.

        A ``pom.xml`` module without scanned ``.java`` files still passes its dependencies on.
        """
        result = set(modules)
        pending = self._aggregators(modules)
        while pending:
            directory = pending.pop()
            pom = self._build_files.pom(directory / _POM)
            for entry in () if pom is None else pom.modules:
                child = _aggregated_module(directory, entry)
                if child not in result and (child / _POM).is_file():
                    result.add(child)
                    pending.append(child)
        return result

    def _identities(self) -> dict[ModuleKey, tuple[Path, ...]]:
        """Map the identity of every known module to its directories.

        Known modules hold a scanned file or are aggregated by a ``pom.xml`` ``<modules>``.
        """
        if self._by_identity is None:
            scanned = {self.module_of(source_file.parent) for source_file in self._source_files}
            modules = self._with_maven_modules({m for m in scanned if m is not None})
            found: dict[ModuleKey, list[Path]] = {}
            accessors: dict[ModuleKey, list[Path]] = {}
            for module in sorted(modules):
                key = self.identity(module)
                if key is None:
                    continue
                found.setdefault(key, []).append(module)
                if key[0] == "gradle":
                    accessors.setdefault((*key[:2], _gradle_key(key[2])), []).append(module)
            self._by_identity = {key: tuple(paths) for key, paths in found.items()}
            self._by_accessor = {key: tuple(paths) for key, paths in accessors.items()}
        return self._by_identity

    def reachable(self, module: Path) -> frozenset[Path]:
        """Return the module and every scanned module it depends on, transitively."""
        cached = self._reachable.get(module)
        if cached is not None:
            return cached
        seen = {module}
        pending = [module]
        while pending:
            for dependency in self._dependencies(pending.pop()):
                if dependency not in seen:
                    seen.add(dependency)
                    pending.append(dependency)
        result = frozenset(seen)
        self._reachable[module] = result
        return result

    def visible(self, candidates: tuple[Path, ...], importer: Path) -> tuple[Path, ...]:
        """Keep the candidates the importer's module can see; empty outside any module."""
        home = self.module_of(importer.parent)
        if home is None:
            return ()
        reachable = self.reachable(home)
        return tuple(c for c in candidates if self.module_of(c.parent) in reachable)


class JavaLanguageAdapter(LanguageAdapter):
    """Java adapter: class-qualified methods, class imports, source-root-agnostic resolution."""

    report_method_names = "jvm"

    def __init__(self) -> None:
        # Suffix index of the last scanned file list, built once per scan and reused by
        # every resolution of that scan: ``(files, file count, index)``.
        self._index_cache: tuple[list[Path], int, dict[str, tuple[Path, ...]]] | None = None
        # Type paths declared by each file inspected for a nested-class import, keyed by
        # ``(mtime, size)`` so that every file is parsed at most once while it is unchanged.
        self._type_paths_cache: dict[Path, tuple[tuple[int, int] | None, frozenset[str] | None]] = {}
        # Package declared by each candidate of a qualified name, keyed the same way.
        self._packages_cache: dict[Path, tuple[tuple[int, int] | None, str | None]] = {}
        # Build files parsed for homonymous classes, reused across scans while unchanged, and
        # the module graph of the current scan, rebuilt with the suffix index.
        self._build_files = _BuildFiles()
        self._module_graph: _ModuleGraph | None = None

    def _type_paths(self, source_file: Path) -> frozenset[str] | None:
        signature = _file_signature(source_file)
        cached = self._type_paths_cache.get(source_file)
        if cached is not None and signature is not None and cached[0] == signature:
            return cached[1]
        paths = _file_type_paths(source_file) if signature is not None else None
        self._type_paths_cache[source_file] = (signature, paths)
        return paths

    def _in_package(self, source_file: Path, package: str) -> bool:
        """Tell whether a file declares ``package``; an unreadable file is not refuted."""
        signature = _file_signature(source_file)
        cached = self._packages_cache.get(source_file)
        if cached is not None and signature is not None and cached[0] == signature:
            declared = cached[1]
        else:
            declared = _file_package(source_file) if signature is not None else None
            self._packages_cache[source_file] = (signature, declared)
        return declared is None or declared == package

    def _declares(self, source_file: Path, type_path: str) -> bool:
        """Tell whether a file declares a (nested) type; an unreadable file is not refuted."""
        paths = self._type_paths(source_file)
        return paths is None or type_path in paths

    def _index(self, source_files: list[Path]) -> dict[str, tuple[Path, ...]]:
        cached = self._index_cache
        if cached is not None and cached[0] is source_files and cached[1] == len(source_files):
            return cached[2]
        index = _path_suffix_index(source_files)
        self._index_cache = (source_files, len(source_files), index)
        self._module_graph = None
        return index

    def _visible(
        self, candidates: tuple[Path, ...], importer: Path, source_files: list[Path]
    ) -> tuple[Path, ...]:
        """Keep the candidates the importer's module can see (empty outside any module)."""
        if self._module_graph is None:
            self._module_graph = _ModuleGraph(source_files, self._build_files)
        return self._module_graph.visible(candidates, importer)

    def _pick(self, candidates: tuple[Path, ...], importer: Path, source_files: list[Path]) -> Path:
        """Pick among homonymous class files: visible modules first, then the nearest."""
        if len(candidates) == 1:
            return candidates[0]
        visible = self._visible(candidates, importer, source_files)
        return _nearest(visible or candidates, importer)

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
        """Return the classes the file uses, one file-level reference per class.

        Explicit imports first; then the fully qualified names written in the code; then
        each simple class name neither imported nor declared by the file, as the
        alternatives Java tries in order: the file's own package, then every on-demand
        import (``import a.b.*``). An alternative that names no scanned file (a JDK class)
        does not resolve and does not count.
        """
        root, data = _parse(source)
        modules: list[str] = []
        imported: set[str] = set()
        on_demand: list[str] = []
        for node in root.named_children:
            if node.type != "import_declaration":
                continue
            module = _imported_class(node, data)
            if module:
                modules.append(module)
                is_static = any(child.type == "static" for child in node.children)
                if not is_static:
                    imported.add(module.rpartition(".")[2])
                elif not any(child.type == "asterisk" for child in node.named_children):
                    # ``import static a.b.Outer.Inner;`` may import a nested type: it then
                    # shadows a homonym of the file's own package (JLS 6.4.1).
                    path = next(
                        c for c in node.named_children if c.type in {"identifier", "scoped_identifier"}
                    )
                    imported.add(list(_identifiers(path, data))[-1])
            elif not any(child.type == "static" for child in node.children):
                path = next(
                    (c for c in node.named_children if c.type in {"identifier", "scoped_identifier"}),
                    None,
                )
                if path is not None:
                    on_demand.append(".".join(_identifiers(path, data)))
        package = _package(root, data)
        simple, qualified, declared = _used_names(root, data)
        modules.extend(qualified)
        # The default package is written "": its classes are referenced by their bare name.
        packages = [package]
        packages.extend(p for p in on_demand if p not in packages)
        for name in simple:
            if name in imported or name in declared:
                continue
            modules.append(_ALTERNATIVES.join(f"{p}.{name}" if p else name for p in packages))
        return [ImportReference(module) for module in dict.fromkeys(modules)]

    def resolve_import(
        self,
        module: str,
        importer: Path,
        source_files: list[Path],
        source_dirs: list[Path],
    ) -> Path | None:
        """Find ``<package path>/<Class>.java`` under any source root of any module.

        A nested class (``a.b.Outer.Inner``) resolves to the file of its outermost class
        (``a/b/Outer.java``): the longest prefix file that declares ``Outer.Inner``. When
        several modules hold the same class file, only those the importer's Maven or Gradle
        module can see (itself and its in-tree dependencies, transitively) are kept, and the
        one closest to the importer wins; without a visible one, every candidate competes.
        Classes outside the scanned files do not resolve. An implicit reference lists
        alternatives separated by ``|``, tried in order: the first one with a candidate the
        importer's module can see wins; only when none has one does the first alternative that
        resolves at all win, so that a homonym in an unrelated module never shadows the class
        javac really uses. A bare class name (default package) resolves only to a file of the
        importer's directory.
        """
        if _ALTERNATIVES in module:
            resolved: list[tuple[Path, ...]] = []
            for alternative in module.split(_ALTERNATIVES):
                candidates = self._candidates(alternative, importer, source_files)
                if not candidates:
                    continue
                visible = self._visible(candidates, importer, source_files)
                if visible:
                    return _nearest(visible, importer)
                resolved.append(candidates)
            return self._pick(resolved[0], importer, source_files) if resolved else None
        candidates = self._candidates(module, importer, source_files)
        return self._pick(candidates, importer, source_files) if candidates else None

    def _candidates(self, module: str, importer: Path, source_files: list[Path]) -> tuple[Path, ...]:
        """Return the class files that may declare one qualified class, before any choice."""
        parts = module.split(".")
        index = self._index(source_files)
        if len(parts) == 1:
            # A class of the default package: only a file of the importer's directory,
            # where the default package of its source root lives, can declare it.
            return tuple(c for c in index.get(module + _JAVA_SUFFIX, ()) if c.parent == importer.parent)
        for length in range(len(parts), 1, -1):
            candidates = index.get("/".join(parts[:length]) + _JAVA_SUFFIX)
            if candidates:
                # The path suffix is not enough: javac finds ``a.b.C`` in a file of package
                # ``a.b`` only. ``log.Level`` (a chain on an inherited field ``log``) is
                # never ``com/other/log/Level.java``.
                package = ".".join(parts[: length - 1])
                candidates = tuple(c for c in candidates if self._in_package(c, package))
            if candidates and length < len(parts):
                # Fallback on an enclosing class file: it must declare the nested type path.
                type_path = ".".join(parts[length - 1 :])
                candidates = tuple(c for c in candidates if self._declares(c, type_path))
            if candidates:
                return candidates
        return ()
