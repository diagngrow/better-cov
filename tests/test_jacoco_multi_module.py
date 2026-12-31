"""JaCoCo report aggregated over several modules (spec #147: AC-4).

``jacoco:report-aggregate`` writes one ``<group>`` per module. Two modules may hold a
class of the same package and name: each keeps its own counters and its own importance.
"""

from __future__ import annotations

import json
from pathlib import Path

from better_cov.cli import main


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


_APP_CONFIG = """package com.acme.config;

public final class AppConfig {
    public int port() {
        return 8080;
    }
}
"""


def _group(name: str, covered: int) -> str:
    missed = 1 - covered
    return f"""
  <group name="{name}">
    <package name="com/acme/config">
      <class name="com/acme/config/AppConfig" sourcefilename="AppConfig.java">
        <method name="port" desc="()I" line="5">
          <counter type="INSTRUCTION" missed="{2 * missed}" covered="{2 * covered}"/>
          <counter type="LINE" missed="{missed}" covered="{covered}"/>
          <counter type="METHOD" missed="{missed}" covered="{covered}"/>
        </method>
        <counter type="LINE" missed="{missed}" covered="{covered}"/>
      </class>
      <sourcefile name="AppConfig.java">
        <line nr="5" mi="{2 * missed}" ci="{2 * covered}" mb="0" cb="0"/>
        <counter type="LINE" missed="{missed}" covered="{covered}"/>
      </sourcefile>
    </package>
  </group>"""


def test_homonymous_classes_of_two_modules_stay_distinct(tmp_path, monkeypatch, capsys) -> None:
    """TEST-BCOV-15 — AC-4: ``service-a`` and ``service-b`` both have
    ``com/acme/config/AppConfig.java``; the report gives two files, each with the
    counters of its ``<group>`` and the importance of its own importers."""
    _write(
        tmp_path / "pom.xml",
        "<project><modules><module>service-a</module><module>service-b</module>"
        "</modules></project>\n",
    )
    for module in ("service-a", "service-b"):
        _write(tmp_path / module / "pom.xml", "<project></project>\n")
        _write(
            tmp_path / module / "src/main/java/com/acme/config/AppConfig.java", _APP_CONFIG
        )
    for importer in ("Main", "Boot"):
        _write(
            tmp_path / f"service-a/src/main/java/com/acme/app/{importer}.java",
            f"package com.acme.app;\n\nimport com.acme.config.AppConfig;\n\n"
            f"public final class {importer} {{\n    int port() {{\n"
            "        return new AppConfig().port();\n    }\n}\n",
        )
    report = _write(
        tmp_path / "target/site/jacoco-aggregate/jacoco.xml",
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<report name="acme">{_group("service-a", 1)}{_group("service-b", 0)}\n</report>\n',
    )
    monkeypatch.chdir(tmp_path)

    code = main(
        [
            "--coverage-xml", str(report),
            "--source-dirs", str(tmp_path),
            "--language", "java",
            "--output", "out.json",
        ]
    )

    assert code == 0
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    files = {
        item["file"]: (item["lines_covered"], item["lines_total"])
        for item in data["files"]
        if item["file"].endswith("AppConfig.java")
    }
    assert len(files) == 2
    by_module = {
        module: counters
        for path, counters in files.items()
        for module in ("service-a", "service-b")
        if module in path
    }
    assert by_module == {"service-a": (1, 1), "service-b": (0, 1)}
    importance = {
        module: item["importance"]
        for item in data["functions"]
        if item["file"].endswith("AppConfig.java")
        for module in ("service-a", "service-b")
        if module in item["file"]
    }
    assert importance == {"service-a": 1.0, "service-b": 0.1}
