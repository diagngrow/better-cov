"""One displayed name per file, even for source roots outside the repository
(spec #147: AC-7, decision D-2).

A file outside the repository is named relative to the parent of its source root. Two
roots outside the repository that end alike (``/a/src`` and ``/b/src``) would give
``src/P.php`` to both ``/a/src/P.php`` and ``/b/src/P.php``: their lines would merge and
the second would take the importance of the first. Such names get enough parent
directories to tell the files apart.
"""

from __future__ import annotations

import json
from pathlib import Path

from better_cov.cli import main
from better_cov.parsers.paths import DisplayPaths


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _php_class(namespace: str, name: str, head: str = "") -> str:
    return (
        f"<?php\n\nnamespace {namespace};\n\n{head}class {name}\n{{\n"
        "    public function value(): int\n    {\n        return 1;\n    }\n}\n"
    )


def _class_entry(filename: Path, hits: int) -> str:
    return (
        f'<class name="P" filename="{filename}" line-rate="{hits}">'
        f'<methods><method name="value" signature="()" line-rate="{hits}"><lines>'
        f'<line number="9" hits="{hits}"/></lines></method></methods>'
        f'<lines><line number="9" hits="{hits}"/></lines></class>'
    )


def test_two_roots_outside_the_repository_ending_alike_keep_two_names(tmp_path) -> None:
    namer = DisplayPaths(tmp_path / "repo", [tmp_path / "a" / "src", tmp_path / "b" / "src"])
    first = (tmp_path / "a" / "src" / "P.php").resolve()
    second = (tmp_path / "b" / "src" / "P.php").resolve()

    names = [namer.name(first), namer.name(second), namer.name(first)]

    assert names == ["a/src/P.php", "b/src/P.php", "a/src/P.php"]
    assert namer.located == {"a/src/P.php": str(first), "b/src/P.php": str(second)}


def test_a_root_outside_the_repository_keeps_its_short_name_when_alone(tmp_path) -> None:
    namer = DisplayPaths(tmp_path / "repo", [tmp_path / "a" / "src", tmp_path / "b" / "lib"])

    assert namer.name(tmp_path / "a" / "src" / "P.php") == "src/P.php"
    assert namer.name(tmp_path / "b" / "lib" / "P.php") == "lib/P.php"


def test_a_name_taken_by_a_repository_file_is_lengthened(tmp_path) -> None:
    """``repo/src/P.php`` is ``src/P.php``; ``/ext/src/P.php`` cannot reuse that name."""
    repo = tmp_path / "repo"
    namer = DisplayPaths(repo, [repo / "src", tmp_path / "ext" / "src"])
    inside = (repo / "src" / "P.php").resolve()
    outside = (tmp_path / "ext" / "src" / "P.php").resolve()

    assert namer.name(inside) == "src/P.php"
    assert namer.name(outside) == "ext/src/P.php"
    assert namer.located == {"src/P.php": str(inside), "ext/src/P.php": str(outside)}


def test_homonymous_files_of_two_outside_roots_keep_their_own_lines_and_importance(
    tmp_path, monkeypatch
) -> None:
    """``/a/src/P.php`` (0 %, used by no one) and ``/b/src/P.php`` (100 %, three
    importers) stay two files of the JSON, each with its own coverage and importance."""
    first = _write(tmp_path / "a" / "src" / "P.php", _php_class("A", "P"))
    second = _write(tmp_path / "b" / "src" / "P.php", _php_class("B", "P"))
    _write(tmp_path / "a" / "src" / "composer.json", json.dumps({"autoload": {"psr-4": {"A\\": ""}}}))
    _write(tmp_path / "b" / "src" / "composer.json", json.dumps({"autoload": {"psr-4": {"B\\": ""}}}))
    for user in ("Cart", "Order", "Invoice"):
        _write(
            tmp_path / "b" / "src" / "Users" / f"{user}.php",
            _php_class("B\\Users", user, "use B\\P;\n\n"),
        )
    repo = tmp_path / "repo"
    classes = _class_entry(first.resolve(), 0) + _class_entry(second.resolve(), 1)
    _write(
        repo / "coverage.xml",
        f'<coverage><packages><package name="p"><classes>{classes}</classes></package>'
        "</packages></coverage>",
    )
    monkeypatch.chdir(repo)

    code = main(
        [
            "--coverage-xml", "coverage.xml",
            "--source-dirs", str(tmp_path / "a" / "src"), str(tmp_path / "b" / "src"),
            "--language", "php",
            "--output", "out.json",
        ]
    )

    assert code == 0
    data = json.loads((repo / "out.json").read_text(encoding="utf-8"))
    files = {item["file"]: item for item in data["files"]}
    assert set(files) == {"a/src/P.php", "b/src/P.php"}
    assert files["a/src/P.php"]["lines_covered"] == 0
    assert files["b/src/P.php"]["lines_covered"] == 1
    functions = {item["file"]: item for item in data["functions"]}
    assert functions["a/src/P.php"]["indicator_scores"]["import_count"] == 0.0
    assert functions["b/src/P.php"]["indicator_scores"]["import_count"] > 0.0


def test_a_repository_file_keeps_its_relative_name_whatever_the_report_order(tmp_path) -> None:
    """Review: an outside file named first never takes the name of a repository file,
    which keeps its path relative to the repository (AC-8); only the outside name gets
    longer, and the names do not depend on the order of the report entries."""
    repository = tmp_path / "checkout"
    inside = _write(repository / "src" / "P.php", _php_class("App", "P")).resolve()
    outside = _write(tmp_path / "ext" / "src" / "P.php", _php_class("Ext", "P")).resolve()
    roots = [repository / "src", tmp_path / "ext" / "src"]

    outside_first = DisplayPaths(repository, roots)
    outside_then_inside = (outside_first.name(outside), outside_first.name(inside))
    inside_first = DisplayPaths(repository, roots)
    inside_then_outside = (inside_first.name(inside), inside_first.name(outside))

    assert outside_then_inside == ("ext/src/P.php", "src/P.php")
    assert inside_then_outside == ("src/P.php", "ext/src/P.php")
    assert outside_first.located == inside_first.located
