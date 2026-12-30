"""Computes the coverage score weighted by function importance.

Formula:
    weighted_score = Σ(line_rate_i × importance_i) / Σ(importance_i)

A function's importance is the weighted sum of scores from each
indicator. Functions not referenced by any indicator receive
a minimum importance (``min_importance``) to avoid being ignored.

Files of the coverage report are also aggregated: their raw importance (the
indicators' score of the file itself, or the highest composite score of its functions,
before the ``min_importance`` floor; never a sum, so that it does not grow with the
number of methods) is ranked as a percentile among the report files, and important
but poorly covered files form the "untested core".
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass, field

from better_cov.indicators.base import ImportanceIndicator
from better_cov.models import FunctionCoverage


@dataclass
class IndicatorConfig:
    """Binds an indicator with its relative weight in the calculation."""

    indicator: ImportanceIndicator
    weight: float = 1.0
    """Weight of this indicator in the composite importance score."""


@dataclass
class FunctionScore:
    """Detailed score for an individual function."""

    file: str
    function: str
    line_rate: float
    lines_covered: int
    lines_total: int
    importance: float
    """Normalized importance score [min_importance, 1.0]."""
    weighted_contribution: float
    """Weighted contribution of this function to the global score."""
    indicator_scores: dict[str, float] = field(default_factory=dict)
    """Raw scores per indicator (for debugging/detailed reporting)."""


DEFAULT_UNTESTED_CORE_PERCENTILE = 0.9
"""Importance percentile from which a file may belong to the untested core."""

DEFAULT_UNTESTED_CORE_COVERAGE = 0.5
"""Line coverage below which an important file belongs to the untested core."""


@dataclass
class FileScore:
    """Aggregated importance and coverage of a file of the coverage report."""

    file: str
    importance_percentile: float
    """Share of the other report files strictly less important than this one, in
    [0.0, 1.0]; files tied at the top, and a file alone in the report, are at 1.0."""
    line_rate: float
    lines_covered: int
    lines_total: int
    untested_core: bool
    """True when the file is used, important (percentile) and poorly covered."""
    uncovered_functions: list[str] = field(default_factory=list)
    """Functions without covered lines, from the most to the least imported."""


@dataclass
class WeightedCoverageResult:
    """Complete result of the weighted coverage calculation."""

    global_score: float
    """Global weighted score between 0.0 and 1.0."""

    global_score_pct: float
    """Global score as percentage (0 to 100)."""

    raw_coverage: float
    """Unweighted raw coverage (for comparison)."""

    total_functions: int
    functions: list[FunctionScore]

    source_dirs: list[str]
    indicators: list[str]
    """Names of indicators used."""

    files: list[FileScore] = field(default_factory=list)
    """Per-file aggregates, sorted by file path."""

    untested_core_percentile: float = DEFAULT_UNTESTED_CORE_PERCENTILE
    """Importance percentile applied to flag the untested core."""

    untested_core_coverage: float = DEFAULT_UNTESTED_CORE_COVERAGE
    """Line coverage threshold applied to flag the untested core."""


def compute_weighted_coverage(
    functions: list[FunctionCoverage],
    indicator_configs: list[IndicatorConfig],
    source_dirs: list[str],
    min_importance: float = 0.1,
    untested_core_percentile: float = DEFAULT_UNTESTED_CORE_PERCENTILE,
    untested_core_coverage: float = DEFAULT_UNTESTED_CORE_COVERAGE,
    file_lines: dict[str, tuple[int, int]] | None = None,
    unique_line_files: frozenset[str] | None = None,
    file_paths: dict[str, str] | None = None,
    unlocated_files: frozenset[str] = frozenset(),
) -> WeightedCoverageResult:
    """Computes the weighted coverage score.

    Args:
        functions: List of per-function coverages (from parse_coverage_xml).
        indicator_configs: Importance indicators with their weights.
        source_dirs: Source directories passed to indicators.
        min_importance: Minimum importance for functions not referenced
            by any indicator (prevents them from being completely ignored).
        untested_core_percentile: Importance percentile from which a file may
            belong to the untested core.
        untested_core_coverage: Line coverage below which an important file
            belongs to the untested core.
        file_lines: Each report file's own ``(covered, total)`` lines.
        unique_line_files: Files whose functions may share lines: when their
            functions count more lines than the file has, the raw coverage counts
            their ``file_lines`` instead of the sum over their functions.
        file_paths: Complete path of report files named relative to the repository:
            their importance is looked up with it, so that a short name never takes
            the score of a longer path it is a suffix of.
        unlocated_files: Report files that no single scanned file matches: their
            importance is 0, never that of a file whose path ends like their name.

    Returns:
        WeightedCoverageResult with global score and per-function details.
    """
    indicator_scores_map: dict[str, dict[str, float]] = {}
    indicator_score_indexes: dict[str, _ScoreIndex] = {}
    # An empty report needs no scan of the sources.
    for ic in indicator_configs if functions or file_lines else []:
        scores = ic.indicator.compute(source_dirs)
        indicator_scores_map[ic.indicator.name] = scores
        indicator_score_indexes[ic.indicator.name] = _build_score_index(scores)

    total_weight = sum(ic.weight for ic in indicator_configs) or 1.0
    lookup_paths = file_paths or {}

    def file_importance(path: str) -> float:
        if path in unlocated_files:
            return 0.0
        return _composite_file_score(
            lookup_paths.get(path, path),
            indicator_configs,
            indicator_scores_map,
            indicator_score_indexes,
            total_weight,
        )

    if not functions:
        return WeightedCoverageResult(
            global_score=0.0,
            global_score_pct=0.0,
            raw_coverage=0.0,
            total_functions=0,
            functions=[],
            source_dirs=source_dirs,
            indicators=[ic.indicator.name for ic in indicator_configs],
            files=_aggregate_files(
                [],
                [],
                percentile_threshold=untested_core_percentile,
                coverage_threshold=untested_core_coverage,
                file_lines=file_lines,
                file_importance=file_importance,
            ),
            untested_core_percentile=untested_core_percentile,
            untested_core_coverage=untested_core_coverage,
        )

    function_scores: list[FunctionScore] = []
    raw_importances: list[float] = []
    for fc in functions:
        raw_scores: dict[str, float] = {}
        composite_importance = 0.0

        for ic in indicator_configs:
            scores = indicator_scores_map[ic.indicator.name]
            score = (
                0.0
                if fc.file in unlocated_files
                else _lookup_score(
                    lookup_paths.get(fc.file, fc.file),
                    scores,
                    fc.function,
                    index=indicator_score_indexes[ic.indicator.name],
                )
            )
            raw_scores[ic.indicator.name] = score
            composite_importance += score * ic.weight

        composite_importance /= total_weight
        raw_importances.append(composite_importance)

        importance = max(min_importance, composite_importance)

        function_scores.append(
            FunctionScore(
                file=fc.file,
                function=fc.function,
                line_rate=fc.line_rate,
                lines_covered=fc.lines_covered,
                lines_total=fc.lines_total,
                importance=importance,
                weighted_contribution=fc.line_rate * importance,
                indicator_scores=raw_scores,
            )
        )

    measurable_scores = [fs for fs in function_scores if fs.lines_total > 0]
    total_importance = sum(fs.importance for fs in measurable_scores)
    if total_importance == 0:
        global_score = 0.0
    else:
        global_score = (
            sum(fs.line_rate * fs.importance for fs in measurable_scores)
            / total_importance
        )

    function_lines: dict[str, int] = {}
    for fc in functions:
        function_lines[fc.file] = function_lines.get(fc.file, 0) + fc.lines_total
    # Only files whose functions count some line twice: elsewhere the functions' sum
    # stays the raw coverage of 0.3.0.
    by_file_lines = {
        path: counts
        for path, counts in (file_lines or {}).items()
        if unique_line_files
        and path in unique_line_files
        and function_lines.get(path, 0) > counts[1]
    }
    summed = [fc for fc in functions if fc.file not in by_file_lines]
    total_lines = sum(fc.lines_total for fc in summed) + sum(t for _, t in by_file_lines.values())
    raw_coverage = (
        (sum(fc.lines_covered for fc in summed) + sum(c for c, _ in by_file_lines.values()))
        / total_lines
        if total_lines > 0
        else 0.0
    )

    files = _aggregate_files(
        function_scores,
        raw_importances,
        percentile_threshold=untested_core_percentile,
        coverage_threshold=untested_core_coverage,
        file_lines=file_lines,
        file_importance=file_importance,
    )

    function_scores.sort(key=lambda fs: fs.importance, reverse=True)

    return WeightedCoverageResult(
        global_score=round(global_score, 6),
        global_score_pct=round(global_score * 100, 2),
        raw_coverage=round(raw_coverage, 6),
        total_functions=len(function_scores),
        functions=function_scores,
        source_dirs=source_dirs,
        indicators=[ic.indicator.name for ic in indicator_configs],
        files=files,
        untested_core_percentile=untested_core_percentile,
        untested_core_coverage=untested_core_coverage,
    )


def _composite_file_score(
    path: str,
    indicator_configs: list[IndicatorConfig],
    scores_map: dict[str, dict[str, float]],
    indexes: dict[str, _ScoreIndex],
    total_weight: float,
) -> float:
    """Weighted score of a file itself (whole-file imports), 0.0 when none."""
    normalized = path.replace("\\", "/")
    segments = _path_segments(normalized)
    total = 0.0
    for ic in indicator_configs:
        name = ic.indicator.name
        total += ic.weight * _file_score(path, normalized, segments, scores_map[name], indexes[name])
    return total / total_weight


def _aggregate_files(
    function_scores: list[FunctionScore],
    raw_importances: list[float],
    *,
    percentile_threshold: float,
    coverage_threshold: float,
    file_lines: dict[str, tuple[int, int]] | None = None,
    file_importance: Callable[[str], float] | None = None,
) -> list[FileScore]:
    """Aggregate functions per report file and flag the untested core.

    ``function_scores`` and ``raw_importances`` must be in report order: it breaks
    ties between equally imported uncovered functions. Report files without any
    function (``file_lines`` only, e.g. a JaCoCo marker interface) are ranked too.

    A file's importance is the highest of its own score (``file_importance``) and of
    its functions' raw importances. Its percentile is the share of the other files
    strictly less important: tied files share the bottom of their group, so a large
    tie group below the top does not reach the threshold as a whole; files tied at the
    top, and a file alone, are at 1.0. A file nobody uses (importance 0) is never part
    of the untested core.
    """
    grouped: dict[str, list[tuple[FunctionScore, float]]] = {}
    for score, raw_importance in zip(function_scores, raw_importances):
        grouped.setdefault(score.file, []).append((score, raw_importance))
    for path in file_lines or {}:
        grouped.setdefault(path, [])

    file_importances = {
        path: max(
            [raw for _, raw in entries]
            + [file_importance(path) if file_importance is not None else 0.0]
        )
        for path, entries in grouped.items()
    }
    ranked = sorted(file_importances.values())
    denominator = len(ranked) - 1

    files: list[FileScore] = []
    for path in sorted(grouped):
        entries = grouped[path]
        importance = file_importances[path]
        percentile = (
            bisect_left(ranked, importance) / denominator
            if denominator > 0 and importance < ranked[-1]
            else 1.0
        )
        # The report's own counters for the file, when it has them: they include the
        # lines outside any method, which a sum over methods would miss.
        lines_covered, lines_total = (file_lines or {}).get(path) or (
            sum(score.lines_covered for score, _ in entries),
            sum(score.lines_total for score, _ in entries),
        )
        line_rate = lines_covered / lines_total if lines_total > 0 else 0.0
        uncovered = sorted(
            (entry for entry in entries if entry[0].line_rate == 0),
            key=lambda entry: entry[1],
            reverse=True,
        )
        files.append(
            FileScore(
                file=path,
                importance_percentile=round(percentile, 6),
                line_rate=round(line_rate, 6),
                lines_covered=lines_covered,
                lines_total=lines_total,
                untested_core=(
                    importance > 0
                    and percentile >= percentile_threshold
                    and line_rate < coverage_threshold
                ),
                uncovered_functions=[score.function for score, _ in uncovered],
            )
        )
    return files


@dataclass(frozen=True)
class _PathScore:
    path: tuple[str, ...]
    score: float


@dataclass
class _ScoreIndex:
    symbols: dict[str, list[_PathScore]] = field(default_factory=dict)
    files: dict[str, list[_PathScore]] = field(default_factory=dict)


def _path_segments(path: str) -> tuple[str, ...]:
    """Normalize a path into non-empty slash-delimited segments."""
    return tuple(part for part in path.replace("\\", "/").split("/") if part)


def _paths_match(left: tuple[str, ...], right: tuple[str, ...]) -> bool:
    """Match equal paths or complete suffixes without partial filename matches."""
    if not left or not right:
        return False
    return (
        len(left) >= len(right) and left[-len(right) :] == right
    ) or (
        len(right) >= len(left) and right[-len(left) :] == left
    )


def _build_score_index(scores: dict[str, float]) -> _ScoreIndex:
    """Index score entries by symbol while retaining file-level fallbacks."""
    index = _ScoreIndex()
    for key, score in scores.items():
        if "::" in key:
            file_part, symbol = key.rsplit("::", 1)
            index.symbols.setdefault(symbol, []).append(
                _PathScore(_path_segments(file_part), score)
            )
        else:
            path = _path_segments(key)
            if path:
                index.files.setdefault(path[-1], []).append(_PathScore(path, score))
    return index


def _symbol_score(
    file_path: str,
    normalized_file: str,
    file_segments: tuple[str, ...],
    function: str,
    scores: dict[str, float],
    index: _ScoreIndex,
) -> float | None:
    """Look up an exact or suffix-matched symbol score."""
    symbols = [function] if function else []
    if "." in function:
        symbols.append(function.rsplit(".", 1)[0])
    for symbol in symbols:
        for exact_key in (f"{file_path}::{symbol}", f"{normalized_file}::{symbol}"):
            if exact_key in scores:
                return scores[exact_key]
        for candidate in index.symbols.get(symbol, []):
            if _paths_match(candidate.path, file_segments):
                return candidate.score
    return None


def _file_score(
    file_path: str,
    normalized_file: str,
    file_segments: tuple[str, ...],
    scores: dict[str, float],
    index: _ScoreIndex,
) -> float:
    """Look up an exact or suffix-matched file score."""
    for exact_key in (file_path, normalized_file):
        if exact_key in scores:
            return scores[exact_key]
    file_candidates = index.files.get(file_segments[-1], []) if file_segments else []
    for candidate in file_candidates:
        if _paths_match(candidate.path, file_segments):
            return candidate.score
    return 0.0


def _lookup_score(
    file_path: str,
    scores: dict[str, float],
    function: str = "",
    *,
    index: _ScoreIndex | None = None,
) -> float:
    """Looks up symbol, containing class, and file scores across path variants."""
    normalized_file = file_path.replace("\\", "/")
    file_segments = _path_segments(normalized_file)
    score_index = index or _build_score_index(scores)
    symbol_score = _symbol_score(
        file_path, normalized_file, file_segments, function, scores, score_index
    )
    return symbol_score if symbol_score is not None else _file_score(
        file_path, normalized_file, file_segments, scores, score_index
    )
