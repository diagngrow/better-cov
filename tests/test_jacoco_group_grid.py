"""JaCoCo ``<group>``s and every way of passing ``--source-dirs`` (spec #147: AC-4, AC-7).

The usual multi-module layout: ``service-a`` and ``service-b`` both hold
``com/acme/config/AppConfig.java`` and a file importing it, and the aggregated report
has one ``<group>`` per module. Whatever the source directories (the project, the
modules, their ``src/main/java``, one module only, relative or absolute, launched from
the project or from elsewhere) and whatever the project directory's name (neutral, or
named like a module), each group's entry is attached to its own module's file, with its
own counters and importance, and never to the other module's file.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from better_cov.cli import main

_APP_CONFIG = """package com.acme.config;

public final class AppConfig {
    public int port() {
        return 8080;
    }
}
"""

_RELATIVE = "com/acme/config/AppConfig.java"

# ``service-a``'s ``AppConfig`` has two importers, ``service-b``'s one: their importance
# tells which scanned file each report entry was attached to.
_IMPORTERS = {"service-a": ("Main", "Boot"), "service-b": ("Main",)}

#: Importance of a report file found nowhere among the scanned files.
_UNSCANNED = 0.1


def _write(path: Path, content: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _group(name: str, covered: int, cls: str = "AppConfig") -> str:
    missed = 1 - covered
    return (
        f'<group name="{name}"><package name="com/acme/config">'
        f'<class name="com/acme/config/{cls}" sourcefilename="{cls}.java">'
        '<method name="port" desc="()I" line="4">'
        f'<counter type="LINE" missed="{missed}" covered="{covered}"/>'
        f'<counter type="METHOD" missed="{missed}" covered="{covered}"/></method>'
        f'<counter type="LINE" missed="{missed}" covered="{covered}"/></class>'
        f'<sourcefile name="{cls}.java"><line nr="4" mi="{2 * missed}" ci="{2 * covered}"'
        ' mb="0" cb="0"/>'
        f'<counter type="LINE" missed="{missed}" covered="{covered}"/></sourcefile>'
        "</package></group>"
    )


def _project(project: Path, modules: dict[str, str], classes: tuple[str, str] = ("AppConfig",) * 2) -> Path:
    """Modules (directory → ``<group>`` name) with ``AppConfig`` and its importers;
    returns the aggregated report, whose first group is uncovered, the second covered,
    each describing its class of ``classes`` (``AppConfig`` in both by default)."""
    _write(
        project / "pom.xml",
        "<project><modules>"
        + "".join(f"<module>{d}</module>" for d in modules)
        + "</modules></project>\n",
    )
    for directory in modules:
        _write(project / directory / "pom.xml", "<project></project>\n")
        sources = project / directory / "src/main/java"
        _write(sources / _RELATIVE, _APP_CONFIG)
        for importer in _IMPORTERS.get(directory, ("Main",)):
            _write(
                sources / f"com/acme/app/{importer}.java",
                f"package com.acme.app;\n\nimport com.acme.config.AppConfig;\n\n"
                f"public final class {importer} {{\n    int port() {{\n"
                "        return new AppConfig().port();\n    }\n}\n",
            )
    groups = "".join(
        _group(name, covered, cls)
        for covered, (name, cls) in enumerate(zip(modules.values(), classes))
    )
    return _write(
        project / "target/site/jacoco-aggregate/jacoco.xml",
        f'<?xml version="1.0" encoding="UTF-8"?>\n<report name="acme">{groups}</report>\n',
    )


def _run(cwd: Path, report: Path, source_dirs: list[str], monkeypatch) -> dict:
    monkeypatch.chdir(cwd)
    output = cwd / "out.json"
    code = main(
        [
            "--coverage-xml", str(report),
            "--source-dirs", *source_dirs,
            "--language", "java",
            "--output", str(output),
        ]
    )
    assert code == 0
    return json.loads(output.read_text(encoding="utf-8"))


def _app_configs(data: dict) -> dict[str, tuple[int, int, float]]:
    """``AppConfig`` entries: name → (covered lines, total lines, importance)."""
    importance = {
        item["file"]: item["importance"]
        for item in data["functions"]
        if item["file"].endswith("AppConfig.java")
    }
    files = {
        item["file"]: (item["lines_covered"], item["lines_total"])
        for item in data["files"]
        if item["file"].endswith("AppConfig.java")
    }
    assert files.keys() == importance.keys()
    return {name: (*files[name], importance[name]) for name in files}


_SOURCE_DIRS = {
    "project": ["."],
    "modules": ["service-a", "service-b"],
    "module-a": ["service-a"],
    "sources": ["service-a/src/main/java", "service-b/src/main/java"],
    "sources-a": ["service-a/src/main/java"],
}

_B_SCANNED = {"project": True, "modules": True, "module-a": False, "sources": True, "sources-a": False}


@pytest.mark.parametrize("project_name", ["acme-project", "service-a", "service-b"])
@pytest.mark.parametrize("absolute", [False, True], ids=["relative", "absolute"])
@pytest.mark.parametrize("case", list(_SOURCE_DIRS))
def test_each_group_is_attached_to_its_own_module_file(
    tmp_path, monkeypatch, capsys, project_name: str, absolute: bool, case: str
) -> None:
    project = tmp_path / "work" / project_name
    report = _project(project, {"service-a": "service-a", "service-b": "service-b"})
    if absolute:
        cwd = tmp_path / "elsewhere"
        cwd.mkdir()
        source_dirs = [str((project / item).resolve()) for item in _SOURCE_DIRS[case]]
    else:
        cwd = project
        source_dirs = _SOURCE_DIRS[case]

    entries = _app_configs(_run(cwd, report, source_dirs, monkeypatch))

    assert len(entries) == 2, entries
    (a_name,) = [name for name, (covered, _, _) in entries.items() if covered == 0]
    (b_name,) = [name for name, (covered, _, _) in entries.items() if covered == 1]
    # ``service-a``'s entry is its scanned file: its counters and its two importers.
    assert entries[a_name] == (0, 1, 1.0)
    assert a_name.endswith(f"/{_RELATIVE}") and a_name != f"service-a/{_RELATIVE}"
    if not absolute:
        assert a_name == f"service-a/src/main/java/{_RELATIVE}"
    if _B_SCANNED[case]:
        # ``service-b``'s entry is its own scanned file, with one importer.
        assert entries[b_name][:2] == (1, 1)
        assert _UNSCANNED < entries[b_name][2] < 1.0
        if not absolute:
            assert b_name == f"service-b/src/main/java/{_RELATIVE}"
    else:
        # Not scanned: kept apart under its group's name, never added to ``service-a``.
        assert entries[b_name] == (1, 1, _UNSCANNED)
        assert b_name == f"service-b/{_RELATIVE}"


@pytest.mark.parametrize("project_name", ["acme-project", "billing", "legacy"])
@pytest.mark.parametrize("absolute", [False, True], ids=["relative", "absolute"])
def test_a_group_named_after_its_artifact_id_finds_its_module_sources(
    tmp_path, monkeypatch, capsys, project_name: str, absolute: bool
) -> None:
    """``acme-billing`` is the group of ``billing/``, named like no directory: with
    ``--source-dirs billing/src/main/java``, its entry is ``billing``'s file, even in a
    project directory named like the other group, ``legacy``, whose own class is not
    scanned and keeps its group's name."""
    project = tmp_path / "work" / project_name
    report = _project(
        project, {"billing": "acme-billing", "legacy": "legacy"}, ("AppConfig", "Legacy")
    )
    sources = project / "billing/src/main/java"
    if absolute:
        cwd = tmp_path / "elsewhere"
        cwd.mkdir()
        source_dirs = [str(sources.resolve())]
    else:
        cwd = project
        source_dirs = ["billing/src/main/java"]

    data = _run(cwd, report, source_dirs, monkeypatch)
    entries = _app_configs(data)

    assert {item["file"] for item in data["files"]} >= {"legacy/com/acme/config/Legacy.java"}
    (billing,) = [name for name, (covered, _, _) in entries.items() if covered == 0]
    assert entries[billing] == (0, 1, 1.0)
    if not absolute:
        assert billing == f"billing/src/main/java/{_RELATIVE}"
    assert len(entries) == 1, entries
