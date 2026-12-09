"""Language-independent coverage models."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class FunctionCoverage:
    """Coverage of an individual function or method."""

    file: str
    function: str
    line_rate: float
    lines_covered: int
    lines_total: int


@dataclass
class CoverageReport:
    """Per-function coverage plus each file's own line counters.

    ``file_lines`` maps a report file to its ``(covered, total)`` lines as the report
    counts them for the whole file: lines outside any method are included, which a sum
    over methods would miss.
    """

    functions: list[FunctionCoverage]
    file_lines: dict[str, tuple[int, int]]
