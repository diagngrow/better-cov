"""Java adapter: homonymous classes resolve to a module the importer can see.

When modules ``a`` and ``b`` both hold ``p/Pricing.java`` and ``app`` depends on ``b`` only,
``import p.Pricing`` in ``app`` counts for ``b``'s file, read from Maven or Gradle build files.
Both files are equally close to ``app`` and ``a`` sorts first: the old heuristic picked ``a``.
"""

from __future__ import annotations

from pathlib import Path

from better_cov.languages import get_language_adapters

_POM_NAMESPACE = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _java_adapter():
    """Return the adapter selected by ``--language java``."""
    return get_language_adapters("java")[0]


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


def _pom(root: Path, module: str, dependencies: tuple[str, ...] = ()) -> None:
    entries = "".join(
        f"<dependency><groupId>{group}</groupId><artifactId>{artifact}</artifactId></dependency>"
        for group, _, artifact in (dependency.partition(":") for dependency in dependencies)
    )
    _write(
        root / module / "pom.xml",
        f"<project {_POM_NAMESPACE}>"
        "<parent><groupId>com.acme</groupId><artifactId>parent</artifactId></parent>"
        f"<artifactId>{module}</artifactId>"
        f"<dependencies>{entries}</dependencies></project>",
    )


def _resolve(files: list[Path], importer: Path, root: Path) -> Path | None:
    return _java_adapter().resolve_import("p.Pricing", importer, files, [root])


def test_maven_dependency_selects_the_visible_homonym(tmp_path) -> None:
    _write(
        tmp_path / "pom.xml",
        f"<project {_POM_NAMESPACE}><groupId>com.acme</groupId><artifactId>parent</artifactId>"
        "<modules><module>a</module><module>b</module><module>app</module></modules></project>",
    )
    _pom(tmp_path, "a")
    _pom(tmp_path, "b")
    _pom(tmp_path, "app", ("${project.groupId}:b", "junit:junit"))
    in_a, in_b, importer = _pricing(tmp_path, "a"), _pricing(tmp_path, "b"), _checkout(tmp_path)

    assert _resolve([in_a, in_b, importer], importer, tmp_path) == in_b
    assert _resolve([importer, in_b, in_a], importer, tmp_path) == in_b


def test_maven_visibility_follows_dependencies_transitively(tmp_path) -> None:
    _pom(tmp_path, "a")
    _pom(tmp_path, "b")
    _pom(tmp_path, "core", ("com.acme:b",))
    _pom(tmp_path, "app", ("com.acme:core",))
    in_a, in_b, importer = _pricing(tmp_path, "a"), _pricing(tmp_path, "b"), _checkout(tmp_path)
    core = _write(tmp_path / "core" / "src" / "main" / "java" / "c" / "Core.java", "package c;\n")

    assert _resolve([in_a, in_b, core, importer], importer, tmp_path) == in_b


def test_gradle_project_dependency_selects_the_visible_homonym(tmp_path) -> None:
    _write(tmp_path / "settings.gradle", "rootProject.name = 'shop'\ninclude ':a', ':b'\ninclude 'app'\n")
    _write(tmp_path / "a" / "build.gradle", "plugins { id 'java' }\n")
    _write(tmp_path / "b" / "build.gradle", "plugins { id 'java' }\n")
    _write(
        tmp_path / "app" / "build.gradle",
        "dependencies {\n    // implementation project(':a')\n    implementation project(':b')\n}\n",
    )
    in_a, in_b, importer = _pricing(tmp_path, "a"), _pricing(tmp_path, "b"), _checkout(tmp_path)

    assert _resolve([in_a, in_b, importer], importer, tmp_path) == in_b


def test_gradle_kotlin_dsl_and_type_safe_accessor_are_read(tmp_path) -> None:
    _write(tmp_path / "settings.gradle.kts", 'include(":a", ":b", ":app", ":core-lib")\n')
    for module in ("a", "b"):
        _write(tmp_path / module / "build.gradle.kts", "plugins { java }\n")
    _write(tmp_path / "core-lib" / "build.gradle.kts", 'dependencies { api(project(":b")) }\n')
    _write(tmp_path / "app" / "build.gradle.kts", "dependencies { implementation(projects.coreLib) }\n")
    in_a, in_b, importer = _pricing(tmp_path, "a"), _pricing(tmp_path, "b"), _checkout(tmp_path)

    assert _resolve([in_a, in_b, importer], importer, tmp_path) == in_b


def test_without_build_files_the_nearest_homonym_still_wins(tmp_path) -> None:
    in_a, in_b, importer = _pricing(tmp_path, "a"), _pricing(tmp_path, "b"), _checkout(tmp_path)
    in_app = _pricing(tmp_path, "app")

    assert _resolve([in_a, in_b, importer], importer, tmp_path) == in_a
    assert _resolve([in_b, in_a, importer], importer, tmp_path) == in_a
    assert _resolve([in_a, in_b, in_app, importer], importer, tmp_path) == in_app


def test_without_a_visible_homonym_the_nearest_one_wins(tmp_path) -> None:
    _pom(tmp_path, "a")
    _pom(tmp_path, "b")
    _pom(tmp_path, "app")
    in_a, in_b, importer = _pricing(tmp_path, "a"), _pricing(tmp_path, "b"), _checkout(tmp_path)

    assert _resolve([in_b, in_a, importer], importer, tmp_path) == in_a


def test_an_edited_build_file_is_read_again(tmp_path) -> None:
    _pom(tmp_path, "a")
    _pom(tmp_path, "b")
    _pom(tmp_path, "app", ("com.acme:b",))
    in_a, in_b, importer = _pricing(tmp_path, "a"), _pricing(tmp_path, "b"), _checkout(tmp_path)
    adapter = _java_adapter()

    assert adapter.resolve_import("p.Pricing", importer, [in_a, in_b, importer], [tmp_path]) == in_b
    _pom(tmp_path, "app", ("com.acme:a", "com.acme:extra"))

    assert adapter.resolve_import("p.Pricing", importer, [in_a, in_b, importer], [tmp_path]) == in_a


def _on_demand_usage(root: Path) -> tuple[Path, Path, Path]:
    """``service-a`` uses ``Helper`` through ``import com.acme.util.*`` from ``shared``,
    while an unrelated ``service-b`` declares ``com.acme.app.Helper``, the importer's package."""
    _pom(root, "shared")
    _pom(root, "service-b")
    _pom(root, "service-a", ("com.acme:shared",))
    importer = _write(
        root / "service-a" / "src" / "main" / "java" / "com" / "acme" / "app" / "Main.java",
        "package com.acme.app;\n\nimport com.acme.util.*;\n\n"
        "public class Main {\n    Object helper = new Helper();\n}\n",
    )
    used = _write(
        root / "shared" / "src" / "main" / "java" / "com" / "acme" / "util" / "Helper.java",
        "package com.acme.util;\n\npublic class Helper {}\n",
    )
    homonym = _write(
        root / "service-b" / "src" / "main" / "java" / "com" / "acme" / "app" / "Helper.java",
        "package com.acme.app;\n\npublic class Helper {}\n",
    )
    return importer, used, homonym


def test_implicit_usage_skips_a_same_package_class_of_an_invisible_module(tmp_path) -> None:
    importer, used, homonym = _on_demand_usage(tmp_path)
    files = [importer, used, homonym]
    reference = "com.acme.app.Helper|com.acme.util.Helper"

    assert _java_adapter().resolve_import(reference, importer, files, [tmp_path]) == used


def test_implicit_usage_counts_for_the_class_javac_uses(tmp_path) -> None:
    from better_cov.indicators.import_count import ImportCountIndicator

    _, used, homonym = _on_demand_usage(tmp_path)

    scores = ImportCountIndicator(language="java").compute([tmp_path])

    assert scores.get(str(used)) == 1.0
    assert str(homonym) not in scores


def test_implicit_usage_without_a_visible_candidate_keeps_the_first_alternative(tmp_path) -> None:
    importer, used, homonym = _on_demand_usage(tmp_path)
    # ``service-a`` no longer depends on ``shared``: no alternative is visible, Java order wins.
    _pom(tmp_path, "service-a")
    files = [importer, used, homonym]
    reference = "com.acme.app.Helper|com.acme.util.Helper"

    assert _java_adapter().resolve_import(reference, importer, files, [tmp_path]) == homonym
