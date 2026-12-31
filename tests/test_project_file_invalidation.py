"""Memorised scores are computed again when a file steering resolution changes: a
``.csproj``, a ``tsconfig.json`` or ``composer.json`` above the sources, a ``pom.xml``
(review of PR #9)."""

from __future__ import annotations

import json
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


def test_a_new_project_file_invalidates_the_memorised_scores(tmp_path) -> None:
    """Adding a ``.csproj`` changes C# project boundaries, hence the resolved imports."""
    project = tmp_path / "proj"
    (project / "First").mkdir(parents=True)
    (project / "B").mkdir()
    (project / "Proj.csproj").write_text("<Project />\n", encoding="utf-8")
    (project / "GlobalUsings.cs").write_text("global using First;\n", encoding="utf-8")
    (project / "First" / "Pricing.cs").write_text(
        "namespace First;\n\npublic class Pricing\n{\n}\n", encoding="utf-8"
    )
    (project / "B" / "Checkout.cs").write_text(
        "namespace Shop;\n\npublic class Checkout\n{\n    private Pricing _p = new Pricing();\n}\n",
        encoding="utf-8",
    )
    indicator = ImportCountIndicator(language="csharp", jobs=1)
    pricing = str((project / "First" / "Pricing.cs").resolve())

    before = indicator.compute([str(project)])
    (project / "B" / "B.csproj").write_text("<Project />\n", encoding="utf-8")
    after = indicator.compute([str(project)])

    assert any(key.startswith(pricing) for key in before)
    assert not any(key.startswith(pricing) for key in after)


def test_a_parent_config_change_invalidates_the_memorised_scores(tmp_path) -> None:
    """A ``tsconfig.json`` above the source directory steers its aliases too."""
    project = tmp_path / "proj"
    source = project / "src"
    _write(source / "a.ts", "export function a(): number {\n  return 1\n}\n")
    _write(source / "b.ts", "export function b(): number {\n  return 2\n}\n")
    _write(source / "main.ts", "import { x } from '@x'\n")
    config = project / "tsconfig.json"
    _write(config, '{"compilerOptions": {"baseUrl": ".", "paths": {"@x": ["src/a.ts"]}}}')
    indicator = ImportCountIndicator(language="typescript", jobs=1)

    before = indicator.compute([str(source)])
    _write(config, '{"compilerOptions": {"baseUrl": ".", "paths": {"@x": ["src/b.ts"]}}}\n')
    after = indicator.compute([str(source)])

    assert any(key.startswith(str((source / "a.ts").resolve())) for key in before)
    assert any(key.startswith(str((source / "b.ts").resolve())) for key in after)


def test_a_parent_config_created_later_invalidates_the_memorised_scores(tmp_path) -> None:
    """A ``composer.json`` created above ``src/`` after a first computation is seen."""
    project = tmp_path / "proj"
    source = project / "src"
    (source / "Billing").mkdir(parents=True)
    pricing = source / "Billing" / "Pricing.php"
    pricing.write_text("<?php\n\nnamespace Acme\\Billing;\n\nfinal class Pricing {}\n", encoding="utf-8")
    (source / "Checkout.php").write_text(
        "<?php\n\nnamespace Acme;\n\nuse Acme\\Billing\\Pricing;\n\nfinal class Checkout {}\n",
        encoding="utf-8",
    )
    indicator = ImportCountIndicator(language="php", jobs=1)

    before = indicator.compute([str(source)])
    (project / "composer.json").write_text(
        json.dumps({"autoload": {"psr-4": {"Acme\\": "src/"}}}), encoding="utf-8"
    )
    after = indicator.compute([str(source)])

    assert not any(key.startswith(str(pricing.resolve())) for key in before)
    assert any(key.startswith(str(pricing.resolve())) for key in after)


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

