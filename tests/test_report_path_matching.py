"""Report entries are attached to scanned files by their path (spec #147: AC-7, AC-8).

A coverage-report entry describes a scanned file only when its path matches, not when
only its file name does: two homonymous files of two projects never share their
coverage. The JSON export names every file relative to the repository.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from better_cov.cli import main

_PROJECTS = Path(__file__).parent / "fixtures" / "projects"


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _csharp_program(namespace: str, methods: int) -> str:
    """A ``Program`` class whose methods ``Run0``, ``Run1``... span lines 6-8, 11-13..."""
    body = "\n".join(
        f"    public static int Run{index}()\n    {{\n        return {index};\n    }}\n"
        for index in range(methods)
    )
    return f"namespace {namespace};\n\npublic static class Program\n{{\n{body}}}\n"


def _cobertura_class(filename: str, methods: dict[str, tuple[int, int]], covered: bool) -> str:
    """A coverlet/PHPUnit class entry: ``methods`` maps a name to its (start, end) lines."""
    hits = 1 if covered else 0
    method_xml = "".join(
        f'<method name="{name}" signature="()" line-rate="{hits}"><lines>'
        + "".join(f'<line number="{n}" hits="{hits}"/>' for n in range(start, end + 1))
        + "</lines></method>"
        for name, (start, end) in methods.items()
    )
    lines = "".join(
        f'<line number="{n}" hits="{hits}"/>'
        for start, end in methods.values()
        for n in range(start, end + 1)
    )
    return (
        f'<class name="{filename}" filename="{filename}" line-rate="{hits}">'
        f"<methods>{method_xml}</methods><lines>{lines}</lines></class>"
    )


def _report(path: Path, source: str, classes: list[str]) -> Path:
    return _write(
        path,
        f"<coverage><sources><source>{source}</source></sources><packages>"
        f"<package name=\"p\"><classes>{''.join(classes)}</classes></package>"
        "</packages></coverage>",
    )


def _run(tmp_path: Path, monkeypatch, report: Path, source_dirs: Path, language: str) -> dict:
    monkeypatch.chdir(tmp_path)
    code = main(
        [
            "--coverage-xml", str(report),
            "--source-dirs", str(source_dirs),
            "--language", language,
            "--output", "out.json",
        ]
    )
    assert code == 0
    return json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))


def _entries(data: dict, suffix: str) -> tuple[list[dict], list[dict]]:
    """The ``files`` and ``functions`` entries whose path ends with ``suffix``."""
    def matches(item: dict) -> bool:
        return item["file"].replace("\\", "/").endswith(suffix)

    return (
        [item for item in data["files"] if matches(item)],
        [item for item in data["functions"] if matches(item)],
    )


def test_homonymous_csharp_file_of_another_project_keeps_its_own_coverage(
    tmp_path, monkeypatch, capsys
) -> None:
    """TEST-BCOV-01 — AC-7: ``Worker/Program.cs`` (100 %) is not merged into the scanned
    ``src/Api/Program.cs`` (0 %) because both are named ``Program.cs``."""
    _write(tmp_path / "src" / "Api" / "Program.cs", _csharp_program("Acme.Api", 1))
    _write(tmp_path / "src" / "Worker" / "Program.cs", _csharp_program("Acme.Worker", 2))
    report = _report(
        tmp_path / "coverage.cobertura.xml",
        "/work/src/",
        [
            _cobertura_class("Api/Program.cs", {"Run0": (6, 8)}, covered=False),
            _cobertura_class(
                "Worker/Program.cs", {"Run0": (6, 8), "Run1": (11, 13)}, covered=True
            ),
        ],
    )

    data = _run(tmp_path, monkeypatch, report, tmp_path / "src" / "Api", "csharp")

    files, functions = _entries(data, "Api/Program.cs")
    assert len(files) == 1
    assert (files[0]["lines_covered"], files[0]["lines_total"]) == (0, 3)
    assert [item["function"] for item in functions] == ["Run0"]
    assert functions[0]["line_rate"] == 0.0


def test_homonymous_php_file_of_another_namespace_keeps_its_own_coverage(
    tmp_path, monkeypatch, capsys
) -> None:
    """TEST-BCOV-02 — AC-7: ``Shop/Config.php`` (100 %) is not merged into the scanned
    ``src/Billing/Config.php`` (0 %)."""
    _write(
        tmp_path / "src" / "Billing" / "Config.php",
        "<?php\n\nnamespace App\\Billing;\n\nfinal class Config\n{\n"
        "    public function rate(): int\n    {\n        return 1;\n    }\n}\n",
    )
    _write(
        tmp_path / "src" / "Shop" / "Config.php",
        "<?php\n\nnamespace App\\Shop;\n\nfinal class Config\n{\n"
        "    public function rate(): int\n    {\n        return 1;\n    }\n\n"
        "    public function name(): string\n    {\n        return 'shop';\n    }\n}\n",
    )
    report = _report(
        tmp_path / "cobertura.xml",
        "/work/src",
        [
            _cobertura_class("Billing/Config.php", {"rate": (9, 9)}, covered=False),
            _cobertura_class("Shop/Config.php", {"rate": (9, 9), "name": (14, 14)}, covered=True),
        ],
    )

    data = _run(tmp_path, monkeypatch, report, tmp_path / "src" / "Billing", "php")

    files, functions = _entries(data, "Billing/Config.php")
    assert len(files) == 1
    assert (files[0]["lines_covered"], files[0]["lines_total"]) == (0, 1)
    assert [item["function"] for item in functions] == ["rate"]
    assert functions[0]["line_rate"] == 0.0


def test_entry_whose_directories_differ_is_not_attached_by_its_name_alone(
    tmp_path, monkeypatch, capsys
) -> None:
    """TEST-BCOV-03 — AC-7: an entry ``Other/Program.cs`` is not attached to the only
    scanned ``src/Api/Program.cs``: its directory does not match."""
    _write(tmp_path / "src" / "Api" / "Program.cs", _csharp_program("Acme.Api", 1))
    report = _report(
        tmp_path / "coverage.cobertura.xml",
        "/work/src/",
        [_cobertura_class("Other/Program.cs", {"Run0": (6, 8)}, covered=True)],
    )

    data = _run(tmp_path, monkeypatch, report, tmp_path / "src", "csharp")

    files, functions = _entries(data, "Api/Program.cs")
    assert files == []
    assert functions == []


# project: (report produced by the tool, --language, source directory)
_REAL = {
    "real_vue": ("coverage/cobertura-coverage.xml", "typescript", "src"),
    "real_java": ("coverage/jacoco.xml", "java", "src/main/java"),
    "real_php": ("coverage/cobertura.xml", "php", "src"),
    "real_csharp": ("coverage/coverage.cobertura.xml", "csharp", "src"),
}


@pytest.mark.parametrize("name", sorted(_REAL))
def test_json_paths_are_relative_to_the_repository(name, tmp_path, monkeypatch, capsys) -> None:
    """TEST-BCOV-04 — AC-8: with absolute ``--source-dirs``, every path of the JSON
    export is relative to the repository: none starts with ``/`` or contains the
    machine's own directory."""
    report, language, sources = _REAL[name]
    project = tmp_path / name
    shutil.copytree(_PROJECTS / name, project)

    data = _run(tmp_path, monkeypatch, project / report, project / sources, language)

    paths = [item["file"] for item in data["functions"]] + [item["file"] for item in data["files"]]
    assert paths
    absolute = [path for path in paths if path.startswith("/") or str(tmp_path) in path]
    assert absolute == []
