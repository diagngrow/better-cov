"""Java adapter: build-file regressions found in review of PR #9 (spec #147).

Literal Gradle project paths keep their exact identity, and Maven modules without any
scanned ``.java`` file still pass their dependencies on.
"""

from __future__ import annotations

from pathlib import Path

from better_cov.languages import get_language_adapters

_POM_NAMESPACE = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _pricing(root: Path, module: str) -> Path:
    return _write(
        root / module / "src" / "main" / "java" / "p" / "Pricing.java",
        "package p;\n\npublic class Pricing {}\n",
    )


def _checkout(root: Path) -> Path:
    return _write(
        root / "app" / "src" / "main" / "java" / "q" / "Checkout.java",
        "package q;\n\nimport p.Pricing;\n\npublic class Checkout {}\n",
    )


def _pom(root: Path, module: str, dependencies: tuple[str, ...] = (), packaging: str = "jar") -> None:
    entries = "".join(
        f"<dependency><groupId>com.acme</groupId><artifactId>{artifact}</artifactId></dependency>"
        for artifact in dependencies
    )
    _write(
        root / module / "pom.xml",
        f"<project {_POM_NAMESPACE}>"
        "<parent><groupId>com.acme</groupId><artifactId>parent</artifactId></parent>"
        f"<artifactId>{module}</artifactId><packaging>{packaging}</packaging>"
        f"<dependencies>{entries}</dependencies></project>",
    )


def _resolve(files: list[Path], importer: Path, root: Path) -> Path | None:
    return get_language_adapters("java")[0].resolve_import("p.Pricing", importer, files, [root])


def test_literal_gradle_path_does_not_match_a_differently_spelled_project(tmp_path) -> None:
    """``project(':core_lib')`` sees ``:core_lib`` only, not ``:core-lib``, which sorts first."""
    _write(tmp_path / "settings.gradle", "include ':core-lib', ':core_lib', ':app'\n")
    _write(tmp_path / "core-lib" / "build.gradle", "plugins { id 'java' }\n")
    _write(tmp_path / "core_lib" / "build.gradle", "plugins { id 'java' }\n")
    _write(tmp_path / "app" / "build.gradle", "dependencies {\n    implementation project(':core_lib')\n}\n")
    in_dash, in_underscore = _pricing(tmp_path, "core-lib"), _pricing(tmp_path, "core_lib")
    importer = _checkout(tmp_path)

    assert _resolve([in_dash, in_underscore, importer], importer, tmp_path) == in_underscore
    assert _resolve([importer, in_underscore, in_dash], importer, tmp_path) == in_underscore


def test_literal_gradle_path_keeps_its_case(tmp_path) -> None:
    """``project(':core')`` does not see ``:Core``, which sorts first."""
    _write(tmp_path / "settings.gradle", "include ':Core', ':core', ':app'\n")
    _write(tmp_path / "Core" / "build.gradle", "plugins { id 'java' }\n")
    _write(tmp_path / "core" / "build.gradle", "plugins { id 'java' }\n")
    _write(tmp_path / "app" / "build.gradle", "dependencies { implementation project(':core') }\n")
    in_upper, in_lower = _pricing(tmp_path, "Core"), _pricing(tmp_path, "core")
    importer = _checkout(tmp_path)

    assert _resolve([in_upper, in_lower, importer], importer, tmp_path) == in_lower


def test_maven_chain_through_a_module_without_java_sources(tmp_path) -> None:
    """``app`` -> ``mid`` (POM only, no ``.java``) -> ``b`` resolves to ``b``'s homonym."""
    _write(
        tmp_path / "pom.xml",
        f"<project {_POM_NAMESPACE}><groupId>com.acme</groupId><artifactId>parent</artifactId>"
        "<modules><module>a</module><module>b</module><module>mid</module>"
        "<module>app/pom.xml</module></modules></project>",
    )
    _pom(tmp_path, "a")
    _pom(tmp_path, "b")
    _pom(tmp_path, "mid", ("b",), packaging="pom")
    _pom(tmp_path, "app", ("mid",))
    in_a, in_b, importer = _pricing(tmp_path, "a"), _pricing(tmp_path, "b"), _checkout(tmp_path)

    assert _resolve([in_a, in_b, importer], importer, tmp_path) == in_b
    assert _resolve([importer, in_b, in_a], importer, tmp_path) == in_b
