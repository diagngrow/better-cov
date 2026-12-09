"""Parse JaCoCo XML reports (``jacoco.xml``) directly.

Each ``<method>`` becomes one function named ``Class.method`` (nested classes
``Outer$Inner`` become ``Outer.Inner``; constructors keep JaCoCo's ``<init>``). Its file
is the package path joined with the class's ``sourcefilename``, e.g.
``com/acme/billing/Pricing.java``. Coverage comes from the method's ``LINE`` counter.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from better_cov.models import CoverageReport, FunctionCoverage


def _line_counts(method: ET.Element) -> tuple[int, int]:
    """Return covered and total lines from a method's ``LINE`` counter."""
    for counter in method.findall("counter"):
        if counter.get("type") == "LINE":
            try:
                missed = int(counter.get("missed", "0"))
                covered = int(counter.get("covered", "0"))
            except ValueError:
                return 0, 0
            return covered, covered + missed
    return 0, 0


def _class_name(qualified: str) -> str:
    """Turn ``com/acme/Outer$Inner`` into ``Outer.Inner``."""
    return qualified.rsplit("/", 1)[-1].replace("$", ".")


def _source_file(package_name: str, cls: ET.Element) -> str:
    """Return the report path of a class's source file."""
    source = cls.get("sourcefilename")
    if not source:
        source = _class_name(cls.get("name", "<unknown>")).split(".")[0] + ".java"
    return f"{package_name}/{source}" if package_name else source


def parse_jacoco_root(root: ET.Element) -> list[FunctionCoverage]:
    """Return per-method coverage from the root ``<report>`` element of a JaCoCo report."""
    return parse_jacoco_report(root).functions


def parse_jacoco_report(root: ET.Element) -> CoverageReport:
    """Per-method coverage and each source file's ``LINE`` counter of a JaCoCo report."""
    file_lines: dict[str, tuple[int, int]] = {}
    for package in root.iter("package"):
        package_name = package.get("name", "").strip("/")
        for source in package.findall("sourcefile"):
            name = source.get("name")
            if name:
                path = f"{package_name}/{name}" if package_name else name
                file_lines[path] = _line_counts(source)
    return CoverageReport(_methods(root), file_lines)


def _methods(root: ET.Element) -> list[FunctionCoverage]:
    """One function per ``<method>``, with its ``LINE`` counter."""
    results: list[FunctionCoverage] = []
    for package in root.iter("package"):
        package_name = package.get("name", "").strip("/")
        for cls in package.findall("class"):
            filename = _source_file(package_name, cls)
            owner = _class_name(cls.get("name", "<unknown>"))
            for method in cls.findall("method"):
                covered, total = _line_counts(method)
                results.append(
                    FunctionCoverage(
                        file=filename,
                        function=f"{owner}.{method.get('name', '<unknown>')}",
                        line_rate=covered / total if total else 0.0,
                        lines_covered=covered,
                        lines_total=total,
                    )
                )
    return results
