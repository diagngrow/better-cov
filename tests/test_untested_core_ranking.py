"""Ranking of files for the untested core (spec #147: AC-18 to AC-20).

A file's importance does not grow with its number of methods. Files equally important
at the top share the highest percentile, a file alone in the report is at the top, and
a file nobody uses is never flagged as untested core.
"""

from __future__ import annotations

import json
from pathlib import Path

from better_cov.cli import main


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _class_source(name: str, methods: int) -> str:
    """``App\\Core\\<name>`` with methods ``m0``, ``m1``... whose body is on line 9, 14..."""
    body = "\n".join(
        f"    public function m{index}(): int\n    {{\n        return {index};\n    }}\n"
        for index in range(methods)
    )
    return f"<?php\n\nnamespace App\\Core;\n\nfinal class {name}\n{{\n{body}}}\n"


def _body_line(index: int) -> int:
    return 9 + 5 * index


def _project(
    root: Path,
    classes: dict[str, tuple[int, int]],
    *,
    covered: tuple[str, ...] = (),
    absent_from_report: tuple[str, ...] = (),
) -> Path:
    """Write a Composer project: ``classes`` maps a class to (methods, importers).

    Each class is used (``use App\\Core\\<name>;``) by ``importers`` distinct files of
    ``src/Users``, which are not in the report. Classes in ``covered`` are fully covered,
    the others not at all. Returns the PHPUnit-shaped Cobertura report.
    """
    _write(root / "composer.json", json.dumps({"autoload": {"psr-4": {"App\\": "src/"}}}))
    entries = []
    for name, (methods, importers) in classes.items():
        _write(root / "src" / "Core" / f"{name}.php", _class_source(name, methods))
        for index in range(importers):
            _write(
                root / "src" / "Users" / f"{name}User{index}.php",
                f"<?php\n\nnamespace App\\Users;\n\nuse App\\Core\\{name};\n\n"
                f"final class {name}User{index}\n{{\n}}\n",
            )
        if name in absent_from_report:
            continue
        hits = 1 if name in covered else 0
        method_xml = "".join(
            f'<method name="m{index}" signature="" line-rate="{hits}">'
            f'<lines><line number="{_body_line(index)}" hits="{hits}"/></lines></method>'
            for index in range(methods)
        )
        lines = "".join(
            f'<line number="{_body_line(index)}" hits="{hits}"/>' for index in range(methods)
        )
        entries.append(
            f'<package name="Core/{name}.php"><classes>'
            f'<class name="App\\Core\\{name}" filename="Core/{name}.php" line-rate="{hits}">'
            f"<methods>{method_xml}</methods><lines>{lines}</lines></class></classes></package>"
        )
    return _write(
        root / "coverage" / "cobertura.xml",
        f"<coverage><sources><source>/work/src</source></sources>"
        f"<packages>{''.join(entries)}</packages></coverage>",
    )


def _files(root: Path, monkeypatch, report: Path) -> dict[str, dict]:
    monkeypatch.chdir(root)
    code = main(
        [
            "--coverage-xml", str(report),
            "--source-dirs", str(root / "src"),
            "--language", "php",
            "--output", "out.json",
        ]
    )
    assert code == 0
    data = json.loads((root / "out.json").read_text(encoding="utf-8"))
    return {Path(item["file"]).stem: item for item in data["files"]}


def test_file_importance_does_not_grow_with_its_number_of_methods(
    tmp_path, monkeypatch, capsys
) -> None:
    """TEST-BCOV-07 — AC-19, AC-20: ``Big`` (10 methods, 1 importer) ranks below
    ``Small`` (1 method, 6 importers); only ``Small`` is untested core."""
    report = _project(tmp_path, {"Big": (10, 1), "Small": (1, 6)})

    files = _files(tmp_path, monkeypatch, report)

    assert files["Big"]["importance_percentile"] < files["Small"]["importance_percentile"]
    assert files["Small"]["untested_core"] is True
    assert files["Big"]["untested_core"] is False


def test_files_tied_at_the_top_share_the_highest_percentile(tmp_path, monkeypatch, capsys) -> None:
    """TEST-BCOV-08 — AC-20: two files equally imported, more than any other, are both
    at percentile 1.0 and, uncovered, both untested core."""
    report = _project(
        tmp_path, {"Alpha": (1, 3), "Beta": (1, 3), "Gamma": (1, 1), "Delta": (1, 0)}
    )

    files = _files(tmp_path, monkeypatch, report)

    for name in ("Alpha", "Beta"):
        assert files[name]["importance_percentile"] == 1.0
        assert files[name]["untested_core"] is True
    assert files["Gamma"]["untested_core"] is False
    assert files["Delta"]["untested_core"] is False


def test_single_imported_file_is_at_the_top(tmp_path, monkeypatch, capsys) -> None:
    """TEST-BCOV-09 — AC-20: a report with one imported, uncovered file puts it at
    percentile 1.0, in the untested core."""
    report = _project(tmp_path, {"Solo": (1, 2)})

    files = _files(tmp_path, monkeypatch, report)

    assert files["Solo"]["importance_percentile"] == 1.0
    assert files["Solo"]["untested_core"] is True


def test_unused_files_are_never_untested_core(tmp_path, monkeypatch, capsys) -> None:
    """TEST-BCOV-10 — AC-20: a file nobody imports is never untested core, even alone
    in the report (percentile 1.0) or tied at the top with other unused files."""
    alone = tmp_path / "alone"
    files = _files(alone, monkeypatch, _project(alone, {"Lonely": (1, 0)}))

    assert files["Lonely"]["importance_percentile"] == 1.0
    assert files["Lonely"]["untested_core"] is False

    tied = tmp_path / "tied"
    files = _files(tied, monkeypatch, _project(tied, {"One": (1, 0), "Two": (1, 0), "Three": (1, 0)}))

    assert {name: item["importance_percentile"] for name, item in files.items()} == {
        "One": 1.0,
        "Two": 1.0,
        "Three": 1.0,
    }
    assert not any(item["untested_core"] for item in files.values())


def test_scanned_file_absent_from_the_report_is_neither_measured_nor_flagged(
    tmp_path, monkeypatch, capsys
) -> None:
    """TEST-BCOV-11 (non-régression) — AC-18: ``Hidden`` is scanned and imported five
    times but absent from the report: it has no entry in ``files``."""
    report = _project(
        tmp_path,
        {"Hidden": (1, 5), "Shown": (1, 1), "Other": (1, 0)},
        absent_from_report=("Hidden",),
    )

    files = _files(tmp_path, monkeypatch, report)

    assert set(files) == {"Shown", "Other"}
    assert files["Shown"]["importance_percentile"] == 1.0
