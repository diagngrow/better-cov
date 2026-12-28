"""Thresholds of the untested core (spec #147: AC-21, AC-22).

Both thresholds are shares between 0 and 1: anything else is rejected with a usage
error. The thresholds applied are written in the ``config`` of the JSON export, which
keeps every field of better-cov 0.3.0.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from better_cov.cli import build_parser, main

_FIXTURES = Path(__file__).parent / "fixtures" / "projects"


@pytest.mark.parametrize("option", ["--untested-core-percentile", "--untested-core-coverage"])
@pytest.mark.parametrize("value", ["1.5", "-1", "nan", "inf", "abc"])
def test_threshold_outside_zero_to_one_is_a_usage_error(option, value, capsys) -> None:
    """TEST-BCOV-12 — AC-21: a threshold above 1, negative, not a number or not numeric
    stops the CLI with exit code 2 and a message on stderr (``abc`` was already
    rejected: non-régression)."""
    with pytest.raises(SystemExit) as stopped:
        build_parser().parse_args([option, value])

    assert stopped.value.code == 2
    assert option in capsys.readouterr().err


@pytest.mark.parametrize("value", ["0", "1", "0.75"])
def test_threshold_between_zero_and_one_is_accepted(value) -> None:
    """TEST-BCOV-12 (non-régression) — AC-21: bounds included, a share is accepted."""
    args = build_parser().parse_args(
        ["--untested-core-percentile", value, "--untested-core-coverage", value]
    )

    assert args.untested_core_percentile == float(value)
    assert args.untested_core_coverage == float(value)


def _export(tmp_path: Path, monkeypatch, *extra: str) -> dict:
    project = _FIXTURES / "python_project"
    monkeypatch.chdir(tmp_path)
    code = main(
        [
            "--coverage-xml", str(project / "python-cobertura.xml"),
            "--source-dirs", str(project),
            "--language", "python",
            "--output", "out.json",
            *extra,
        ]
    )
    assert code == 0
    return json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))


def test_applied_thresholds_are_written_in_the_json_config(tmp_path, monkeypatch, capsys) -> None:
    """TEST-BCOV-13 — AC-21: the JSON ``config`` gives the thresholds applied, default
    or passed on the command line."""
    default = _export(tmp_path, monkeypatch)

    assert default["config"]["untested_core_percentile"] == 0.9
    assert default["config"]["untested_core_coverage"] == 0.5

    passed = _export(
        tmp_path, monkeypatch,
        "--untested-core-percentile", "0.8",
        "--untested-core-coverage", "0.3",
    )

    assert passed["config"]["untested_core_percentile"] == 0.8
    assert passed["config"]["untested_core_coverage"] == 0.3


# Every key of the JSON export of better-cov 0.3.0 (tag v0.3.0, reporter.export_json).
_KEYS_0_3_0 = {
    "": {"generated_at", "score", "config", "functions"},
    "score": {"weighted_pct", "weighted", "raw_pct", "raw", "diff_pct"},
    "config": {"source_dirs", "indicators", "total_functions"},
    "functions": {
        "file",
        "function",
        "line_rate",
        "lines_covered",
        "lines_total",
        "importance",
        "weighted_contribution",
        "indicator_scores",
    },
}


def test_every_json_key_of_0_3_0_is_kept(tmp_path, monkeypatch, capsys) -> None:
    """TEST-BCOV-14 (non-régression) — AC-22: new keys may appear in the JSON export,
    but none of 0.3.0 disappears."""
    data = _export(tmp_path, monkeypatch)

    assert _KEYS_0_3_0[""] <= set(data)
    assert _KEYS_0_3_0["score"] <= set(data["score"])
    assert _KEYS_0_3_0["config"] <= set(data["config"])
    assert data["functions"]
    for item in data["functions"]:
        assert _KEYS_0_3_0["functions"] <= set(item)
