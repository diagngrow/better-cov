"""Maven ``<module>`` entries naming a directory (review of PR #9)."""

from __future__ import annotations

from pathlib import Path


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


def test_a_maven_module_directory_named_like_a_pom_file_is_a_directory(tmp_path) -> None:
    """``<module>mid.xml</module>`` naming a directory ``mid.xml/`` is still traversed."""
    from better_cov.languages import get_language_adapters

    _write(
        tmp_path / "pom.xml",
        "<project><groupId>g</groupId><artifactId>root</artifactId><modules>"
        "<module>a</module><module>b</module><module>mid.xml</module><module>app</module>"
        "</modules></project>\n",
    )
    for module in ("a", "b"):
        _write(tmp_path / module / "pom.xml", _pom(module))
        _write(
            tmp_path / module / "src/main/java/p/Pricing.java",
            "package p;\n\npublic class Pricing {\n}\n",
        )
    _write(tmp_path / "mid.xml" / "pom.xml", _pom("mid", "b"))
    _write(tmp_path / "app" / "pom.xml", _pom("app", "mid"))
    checkout = _write(
        tmp_path / "app/src/main/java/q/Checkout.java",
        "package q;\n\nimport p.Pricing;\n\npublic class Checkout {\n}\n",
    )
    adapter = get_language_adapters("java")[0]
    files = sorted(path.resolve() for path in tmp_path.rglob("*.java"))

    resolved = adapter.resolve_import("p.Pricing", checkout.resolve(), files, [tmp_path])

    assert resolved == (tmp_path / "b/src/main/java/p/Pricing.java").resolve()

