"""Hygiene of the test suite and of the real-report script (spec #147: AC-28).

The script that regenerates the real reports runs the C# tests under Docker on arm64
machines too, tests are named after the behaviour they prove (not after a review round),
and no test asserts on a measured duration: performance is proven by the benchmark.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

_ROOT = Path(__file__).parent.parent
_TESTS = Path(__file__).parent
_CLOCKS = {"perf_counter", "perf_counter_ns", "time", "time_ns", "monotonic", "monotonic_ns"}


def test_csharp_report_step_disables_the_artifacts_directory_verification() -> None:
    """TEST-BCOV-45 — AC-28: the C# ``docker run`` of ``generate-real-coverage.sh``
    passes ``VSTEST_DISABLE_ARTIFACTS_DIRECTORY_VERIFICATION=1``, without which
    ``dotnet test`` fails in the SDK image under Docker on arm64."""
    script = (_ROOT / "scripts" / "generate-real-coverage.sh").read_text(encoding="utf-8")
    csharp = script.split("real_csharp)", 2)[2].split(";;", 1)[0]

    assert re.search(r"-e\s+VSTEST_DISABLE_ARTIFACTS_DIRECTORY_VERIFICATION=1\b", csharp)
    assert "mcr.microsoft.com/dotnet/sdk" in csharp


def _clock_calls_in_assertions(source: str) -> list[int]:
    """Lines of ``assert`` statements that call ``time.<clock>()``."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Assert):
            continue
        for call in ast.walk(node):
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr in _CLOCKS
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "time"
            ):
                lines.append(node.lineno)
    return lines


def test_no_test_asserts_on_a_duration_or_is_named_after_a_review_round() -> None:
    """TEST-BCOV-46 — AC-28: no assertion of ``tests/`` reads a clock, and no test file
    is called ``test_review_round*.py``."""
    timed = {
        path.name: lines
        for path in sorted(_TESTS.glob("test_*.py"))
        if (lines := _clock_calls_in_assertions(path.read_text(encoding="utf-8")))
    }
    review_rounds = sorted(path.name for path in _TESTS.glob("test_review_round*.py"))

    assert timed == {}
    assert review_rounds == []
