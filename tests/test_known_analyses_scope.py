"""The analyses kept for the coverage report are those of the last scan only: a
long-lived process running many scans does not keep every analysis in memory."""

from __future__ import annotations

from pathlib import Path

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages.base import known_analysis


def _module(directory: Path, name: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.py"
    path.write_text("def run():\n    return 1\n", encoding="utf-8")
    return path.resolve()


def test_a_new_scan_forgets_the_analyses_of_the_previous_one(tmp_path) -> None:
    first = _module(tmp_path / "first", "alpha")
    second = _module(tmp_path / "second", "beta")
    indicator = ImportCountIndicator(language="python")

    indicator.compute([str(tmp_path / "first")])
    assert known_analysis(first, "python") is not None

    indicator.compute([str(tmp_path / "second")])
    assert known_analysis(second, "python") is not None
    assert known_analysis(first, "python") is None
