"""A file's line counters come from the report's own file lines (review of PR #9)."""

from __future__ import annotations

import json
from pathlib import Path

from better_cov.cli import main
from better_cov.parsers.cobertura import parse_coverage_report

_JACOCO = """<?xml version="1.0" encoding="UTF-8"?>
<report name="r">
  <package name="com/acme">
    <class name="com/acme/Pricing" sourcefilename="Pricing.java">
      <method name="compute" desc="()I" line="4">
        <counter type="LINE" missed="0" covered="1"/>
      </method>
    </class>
    <sourcefile name="Pricing.java">
      <counter type="LINE" missed="3" covered="1"/>
    </sourcefile>
    <sourcefile name="Marker.java"/>
  </package>
</report>
"""


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_file_coverage_counts_lines_outside_methods(tmp_path, monkeypatch, capsys) -> None:
    """A file's coverage uses the report's file lines, not only the methods' lines."""
    source = tmp_path / "src"
    source.mkdir()
    (source / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    uncovered = "".join(f'<line number="{number}" hits="0"/>' for number in range(3, 12))
    (tmp_path / "coverage.xml").write_text(
        '<coverage><packages><package><classes><class filename="app.py">'
        '<methods><method name="run" line-rate="1"><lines><line number="1" hits="1"/>'
        "</lines></method></methods>"
        f'<lines><line number="1" hits="1"/>{uncovered}</lines>'
        "</class></classes></package></packages></coverage>",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    assert main(["--coverage-xml", "coverage.xml", "--source-dirs", str(source),
                 "--language", "python", "--output", "out.json"]) == 0

    files = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))["files"]
    assert (files[0]["lines_covered"], files[0]["lines_total"]) == (1, 10)
    assert files[0]["line_rate"] == 0.1


def test_jacoco_file_counters_come_from_the_sourcefile(tmp_path) -> None:
    """A JaCoCo file's lines come from its ``sourcefile`` LINE counter."""
    report = parse_coverage_report(_write(tmp_path / "jacoco.xml", _JACOCO), language="java")

    assert report.file_lines["com/acme/Pricing.java"] == (1, 4)
    assert report.file_lines["com/acme/Marker.java"] == (0, 0)


def test_report_files_without_methods_are_listed(tmp_path, monkeypatch, capsys) -> None:
    """A file of the report without any method (a marker interface) is still ranked."""
    _write(tmp_path / "jacoco.xml", _JACOCO)
    (tmp_path / "src").mkdir()
    monkeypatch.chdir(tmp_path)

    assert main(["--coverage-xml", "jacoco.xml", "--source-dirs", "src",
                 "--language", "java", "--output", "out.json"]) == 0

    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    files = data["files"]
    assert [item["file"] for item in files] == ["com/acme/Marker.java", "com/acme/Pricing.java"]
    # The file's lines come from its sourcefile counter (1 of 4) ...
    assert (files[1]["lines_covered"], files[1]["lines_total"]) == (1, 4)
    assert files[1]["line_rate"] == 0.25
    # ... while the method keeps its own counter (1 of 1) and drives the weighted score.
    compute = next(item for item in data["functions"] if item["function"] == "Pricing.compute")
    assert (compute["line_rate"], compute["lines_covered"], compute["lines_total"]) == (1.0, 1, 1)
    assert data["score"]["weighted"] == 1.0
    assert data["score"]["raw"] == 1.0


def test_an_existing_absolute_report_path_is_kept(tmp_path) -> None:
    """Only container paths are matched by name: an existing path is not replaced."""
    external = _write(tmp_path / "external" / "Other" / "Pricing.php", "<?php\n")
    _write(tmp_path / "project" / "src" / "Billing" / "Pricing.php", "<?php\n")
    report = _write(
        tmp_path / "cobertura.xml",
        f'<coverage><packages><package><classes><class filename="{external}">'
        '<methods><method name="compute" line-rate="1"><lines><line number="1" hits="1"/>'
        "</lines></method></methods><lines><line number=\"1\" hits=\"1\"/></lines></class>"
        "</classes></package></packages></coverage>",
    )

    parsed = parse_coverage_report(report, [tmp_path / "project" / "src"], language="php")

    assert {item.file for item in parsed.functions} == {str(external)}

