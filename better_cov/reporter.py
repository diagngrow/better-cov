"""Console report and JSON export for weighted coverage score."""

from __future__ import annotations

import errno
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from better_cov.scorer import WeightedCoverageResult

_BAR_WIDTH = 20
_TOP_N = 10


def _safe_output_path(
    output_path: str | Path,
    base: Path | None = None,
) -> Path:
    """Normalize an output path without resolving any output symlinks."""
    base = Path.cwd().resolve() if base is None else base
    candidate = Path(output_path).expanduser()
    if not candidate.is_absolute():
        candidate = base / candidate
    normalized = Path(os.path.normpath(candidate))
    try:
        relative = normalized.relative_to(base)
    except ValueError as error:
        suffix = [normalized.name]
        ancestor = normalized.parent
        while ancestor != ancestor.parent:
            if ancestor.resolve(strict=False) == base:
                relative = Path(*reversed(suffix))
                break
            suffix.append(ancestor.name)
            ancestor = ancestor.parent
        else:
            raise ValueError(
                "output path must stay within the current working directory"
            ) from error
        normalized = base / relative
    if not relative.parts:
        raise ValueError("output path must name a file")
    return normalized


def _supports_secure_output() -> bool:
    """Return whether the platform supports descriptor-relative no-follow opens."""
    return (
        os.open in os.supports_dir_fd
        and os.mkdir in os.supports_dir_fd
        and hasattr(os, "O_DIRECTORY")
        and hasattr(os, "O_NOFOLLOW")
    )


def _open_directory_component(name: str, parent_fd: int) -> int:
    """Open or create one output directory without following symlinks."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        return os.open(name, flags, dir_fd=parent_fd)
    except FileNotFoundError:
        try:
            os.mkdir(name, dir_fd=parent_fd)
        except FileExistsError:
            pass
        return os.open(name, flags, dir_fd=parent_fd)


def _open_output_file_fallback(output: Path, base: Path) -> TextIO:
    """Open an output path with best-effort symlink checks on unsupported platforms."""
    current = base
    for component in output.relative_to(base).parts:
        current /= component
        if current.is_symlink():
            raise ValueError("output path must not contain symbolic links")
    output.parent.mkdir(parents=True, exist_ok=True)
    return output.open("w", encoding="utf-8")


def _open_output_file(output_path: str | Path) -> TextIO:
    """Open an output relative to cwd while rejecting symlink path components.

    Platforms without descriptor-relative and no-follow open support use a
    best-effort check because their standard library cannot eliminate the
    corresponding symlink race.
    """
    base = Path.cwd().resolve()
    output = _safe_output_path(output_path, base)
    if not _supports_secure_output():
        return _open_output_file_fallback(output, base)

    relative = output.relative_to(base)
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    base_fd = os.open(".", directory_flags)
    parent_fd = base_fd
    try:
        for component in relative.parts[:-1]:
            next_fd = _open_directory_component(component, parent_fd)
            if parent_fd != base_fd:
                os.close(parent_fd)
            parent_fd = next_fd
        output_fd = os.open(
            relative.parts[-1],
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
            0o666,
            dir_fd=parent_fd,
        )
        try:
            return os.fdopen(output_fd, "w", encoding="utf-8")
        except BaseException:
            os.close(output_fd)
            raise
    except OSError as error:
        if error.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise ValueError("output path must not contain symbolic links") from error
        raise
    finally:
        if parent_fd != base_fd:
            os.close(parent_fd)
        os.close(base_fd)


def _coverage_bar(rate: float, width: int = _BAR_WIDTH) -> str:
    """Generates an ASCII bar representing the coverage rate."""
    filled = round(rate * width)
    empty = width - filled
    return f"[{'█' * filled}{'░' * empty}]"


def _color(text: str, code: str) -> str:
    """Wraps text with an ANSI code if the terminal supports it."""
    return f"\033[{code}m{text}\033[0m"


def _score_color(score_pct: float) -> str:
    """Returns an ANSI color code based on the score."""
    if score_pct >= 80:
        return "32"
    if score_pct >= 50:
        return "33"
    return "31"


def print_report(result: WeightedCoverageResult, top_n: int = _TOP_N) -> None:
    """Displays the weighted coverage report in the console."""
    sep = "─" * 72

    print()
    print(_color("  Weighted Coverage Report", "1"))
    print(sep)

    score_str = f"{result.global_score_pct:.1f}%"
    raw_str = f"{result.raw_coverage * 100:.1f}%"
    color = _score_color(result.global_score_pct)

    print(
        f"  {'Weighted score':<20} {_color(score_str, color)} "
        f" {_coverage_bar(result.global_score)}"
    )
    print(
        f"  {'Raw coverage':<20} {raw_str:<8} "
        f" {_coverage_bar(result.raw_coverage)}"
    )
    diff = result.global_score_pct - result.raw_coverage * 100
    diff_str = f"{diff:+.1f}%"
    print(f"  {'Difference':<20} {diff_str}")
    print()
    print(f"  Indicators : {', '.join(result.indicators) or 'none'}")
    print(f"  Functions  : {result.total_functions}")
    print(sep)

    if result.functions:
        top = result.functions[:top_n]
        print()
        print(
            _color(
                f"  Top {min(top_n, len(top))} most important functions",
                "1",
            )
        )
        print()

        header = (
            f"  {'File':<35} {'Function':<30} {'Coverage':>9}  {'Importance':>10}"
        )
        print(_color(header, "2"))
        print("  " + "·" * 68)

        for fs in top:
            short_file = fs.file
            if len(short_file) > 33:
                short_file = "…" + short_file[-32:]
            short_func = fs.function
            if len(short_func) > 28:
                short_func = short_func[:27] + "…"
            cov_str = f"{fs.line_rate * 100:.1f}%"
            cov_color = _score_color(fs.line_rate * 100)
            imp_str = f"{fs.importance:.3f}"
            print(
                f"  {short_file:<35} {short_func:<30} "
                f"{_color(cov_str, cov_color):>9}  {imp_str:>10}"
            )

    print()
    print(sep)
    print()


def format_markdown_report(result: WeightedCoverageResult, top_n: int = _TOP_N) -> str:
    """Generates a Markdown report suitable for a PR comment."""
    score_pct = result.global_score_pct
    raw_pct = result.raw_coverage * 100
    diff = score_pct - raw_pct

    if score_pct >= 80:
        badge = "🟢"
    elif score_pct >= 50:
        badge = "🟡"
    else:
        badge = "🔴"

    lines: list[str] = [
        "<!-- better-cov-report -->",
        "## 📊 Weighted Coverage Report",
        "",
        "| Metric | Value |",
        "|--------|-------|",
        f"| {badge} Weighted score | **{score_pct:.1f}%** |",
        f"| Raw coverage | {raw_pct:.1f}% |",
        f"| Difference | {diff:+.1f}% |",
        f"| Functions | {result.total_functions} |",
        f"| Indicators | {', '.join(result.indicators) or 'none'} |",
    ]

    if result.functions:
        top = result.functions[:top_n]
        lines.extend(
            [
                "",
                f"### Top {min(top_n, len(top))} most important functions",
                "",
                "| File | Function | Coverage | Importance |",
                "|------|----------|----------|------------|",
            ]
        )
        for fs in top:
            short_file = fs.file
            if len(short_file) > 40:
                short_file = "…" + short_file[-39:]
            cov_pct = fs.line_rate * 100
            if cov_pct >= 80:
                cov_icon = "🟢"
            elif cov_pct >= 50:
                cov_icon = "🟡"
            else:
                cov_icon = "🔴"
            lines.append(
                f"| `{short_file}` | `{fs.function}` | {cov_icon} {cov_pct:.1f}% | {fs.importance:.3f} |"
            )

    lines.append("")
    lines.append(
        f"<sub>Generated by [better-cov](https://github.com/diagngrow/better-cov) "
        f"· {datetime.now(tz=timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}</sub>"
    )
    return "\n".join(lines)


def export_markdown(result: WeightedCoverageResult, output_path: str | Path, top_n: int = _TOP_N) -> None:
    """Exports the Markdown report to a file."""
    with _open_output_file(output_path) as output:
        output.write(format_markdown_report(result, top_n=top_n))


def export_json(result: WeightedCoverageResult, output_path: str | Path) -> None:
    """Exports the complete result to JSON format.

    Structure:
    {
        "generated_at": "<ISO timestamp>",
        "score": { "weighted_pct": ..., "raw_pct": ... },
        "config": {
            "source_dirs": [...], "indicators": [...], "total_functions": ...,
            "untested_core_percentile": ..., "untested_core_coverage": ...
        },
        "functions": [
            {
                "file": ..., "function": ..., "line_rate": ...,
                "lines_covered": ..., "lines_total": ...,
                "importance": ..., "indicator_scores": {...}
            },
            ...
        ],
        "files": [
            {
                "file": ..., "importance_percentile": ..., "line_rate": ...,
                "lines_covered": ..., "lines_total": ..., "untested_core": ...,
                "uncovered_functions": [...]
            },
            ...
        ]
    }
    """
    data = {
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        "score": {
            "weighted_pct": result.global_score_pct,
            "weighted": result.global_score,
            "raw_pct": round(result.raw_coverage * 100, 2),
            "raw": result.raw_coverage,
            "diff_pct": round(result.global_score_pct - result.raw_coverage * 100, 2),
        },
        "config": {
            "source_dirs": result.source_dirs,
            "indicators": result.indicators,
            "total_functions": result.total_functions,
            "untested_core_percentile": result.untested_core_percentile,
            "untested_core_coverage": result.untested_core_coverage,
        },
        "functions": [
            {
                "file": fs.file,
                "function": fs.function,
                "line_rate": fs.line_rate,
                "lines_covered": fs.lines_covered,
                "lines_total": fs.lines_total,
                "importance": fs.importance,
                "weighted_contribution": fs.weighted_contribution,
                "indicator_scores": fs.indicator_scores,
            }
            for fs in result.functions
        ],
        "files": [
            {
                "file": fd.file,
                "importance_percentile": fd.importance_percentile,
                "line_rate": fd.line_rate,
                "lines_covered": fd.lines_covered,
                "lines_total": fd.lines_total,
                "untested_core": fd.untested_core,
                "uncovered_functions": fd.uncovered_functions,
            }
            for fd in result.files
        ],
    }

    with _open_output_file(output_path) as output:
        output.write(json.dumps(data, indent=2, ensure_ascii=False))
