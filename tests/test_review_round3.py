"""Third round of review findings on PR #9."""

from __future__ import annotations

import json
import time
from pathlib import Path

from better_cov.cli import main
from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages.vue import extract_scripts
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


def test_a_parent_config_change_invalidates_the_memorised_scores(tmp_path) -> None:
    """A ``tsconfig.json`` above the source directory steers its aliases too."""
    project = tmp_path / "proj"
    source = project / "src"
    _write(source / "a.ts", "export function a(): number {\n  return 1\n}\n")
    _write(source / "b.ts", "export function b(): number {\n  return 2\n}\n")
    _write(source / "main.ts", "import { x } from '@x'\n")
    config = project / "tsconfig.json"
    _write(config, '{"compilerOptions": {"baseUrl": ".", "paths": {"@x": ["src/a.ts"]}}}')
    indicator = ImportCountIndicator(language="typescript", jobs=1)

    before = indicator.compute([str(source)])
    _write(config, '{"compilerOptions": {"baseUrl": ".", "paths": {"@x": ["src/b.ts"]}}}\n')
    after = indicator.compute([str(source)])

    assert any(key.startswith(str((source / "a.ts").resolve())) for key in before)
    assert any(key.startswith(str((source / "b.ts").resolve())) for key in after)


def test_an_unfinished_tag_is_scanned_in_linear_time() -> None:
    """An incomplete ``.vue`` file ending with ``<`` and many letters stays fast."""
    source = "<template><div></div></template>\n<" + "a" * 20000

    start = time.perf_counter()
    scripts = extract_scripts(source)

    assert scripts == []
    assert time.perf_counter() - start < 0.5
