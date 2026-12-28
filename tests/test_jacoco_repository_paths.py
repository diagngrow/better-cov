"""JaCoCo files are named by their path in the repository, like PHP and C# files
(spec #147: AC-8; decision of PAUSE-HUMAINE-1)."""

from __future__ import annotations

import json
from pathlib import Path

from better_cov.cli import main


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _package(name: str, classes: dict[str, int]) -> str:
    """A JaCoCo ``<package>``: ``classes`` maps a class to its covered line count (of 1)."""
    entries = "".join(
        f'<class name="{name}/{cls}" sourcefilename="{cls}.java">'
        f'<method name="run" desc="()I" line="4"><counter type="LINE" missed="{1 - covered}" '
        f'covered="{covered}"/></method></class>'
        for cls, covered in classes.items()
    )
    files = "".join(
        f'<sourcefile name="{cls}.java"><counter type="LINE" missed="{1 - covered}" '
        f'covered="{covered}"/></sourcefile>'
        for cls, covered in classes.items()
    )
    return f'<package name="{name}">{entries}{files}</package>'


def _class(path: Path, package: str, name: str) -> None:
    _write(path, f"package {package};\n\npublic class {name} {{\n    int run() {{\n        return 1;\n    }}\n}}\n")


def _files(root: Path, monkeypatch, report: Path, sources: list[Path]) -> dict[str, tuple[int, int]]:
    monkeypatch.chdir(root)
    code = main(
        [
            "--coverage-xml", str(report),
            "--source-dirs", *(str(source) for source in sources),
            "--language", "java",
            "--output", "out.json",
        ]
    )
    assert code == 0
    data = json.loads((root / "out.json").read_text(encoding="utf-8"))
    assert {item["file"] for item in data["functions"]} <= {item["file"] for item in data["files"]}
    return {item["file"]: (item["lines_covered"], item["lines_total"]) for item in data["files"]}


def test_single_module_files_are_named_by_their_repository_path(tmp_path, monkeypatch, capsys) -> None:
    """``com/acme/Pricing.java`` of the report is ``src/main/java/com/acme/Pricing.java``."""
    _class(tmp_path / "src/main/java/com/acme/Pricing.java", "com.acme", "Pricing")
    report = _write(
        tmp_path / "target/site/jacoco/jacoco.xml",
        f'<report name="r">{_package("com/acme", {"Pricing": 1})}</report>',
    )

    files = _files(tmp_path, monkeypatch, report, [tmp_path / "src/main/java"])

    assert files == {"src/main/java/com/acme/Pricing.java": (1, 1)}


def test_multi_module_files_are_named_by_their_module_path(tmp_path, monkeypatch, capsys) -> None:
    """Two modules with ``com/acme/Pricing.java``: each group's file keeps its module."""
    for module in ("billing", "shop"):
        _write(tmp_path / module / "pom.xml", "<project></project>\n")
        _class(tmp_path / module / "src/main/java/com/acme/Pricing.java", "com.acme", "Pricing")
    groups = "".join(
        f'<group name="{module}">{_package("com/acme", {"Pricing": covered})}</group>'
        for module, covered in (("billing", 1), ("shop", 0))
    )
    report = _write(tmp_path / "target/jacoco.xml", f'<report name="r">{groups}</report>')

    files = _files(tmp_path, monkeypatch, report, [tmp_path])

    assert files == {
        "billing/src/main/java/com/acme/Pricing.java": (1, 1),
        "shop/src/main/java/com/acme/Pricing.java": (0, 1),
    }


def test_a_report_file_missing_from_the_sources_keeps_the_report_path(
    tmp_path, monkeypatch, capsys
) -> None:
    _class(tmp_path / "src/main/java/com/acme/Pricing.java", "com.acme", "Pricing")
    report = _write(
        tmp_path / "jacoco.xml",
        f'<report name="r">{_package("com/acme", {"Pricing": 1, "Generated": 0})}</report>',
    )

    files = _files(tmp_path, monkeypatch, report, [tmp_path / "src/main/java"])

    assert files == {
        "src/main/java/com/acme/Pricing.java": (1, 1),
        "com/acme/Generated.java": (0, 1),
    }
