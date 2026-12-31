"""Importance indicator based on source-level symbol imports.

The computation runs in three stages:

1. every source file is analysed once for its imports, see ``analyse_source_file``;
2. each distinct ``(adapter, module, importer directory)`` triple is resolved once;
3. resolved references are counted in source-file order, then normalized; the exports
   of an imported file are read on demand, once, only when a symbol import needs them.
"""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Iterator
from functools import lru_cache
from itertools import repeat
from pathlib import Path

from better_cov.cache import AnalysisCache
from better_cov.indicators.base import ImportanceIndicator
from better_cov.languages.base import (
    FileAnalysis,
    ImportReference,
    LanguageAdapter,
    ScannedFiles,
    file_signature,
    forget_analyses,
    remember_analysis,
)
from better_cov.languages.registry import detect_language_adapter, get_language_adapters

_ResolutionKey = tuple[str, str, Path, Path, str]
_IGNORED_DIRS = frozenset({".git", ".venv", "node_modules"})
_Signature = tuple[tuple[str, int, int], ...]
# Besides ``*.csproj``: files read by the adapters to resolve imports.
_PROJECT_FILE_NAMES = frozenset(
    {
        "tsconfig.json",
        "jsconfig.json",
        "composer.json",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "settings.gradle",
        "settings.gradle.kts",
    }
)


def _signature(source_files: list[Path]) -> _Signature:
    """Paths, sizes and modification times of the scanned files."""
    entries: list[tuple[str, int, int]] = []
    for path in source_files:
        try:
            stat = path.stat()
        except OSError:
            entries.append((str(path), -1, -1))
        else:
            entries.append((str(path), stat.st_size, stat.st_mtime_ns))
    return tuple(entries)


def _parent_project_files(root: Path) -> list[Path]:
    """Project files directly in the parent directories of a source root."""
    found: list[Path] = []
    for parent in root.parents:
        try:
            names = os.listdir(parent)
        except OSError:
            continue
        found.extend(
            parent / name
            for name in names
            if name in _PROJECT_FILE_NAMES or name.lower().endswith(".csproj")
        )
    return found


@lru_cache(maxsize=65536)
def _parents(importer: Path) -> tuple[Path, Path]:
    """The directory a file is written in, and the one it really lies in."""
    return importer.parent, Path(os.path.realpath(importer)).parent


def read_source(source_file: Path) -> str | None:
    """Read a source file as text, or return ``None`` when it cannot be read."""
    try:
        return source_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def analyse_source_file(
    source_file: Path,
    language: str,
    cache: AnalysisCache | None = None,
) -> FileAnalysis:
    """Read one source file and extract its imports with the adapter selected by
    ``language``. With a ``cache``, an analysis of identical text by the same adapter
    is reused."""
    source = read_source(source_file)
    if source is None:
        return FileAnalysis(readable=False)
    suffix = source_file.suffix.lower()
    adapter = detect_language_adapter(source_file, language)
    if cache is None:
        return _extract(source, suffix, adapter)
    key = cache.key(source, suffix, (adapter.name if adapter else "",))
    analysis = cache.load(key)
    if analysis is None:
        analysis = _extract(source, suffix, adapter)
        cache.store(key, analysis)
    return analysis


def analyse_in_worker(
    source_file: Path,
    language: str,
    cache: AnalysisCache | None = None,
) -> tuple[FileAnalysis, object | None]:
    """Analyse a file in a worker process, with what its adapter learned on the way."""
    analysis = analyse_source_file(source_file, language, cache)
    adapter = detect_language_adapter(source_file, language)
    source = read_source(source_file) if adapter is not None and analysis.readable else None
    snapshot = (
        adapter.analysis_snapshot(source, source_file.suffix.lower())
        if adapter is not None and source is not None
        else None
    )
    return analysis, snapshot


def _same_adapter(path: Path, language: str) -> bool:
    scanned = detect_language_adapter(path, language)
    reading = detect_language_adapter(path, "auto")
    return scanned is not None and reading is not None and scanned.name == reading.name


def _extract(source: str, suffix: str, adapter: LanguageAdapter | None) -> FileAnalysis:
    """Everything later steps need from one file: the report then reads none of it again."""
    if adapter is None:
        return FileAnalysis(functions=(), exports=())
    imports = tuple(adapter.extract_imports(source, suffix))
    if not adapter.extracts_in_one_parse:
        # A second parse of every file would cost more than reading the report's files.
        return FileAnalysis(imports=imports)
    return FileAnalysis(
        imports=imports,
        functions=tuple(adapter.extract_function_ranges(source, suffix)),
        exports=tuple(sorted(adapter.extract_exports(source, suffix).items())),
    )


class ImportCountIndicator(ImportanceIndicator):
    """Compute importance from imports resolved by source-language adapters."""

    # Below this many files, starting worker processes costs more than it saves.
    PARALLEL_MIN_FILES = 64
    # Files looked up in the cache before giving up on a cold one.
    CACHE_PROBE = 32

    def __init__(
        self,
        language: str = "auto",
        jobs: int = 1,
        cache_dir: str | Path | None = None,
    ) -> None:
        if jobs < 1:
            raise ValueError(f"jobs must be at least 1, got {jobs}")
        self.language = language
        self.jobs = jobs
        self.cache = AnalysisCache(Path(cache_dir)) if cache_dir is not None else None
        self._results: dict[tuple[str, ...], tuple[_Signature, dict[str, float]]] = {}

    @property
    def name(self) -> str:
        return "import_count"

    def compute(self, source_dirs: list[str]) -> dict[str, float]:
        """Scan source directories and return normalized scores per symbol.

        The result is kept per directory list while the scanned files and the project
        files that steer resolution (``tsconfig.json``, ``composer.json``, ``pom.xml``, Gradle
        build and settings files, ``.csproj``…)
        are unchanged (same paths, sizes and modification times): the CLI computes it
        before parsing the coverage report, which then reuses the files analysed in
        parallel.
        """
        roots = [Path(source_dir).resolve() for source_dir in source_dirs]
        source_files = self._collect_source_files(roots, get_language_adapters(self.language))
        signature = _signature(source_files) + _signature(self._project_files(roots))
        key = tuple(source_dirs)
        cached = self._results.get(key)
        if cached is None or cached[0] != signature:
            cached = self._results[key] = (signature, self._compute(source_files, roots))
        return dict(cached[1])

    def _compute(self, source_files: list[Path], roots: list[Path]) -> dict[str, float]:
        analyses = self._analyse(source_files)
        resolutions = self._resolve(source_files, analyses, roots)
        return self._normalize(self._count(source_files, analyses, resolutions))

    def _analyse(self, source_files: list[Path]) -> dict[Path, FileAnalysis]:
        """Analyse every distinct source file once.

        With several jobs, files are analysed in worker processes; ``map`` returns
        results in input order, so the outcome does not depend on the job count.
        """
        distinct = list(dict.fromkeys(source_files))
        signatures = {path: file_signature(path) for path in distinct}
        known = self._cached_analyses(distinct)
        missing = [path for path in distinct if path not in known]
        jobs = min(self.jobs, len(missing))
        if jobs <= 1 or len(missing) < self.PARALLEL_MIN_FILES:
            results = [
                known.get(path) or analyse_source_file(path, self.language, self.cache)
                for path in distinct
            ]
        else:
            # Imported lazily: multiprocessing is slow to import and most runs are small.
            from concurrent.futures import ProcessPoolExecutor

            chunksize = max(1, len(missing) // (jobs * 4))
            with ProcessPoolExecutor(max_workers=jobs) as executor:
                outcomes = list(
                    executor.map(
                        analyse_in_worker,
                        missing,
                        repeat(self.language),
                        repeat(self.cache),
                        chunksize=chunksize,
                    )
                )
            for path, (analysis, snapshot) in zip(missing, outcomes):
                adapter = detect_language_adapter(path, self.language)
                if adapter is not None and snapshot is not None:
                    adapter.restore_analysis(snapshot)
                known[path] = analysis
            results = [known[path] for path in distinct]
        analyses = dict(zip(distinct, results))
        forget_analyses()
        for path, analysis in analyses.items():
            adapter = detect_language_adapter(path, self.language)
            if adapter is not None:
                remember_analysis(path, adapter.name, analysis, signatures[path])
        return analyses

    def _cached_analyses(self, files: list[Path]) -> dict[Path, FileAnalysis]:
        """Analyses already in the cache, read in this process: workers only get the
        files left to analyse (a warm cache needs no worker at all)."""
        if self.cache is None:
            return {}
        found: dict[Path, FileAnalysis] = {}
        for position, path in enumerate(files):
            if position == self.CACHE_PROBE and not found:
                return {}  # A cold cache: the workers read and store everything.
            source = read_source(path)
            adapter = detect_language_adapter(path, self.language)
            if source is None:
                continue
            suffix = path.suffix.lower()
            analysis = self.cache.load(self.cache.key(source, suffix, (adapter.name if adapter else "",)))
            if analysis is not None:
                found[path] = analysis
        return found

    def _references(
        self,
        source_files: list[Path],
        analyses: dict[Path, FileAnalysis],
    ) -> Iterator[tuple[LanguageAdapter, Path, ImportReference]]:
        """Yield ``(adapter, importer, reference)`` triples in source-file order."""
        for source_file in source_files:
            analysis = analyses[source_file]
            adapter = detect_language_adapter(source_file, self.language)
            if adapter is None or not analysis.readable:
                continue
            for reference in analysis.imports:
                yield adapter, source_file, reference

    @staticmethod
    def _resolution_key(
        adapter: LanguageAdapter,
        importer: Path,
        reference: ImportReference,
    ) -> _ResolutionKey:
        # The suffix matters: in one directory, a ``.vue`` file and a ``.js`` file read by
        # the same adapter may resolve the same alias differently.
        # Both directories of a linked file: TypeScript resolves from the one it links to,
        # Python from the one holding the link.
        return (
            adapter.name,
            reference.qualified_module,
            *_parents(importer),
            importer.suffix.lower(),
        )

    def _resolve(
        self,
        source_files: list[Path],
        analyses: dict[Path, FileAnalysis],
        roots: list[Path],
    ) -> dict[_ResolutionKey, tuple[Path, ...]]:
        """Resolve each distinct (adapter, module, importer directory and suffix) once.

        Adapters resolve an import from the importer's directory and kind only, so
        files of the same directory and suffix share their resolutions. A reference may
        stand for several files (the parts of a C# partial type); they are deduplicated.
        """
        resolutions: dict[_ResolutionKey, tuple[Path, ...]] = {}
        for adapter, importer, reference in self._references(source_files, analyses):
            key = self._resolution_key(adapter, importer, reference)
            if key not in resolutions:
                targets = adapter.resolve_targets(key[1], importer, source_files, roots)
                resolutions[key] = tuple(dict.fromkeys(targets))
        return resolutions

    def _count(
        self,
        source_files: list[Path],
        analyses: dict[Path, FileAnalysis],
        resolutions: dict[_ResolutionKey, tuple[Path, ...]],
    ) -> dict[str, int]:
        """Count resolved ``path`` and ``path::symbol`` keys in source-file order.

        Each target file of a reference counts once for that reference. A file never
        counts as its own importer (a PHP class naming itself, ``new Money()`` in
        ``Money.php``).
        """
        symbol_counts: dict[str, int] = defaultdict(int)
        # Exports are read with the adapter of the file's suffix: an analysis made by
        # the same adapter already holds them.
        exports_by_file: dict[Path, dict[str, str]] = {
            path: dict(analysis.exports)
            for path, analysis in analyses.items()
            if analysis.exports is not None
            and analysis.readable
            and _same_adapter(path, self.language)
        }
        for adapter, importer, reference in self._references(source_files, analyses):
            for target in resolutions[self._resolution_key(adapter, importer, reference)]:
                if target == importer:
                    continue
                self._count_target(target, reference, symbol_counts, exports_by_file)
        return dict(symbol_counts)

    def _count_target(
        self,
        target: Path,
        reference: ImportReference,
        symbol_counts: dict[str, int],
        exports_by_file: dict[Path, dict[str, str]],
    ) -> None:
        """Count one reference to one resolved file, per imported symbol."""
        path_key = self._path_key(target)
        if not reference.symbols:
            symbol_counts[path_key] += 1
            return
        exports = self._exports_for(target, exports_by_file)
        for symbol in reference.symbols:
            local = exports.get(symbol, symbol)
            # "*" stands for the whole file: a namespace import, or an export that is
            # the file itself (the default export of a Vue component).
            if "*" in (symbol, local):
                symbol_counts[path_key] += 1
            else:
                symbol_counts[f"{path_key}::{local}"] += 1

    def _exports_for(
        self,
        target: Path,
        exports_by_file: dict[Path, dict[str, str]],
    ) -> dict[str, str]:
        """Return an imported file's exports, read once with the adapter of its suffix."""
        if target not in exports_by_file:
            adapter = detect_language_adapter(target, "auto")
            source = read_source(target) if adapter else None
            exports_by_file[target] = (
                adapter.extract_exports(source, target.suffix.lower())
                if adapter and source is not None
                else {}
            )
        return exports_by_file[target]

    def _collect_source_files(
        self,
        source_dirs: list[Path],
        adapters: list[LanguageAdapter],
    ) -> list[Path]:
        extensions = {suffix for adapter in adapters for suffix in adapter.extensions}
        files = ScannedFiles()
        for base in source_dirs:
            if (
                base.is_file()
                and base.suffix.lower() in extensions
                and not self._is_ignored_path(base)
            ):
                files.append(base)
            elif base.is_dir():
                files.extend(self._walk(base, extensions))
        return files

    def _project_files(self, roots: list[Path]) -> list[Path]:
        """Project files whose content changes how imports resolve: below the roots, and
        in their parent directories (a ``tsconfig.json`` or ``composer.json`` above
        ``src/`` applies to it)."""
        found: list[Path] = []
        for root in roots:
            found.extend(_parent_project_files(root))
            if not root.is_dir():
                continue
            for current, directories, names in os.walk(root):
                directories[:] = [name for name in directories if name not in _IGNORED_DIRS]
                found.extend(
                    Path(current, name)
                    for name in names
                    if name in _PROJECT_FILE_NAMES or Path(name).suffix.lower() == ".csproj"
                )
        return sorted(found)

    def _walk(self, base: Path, extensions: set[str]) -> list[Path]:
        """List matching files below ``base`` in a stable order, without descending into
        ignored directories (walking ``node_modules`` dominated the scan time)."""
        found: list[Path] = []
        for root, directories, names in os.walk(base):
            directories[:] = [name for name in directories if name not in _IGNORED_DIRS]
            current = Path(root)
            found.extend(
                current / name
                for name in names
                if Path(name).suffix.lower() in extensions
                and not self._is_ignored_path(current / name)
            )
        return sorted(found)

    def _is_ignored_path(self, path: Path) -> bool:
        return any(part in _IGNORED_DIRS for part in path.parts)

    def _path_key(self, source_file: Path) -> str:
        return str(source_file).replace("\\", "/")

    def _normalize(self, scores: dict[str, int]) -> dict[str, float]:
        """Normalize scores between zero and one."""
        if not scores:
            return {}
        max_score = max(scores.values())
        if max_score == 0:
            return dict.fromkeys(scores, 0.0)
        return {key: value / max_score for key, value in scores.items()}
