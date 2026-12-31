"""Real coverage reports for the new languages (spec #147: AC-6 to AC-10).

Each project under ``tests/fixtures/projects/real_*`` is a tiny project whose report was
produced by the coverage tool of its language (Vitest, JaCoCo, PHPUnit, coverlet), never
written by hand. ``scripts/generate-real-coverage.sh`` regenerates them with Docker.

In every project, ``pricing`` is imported by two other files, its ``compute`` function is
covered by the tests and its ``discount`` function is not.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from better_cov.cli import main

_PROJECTS = Path(__file__).parent / "fixtures" / "projects"

# project: (report produced by the tool, --language, source directory, pricing file suffix)
_REAL = {
    "real_vue": ("coverage/cobertura-coverage.xml", "typescript", "src", "src/utils/pricing.ts"),
    "real_java": ("coverage/jacoco.xml", "java", "src/main/java", "com/acme/billing/Pricing.java"),
    "real_php": ("coverage/cobertura.xml", "php", "src", "src/Billing/Pricing.php"),
    "real_csharp": (
        "coverage/coverage.cobertura.xml",
        "csharp",
        "src",
        "Acme.Billing/Pricing.cs",
    ),
}


def _report(project: Path, relative: str) -> Path:
    report = project / relative
    if not report.is_file():
        pytest.fail(
            f"Real coverage report missing: {report}. "
            f"Generate it with scripts/generate-real-coverage.sh {project.name} (plan task P1-T1).",
            pytrace=False,
        )
    return report


@pytest.mark.parametrize("name", sorted(_REAL))
def test_real_report_weighs_the_most_imported_code(name, tmp_path, monkeypatch, capsys) -> None:
    """AC-10: on a report produced by the language's own tool, better-cov finds the
    functions, their coverage and their importance."""
    relative, language, sources, pricing_suffix = _REAL[name]
    project = _PROJECTS / name
    report = _report(project, relative)
    monkeypatch.chdir(tmp_path)

    code = main(
        [
            "--coverage-xml", str(report),
            "--source-dirs", str(project / sources),
            "--language", language,
            "--output", "out.json",
        ]
    )

    assert code == 0
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    pricing = {
        item["function"].rsplit(".", 1)[-1].casefold(): item
        for item in data["functions"]
        if item["file"].replace("\\", "/").endswith(pricing_suffix)
    }
    assert pricing["compute"]["line_rate"] == 1.0
    assert pricing["discount"]["line_rate"] == 0.0
    assert pricing["compute"]["importance"] == 1.0
    assert pricing["discount"]["importance"] == 1.0


def test_real_vue_report_measures_component_functions(tmp_path, monkeypatch, capsys) -> None:
    """AC-6: functions of a ``.vue`` component appear with their own coverage."""
    relative, language, sources, _ = _REAL["real_vue"]
    project = _PROJECTS / "real_vue"
    report = _report(project, relative)
    monkeypatch.chdir(tmp_path)

    assert main(
        [
            "--coverage-xml", str(report),
            "--source-dirs", str(project / sources),
            "--language", language,
            "--output", "out.json",
        ]
    ) == 0

    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    component = {
        item["function"]: item
        for item in data["functions"]
        if item["file"].endswith("PriceTag.vue")
    }
    assert "label" in component
    assert component["label"]["lines_total"] > 0
