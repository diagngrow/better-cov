"""Locating report entries: Windows paths, ``..`` segments and JaCoCo groups named
after their artifactId."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from better_cov.cli import main
from better_cov.languages.base import ReportFileLocator


def _write(path: Path, content: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "filename",
    [
        "C:\\agent\\_work\\1\\s\\src\\Acme\\Pricing.cs",
        "c:/agent/_work/1/s/src/Acme/Pricing.cs",
        "\\\\build-host\\share\\src\\Acme\\Pricing.cs",
    ],
)
def test_a_windows_absolute_path_is_located_by_its_longest_suffix(tmp_path, filename) -> None:
    """A coverlet or PHPUnit report written on a Windows agent names its files with a
    drive letter or a UNC path: the file is still found by its directory and name."""
    pricing = _write(tmp_path / "src" / "Acme" / "Pricing.cs").resolve()
    _write(tmp_path / "src" / "Legacy" / "Pricing.cs")

    assert ReportFileLocator([], [tmp_path]).locate(filename) == pricing


def test_a_relative_path_with_parent_segments_is_located(tmp_path) -> None:
    """``../src/Acme/Pricing.cs`` only requires the segments after the last ``..``."""
    pricing = _write(tmp_path / "src" / "Acme" / "Pricing.cs").resolve()
    _write(tmp_path / "src" / "Legacy" / "Pricing.cs")
    locator = ReportFileLocator([], [tmp_path])

    assert locator.locate("../src/Acme/Pricing.cs") == pricing
    assert locator.locate("./src/./Acme/Pricing.cs") == pricing
    assert locator.locate("../other/Pricing.cs") is None


def test_a_module_matching_no_directory_does_not_narrow_the_search(tmp_path) -> None:
    """A JaCoCo ``<group>`` named after its artifactId is no directory: the file is
    located as if no group were given; a group that is a directory still narrows it."""
    billing = _write(tmp_path / "billing/src/main/java/com/acme/Pricing.java").resolve()
    legacy = _write(tmp_path / "legacy/src/main/java/com/acme/Pricing.java").resolve()
    locator = ReportFileLocator([], [tmp_path])

    assert locator.locate("com/acme/Pricing.java", module="legacy") == legacy
    assert locator.locate("com/acme/Pricing.java", module="billing") == billing
    assert locator.locate("com/acme/Pricing.java", module="acme-billing") is None
    _write(tmp_path / "legacy/src/main/java/com/acme/Pricing.java").unlink()
    fresh = ReportFileLocator([], [tmp_path])
    assert fresh.locate("com/acme/Pricing.java", module="acme-billing") == billing


_PRICING = """package com.acme.billing;

public final class Pricing {
    public int total() {
        return 1;
    }
}
"""


def test_a_group_named_after_the_artifact_id_keeps_the_importance(tmp_path, monkeypatch) -> None:
    """``report-aggregate`` names the group of ``billing/`` ``acme-billing``: the file is
    still the scanned ``billing/.../Pricing.java``, with its importer and its untested
    core flag."""
    _write(tmp_path / "pom.xml", "<project><modules><module>billing</module></modules></project>\n")
    _write(tmp_path / "billing/pom.xml", "<project></project>\n")
    _write(tmp_path / "billing/src/main/java/com/acme/billing/Pricing.java", _PRICING)
    _write(
        tmp_path / "billing/src/main/java/com/acme/billing/Checkout.java",
        "package com.acme.billing;\n\npublic final class Checkout {\n"
        "    int pay() {\n        return new Pricing().total();\n    }\n}\n",
    )
    report = _write(
        tmp_path / "target/site/jacoco-aggregate/jacoco.xml",
        '<?xml version="1.0" encoding="UTF-8"?>\n<report name="acme">'
        '<group name="acme-billing"><package name="com/acme/billing">'
        '<class name="com/acme/billing/Pricing" sourcefilename="Pricing.java">'
        '<method name="total" desc="()I" line="4">'
        '<counter type="LINE" missed="1" covered="0"/>'
        '<counter type="METHOD" missed="1" covered="0"/></method>'
        '<counter type="LINE" missed="1" covered="0"/></class>'
        '<sourcefile name="Pricing.java"><line nr="5" mi="2" ci="0" mb="0" cb="0"/>'
        '<counter type="LINE" missed="1" covered="0"/></sourcefile>'
        "</package></group></report>\n",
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
    name = "billing/src/main/java/com/acme/billing/Pricing.java"
    files = {item["file"]: item for item in data["files"]}
    assert set(files) == {name}
    assert files[name]["untested_core"] is True
    functions = [item for item in data["functions"] if item["file"] == name]
    assert functions and functions[0]["indicator_scores"]["import_count"] > 0.0


def test_source_roots_without_common_path_do_not_crash(tmp_path, monkeypatch) -> None:
    """On Windows, roots on two drives (``C:\\repo\\src``, ``D:\\shared\\src``) have no
    common path: the locator still works, without that anchor."""
    from better_cov.languages import base

    def no_common_path(paths):
        raise ValueError("Paths don't have the same drive")

    monkeypatch.setattr(base.os.path, "commonpath", no_common_path)
    source = _write(tmp_path / "src" / "Acme" / "Pricing.cs")

    locator = ReportFileLocator([], [tmp_path / "src", tmp_path / "other"], base=tmp_path)

    assert locator.locate("Acme/Pricing.cs") == source.resolve()


def test_an_absolute_entry_at_the_root_of_a_report_source_is_located(tmp_path) -> None:
    """``/app/Program.cs`` of a report whose ``<source>`` is ``/app`` is the checkout's
    root ``Program.cs``; deeper entries still need their directory."""
    program = _write(tmp_path / "proj" / "Program.cs").resolve()
    foo = _write(tmp_path / "proj" / "Services" / "Foo.cs").resolve()
    _write(tmp_path / "proj" / "Legacy" / "Foo.cs")
    locator = ReportFileLocator(["/app"], [tmp_path / "proj"])

    assert locator.locate("/app/Program.cs") == program
    assert locator.locate("/app/Services/Foo.cs") == foo
    assert locator.locate("/app/Other/Foo.cs") is None
    assert ReportFileLocator([], [tmp_path / "proj"]).locate("/app/Program.cs") is None
