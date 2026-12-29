"""Contracts shared by source-language adapters."""

from __future__ import annotations

import os
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TypeVar

_T = TypeVar("_T")


@dataclass(frozen=True)
class FunctionRange:
    """One executable function and its inclusive source line range."""

    name: str
    start: int
    end: int


@dataclass(frozen=True)
class ImportReference:
    """Symbols imported from a source module."""

    module: str
    symbols: tuple[str, ...] = ()
    level: int = 0

    @property
    def qualified_module(self) -> str:
        """Module string passed to ``resolve_import``, relative dots included."""
        return f"{'.' * self.level}{self.module}"


@dataclass(frozen=True)
class FileAnalysis:
    """Imports, function ranges and exports extracted once from one source file.

    ``readable`` is false when the file could not be read; such a file imports nothing.
    ``functions`` and ``exports`` are ``None`` when they were not extracted.
    """

    imports: tuple[ImportReference, ...] = ()
    readable: bool = True
    functions: tuple[FunctionRange, ...] | None = None
    exports: tuple[tuple[str, str], ...] | None = None


_Signature = tuple[int, int]
#: Analyses of the files of the last scan, by real path, adapter and suffix, with the
#: file's ``(mtime, size)``: the coverage report reuses them instead of reading and
#: parsing the files again.
_KNOWN_ANALYSES: dict[tuple[Path, str, str], tuple[_Signature, FileAnalysis]] = {}


def _file_signature(path: Path) -> _Signature | None:
    try:
        status = path.stat()
    except OSError:
        return None
    return status.st_mtime_ns, status.st_size


def forget_analyses() -> None:
    """Drop the analyses kept by earlier scans: only the current scan's stay in memory."""
    _KNOWN_ANALYSES.clear()


def remember_analysis(path: Path, adapter: str, analysis: FileAnalysis) -> None:
    """Keep the analysis of a scanned file for the coverage report of the same run."""
    signature = _file_signature(path)
    if signature is not None and analysis.readable:
        key = (Path(os.path.realpath(path)), adapter, path.suffix.lower())
        _KNOWN_ANALYSES[key] = (signature, analysis)


def known_analysis(path: Path, adapter: str) -> FileAnalysis | None:
    """The analysis kept for ``path`` by ``adapter``, if the file has not changed since."""
    key = (Path(os.path.realpath(path)), adapter, path.suffix.lower())
    entry = _KNOWN_ANALYSES.get(key)
    if entry is None or entry[0] != _file_signature(path):
        return None
    return entry[1]


class ScannedFiles(list):  # type: ignore[type-arg]
    """The source files of one scan, with the indexes derived from them.

    Resolutions query indexes of the scanned files thousands of times: they are built
    once per scan and kept on the list, instead of hashing the whole file list on every
    query. The list must not be modified once indexes are derived from it.
    """

    def __init__(self, files: Iterable[Path] = ()) -> None:
        super().__init__(files)
        self._derived: dict[object, object] = {}

    def derived(self, key: object, build: Callable[[], _T]) -> _T:
        """Return the index stored under ``key``, built by ``build`` on first use."""
        if key not in self._derived:
            self._derived[key] = build()
        return self._derived[key]  # type: ignore[return-value]


def _build_source_file_index(
    source_files: Iterable[Path],
    ignored_dirs: frozenset[str],
) -> dict[Path, Path]:
    files: dict[Path, Path] = {}
    for source in source_files:
        normalized = source.expanduser().resolve(strict=False)
        if not any(part.lower() in ignored_dirs for part in normalized.parts):
            files.setdefault(normalized, source)
    return files


@lru_cache(maxsize=32)
def _cached_source_file_index(
    source_files: tuple[Path, ...],
    ignored_dirs: frozenset[str],
) -> dict[Path, Path]:
    """Build a normalized source-file index for a stable path collection."""
    return _build_source_file_index(source_files, ignored_dirs)


def source_file_index(
    source_files: list[Path],
    ignored_dirs: frozenset[str] = frozenset(),
) -> dict[Path, Path]:
    """Reuse normalized source paths across repeated import resolutions."""
    if isinstance(source_files, ScannedFiles):
        return source_files.derived(
            ("source_file_index", ignored_dirs),
            lambda: _build_source_file_index(source_files, ignored_dirs),
        )
    return _cached_source_file_index(tuple(source_files), ignored_dirs)


_REPORT_SEARCH_IGNORED = frozenset({".git", ".venv", "node_modules", "vendor", "bin", "obj"})
_BUILD_FILES = ("pom.xml", "build.gradle", "build.gradle.kts")


def _path_parts(path: str) -> tuple[str, ...]:
    return tuple(part for part in path.replace("\\", "/").split("/") if part and part != ".")


class ReportFileLocator:
    """Find the scanned files that coverage-report entries describe.

    Reports produced inside a container name files relative to container paths
    (``<source>/work/src</source>`` + ``Billing/Pricing.php``). A scanned file can only
    describe an entry when its path ends with every segment of the entry's relative
    ``filename`` (``Api/Program.cs`` never describes ``Worker/Program.cs``); an absolute
    ``filename`` (POSIX, drive letter or UNC) must match its directory and name at least
    (only its name when it sits right below a report ``<source>``), and a relative one with ``..`` the segments after its last ``..``. Among those files,
    the one sharing the longest path suffix with ``<source>/<filename>`` (or ``filename``
    alone) wins; ``None`` when no file matches or when two match equally well. ``module``,
    when given, keeps the files of that JaCoCo ``<group>`` (see ``_owner``). When no file
    belongs to it (a group named after its artifactId), the group falls back to
    the files outside the directories of the report's other groups, but only when no
    other group holds the same relative path: otherwise nothing is located, so that one
    module's coverage is never added to another module's file. The roots
    are indexed by file name once, on first use, without descending into ignored
    directories.

    ``report_entries``, when given, lists every entry of the report: the root of the
    project in the container is then found once, for all entries (see
    ``_container_roots``), and decides first. An entry whose container path (absolute,
    or relative to an absolute ``<source>``) lies below that root is attached to the
    scanned file at the same path relative to the repository (``base``), or to nothing:
    ``/app/Program.cs`` never describes ``Services/Program.cs``. The rules above are
    the fallback when no root is found, or for an entry outside it, among the files
    outside the repository and those of the repository that no entry below the root
    describes. The root may be mounted from a subfolder of the repository (``backend``
    at ``/app``, see ``_container_roots``).

    A relative entry below an absolute ``<source>`` that does not exist on this machine
    is located as the absolute entry ``<source>/<entry>`` (see ``_mounted``).
    """

    def __init__(
        self,
        report_sources: list[str],
        source_roots: list[Path],
        base: Path | None = None,
        report_entries: Callable[[], Iterable[str]] | None = None,
    ) -> None:
        self._report_sources = list(report_sources)
        self._report_entries = report_entries
        self._roots: list[tuple[tuple[str, ...], tuple[str, ...]]] | None = None
        self._subfolders: set[tuple[str, ...]] = set()
        self._claimed_files: set[Path] | None = None
        self._source_roots = list(source_roots)
        self._base = (base if base is not None else Path.cwd()).expanduser().resolve()
        roots = [str(root.expanduser().resolve()) for root in self._source_roots]
        try:
            self._anchor = Path(os.path.commonpath(roots)) if roots else None
        except ValueError:
            # Roots on different drives (Windows) have no common path.
            self._anchor = None
        self._index: dict[str, tuple[Path, ...]] | None = None
        self._modules: dict[Path, bool] = {}

    def _below_source(self, own: tuple[str, ...]) -> tuple[str, ...]:
        """The segments of an absolute entry below the longest report ``<source>`` it
        starts with (``/app`` + ``/app/Program.cs`` → ``Program.cs``), or all of them.
        A file at the root of a container mount only has to match its name."""
        below = own
        for source in self._report_sources:
            prefix = _path_parts(source)
            if prefix and len(own) - len(prefix) in range(1, len(below)) and own[: len(prefix)] == prefix:
                below = own[len(prefix) :]
        return below

    def locate(
        self,
        filename: str,
        module: str | None = None,
        *,
        other_groups: Collection[str] = (),
        shared: bool = False,
    ) -> Path | None:
        """Return the scanned file matching a report entry, if exactly one does.

        ``other_groups`` names the report's other ``<group>``s and ``shared`` tells
        whether one of them holds the same relative path (see the class docstring).
        """
        mounted = self._mounted(filename)
        if mounted:
            found = {
                self._locate(path, module, other_groups, shared, minimum)
                for path, minimum in mounted
            } - {None}
            return found.pop() if len(found) == 1 else None
        return self._locate(filename, module, other_groups, shared, 0)

    def _mounted(self, filename: str) -> list[tuple[str, int]]:
        """A relative entry below an absolute report ``<source>`` that does not exist on
        this machine is the absolute entry ``<source>/<entry>`` (``<source>/</source>``
        + ``app/Program.cs`` is ``/app/Program.cs``), with the segments it must match.

        Below a ``<source>`` deeper than the root, the entry keeps requiring all its
        segments, so that ``Api/Sub/Program.cs`` below ``/src/`` is never attached to
        ``Worker/Sub/Program.cs`` (an absolute entry would only require ``Sub/Program.cs``).
        A path with ``..`` keeps the rules of relative entries.
        """
        own = _path_parts(filename)
        if _is_absolute(filename) or not own or ".." in own:
            return []
        mounted: list[tuple[str, int]] = []
        for source in self._report_sources:
            if not _is_absolute(source):
                continue
            path = source.rstrip("/\\") + "/" + "/".join(own)
            if not Path(path).is_file():
                mounted.append((path, len(own) if _path_parts(source) else 0))
        return mounted

    def _locate(
        self,
        filename: str,
        module: str | None,
        other_groups: Collection[str],
        shared: bool,
        minimum: int,
    ) -> Path | None:
        own = _path_parts(filename)
        wanted = [_path_parts(f"{source}/{filename}") for source in self._report_sources]
        wanted.append(own)
        name = own[-1] if own else ""
        if not name:
            return None
        outside_repository = False
        if module is None and self._report_entries is not None:
            container_paths = self._container_paths(filename, minimum)
            roots = self._container_roots() if container_paths else []
            below = self._below_roots(container_paths, roots)
            if below is None:
                return None
            if below:
                return self._in_repository(below, name)
            outside_repository = bool(roots)
        required = max(
            minimum,
            min(2, len(self._below_source(own))) if _is_absolute(filename) else _known_length(own),
        )
        candidates = [
            candidate
            for candidate in sorted(set(self._files_by_name().get(name, ())))
            if _common_suffix_length(candidate.parts, own) >= required
        ]
        if module is not None:
            owners = self._owners(candidates, {module, *other_groups}, own)
            in_module = [c for c in candidates if owners[c] == module]
            if in_module:
                candidates = in_module
            elif shared:
                # Another group holds the same path: no scanned file can be told apart
                # as this group's own, whose entry keeps ``<group>/<path>``.
                candidates = []
            else:
                # A ``<group>`` named after the artifactId (``acme-billing`` for
                # ``billing/``) is no directory: the search keeps every file outside
                # the directories of the report's other groups.
                candidates = [c for c in candidates if owners[c] is None]
        if outside_repository:
            # A file of the repository that an entry below the project root describes
            # is never taken by an entry outside it; one that no such entry describes
            # (a subfolder mounted on its own, ``./libs/shared:/shared``) still can be.
            claimed = self._claimed()
            candidates = [
                c for c in candidates if not c.is_relative_to(self._base) or c not in claimed
            ]
        best: list[Path] = []
        best_length = 0
        for candidate in candidates:
            length = max(_common_suffix_length(candidate.parts, target) for target in wanted)
            if length > best_length:
                best, best_length = [candidate], length
            elif length == best_length:
                best.append(candidate)
        return best[0] if len(best) == 1 else None

    def _container_paths(
        self, filename: str, minimum: int = 0
    ) -> list[tuple[tuple[str, ...], int]]:
        """The entry's paths in the container: itself when absolute, else below each
        absolute report ``<source>``. A path with ``..`` is left out.

        Each path comes with the number of its last segments that a subfolder of the
        repository must hold to be mounted above them: all the segments of a relative
        entry below a ``<source>`` deeper than the root (``minimum`` for an absolute
        entry that stands for one, see ``_mounted``), none otherwise."""
        own = _path_parts(filename)
        if _is_absolute(filename):
            paths = [(own, minimum)]
        else:
            paths = [
                (_path_parts(source) + own, len(own) if _path_parts(source) else 0)
                for source in self._report_sources
                if _is_absolute(source)
            ]
        return [(_lower_drive(path), kept) for path, kept in paths if path and ".." not in path]

    def _below_roots(
        self,
        container_paths: list[tuple[tuple[str, ...], int]],
        roots: list[tuple[tuple[str, ...], tuple[str, ...]]],
    ) -> list[tuple[str, ...]] | None:
        """The repository paths of an entry below the project roots in the container.

        Below a root mounted from a subfolder of the repository (``backend`` at
        ``/app``), an entry whose path below the root also names a file elsewhere in
        the repository (at its root, or below another candidate subfolder) is in doubt:
        ``None``, it is attached to nothing.
        """
        paths: list[tuple[str, ...]] = []
        for path, kept in container_paths:
            for prefix, directory in roots:
                if len(path) <= len(prefix) or path[: len(prefix)] != prefix:
                    continue
                rest = path[len(prefix) :]
                if directory and len(rest) < kept:
                    continue
                if directory and any(
                    self._base.joinpath(*other, *rest).is_file()
                    for other in ({()} | self._subfolders) - {directory}
                ):
                    return None
                paths.append(directory + rest)
        return paths

    def _container_roots(self) -> list[tuple[tuple[str, ...], tuple[str, ...]]]:
        """The project root in the container, with the directory of the repository
        mounted there: the prefix that, once removed, makes the most report entries name
        real files of the repository (``base``). Several prefixes when they tie; none
        when no entry names a file of the repository.

        A prefix is a root only when most of the entries below it name a file of the
        repository: one file at the repository's root (``index.php``) that happens to
        match ``/var/www/index.php`` does not make ``/var/www`` the root when the other
        entries below ``/var/www`` name no file of the repository.

        When no prefix is a root of the repository itself, the project may live in a
        subfolder (``backend/`` mounted at ``/app``): each subfolder that an entry names
        through at least its directory and name (``/app/Services/Foo.cs`` and
        ``backend/Services/Foo.cs``) is tried as the mounted directory, with the same
        majority rule. A file named by its name only (``/app/Program.cs``) never
        proposes a subfolder: ``/app/Api/Program.cs`` alone is never attached to
        ``Worker/Program.cs``.
        """
        if self._roots is None:
            assert self._report_entries is not None
            paths = [self._container_paths(entry) for entry in set(self._report_entries())]
            below: dict[tuple[str, ...], int] = {}
            for entry_paths in paths:
                containing = {
                    path[:start] for path, _ in entry_paths for start in range(len(path))
                }
                for prefix in containing:
                    below[prefix] = below.get(prefix, 0) + 1
            roots = self._best_roots(paths, below, [()])
            if not roots:
                self._subfolders = self._proposed_subfolders(paths)
                roots = self._best_roots(paths, below, sorted(self._subfolders))
            self._roots = roots
        return self._roots

    def _best_roots(
        self,
        paths: list[list[tuple[tuple[str, ...], int]]],
        below: dict[tuple[str, ...], int],
        directories: list[tuple[str, ...]],
    ) -> list[tuple[tuple[str, ...], tuple[str, ...]]]:
        """The ``(prefix, directory)`` pairs, for ``directory`` of the repository
        mounted at ``prefix``, that the most entries vote for, among those that most
        entries below their prefix vote for."""
        exists: dict[tuple[str, ...], bool] = {}
        votes: dict[tuple[tuple[str, ...], tuple[str, ...]], int] = {}
        for entry_paths in paths:
            pairs: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()
            for path, kept in entry_paths:
                for start in range(len(path)):
                    for directory in directories:
                        if directory and len(path) - start < kept:
                            continue
                        rest = directory + path[start:]
                        if rest not in exists:
                            exists[rest] = self._base.joinpath(*rest).is_file()
                        if exists[rest]:
                            pairs.add((path[:start], directory))
            for pair in pairs:
                votes[pair] = votes.get(pair, 0) + 1
        accepted = {pair: count for pair, count in votes.items() if 2 * count > below[pair[0]]}
        best = max(accepted.values(), default=0)
        return [pair for pair, count in accepted.items() if count == best and best]

    def _proposed_subfolders(
        self, paths: list[list[tuple[tuple[str, ...], int]]]
    ) -> set[tuple[str, ...]]:
        """The subfolders of the repository whose scanned files end with the directory
        and name of an entry (and every segment it must keep), the rest of the entry's
        path being the mount point."""
        proposed: set[tuple[str, ...]] = set()
        index = self._files_by_name()
        for entry_paths in paths:
            for path, kept in entry_paths:
                for candidate in index.get(path[-1], ()):
                    if not candidate.is_relative_to(self._base):
                        continue
                    relative = candidate.relative_to(self._base).parts
                    length = _common_suffix_length(relative, path)
                    if max(2, kept) <= length < min(len(path), len(relative)):
                        proposed.add(relative[:-length])
        return proposed

    def _claimed(self) -> set[Path]:
        """The scanned files that an entry below the project root is attached to."""
        if self._claimed_files is None:
            assert self._report_entries is not None
            roots = self._container_roots()
            claimed: set[Path] = set()
            for entry in set(self._report_entries()):
                paths = self._below_roots(self._container_paths(entry), roots)
                if paths:
                    found = self._in_repository(paths, paths[0][-1])
                    if found is not None:
                        claimed.add(found)
            self._claimed_files = claimed
        return self._claimed_files

    def _in_repository(self, paths: list[tuple[str, ...]], name: str) -> Path | None:
        """The scanned file at one of ``paths`` relative to the repository, if exactly
        one: a file of the repository that is not scanned is never replaced by another."""
        scanned = set(self._files_by_name().get(name, ()))
        found = {
            candidate
            for candidate in (self._base.joinpath(*path).resolve() for path in paths)
            if candidate in scanned
        }
        return found.pop() if len(found) == 1 else None

    def _owners(
        self, candidates: list[Path], groups: set[str], entry: tuple[str, ...]
    ) -> dict[Path, str | None]:
        """The ``<group>`` each candidate belongs to, ``None`` for none of ``groups``.

        A group is a directory of the file's path relative to the repository (``base``)
        when the file is below it, else relative to the common ancestor of the source
        roots, and before the report's ``<package>/<file>`` path (``entry``): a package
        ``com.acme.core`` never names a group ``core``. The outermost such directory
        wins, since modules hold packages and not the reverse. Directories above the repository never count: a checkout in ``/app`` or
        ``.../<repo>/<repo>`` named like a module says nothing about its files.

        Outside the repository, when no candidate has a group directory below that
        ancestor (``--source-dirs /abs/service-a/src/main/java``), the ancestor and the
        directories above it count, nearest first, up to the first module directory (one
        holding a build file): the nearest directory named like a group then decides.
        """
        below = {candidate: self._below(candidate, entry) for candidate in candidates}
        owners: dict[Path, str | None] = {
            candidate: next((part for part in parts if part in groups), None)
            for candidate, parts in below.items()
        }
        if any(owner is not None for owner in owners.values()):
            return owners
        for candidate in candidates:
            if self._anchor is not None and not candidate.is_relative_to(self._base):
                owners[candidate] = self._owner_above(candidate, groups)
        return owners

    def _below(self, candidate: Path, entry: tuple[str, ...]) -> tuple[str, ...]:
        """The directories of ``candidate`` below the repository, or below the common
        ancestor of the source roots for a file outside the repository, and above the
        part of its path the report entry (``<package>/<file>``) matches."""
        matched = max(1, _common_suffix_length(candidate.parts, entry))
        for anchor in (self._base, self._anchor):
            if anchor is not None and candidate.is_relative_to(anchor):
                parts = candidate.relative_to(anchor).parts
                return parts[: max(0, len(parts) - matched)]
        return ()

    def _owner_above(self, candidate: Path, groups: set[str]) -> str | None:
        """The group named by the source roots' common ancestor or a directory above it,
        nearest first, stopping at the first module directory."""
        assert self._anchor is not None
        directory = self._anchor if candidate.is_relative_to(self._anchor) else candidate.parent
        for current in (directory, *directory.parents):
            if current.name in groups:
                return current.name
            if self._is_module(current):
                return None
        return None

    def _is_module(self, directory: Path) -> bool:
        if directory not in self._modules:
            self._modules[directory] = any(
                (directory / name).is_file() for name in _BUILD_FILES
            )
        return self._modules[directory]

    def _files_by_name(self) -> dict[str, tuple[Path, ...]]:
        if self._index is None:
            index: dict[str, list[Path]] = {}
            for root in self._source_roots:
                if not root.is_dir():
                    continue
                for current, directories, names in os.walk(root):
                    directories[:] = [
                        name for name in directories if name not in _REPORT_SEARCH_IGNORED
                    ]
                    for name in names:
                        index.setdefault(name, []).append(Path(current, name).resolve())
            self._index = {name: tuple(paths) for name, paths in index.items()}
        return self._index


def locate_report_file(
    filename: str,
    report_sources: list[str],
    source_roots: list[Path],
) -> Path | None:
    """Locate one report entry (see ``ReportFileLocator``, which indexes once for many)."""
    return ReportFileLocator(report_sources, source_roots).locate(filename)


_WINDOWS_ABSOLUTE = re.compile(r"^(?:[A-Za-z]:[\\/]|[\\/]{2})")


_DRIVE = re.compile(r"^[A-Za-z]:$")


def _lower_drive(parts: tuple[str, ...]) -> tuple[str, ...]:
    """``C:`` and ``c:`` name the same drive."""
    return (parts[0].lower(), *parts[1:]) if _DRIVE.match(parts[0]) else parts


def _is_absolute(filename: str) -> bool:
    """POSIX (``/work/src/A.php``), drive-letter (``C:\\agent\\A.cs``) or UNC path."""
    return filename.startswith("/") or _WINDOWS_ABSOLUTE.match(filename) is not None


def _known_length(parts: tuple[str, ...]) -> int:
    """Segments of a relative path that a scanned file must end with: those after the
    last ``..`` (``../src/A.cs`` → ``src/A.cs``)."""
    return parts[::-1].index("..") if ".." in parts else len(parts)


def _common_suffix_length(left: tuple[str, ...], right: tuple[str, ...]) -> int:
    length = 0
    while length < min(len(left), len(right)) and left[-1 - length] == right[-1 - length]:
        length += 1
    return length


class LanguageAdapter(ABC):
    """Source analysis and module resolution for one programming language."""

    #: When true, coverage-report paths of this language are replaced by the matching
    #: scanned file (see ``locate_report_file``): their tools usually run in containers.
    locates_report_files: bool = False

    #: When true, function ranges and exports come from the parse that extracts the
    #: imports: the scan keeps them for every file at no cost. Otherwise they are only
    #: computed for the files of the coverage report, when it is read.
    extracts_in_one_parse: bool = False

    @property
    @abstractmethod
    def name(self) -> str:
        """Stable language name exposed by the CLI."""

    @property
    @abstractmethod
    def extensions(self) -> frozenset[str]:
        """File suffixes supported by this adapter."""

    @abstractmethod
    def extract_function_ranges(self, source: str, suffix: str) -> list[FunctionRange]:
        """Extract executable function ranges from source text."""

    @abstractmethod
    def extract_imports(self, source: str, suffix: str) -> list[ImportReference]:
        """Extract runtime imports from source text."""

    def extract_exports(self, source: str, suffix: str) -> dict[str, str]:
        """Map exported names to local symbol names."""
        return {}

    def analysis_snapshot(self, source: str, suffix: str) -> object | None:
        """Return a picklable copy of what this adapter cached about ``source``.

        Worker processes send it back so that the main process does not parse the
        same file again (for function ranges or exports). ``None``: nothing to share.
        """
        return None

    def restore_analysis(self, snapshot: object) -> None:
        """Store a snapshot returned by ``analysis_snapshot`` in a worker process."""

    @abstractmethod
    def resolve_import(
        self,
        module: str,
        importer: Path,
        source_files: list[Path],
        source_dirs: list[Path],
    ) -> Path | None:
        """Resolve an imported module to one of the scanned source files."""

    def resolve_targets(
        self,
        module: str,
        importer: Path,
        source_files: list[Path],
        source_dirs: list[Path],
    ) -> list[Path]:
        """Resolve an imported module to every scanned source file it stands for.

        Most languages map a module to one file: the default wraps ``resolve_import``.
        An adapter whose module may stand for several files (the parts of a C# partial
        type) overrides it. The result depends only on the module string, the importer's
        real directory and its suffix, and lists distinct files in a stable order.
        """
        resolved = self.resolve_import(module, importer, source_files, source_dirs)
        return [] if resolved is None else [resolved]
