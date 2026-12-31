"""Parallel analysis and reuse between runs (spec #147: AC-14, AC-15).

Neither option may change the result. The JSON export is compared without
``generated_at``, its only field that depends on the run time.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from better_cov.cli import build_parser, main

_FIXTURES = Path(__file__).parent / "fixtures" / "projects"
_PROJECTS = {
    "python_project": ("python-cobertura.xml", "python"),
    "typescript_project": ("coverage/cobertura-coverage.xml", "typescript"),
}


def _result(project: Path, report: str, language: str, cwd: Path, monkeypatch, *extra: str) -> dict:
    monkeypatch.chdir(cwd)
    code = main(
        [
            "--coverage-xml", str(project / report),
            "--source-dirs", str(project),
            "--language", language,
            "--output", "out.json",
            *extra,
        ]
    )
    assert code == 0
    data = json.loads((cwd / "out.json").read_text(encoding="utf-8"))
    data.pop("generated_at")
    return data


@pytest.mark.parametrize("name", sorted(_PROJECTS))
def test_result_is_identical_whatever_the_number_of_jobs(name, tmp_path, monkeypatch, capsys) -> None:
    """AC-14: the user chooses how many files are analysed at once; the result is identical."""
    report, language = _PROJECTS[name]
    project = _FIXTURES / name

    sequential = _result(project, report, language, tmp_path, monkeypatch, "--jobs", "1")
    parallel = _result(project, report, language, tmp_path, monkeypatch, "--jobs", "4")
    default = _result(project, report, language, tmp_path, monkeypatch)

    assert parallel == sequential
    assert default == sequential


def test_jobs_must_be_a_positive_number() -> None:
    """AC-14: a positive number of jobs is accepted, an invalid one is rejected."""
    assert build_parser().parse_args(["--jobs", "2"]).jobs == 2
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--jobs", "0"])


def test_reuse_is_disabled_by_default(tmp_path, monkeypatch, capsys) -> None:
    """AC-15: without the cache option, nothing is written besides the requested outputs."""
    report, language = _PROJECTS["python_project"]
    project = tmp_path / "project"
    shutil.copytree(_FIXTURES / "python_project", project)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    before = sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*"))

    _result(project, report, language, run_dir, monkeypatch)

    after = sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*"))
    assert sorted(set(after) - set(before)) == [Path("run/out.json")]


def test_reuse_gives_the_same_result_and_reanalyses_modified_files(
    tmp_path, monkeypatch, capsys
) -> None:
    """AC-15: with reuse enabled, results equal a fresh run, including after a source change."""
    report, language = _PROJECTS["python_project"]
    project = tmp_path / "project"
    shutil.copytree(_FIXTURES / "python_project", project)
    cache = tmp_path / "cache"

    fresh = _result(project, report, language, tmp_path, monkeypatch)
    first = _result(project, report, language, tmp_path, monkeypatch, "--cache-dir", str(cache))
    second = _result(project, report, language, tmp_path, monkeypatch, "--cache-dir", str(cache))

    assert cache.is_dir() and any(cache.iterdir())
    assert first == fresh
    assert second == fresh

    # An already analysed file now imports `gamma`: its cached analysis must not be reused.
    consumer = project / "coverage_case.py"
    consumer.write_text(
        "from src.module import gamma\n" + consumer.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    changed_fresh = _result(project, report, language, tmp_path, monkeypatch)
    changed_cached = _result(
        project, report, language, tmp_path, monkeypatch, "--cache-dir", str(cache)
    )

    assert changed_fresh != fresh
    assert changed_cached == changed_fresh


# Files of each language in the mixed project: more than ``PARALLEL_MIN_FILES`` in all,
# so that ``--jobs 4`` really starts workers.
_MIXED_FILES_PER_LANGUAGE = 12


def _mixed_project(root: Path) -> Path:
    """A project mixing Python, TypeScript, Vue, Java, PHP and C#; returns its report.

    In every language, file ``n`` imports file ``n // 2``, so importance varies. The
    Cobertura report covers the files of every language, part of their lines hit.
    """
    count = _MIXED_FILES_PER_LANGUAGE
    src = root / "src"

    def write(relative: str, content: str) -> None:
        path = src / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    src.mkdir(parents=True)
    (root / "composer.json").write_text(
        json.dumps({"autoload": {"psr-4": {"App\\": "src/php/"}}}), encoding="utf-8"
    )
    write("py/__init__.py", "")
    for n in range(count):
        parent = n // 2
        imports = f"from py.m{parent} import f{parent}\n\n" if n else ""
        write(f"py/m{n}.py", f"{imports}def f{n}():\n    return {n}\n")
        ts_import = f"import {{ f{parent} }} from './m{parent}'\n\n" if n else ""
        write(f"ts/m{n}.ts", f"{ts_import}export function f{n}(): number {{\n  return {n}\n}}\n")
        vue_import = (
            f"import {{ f{parent} }} from '../ts/m{parent}'\nimport C{parent} from './C{parent}.vue'\n"
            if n
            else ""
        )
        write(
            f"vue/C{n}.vue",
            f"<template><p>{n}</p></template>\n\n<script setup lang=\"ts\">\n{vue_import}"
            f"function g{n}(): number {{\n  return {n}\n}}\n</script>\n",
        )
        java_import = f"import com.acme.b.J{parent};\n\n" if n % 2 else ""
        package = "a" if n % 2 else "b"
        write(
            f"java/com/acme/{package}/J{n}.java",
            f"package com.acme.{package};\n\n{java_import}public class J{n} {{\n"
            f"    public int f() {{\n        return {n};\n    }}\n}}\n",
        )
        php_use = f"use App\\Base\\P{parent};\n\n" if n % 2 else ""
        namespace = "Top" if n % 2 else "Base"
        write(
            f"php/{namespace}/P{n}.php",
            f"<?php\n\nnamespace App\\{namespace};\n\n{php_use}final class P{n}\n{{\n"
            f"    public function f(): int\n    {{\n        return {n};\n    }}\n}}\n",
        )
        cs_using = "using Acme.Base;\n\n" if n % 2 else ""
        write(
            f"cs/{namespace}/C{n}.cs",
            f"{cs_using}namespace Acme.{namespace};\n\npublic class C{n}\n{{\n"
            f"    public int F() => C{parent if n % 2 else n}.Zero + {n};\n"
            f"    public static int Zero => 0;\n}}\n",
        )
    classes = []
    for n in range(count):
        hit = 1 if n % 2 else 0
        py_line = 3 if n else 1
        classes.append(
            f'<class filename="src/py/m{n}.py"><lines>'
            f'<line number="{py_line}" hits="1"/><line number="{py_line + 1}" hits="{hit}"/>'
            "</lines></class>"
        )
        ts_line = 3 if n else 1
        classes.append(
            f'<class filename="src/ts/m{n}.ts"><lines>'
            f'<line number="{ts_line}" hits="1"/><line number="{ts_line + 1}" hits="{hit}"/>'
            "</lines></class>"
        )
        namespace = "Top" if n % 2 else "Base"
        package = "a" if n % 2 else "b"
        others = (f"vue/C{n}.vue", f"java/com/acme/{package}/J{n}.java", f"php/{namespace}/P{n}.php", f"cs/{namespace}/C{n}.cs")
        for path in others:
            classes.append(
                f'<class name="{path}" filename="src/{path}"><lines>'
                + "".join(f'<line number="{line}" hits="{hit}"/>' for line in range(1, 14))
                + "</lines></class>"
            )
    report = root / "coverage.xml"
    report.write_text(
        "<coverage><packages><package><classes>"
        + "".join(classes)
        + "</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    return report


def _json_bytes(root: Path, report: Path, cwd: Path, monkeypatch, *extra: str) -> bytes:
    """The JSON export as written, without its ``generated_at`` line (the run time)."""
    monkeypatch.chdir(cwd)
    code = main(
        [
            "--coverage-xml", str(report),
            "--source-dirs", str(root / "src"),
            "--language", "auto",
            "--output", "out.json",
            *extra,
        ]
    )
    assert code == 0
    written = (cwd / "out.json").read_bytes()
    return re.sub(rb'\n  "generated_at": "[^"]*",', b"", written, count=1)


def test_json_bytes_are_identical_whatever_the_jobs_and_the_cache(
    tmp_path, monkeypatch, capsys
) -> None:
    """TEST-BCOV-41 (non-régression, garde des tâches P2-T2 à P2-T4) — AC-15: on a
    project of more than 64 files mixing every language, the JSON export is the same
    byte for byte with ``--jobs 1``, ``--jobs 4``, without cache, with a cold cache and
    with a warm cache."""
    root = tmp_path / "project"
    report = _mixed_project(root)
    files = [path for path in (root / "src").rglob("*") if path.is_file()]
    assert len(files) > 64
    cache = tmp_path / "cache"

    reference = _json_bytes(root, report, tmp_path, monkeypatch, "--jobs", "1")
    runs = {
        "--jobs 4": _json_bytes(root, report, tmp_path, monkeypatch, "--jobs", "4"),
        "cold cache": _json_bytes(
            root, report, tmp_path, monkeypatch, "--jobs", "4", "--cache-dir", str(cache)
        ),
        "warm cache": _json_bytes(
            root, report, tmp_path, monkeypatch, "--jobs", "4", "--cache-dir", str(cache)
        ),
        "warm cache, --jobs 1": _json_bytes(
            root, report, tmp_path, monkeypatch, "--jobs", "1", "--cache-dir", str(cache)
        ),
    }

    assert b'"generated_at"' not in reference
    # Every language counts in the compared export: some file of each one is imported.
    important = {
        Path(item["file"]).suffix
        for item in json.loads(reference)["functions"]
        if item["importance"] > 0.1
    }
    assert important == {".py", ".ts", ".vue", ".java", ".php", ".cs"}
    assert {name: run == reference for name, run in runs.items()} == dict.fromkeys(runs, True)


def test_jobs_default_to_one_worker() -> None:
    """TEST-BCOV-42 — AC-16 (decision of PAUSE-HUMAINE-2): without ``--jobs``, the
    sources are analysed in the main process, which measurements showed is never slower
    nor more CPU-hungry than ``--jobs 1``; the help says so."""
    parser = build_parser()

    assert parser.parse_args([]).jobs == 1
    jobs_help = next(action.help for action in parser._actions if action.dest == "jobs")
    assert "default: 1" in jobs_help
