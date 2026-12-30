"""Parse JaCoCo XML reports (``jacoco.xml``) directly.

Each source method becomes one function named ``Class.method`` (nested classes
``Outer$Inner`` become ``Outer.Inner``; a constructor is named after its class,
``Cart.Cart``, a static initializer ``Cart.static``; overloads are
``Class.method(int, String)``, see ``parsers.method_names``). Lambdas
(``lambda$total$0``) count in their enclosing method. Its file is the package path
joined with the class's ``sourcefilename`` (``com/acme/billing/Pricing.java``), located
among the scanned files and named relative to the repository
(``src/main/java/com/acme/billing/Pricing.java``); a file not found keeps the report path.
Coverage comes from the methods' ``LINE`` counters; each file's own counter, which
counts every line once, gives ``file_lines``.

An aggregated report (``jacoco:report-aggregate``) holds one ``<group>`` per module, and
two modules may hold the same package and file name: a grouped file is located in the
module named by its group, else named ``<group>/<package>/<file>``. A group named after
its artifactId (no such directory) is located without it only when no other group holds
the same package and file name.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterator

from better_cov.languages.base import ReportFileLocator
from better_cov.models import CoverageReport, FunctionCoverage
from better_cov.parsers.method_names import (
    JAVA_CONSTRUCTORS,
    ReportedMethod,
    java_class_name,
    java_parameters,
    java_source_method,
    merge_methods,
)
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


def _source_name(cls: ET.Element) -> str:
    """Return the name of a class's source file."""
    source = cls.get("sourcefilename")
    if not source:
        source = java_class_name(cls.get("name", "<unknown>")).split(".")[0] + ".java"
    return source


def _packages(element: ET.Element, groups: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], ET.Element]]:
    """Yield ``(enclosing group names, package)`` in report order, groups nested or not."""
    for child in element:
        if child.tag == "package":
            yield groups, child
        elif child.tag == "group":
            yield from _packages(child, (*groups, child.get("name", "")))


def _relative_path(package_name: str, source: str) -> str:
    return f"{package_name}/{source}" if package_name else source


class _FileNamer:
    """Report path of a source file, located among the scanned files in a group.

    A group matching no directory only falls back to the ungrouped search when no other
    group of the report holds the same relative path (see ``ReportFileLocator``).
    """

    def __init__(
        self,
        locator: ReportFileLocator | None,
        display: DisplayPaths | None,
        root: ET.Element | None = None,
    ) -> None:
        self._locator = locator
        self._display = display
        self._names: dict[tuple[tuple[str, ...], str], str] = {}
        self._groups_by_path: dict[str, set[tuple[str, ...]]] = {}
        self._group_names: set[str] = set()
        #: Report names of the files searched among the scanned ones and not found.
        self.unlocated: set[str] = set()
        if root is not None:
            for groups, package in _packages(root):
                if not groups or not groups[-1]:
                    continue
                self._group_names.add(groups[-1])
                package_name = package.get("name", "").strip("/")
                sources = {s.get("name") for s in package.findall("sourcefile")}
                sources.update(_source_name(cls) for cls in package.findall("class"))
                for source in sources:
                    if source:
                        relative = _relative_path(package_name, source)
                        self._groups_by_path.setdefault(relative, set()).add(groups)

    def name(self, groups: tuple[str, ...], package_name: str, source: str) -> str:
        relative = _relative_path(package_name, source)
        key = (groups, relative)
        if key not in self._names:
            located = None
            if self._locator is not None:
                module = groups[-1] if groups and groups[-1] else None
                paths = self._groups_by_path.get(relative, set())
                holders = {path[-1] for path in paths}
                located = self._locator.locate(
                    relative,
                    module=module,
                    other_groups=self._group_names - {module} if module else (),
                    shared=bool(holders - {module}) if module else False,
                )
                # ``a/shared`` and ``b/shared`` have one name: the file found must lie
                # below the directories of the whole group path.
                homonyms = module is not None and any(
                    path != groups and path[-1] == module for path in paths
                )
                if (
                    homonyms
                    and located is not None
                    and not self._locator.is_below_groups(located, groups, relative)
                ):
                    located = None
            if located is not None and self._display is not None:
                self._names[key] = self._display.name(located)
            else:
                self._names[key] = "/".join((*(g for g in groups if g), relative))
                if self._locator is not None:
                    self.unlocated.add(self._names[key])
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
    namer = _FileNamer(locator, display, root)
    file_lines: dict[str, tuple[int, int]] = {}
    for groups, package in _packages(root):
        package_name = package.get("name", "").strip("/")
        for source in package.findall("sourcefile"):
            name = source.get("name")
            if name:
                file_lines[namer.name(groups, package_name, name)] = _line_counts(source)
    functions = _methods(root, namer)
    file_paths = dict(display.located) if display is not None else {}
    unlocated = frozenset(namer.unlocated - file_paths.keys())
    return CoverageReport(functions, file_lines, frozenset(file_lines), file_paths, unlocated)


def _first_line(method: ET.Element) -> int | None:
    try:
        line = int(method.get("line", ""))
    except ValueError:
        return None
    return line if line > 0 else None


def _methods(root: ET.Element, namer: _FileNamer) -> list[FunctionCoverage]:
    """One function per source method, lambdas merged, in report order."""
    by_file: dict[str, list[ReportedMethod]] = {}
    for groups, package in _packages(root):
        package_name = package.get("name", "").strip("/")
        for cls in package.findall("class"):
            filename = namer.name(groups, package_name, _source_name(cls))
            owner = java_class_name(cls.get("name", "<unknown>"))
            methods = by_file.setdefault(filename, [])
            for method in cls.findall("method"):
                covered, total = _line_counts(method)
                name, generated = java_source_method(method.get("name", "<unknown>"))
                methods.append(
                    ReportedMethod(
                        owner=owner,
                        name=name,
                        parameters=java_parameters(method.get("desc")),
                        detailed_parameters=(java_parameters(method.get("desc"), qualified=True),),
                        generated=generated,
                        first_line=_first_line(method),
                        line_rate=covered / total if total else 0.0,
                        covered=covered,
                        total=total,
                    )
                )
    results: list[FunctionCoverage] = []
    for filename, methods in by_file.items():
        results.extend(
            merge_methods(filename, methods, qualified=True, constructors=JAVA_CONSTRUCTORS)
        )
    return results
