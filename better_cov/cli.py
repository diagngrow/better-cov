"""CLI entry point for better-cov.

Usage:
    # Shorthand: pass a project directory, coverage.xml and src/ are auto-detected
    python -m better_cov /path/to/project

    # Explicit:
    python -m better_cov \\
        --coverage-xml coverage.xml \\
        --source-dirs src/ tests/ \\
        --output better_cov.json \\
        [--min-score 80] \\
        [--top-n 10] \\
        [--jobs 4] \\
        [--cache-dir .better_cov_cache] \\
        [--untested-core-percentile 0.9] \\
        [--untested-core-coverage 0.5]
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages.registry import LANGUAGE_NAMES
from better_cov.parsers.cobertura import parse_coverage_report
from better_cov.reporter import export_json, export_markdown, print_report
from better_cov.scorer import (
    DEFAULT_UNTESTED_CORE_COVERAGE,
    DEFAULT_UNTESTED_CORE_PERCENTILE,
    IndicatorConfig,
    compute_weighted_coverage,
)

DEFAULT_JOBS = 1
"""Measured (spec #147, PAUSE-HUMAINE-2): workers are slower and use more CPU time on
small and medium code bases, and gain about 15 % on 2,000 files."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="better_cov",
        description="Computes a coverage score weighted by function importance.",
    )
    parser.add_argument(
        "project_dir",
        nargs="?",
        default=None,
        metavar="PROJECT_DIR",
        help=(
            "Optional project root directory. Auto-detects coverage.xml or "
            "coverage/cobertura-coverage.xml and source directories below PROJECT_DIR."
        ),
    )
    parser.add_argument(
        "--coverage-xml",
        default="coverage.xml",
        metavar="PATH",
        help="Path to the coverage.xml file (default: coverage.xml)",
    )
    parser.add_argument(
        "--source-dirs",
        nargs="+",
        default=["src/"],
        metavar="DIR",
        help="Directories to scan for computing importance (default: src/)",
    )
    parser.add_argument(
        "--language",
        choices=LANGUAGE_NAMES,
        default="auto",
        help="Source language (default: auto-detect from file extensions)",
    )
    parser.add_argument(
        "--output",
        default="better_cov.json",
        metavar="PATH",
        help="Output JSON file (default: better_cov.json)",
    )
    parser.add_argument(
        "--min-score",
        type=float,
        default=None,
        metavar="PCT",
        help=(
            "Minimum expected score in %%. "
            "If the computed score is lower, exit code 1 (useful in CI)."
        ),
    )
    parser.add_argument(
        "--min-importance",
        type=float,
        default=0.1,
        metavar="FLOAT",
        help=(
            "Minimum importance for functions not referenced "
            "by any indicator (default: 0.1)"
        ),
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=10,
        metavar="N",
        help="Number of functions to display in the console report (default: 10)",
    )
    parser.add_argument(
        "--markdown-output",
        default=None,
        metavar="PATH",
        help="Optional path to write a Markdown report (e.g. better_cov.md) for PR comments",
    )
    parser.add_argument(
        "--jobs",
        type=_positive_int,
        default=DEFAULT_JOBS,
        metavar="N",
        help=(
            "Number of worker processes analysing source files (default: 1). More "
            "workers only pay off on large code bases (about 1,000 files and more); "
            "the result is identical whatever the value"
        ),
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        metavar="PATH",
        help=(
            "Directory where per-file analyses are reused between runs; modified files "
            "are analysed again (default: no cache, nothing written)"
        ),
    )
    parser.add_argument(
        "--untested-core-percentile",
        type=_unit_interval,
        default=DEFAULT_UNTESTED_CORE_PERCENTILE,
        metavar="FLOAT",
        help=(
            "Importance percentile (0 to 1) from which a file may belong to the "
            "untested core in the JSON export (default: 0.9)"
        ),
    )
    parser.add_argument(
        "--untested-core-coverage",
        type=_unit_interval,
        default=DEFAULT_UNTESTED_CORE_COVERAGE,
        metavar="FLOAT",
        help=(
            "Line coverage (0 to 1) below which an important file belongs to the "
            "untested core in the JSON export (default: 0.5)"
        ),
    )
    return parser


def _positive_int(value: str) -> int:
    """Parse a strictly positive integer argument."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid integer: {value!r}") from None
    if number < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {number}")
    return number


def _unit_interval(value: str) -> float:
    """Parse a share between 0 and 1, bounds included (``nan`` and ``inf`` refused)."""
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid number: {value!r}") from None
    if not 0.0 <= number <= 1.0:
        raise argparse.ArgumentTypeError(f"must be between 0 and 1, got {value}")
    return number


_IGNORED_DIRS = {".git", ".venv", "node_modules"}


def _find_source_dirs(root: Path) -> list[str]:
    """Find nested src directories without traversing ignored branches."""
    found: list[str] = []
    for current, directories, _ in os.walk(root):
        retained: list[str] = []
        for directory in sorted(directories):
            if directory in _IGNORED_DIRS:
                continue
            if directory == "src":
                found.append(str(Path(current) / directory))
            else:
                retained.append(directory)
        directories[:] = retained
    return sorted(found)


def _resolve_args(args: argparse.Namespace) -> argparse.Namespace:
    """Fills in coverage_xml and source_dirs from project_dir when not explicitly set."""
    if args.project_dir is None:
        return args
    root = Path(args.project_dir)
    parser = build_parser()
    defaults = parser.parse_args([])
    if args.coverage_xml == defaults.coverage_xml:
        candidates = [root / "coverage.xml", root / "coverage" / "cobertura-coverage.xml"]
        args.coverage_xml = str(next((path for path in candidates if path.is_file()), candidates[0]))
    if args.source_dirs == defaults.source_dirs:
        direct = root / "src"
        if direct.is_dir():
            args.source_dirs = [str(direct)]
        else:
            found = _find_source_dirs(root)
            args.source_dirs = found if found else [str(direct)]
    return args


def main(argv: list[str] | None = None) -> int:
    """Main entry point. Returns the exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    args = _resolve_args(args)

    indicator = ImportCountIndicator(
        language=args.language,
        jobs=args.jobs,
        cache_dir=args.cache_dir,
    )
    if Path(args.coverage_xml).is_file():
        # Analyse the sources first, in parallel: the report then reuses those analyses.
        indicator.compute(args.source_dirs)

    try:
        report = parse_coverage_report(
            args.coverage_xml,
            source_roots=args.source_dirs,
            language=args.language,
            base_dir=args.project_dir,
        )
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    functions = report.functions
    if not functions:
        print(
            "Warning: no functions found in coverage.xml.",
            file=sys.stderr,
        )

    indicators = [
        IndicatorConfig(indicator=indicator, weight=1.0),
    ]

    result = compute_weighted_coverage(
        functions=functions,
        indicator_configs=indicators,
        source_dirs=args.source_dirs,
        min_importance=args.min_importance,
        untested_core_percentile=args.untested_core_percentile,
        untested_core_coverage=args.untested_core_coverage,
        file_lines=report.file_lines,
        unique_line_files=report.unique_line_files,
        file_paths=report.file_paths,
        unlocated_files=report.unlocated_files,
    )

    print_report(result, top_n=args.top_n)
    export_json(result, args.output)
    print(f"  Result exported → {args.output}")

    if args.markdown_output is not None:
        export_markdown(result, args.markdown_output, top_n=args.top_n)
        print(f"  Markdown report → {args.markdown_output}")
    print()

    if args.min_score is not None and result.global_score_pct < args.min_score:
        print(
            f"  Score {result.global_score_pct:.1f}% < threshold {args.min_score:.1f}% → failure",
            file=sys.stderr,
        )
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
