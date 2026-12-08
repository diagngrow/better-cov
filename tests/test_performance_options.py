"""Parallel analysis and reuse between runs (spec #147: AC-14, AC-15).

Neither option may change the result. The JSON export is compared without
``generated_at``, its only field that depends on the run time.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from better_cov.cli import build_parser, main

_FIXTURES = Path(__file__).parent / "fixtures" / "projects"
_PROJECTS = {
    "python_project": ("python-cobertura.xml", "python"),
    "typescript_project": ("coverage/cobertura-coverage.xml", "typescript"),
}


def _result(project: Path, report: str, language: str, cwd: Path, monkeypatch, *extra: str) -> dict:
    monkeypatch.chdir(cwd)
    code = main(
        [
            "--coverage-xml", str(project / report),
            "--source-dirs", str(project),
            "--language", language,
            "--output", "out.json",
            *extra,
        ]
    )
    assert code == 0
    data = json.loads((cwd / "out.json").read_text(encoding="utf-8"))
    data.pop("generated_at")
    return data


@pytest.mark.parametrize("name", sorted(_PROJECTS))
def test_result_is_identical_whatever_the_number_of_jobs(name, tmp_path, monkeypatch, capsys) -> None:
    """AC-14: the user chooses how many files are analysed at once; the result is identical."""
    report, language = _PROJECTS[name]
    project = _FIXTURES / name

    sequential = _result(project, report, language, tmp_path, monkeypatch, "--jobs", "1")
    parallel = _result(project, report, language, tmp_path, monkeypatch, "--jobs", "4")
    default = _result(project, report, language, tmp_path, monkeypatch)

    assert parallel == sequential
    assert default == sequential


def test_jobs_must_be_a_positive_number() -> None:
    """AC-14: a positive number of jobs is accepted, an invalid one is rejected."""
    assert build_parser().parse_args(["--jobs", "2"]).jobs == 2
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--jobs", "0"])


def test_reuse_is_disabled_by_default(tmp_path, monkeypatch, capsys) -> None:
    """AC-15: without the cache option, nothing is written besides the requested outputs."""
    report, language = _PROJECTS["python_project"]
    project = tmp_path / "project"
    shutil.copytree(_FIXTURES / "python_project", project)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    before = sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*"))

    _result(project, report, language, run_dir, monkeypatch)

    after = sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*"))
    assert sorted(set(after) - set(before)) == [Path("run/out.json")]


def test_reuse_gives_the_same_result_and_reanalyses_modified_files(
    tmp_path, monkeypatch, capsys
) -> None:
    """AC-15: with reuse enabled, results equal a fresh run, including after a source change."""
    report, language = _PROJECTS["python_project"]
    project = tmp_path / "project"
    shutil.copytree(_FIXTURES / "python_project", project)
    cache = tmp_path / "cache"

    fresh = _result(project, report, language, tmp_path, monkeypatch)
    first = _result(project, report, language, tmp_path, monkeypatch, "--cache-dir", str(cache))
    second = _result(project, report, language, tmp_path, monkeypatch, "--cache-dir", str(cache))

    assert cache.is_dir() and any(cache.iterdir())
    assert first == fresh
    assert second == fresh

    # An already analysed file now imports `gamma`: its cached analysis must not be reused.
    consumer = project / "coverage_case.py"
    consumer.write_text(
        "from src.module import gamma\n" + consumer.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    changed_fresh = _result(project, report, language, tmp_path, monkeypatch)
    changed_cached = _result(
        project, report, language, tmp_path, monkeypatch, "--cache-dir", str(cache)
    )

    assert changed_fresh != fresh
    assert changed_cached == changed_fresh
