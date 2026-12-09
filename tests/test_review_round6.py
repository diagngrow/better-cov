"""Sixth round of review findings on PR #9: build files invalidate memorised scores."""

from __future__ import annotations

from pathlib import Path

from better_cov.indicators.import_count import ImportCountIndicator


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _pom(artifact: str, dependency: str | None = None) -> str:
    dependencies = (
        f"<dependencies><dependency><groupId>g</groupId><artifactId>{dependency}</artifactId>"
        "</dependency></dependencies>"
        if dependency
        else ""
    )
    return (
        f"<project><groupId>g</groupId><artifactId>{artifact}</artifactId>{dependencies}</project>\n"
    )


def test_a_changed_maven_dependency_invalidates_the_memorised_scores(tmp_path) -> None:
    """Switching ``app``'s dependency from ``b`` to ``a`` changes which homonym is imported."""
    for module in ("a", "b"):
        _write(tmp_path / module / "pom.xml", _pom(module))
        _write(
            tmp_path / module / "src/main/java/p/Pricing.java",
            "package p;\n\npublic class Pricing {\n}\n",
        )
    app_pom = _write(tmp_path / "app" / "pom.xml", _pom("app", "b"))
    _write(
        tmp_path / "app/src/main/java/q/Checkout.java",
        "package q;\n\nimport p.Pricing;\n\npublic class Checkout {\n}\n",
    )
    indicator = ImportCountIndicator(language="java", jobs=1)
    pricing_a = str((tmp_path / "a/src/main/java/p/Pricing.java").resolve())
    pricing_b = str((tmp_path / "b/src/main/java/p/Pricing.java").resolve())

    before = indicator.compute([str(tmp_path)])
    app_pom.write_text(_pom("app", "a") + "<!-- changed -->\n", encoding="utf-8")
    after = indicator.compute([str(tmp_path)])

    assert pricing_b in before and pricing_a not in before
    assert pricing_a in after and pricing_b not in after
