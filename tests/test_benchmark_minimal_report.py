"""The benchmark's minimal Cobertura report stays valid XML (spec #147: AC-13)."""

from __future__ import annotations

import importlib.util
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

_SCRIPT = Path(__file__).parent.parent / "scripts" / "benchmark.py"


def _benchmark():
    spec = importlib.util.spec_from_file_location("benchmark", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look their module up
    spec.loader.exec_module(module)
    return module


def test_minimal_report_escapes_a_project_path_with_xml_characters(tmp_path) -> None:
    """A project folder named ``R&D <v2>`` gives a parseable report whose ``<source>``
    is that folder."""
    root = tmp_path / "R&D <v2>"
    source = root / "src" / "app.ts"
    source.parent.mkdir(parents=True)
    source.write_text("export const a = 1;\n\nexport const b = 2;\n", encoding="utf-8")

    report = _benchmark().minimal_report(root, [source], tmp_path / "coverage.xml")

    parsed = ET.parse(report).getroot()
    assert parsed.findtext("sources/source") == str(root)
    lines = [line.get("number") for line in parsed.iter("line")]
    assert lines == ["1", "3"]
