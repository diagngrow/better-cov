"""The benchmark's minimal Cobertura report stays valid XML (spec #147: AC-13)."""

from __future__ import annotations

import importlib.util
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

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


def test_repeat_below_one_is_refused(capsys) -> None:
    """``--repeat 0`` would end in the median of no run: argparse refuses it up front."""
    for value in ("0", "-2"):
        with pytest.raises(SystemExit) as exit_info:
            _benchmark().main(["repo", "--variant", "a=better-cov", "--repeat", value])
        assert exit_info.value.code == 2
        assert "must be at least 1" in capsys.readouterr().err


def test_a_cold_cache_stays_below_the_cache_folder(tmp_path, monkeypatch, capsys) -> None:
    """A relative ``--cache-dir`` names one folder for the run and for the cleaning, and
    a label never leads out of it."""
    benchmark = _benchmark()
    source = tmp_path / "repo" / "a.py"
    source.parent.mkdir()
    source.write_text("a = 1\n", encoding="utf-8")
    outside = tmp_path / "cold cache"
    outside.mkdir()
    (outside / "kept.txt").write_text("kept", encoding="utf-8")
    caches: list[Path] = []

    def measure(command, cwd):
        cache = Path(command[command.index("--cache-dir") + 1])
        assert not cache.exists()  # Emptied before each cold run.
        cache.mkdir(parents=True)
        caches.append(cache)
        return benchmark.Measure(1.0, 1.0, 1.0, 1.0)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(benchmark, "measure_once", measure)
    label = str(outside)

    assert benchmark.main(["repo", "--variant", f"{label}=run", "--cache-dir", "cache", "--repeat", "2"]) == 0
    assert (outside / "kept.txt").exists()
    assert len(set(caches)) == 1
    assert caches[0].is_absolute() and caches[0].is_relative_to(tmp_path / "cache")
