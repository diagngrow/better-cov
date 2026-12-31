"""Tied files below the top share the bottom of their group (decision of PAUSE-HUMAINE-1,
spec #147: AC-20)."""

from __future__ import annotations

from better_cov.indicators.base import ImportanceIndicator
from better_cov.models import FunctionCoverage
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage


class _FixedScores(ImportanceIndicator):
    def __init__(self, scores: dict[str, float]) -> None:
        self._scores = scores

    @property
    def name(self) -> str:
        return "fixed"

    def compute(self, source_dirs: list[str]) -> dict[str, float]:
        return dict(self._scores)


def _files(scores: dict[str, float]) -> dict[str, tuple[float, bool]]:
    result = compute_weighted_coverage(
        functions=[FunctionCoverage(f"src/{name}.py", "run", 0.0, 0, 1) for name in scores],
        indicator_configs=[IndicatorConfig(_FixedScores({f"src/{n}.py": s for n, s in scores.items()}))],
        source_dirs=["src"],
    )
    return {
        item.file.removeprefix("src/").removesuffix(".py"): (item.importance_percentile, item.untested_core)
        for item in result.files
    }


def test_a_large_tie_group_below_the_top_is_not_untested_core_as_a_whole() -> None:
    """Twenty uncovered files tied just below the two top ones share the bottom of their
    group (percentile 0.5 of 41 files), far below 0.9: none of them is flagged."""
    scores = {f"low{i}": 0.1 for i in range(19)}
    scores |= {f"tied{i}": 0.5 for i in range(20)}
    scores |= {"top0": 1.0, "top1": 1.0}

    files = _files(scores)

    assert {files[f"tied{i}"] for i in range(20)} == {(round(19 / 40, 6), False)}
    assert files["top0"] == files["top1"] == (1.0, True)
    assert files["low0"] == (0.0, False)


def test_the_top_group_is_alone_at_the_maximum() -> None:
    """A single top file is at 1.0, the group tied just below it at the bottom of theirs."""
    files = _files({"a": 1.0, "b": 0.5, "c": 0.5, "d": 0.2})

    assert files["a"] == (1.0, True)
    assert files["b"][0] == files["c"][0] == round(1 / 3, 6)
    assert files["d"][0] == 0.0
