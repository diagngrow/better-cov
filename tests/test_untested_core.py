"""Untested core of the code, per file, in the JSON export (spec #147: AC-16 to AC-18).

Each file of the coverage report gets its importance as a percentile (0 to 1) among the
files of the report, its coverage, and whether it belongs to the untested core: importance
at or above the 90th percentile and coverage below 50 %. Both thresholds are CLI options.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from better_cov.cli import main

# Every module has three functions: `run` (lines 1-2), `compute` (4-5), `unused` (7-8).
_MODULE = (
    "def run():\n    return 1\n\n"
    "def compute():\n    return 2\n\n"
    "def unused():\n    return 3\n"
)
_LINES = (1, 2, 4, 5, 7, 8)


def _class_xml(name: str, hits: dict[int, int]) -> str:
    lines = "".join(f'<line number="{line}" hits="{hits.get(line, 1)}"/>' for line in _LINES)
    return f'<class filename="pkg/{name}.py"><lines>{lines}</lines></class>'


def _project(
    tmp_path: Path,
    *,
    importers: dict[str, int],
    low_coverage: tuple[str, ...],
    absent_from_report: tuple[str, ...] = (),
) -> Path:
    """Write ``pkg/<module>.py`` files imported by ``importers[module]`` distinct files.

    Modules listed in ``low_coverage`` only cover ``run`` (2 lines of 6, i.e. 33 %);
    the others are fully covered. Modules in ``absent_from_report`` are scanned for
    imports but missing from the Cobertura report.
    """
    src = tmp_path / "src"
    package = src / "pkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    for module in importers:
        (package / f"{module}.py").write_text(_MODULE, encoding="utf-8")
    users = src / "users"
    users.mkdir()
    (users / "__init__.py").write_text("", encoding="utf-8")
    for module, count in importers.items():
        for index in range(count):
            (users / f"use_{module}_{index}.py").write_text(
                f"from pkg.{module} import run, compute\n", encoding="utf-8"
            )
    classes = "".join(
        _class_xml(module, {line: 0 for line in (4, 5, 7, 8)} if module in low_coverage else {})
        for module in importers
        if module not in absent_from_report
    )
    report = tmp_path / "coverage.xml"
    report.write_text(
        f"<coverage><packages><package><classes>{classes}</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    return src


def _files(tmp_path: Path, monkeypatch, src: Path, *extra: str) -> dict[str, dict]:
    monkeypatch.chdir(tmp_path)
    code = main(
        [
            "--coverage-xml", str(tmp_path / "coverage.xml"),
            "--source-dirs", str(src),
            "--language", "python",
            "--output", "out.json",
            *extra,
        ]
    )
    assert code == 0
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    return {Path(item["file"]).stem: item for item in data["files"]}


# mod0 is imported by no file, mod1 by 1 file ... mod9 by 9 files.
_TEN_MODULES = {f"mod{index}": index for index in range(10)}


def test_most_imported_and_poorly_covered_file_is_untested_core(
    tmp_path, monkeypatch, capsys
) -> None:
    """AC-16, AC-17: the top file (percentile 1.0) under 50 % coverage is flagged,
    with its uncovered functions from the most to the least imported."""
    src = _project(tmp_path, importers=_TEN_MODULES, low_coverage=("mod9", "mod8"))

    files = _files(tmp_path, monkeypatch, src)

    assert set(files) == set(_TEN_MODULES)
    top = files["mod9"]
    assert top["importance_percentile"] == 1.0
    assert top["line_rate"] == pytest.approx(2 / 6)
    assert (top["lines_covered"], top["lines_total"]) == (2, 6)
    assert top["untested_core"] is True
    # `compute` is imported 9 times, `unused` never: most imported first.
    assert top["uncovered_functions"] == ["compute", "unused"]
    # mod8 is just as poorly covered but sits below the 90th percentile.
    assert files["mod8"]["importance_percentile"] < 0.9
    assert files["mod8"]["untested_core"] is False
    assert files["mod0"]["importance_percentile"] == 0.0


def test_important_but_covered_file_is_not_untested_core(tmp_path, monkeypatch, capsys) -> None:
    """AC-17: an important file with at least 50 % coverage is not flagged."""
    src = _project(tmp_path, importers=_TEN_MODULES, low_coverage=())

    files = _files(tmp_path, monkeypatch, src)

    assert files["mod9"]["importance_percentile"] == 1.0
    assert not any(item["untested_core"] for item in files.values())
    assert files["mod9"]["uncovered_functions"] == []


def test_thresholds_are_configurable(tmp_path, monkeypatch, capsys) -> None:
    """AC-17: percentile and coverage thresholds change without a new release."""
    src = _project(tmp_path, importers=_TEN_MODULES, low_coverage=("mod9", "mod8"))

    files = _files(
        tmp_path, monkeypatch, src,
        "--untested-core-percentile", "0.8",
        "--untested-core-coverage", "0.3",
    )

    # 33 % coverage is no longer below the 30 % threshold.
    assert not any(item["untested_core"] for item in files.values())

    files = _files(
        tmp_path, monkeypatch, src,
        "--untested-core-percentile", "0.8",
        "--untested-core-coverage", "0.5",
    )

    assert {name for name, item in files.items() if item["untested_core"]} == {"mod9", "mod8"}


def test_files_absent_from_the_report_are_ignored(tmp_path, monkeypatch, capsys) -> None:
    """AC-16, AC-17: the percentile only ranks files present in the coverage report;
    absent files are neither measured nor flagged, however imported they are."""
    importers = {**_TEN_MODULES, "hub_a": 20, "hub_b": 21}
    src = _project(
        tmp_path,
        importers=importers,
        low_coverage=("mod9", "hub_a", "hub_b"),
        absent_from_report=("hub_a", "hub_b"),
    )

    files = _files(tmp_path, monkeypatch, src)

    assert "hub_a" not in files and "hub_b" not in files
    assert files["mod9"]["importance_percentile"] == 1.0
    assert files["mod9"]["untested_core"] is True


def test_equally_important_files_share_the_top_percentile(tmp_path, monkeypatch, capsys) -> None:
    """AC-20 (spec #147, 0.4.0): files tied at the top share the highest percentile, so
    equally used and poorly covered files are all untested core. Until 0.3.x the rule
    was the opposite (none of them was above the percentile)."""
    src = _project(
        tmp_path,
        importers={f"mod{index}": 3 for index in range(10)},
        low_coverage=tuple(f"mod{index}" for index in range(10)),
    )

    files = _files(tmp_path, monkeypatch, src)

    assert {item["importance_percentile"] for item in files.values()} == {1.0}
    assert all(item["untested_core"] for item in files.values())
