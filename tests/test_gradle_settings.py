"""Gradle build files read for Java module visibility (spec #147: AC-3).

A glob in a string (``'**/*.txt'``) is not the start of a comment: the project
dependencies written after it still count. In Kotlin settings, a project directory
set with ``File(rootDir, "...")`` is honoured.
"""

from __future__ import annotations

from pathlib import Path

from better_cov.languages import get_language_adapters


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _pricing(directory: Path) -> Path:
    return _write(
        directory / "src" / "main" / "java" / "p" / "Pricing.java",
        "package p;\n\npublic class Pricing {}\n",
    )


def _checkout(root: Path) -> Path:
    return _write(
        root / "app" / "src" / "main" / "java" / "q" / "Checkout.java",
        "package q;\n\nimport p.Pricing;\n\npublic class Checkout {}\n",
    )


def _resolve(files: list[Path], importer: Path, root: Path) -> Path | None:
    return get_language_adapters("java")[0].resolve_import("p.Pricing", importer, files, [root])


def test_glob_strings_do_not_hide_project_dependencies(tmp_path) -> None:
    """TEST-BCOV-20 — AC-3: ``'**/*.txt'`` then ``'**/*.md'`` around
    ``implementation project(':core')`` do not form a comment: the import resolves in
    ``core``, not in the homonymous class of ``archive`` (which a scan without
    dependencies would pick: it sorts first)."""
    _write(tmp_path / "settings.gradle", "include ':archive', ':core', ':app'\n")
    _write(tmp_path / "archive" / "build.gradle", "plugins { id 'java' }\n")
    _write(tmp_path / "core" / "build.gradle", "plugins { id 'java' }\n")
    _write(
        tmp_path / "app" / "build.gradle",
        "processResources {\n    include '**/*.txt'\n}\n\n"
        "dependencies {\n    implementation project(':core')\n}\n\n"
        "javadoc {\n    exclude '**/*.md'\n}\n",
    )
    in_archive, in_core = _pricing(tmp_path / "archive"), _pricing(tmp_path / "core")
    importer = _checkout(tmp_path)

    assert _resolve([in_archive, in_core, importer], importer, tmp_path) == in_core
    assert _resolve([importer, in_core, in_archive], importer, tmp_path) == in_core


def test_kotlin_project_dir_set_with_file_root_dir(tmp_path) -> None:
    """TEST-BCOV-21 — AC-3: ``project(":core").projectDir = File(rootDir, "libs/core")``
    places ``:core`` in ``libs/core``, not in the default ``core`` directory."""
    _write(
        tmp_path / "settings.gradle.kts",
        'include(":core", ":app")\n'
        'project(":core").projectDir = File(rootDir, "libs/core")\n',
    )
    _write(tmp_path / "libs" / "core" / "build.gradle.kts", "plugins { java }\n")
    _write(
        tmp_path / "app" / "build.gradle.kts",
        'dependencies {\n    implementation(project(":core"))\n}\n',
    )
    in_libs, in_default = _pricing(tmp_path / "libs" / "core"), _pricing(tmp_path / "core")
    importer = _checkout(tmp_path)

    assert _resolve([in_default, in_libs, importer], importer, tmp_path) == in_libs
    assert _resolve([importer, in_libs, in_default], importer, tmp_path) == in_libs
