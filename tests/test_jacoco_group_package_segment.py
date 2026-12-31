"""A JaCoCo group is a module directory, never a package directory (spec #147: AC-4, AC-7).

The report names a file ``<package>/<file>`` inside its ``<group>``: only the part of
the scanned path before that package path can be the group's directory. A package
``com.acme.core`` in module ``app`` says nothing about a group ``core``."""

from __future__ import annotations

import json
from pathlib import Path

from better_cov.cli import main
from better_cov.languages.base import ReportFileLocator


def _write(path: Path, content: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _locate(tmp_path: Path, filename: str, module: str, others: set[str], shared: bool):
    locator = ReportFileLocator([], [tmp_path], tmp_path)
    return locator.locate(filename, module, other_groups=others, shared=shared)


def test_package_segment_named_like_another_group_does_not_exclude_the_file(tmp_path):
    _write(tmp_path / "core/src/main/java/com/acme/base/B.java")
    util = _write(tmp_path / "app/src/main/java/com/acme/core/Util.java")

    located = _locate(tmp_path, "com/acme/core/Util.java", "acme-app", {"core"}, False)

    assert located == util.resolve()


def test_package_segment_named_like_the_group_is_not_its_directory(tmp_path):
    core_util = _write(tmp_path / "core/src/main/java/com/acme/core/Util.java")
    _write(tmp_path / "app/src/main/java/com/acme/core/Util.java")

    in_core = _locate(tmp_path, "com/acme/core/Util.java", "core", {"acme-app"}, True)
    in_app = _locate(tmp_path, "com/acme/core/Util.java", "acme-app", {"core"}, True)

    assert in_core == core_util.resolve()
    # ``acme-app`` matches no directory and ``core`` holds the same path: nothing is
    # located rather than crediting ``core``'s file with ``app``'s coverage.
    assert in_app is None


def _sourcefile(package: str, cls: str, covered: int) -> str:
    missed = 1 - covered
    return (
        f'<package name="{package}">'
        f'<class name="{package}/{cls}" sourcefilename="{cls}.java">'
        '<method name="run" desc="()V" line="3">'
        f'<counter type="LINE" missed="{missed}" covered="{covered}"/>'
        f'<counter type="METHOD" missed="{missed}" covered="{covered}"/></method>'
        f'<counter type="LINE" missed="{missed}" covered="{covered}"/></class>'
        f'<sourcefile name="{cls}.java"><line nr="3" mi="{2 * missed}" ci="{2 * covered}"'
        ' mb="0" cb="0"/>'
        f'<counter type="LINE" missed="{missed}" covered="{covered}"/></sourcefile>'
        "</package>"
    )


def test_report_attaches_app_file_whose_package_is_named_like_another_module(
    tmp_path, monkeypatch
):
    _write(
        tmp_path / "core/src/main/java/com/acme/base/B.java",
        "package com.acme.base;\n\npublic class B {\n    public void run() {}\n}\n",
    )
    _write(
        tmp_path / "app/src/main/java/com/acme/core/Util.java",
        "package com.acme.core;\n\npublic class Util {\n    public void run() {}\n}\n",
    )
    report = _write(
        tmp_path / "target/site/jacoco-aggregate/jacoco.xml",
        '<?xml version="1.0" encoding="UTF-8"?>\n<report name="acme">'
        f'<group name="core">{_sourcefile("com/acme/base", "B", 1)}</group>'
        f'<group name="acme-app">{_sourcefile("com/acme/core", "Util", 1)}</group>'
        "</report>\n",
    )
    monkeypatch.chdir(tmp_path)

    code = main(
        [
            "--coverage-xml",
            str(report),
            "--source-dirs",
            ".",
            "--language",
            "java",
            "--output",
            "out.json",
        ]
    )

    assert code == 0
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    files = {item["file"] for item in data["files"]}
    assert "app/src/main/java/com/acme/core/Util.java" in files
    assert "core/src/main/java/com/acme/base/B.java" in files
    assert not any(name.startswith("acme-app/") for name in files)
