"""Parse JaCoCo XML reports (``jacoco.xml``) directly.

Each ``<method>`` becomes one function named ``Class.method`` (nested classes
``Outer$Inner`` become ``Outer.Inner``; constructors keep JaCoCo's ``<init>``). Its file
is the package path joined with the class's ``sourcefilename``, e.g.
``com/acme/billing/Pricing.java``. Coverage comes from the method's ``LINE`` counter.

An aggregated report (``jacoco:report-aggregate``) holds one ``<group>`` per module, and
two modules may hold the same package and file name: a grouped file is named by the
scanned file of that module (relative to the repository), else ``<group>/<package>/<file>``.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterator

from better_cov.languages.base import ReportFileLocator
from better_cov.models import CoverageReport, FunctionCoverage
from better_cov.parsers.paths import DisplayPaths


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


def _source_name(cls: ET.Element) -> str:
    """Return the name of a class's source file."""
    source = cls.get("sourcefilename")
    if not source:
        source = _class_name(cls.get("name", "<unknown>")).split(".")[0] + ".java"
    return source


def _packages(element: ET.Element, groups: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], ET.Element]]:
    """Yield ``(enclosing group names, package)`` in report order, groups nested or not."""
    for child in element:
        if child.tag == "package":
            yield groups, child
        elif child.tag == "group":
            yield from _packages(child, (*groups, child.get("name", "")))


class _FileNamer:
    """Report path of a source file, located among the scanned files in a group."""

    def __init__(self, locator: ReportFileLocator | None, display: DisplayPaths | None) -> None:
        self._locator = locator
        self._display = display
        self._names: dict[tuple[tuple[str, ...], str], str] = {}

    def name(self, groups: tuple[str, ...], package_name: str, source: str) -> str:
        relative = f"{package_name}/{source}" if package_name else source
        if not groups:
            return relative
        key = (groups, relative)
        if key not in self._names:
            located = None
            if self._locator is not None:
                located = self._locator.locate(relative, module=groups[-1] or None)
            if located is not None and self._display is not None:
                self._names[key] = self._display.name(located)
            else:
                self._names[key] = "/".join((*(g for g in groups if g), relative))
        return self._names[key]


def parse_jacoco_root(root: ET.Element) -> list[FunctionCoverage]:
    """Return per-method coverage from the root ``<report>`` element of a JaCoCo report."""
    return parse_jacoco_report(root).functions


def parse_jacoco_report(
    root: ET.Element,
    locator: ReportFileLocator | None = None,
    display: DisplayPaths | None = None,
) -> CoverageReport:
    """Per-method coverage and each source file's ``LINE`` counter of a JaCoCo report.

    ``locator`` and ``display`` name the files of a grouped (multi-module) report.
    """
    namer = _FileNamer(locator, display)
    file_lines: dict[str, tuple[int, int]] = {}
    for groups, package in _packages(root):
        package_name = package.get("name", "").strip("/")
        for source in package.findall("sourcefile"):
            name = source.get("name")
            if name:
                file_lines[namer.name(groups, package_name, name)] = _line_counts(source)
    return CoverageReport(_methods(root, namer), file_lines)


def _methods(root: ET.Element, namer: _FileNamer) -> list[FunctionCoverage]:
    """One function per ``<method>``, with its ``LINE`` counter."""
    results: list[FunctionCoverage] = []
    for groups, package in _packages(root):
        package_name = package.get("name", "").strip("/")
        for cls in package.findall("class"):
            filename = namer.name(groups, package_name, _source_name(cls))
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
