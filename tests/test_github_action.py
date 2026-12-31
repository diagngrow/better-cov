"""The composite GitHub Action (spec #147: AC-24).

Its inputs stay those of better-cov 0.3.0. The step that posts the pull-request comment
runs only when the comment file exists, so that a run without it (better-cov stopped
before writing it) does not fail on a missing file.
"""

from __future__ import annotations

import re
from pathlib import Path

_ACTION = Path(__file__).parent.parent / "action.yml"

# Inputs of the action at tag v0.3.0, in their order.
_INPUTS_0_3_0 = [
    "coverage-xml",
    "source-dirs",
    "language",
    "min-score",
    "output",
    "pr-comment",
    "top-n",
]


def _step(action: str, name: str) -> str:
    """The text of the step called ``name``, up to the next step."""
    match = re.search(
        rf"^    - name: {re.escape(name)}\n(?P<body>(?:(?!    - name:).*\n?)*)",
        action,
        re.MULTILINE,
    )
    assert match is not None, f"step {name!r} not found in action.yml"
    return match.group("body")


def test_action_inputs_are_exactly_those_of_0_3_0() -> None:
    """TEST-BCOV-43 (non-régression) — AC-24: no input is added, removed or renamed."""
    action = _ACTION.read_text(encoding="utf-8")
    block = action.split("\ninputs:\n", 1)[1].split("\nruns:\n", 1)[0]

    assert re.findall(r"^  ([a-z-]+):$", block, re.MULTILINE) == _INPUTS_0_3_0


def test_pr_comment_is_posted_only_when_the_comment_file_exists() -> None:
    """TEST-BCOV-44 — AC-24: the « Post PR comment » step is conditioned on
    ``hashFiles('better_cov_comment.md') != ''``."""
    step = _step(_ACTION.read_text(encoding="utf-8"), "Post PR comment")
    condition = re.search(r"^      if: (?P<condition>.+)$", step, re.MULTILINE)

    assert condition is not None
    assert "hashFiles('better_cov_comment.md') != ''" in condition.group("condition")
    assert "inputs.pr-comment == 'true'" in condition.group("condition")
