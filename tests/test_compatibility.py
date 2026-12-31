"""Compatibility contract for existing better-cov users (spec #147: AC-1, AC-2, AC-5).

These tests pin today's behaviour. They pass before the #147 changes and must keep
passing after them: a failure means a user-visible regression, not a test to adapt.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import tomllib

from better_cov.cli import build_parser, main

_ROOT = Path(__file__).parent.parent
_FIXTURES = Path(__file__).parent / "fixtures"

# Scores measured with better-cov 0.3.0 on 2026-12-08 (AC-5). Any change must be listed
# with its cause in the pull request and validated by the analyst before this table moves.
_BASELINES = {
    "python_project": {
        "report": "python-cobertura.xml",
        "language": "python",
        "weighted": 0.958333,
        "raw": 0.875,
        "functions": [
            ("src/module.py", "alpha", 0.5, 1.0),
            ("src/module.py", "Worker.beta", 0.5, 1.0),
            ("src/module.py", "gamma", 0.1, 0.5),
            ("src/module.py", "<module>", 0.1, 1.0),
        ],
    },
    "javascript_project": {
        "report": "coverage/cobertura-coverage.xml",
        "language": "javascript",
        "weighted": 0.75,
        "raw": 0.75,
        "functions": [("src/module.js", "run", 1.0, 0.75)],
    },
    "typescript_project": {
        "report": "coverage/cobertura-coverage.xml",
        "language": "typescript",
        "weighted": 0.454545,
        "raw": 0.333333,
        "functions": [
            ("src/lib/tool.ts", "run", 1.0, 0.5),
            ("src/lib/tool.ts", "unused", 0.1, 0.0),
        ],
    },
}


def _run(project: str, tmp_path: Path, monkeypatch, *extra: str) -> dict:
    """Run the CLI on a committed fixture project and return the exported JSON."""
    baseline = _BASELINES[project]
    base = _FIXTURES / "projects" / project
    monkeypatch.chdir(tmp_path)
    code = main(
        [
            "--coverage-xml",
            str(base / baseline["report"]),
            "--source-dirs",
            str(base),
            "--language",
            baseline["language"],
            "--output",
            "out.json",
            *extra,
        ]
    )
    assert code == 0
    return json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("project", sorted(_BASELINES))
def test_existing_fixture_scores_are_unchanged(project, tmp_path, monkeypatch, capsys) -> None:
    """AC-5: Python and JS/TS scores stay identical to better-cov 0.3.0."""
    data = _run(project, tmp_path, monkeypatch)

    baseline = _BASELINES[project]
    assert data["score"]["weighted"] == baseline["weighted"]
    assert data["score"]["raw"] == baseline["raw"]
    assert [
        (item["file"], item["function"], round(item["importance"], 6), item["line_rate"])
        for item in data["functions"]
    ] == baseline["functions"]


def test_existing_json_fields_are_kept(tmp_path, monkeypatch, capsys) -> None:
    """AC-2: new data may be added to the JSON export, but no existing field disappears."""
    data = _run("python_project", tmp_path, monkeypatch)

    assert {"generated_at", "score", "config", "functions"} <= set(data)
    assert set(data["score"]) >= {"weighted_pct", "weighted", "raw_pct", "raw", "diff_pct"}
    assert set(data["config"]) >= {"source_dirs", "indicators", "total_functions"}
    assert set(data["functions"][0]) >= {
        "file",
        "function",
        "line_rate",
        "lines_covered",
        "lines_total",
        "importance",
        "weighted_contribution",
        "indicator_scores",
    }


def test_existing_options_keep_their_defaults() -> None:
    """AC-2, AC-4: every option of 0.3.0 keeps its default value and its language choices."""
    args = build_parser().parse_args([])

    assert args.coverage_xml == "coverage.xml"
    assert args.source_dirs == ["src/"]
    assert args.language == "auto"
    assert args.output == "better_cov.json"
    assert args.min_score is None
    assert args.min_importance == 0.1
    assert args.top_n == 10
    assert args.markdown_output is None
    for language in ("auto", "python", "javascript", "typescript"):
        assert build_parser().parse_args(["--language", language]).language == language


def test_github_action_inputs_are_unchanged() -> None:
    """AC-2: the composite GitHub Action keeps the inputs and defaults of 0.3.0."""
    action = (_ROOT / "action.yml").read_text(encoding="utf-8")
    inputs = dict(re.findall(r"^  ([a-z-]+):\n(?:    .*\n)*?    default: \"(.*)\"$", action, re.MULTILINE))

    assert inputs == {
        "coverage-xml": "coverage.xml",
        "source-dirs": "src/",
        "language": "auto",
        "min-score": "",
        "output": "better_cov.json",
        "pr-comment": "false",
        "top-n": "10",
    }


# Runtime dependencies allowed in ``[project].dependencies``: any other one, private
# packages included, must be decided in the spec first (spec #147: AC-27).
_ALLOWED_DEPENDENCIES = [
    "json5",
    "tree-sitter",
    "tree-sitter-c-sharp",
    "tree-sitter-java",
    "tree-sitter-javascript",
    "tree-sitter-php",
    "tree-sitter-typescript",
]


def test_runtime_dependencies_are_exactly_the_allowed_ones() -> None:
    """TEST-BCOV-47 (non-régression) — AC-1, AC-27: better-cov installs and runs with
    its public dependencies only: the list of runtime dependencies is closed."""
    project = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    names = [
        re.split(r"[\s<>=!~;\[]", dependency, maxsplit=1)[0].lower()
        for dependency in project["project"]["dependencies"]
    ]

    assert sorted(names) == _ALLOWED_DEPENDENCIES
