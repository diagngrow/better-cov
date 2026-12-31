"""Parse Cobertura XML from pytest-cov, Jest, and Vitest, and JaCoCo XML.

Method-level rates are used when present. Otherwise, source-language adapters
extract function ranges and receive the class line hits; a function that Istanbul
reports as never called (``hits="0"``) is uncovered whatever its line hits say.
Missing or unreadable sources fall back to Istanbul method hits and then file-level
granularity. A JaCoCo report (root ``<report>``) is read by ``parsers.jacoco``.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

from better_cov.languages.base import (
    FunctionRange,
    LanguageAdapter,
    MethodSignature,
    ReportFileLocator,
    known_analysis,
)
from better_cov.languages.python import PythonLanguageAdapter
from better_cov.languages.registry import detect_language_adapter
from better_cov.models import CoverageReport, FunctionCoverage
from better_cov.parsers.jacoco import parse_jacoco_report
from better_cov.parsers.method_names import (
    CSHARP_CONSTRUCTORS,
    JAVA_CONSTRUCTORS,
    ReportedMethod,
    csharp_detailed_parameters,
    csharp_parameters,
    csharp_qualified_owner,
    csharp_source_method,
    csharp_state_machine,
    java_class_name,
    java_parameters,
    java_source_method,
    merge_methods,
)
from better_cov.parsers.paths import DisplayPaths

_MODULE = "<module>"


def _safe_float(value: str | None, default: float = 0.0) -> float:
    """Converts a string to float, returns default on failure."""
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _safe_int(value: str | None, default: int = 0) -> int:
    """Converts a string to int, returns default on failure."""
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        try:
            numeric = float(value)
        except ValueError:
            return default
        return int(numeric) if numeric.is_integer() else default


def _count_lines_from_element(element: ET.Element) -> tuple[int, int]:
    """Counts covered and total lines from a <lines> element."""
    lines_el = element.find("lines")
    if lines_el is None:
        return 0, 0
    all_lines = lines_el.findall("line")
    total = len(all_lines)
    covered = sum(1 for ln in all_lines if _safe_int(ln.get("hits")) > 0)
    return covered, total


# ---------------------------------------------------------------------------
# Python compatibility helpers
# ---------------------------------------------------------------------------

_FuncRange = FunctionRange


def _extract_function_ranges(source: str) -> list[FunctionRange]:
    """Extracts Python function ranges through the language adapter."""
    return PythonLanguageAdapter().extract_function_ranges(source, ".py")


def _function_index_for_line(
    lineno: int,
    func_ranges: list[FunctionRange],
) -> int | None:
    """Return the narrowest function range containing a line."""
    matches = [
        (index, function_range)
        for index, function_range in enumerate(func_ranges)
        if function_range.start <= lineno <= function_range.end
    ]
    if not matches:
        return None
    return min(
        matches,
        key=lambda item: (item[1].end - item[1].start, -item[1].start),
    )[0]


def _assign_lines_to_functions(
    line_hits: dict[int, int],
    func_ranges: list[FunctionRange],
    filename: str,
    never_called: frozenset[int] = frozenset(),
) -> list[FunctionCoverage]:
    """Associates each coverage line to the function containing it.

    Lines outside any function are grouped under ``<module>``. Functions whose index
    is in ``never_called`` count all their lines as uncovered.
    """
    if not func_ranges:
        covered = sum(1 for h in line_hits.values() if h > 0)
        total = len(line_hits)
        rate = covered / total if total else 0.0
        return [
            FunctionCoverage(
                file=filename,
                function=_MODULE,
                line_rate=rate,
                lines_covered=covered,
                lines_total=total,
            )
        ]

    func_covered = [0] * len(func_ranges)
    func_total = [0] * len(func_ranges)
    module_covered = 0
    module_total = 0

    for lineno, hits in line_hits.items():
        index = _function_index_for_line(lineno, func_ranges)
        if index is not None:
            func_total[index] += 1
            if hits > 0 and index not in never_called:
                func_covered[index] += 1
        else:
            module_total += 1
            if hits > 0:
                module_covered += 1

    results: list[FunctionCoverage] = []

    for index, function_range in enumerate(func_ranges):
        total = func_total[index]
        covered = func_covered[index]
        rate = covered / total if total else 0.0
        results.append(
            FunctionCoverage(
                file=filename,
                function=function_range.name,
                line_rate=rate,
                lines_covered=covered,
                lines_total=total,
            )
        )

    if module_total > 0:
        results.append(
            FunctionCoverage(
                file=filename,
                function=_MODULE,
                line_rate=module_covered / module_total,
                lines_covered=module_covered,
                lines_total=module_total,
            )
        )

    return results


def _find_source_file(
    filename: str,
    xml_dir: Path,
    source_roots: list[Path],
) -> Path | None:
    """Attempts to locate the source file from its Cobertura relative path."""
    normalized = Path(filename.replace("\\", "/"))
    candidates = [xml_dir / normalized]
    for root in source_roots:
        candidates.append(root / normalized)
        for position, part in enumerate(normalized.parts):
            if part == root.name and position + 1 < len(normalized.parts):
                candidates.append(root / Path(*normalized.parts[position + 1 :]))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _line_hits_from_element(element: ET.Element) -> dict[int, int]:
    """Return valid line numbers and hit counts from an element."""
    lines_el = element.find("lines")
    if lines_el is None:
        return {}
    line_hits: dict[int, int] = {}
    for line in lines_el.findall("line"):
        lineno = _safe_int(line.get("number"))
        if lineno > 0:
            line_hits[lineno] = _safe_int(line.get("hits"))
    return line_hits


def _counts_from_hits(
    method: ET.Element,
    covered: int,
    total: int,
) -> tuple[int, int]:
    """Return method counts, deriving one line from hits when needed."""
    if total:
        return covered, total
    return (1, 1) if _safe_int(method.get("hits")) > 0 else (0, 1)


def _counts_from_line_rate(
    line_rate: float,
    covered: int,
    total: int,
) -> tuple[int, int]:
    """Return method counts, deriving them from a line rate when needed."""
    if total:
        return covered, total
    if 0.0 < line_rate < 1.0:
        fraction = Fraction(str(line_rate))
        return fraction.numerator, fraction.denominator
    return (1, 1) if line_rate >= 1.0 else (0, 1)


def _method_coverage(method: ET.Element) -> tuple[float, int, int]:
    """Return a method's line rate and covered/total line counts."""
    line_rate_attr = method.get("line-rate")
    covered, total = _count_lines_from_element(method)
    if line_rate_attr is None:
        covered, total = _counts_from_hits(method, covered, total)
        return covered / total, covered, total
    line_rate = _safe_float(line_rate_attr)
    covered, total = _counts_from_line_rate(line_rate, covered, total)
    return line_rate, covered, total


def _coverage_from_methods(
    methods: list[ET.Element],
    filename: str,
) -> list[FunctionCoverage]:
    """Build method coverage, including Istanbul's hits-only variant."""
    results: list[FunctionCoverage] = []
    for method in methods:
        line_rate, covered, total = _method_coverage(method)
        results.append(
            FunctionCoverage(
                file=filename,
                function=method.get("name", "<unknown>"),
                line_rate=line_rate,
                lines_covered=covered,
                lines_total=total,
            )
        )
    return results


def _method_line(method: ET.Element) -> int | None:
    """Return the first line number reported for a method, if any."""
    lines_el = method.find("lines")
    first = lines_el.find("line") if lines_el is not None else None
    lineno = _safe_int(first.get("number")) if first is not None else 0
    return lineno if lineno > 0 else None


def _is_anonymous(name: str) -> bool:
    return not name or name.startswith("(anonymous")


def _narrowest_starting_at(line: int | None, func_ranges: list[FunctionRange], indexes: list[int] | None = None) -> int | None:
    """Return the narrowest range starting at ``line`` among ``indexes`` (all by default)."""
    candidates = range(len(func_ranges)) if indexes is None else indexes
    starting = [index for index in candidates if func_ranges[index].start == line]
    if not starting:
        return None
    return min(starting, key=lambda index: func_ranges[index].end - func_ranges[index].start)


def _range_for_method(
    method: ET.Element,
    func_ranges: list[FunctionRange],
    anonymous_fallback: bool = False,
) -> int | None:
    """Match an Istanbul method with a source function range.

    The match is by name (``discount`` or ``Class.discount``) on a range containing the
    method's declaration line, else the narrowest range starting at that line. An
    anonymous method (``(anonymous_3)``, a callback) matches an anonymous range; it
    never takes the named function Istanbul reports on the same line, which may well
    have run. With ``anonymous_fallback`` (no named Istanbul method on that line, first
    anonymous one), it matches the function better-cov names but Istanbul does not:
    ``export default function () {}``, a class-field arrow ``handler = () => {}``.
    """
    name = method.get("name", "")
    line = _method_line(method)
    if _is_anonymous(name):
        anonymous = [index for index, item in enumerate(func_ranges) if _is_anonymous(item.name)]
        found = _narrowest_starting_at(line, func_ranges, anonymous)
        if found is None and anonymous_fallback:
            found = _narrowest_starting_at(line, func_ranges)
        return found
    by_name = [
        index
        for index, function_range in enumerate(func_ranges)
        if name
        and (function_range.name == name or function_range.name.endswith(f".{name}"))
        and (line is None or function_range.start <= line <= function_range.end)
    ]
    if len(by_name) == 1:
        return by_name[0]
    return _narrowest_starting_at(line, func_ranges)


def _anonymous_fallbacks(methods: list[ET.Element]) -> set[int]:
    """Return the positions of anonymous methods allowed to match a named range.

    Only the first anonymous method of a line qualifies, and only when Istanbul reports
    no named method on that line: Istanbul lists an outer function before the callbacks
    it contains, so a later anonymous method on the line is one of those callbacks.
    """
    named_lines = {
        _method_line(method) for method in methods if not _is_anonymous(method.get("name", ""))
    }
    seen: set[int | None] = set()
    allowed: set[int] = set()
    for position, method in enumerate(methods):
        if not _is_anonymous(method.get("name", "")):
            continue
        line = _method_line(method)
        if line is not None and line not in named_lines and line not in seen:
            allowed.add(position)
        seen.add(line)
    return allowed


def _never_called(methods: list[ET.Element], func_ranges: list[FunctionRange]) -> frozenset[int]:
    """Return the ranges of functions that Istanbul reports as never called.

    Vitest marks a function's declaration line as hit even when the function never
    ran; its hits-only ``<method hits="0">`` is the reliable signal.
    """
    fallbacks = _anonymous_fallbacks(methods)
    indexes = (
        _range_for_method(method, func_ranges, position in fallbacks)
        for position, method in enumerate(methods)
        if method.get("line-rate") is None and method.get("hits") is not None
        and _safe_int(method.get("hits")) == 0
    )
    return frozenset(index for index in indexes if index is not None)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def _class_coverage(
    cls: ET.Element,
    filename: str,
    xml_dir: Path,
    roots: list[Path],
    language: str,
    located: Path | None = None,
) -> list[FunctionCoverage]:
    """Extract coverage for one Cobertura class (``located``: its scanned file, if known)."""
    methods_el = cls.find("methods")
    methods = methods_el.findall("method") if methods_el is not None else []
    if methods and all(method.get("line-rate") is not None for method in methods):
        return _coverage_from_methods(methods, filename)
    line_hits = _line_hits_from_element(cls)
    src_file = located or _find_source_file(filename, xml_dir, roots)
    adapter = detect_language_adapter(filename, language)
    if src_file is not None and adapter is not None:
        try:
            known = known_analysis(src_file, adapter.name)
            if known is not None and known.functions is not None:
                # Analysed during the scan of the sources: not read nor parsed again.
                func_ranges = list(known.functions)
            else:
                source = src_file.read_text(encoding="utf-8", errors="replace")
                func_ranges = adapter.extract_function_ranges(source, src_file.suffix.lower())
            if func_ranges:
                return _assign_lines_to_functions(
                    line_hits, func_ranges, filename, _never_called(methods, func_ranges)
                )
        except OSError:
            pass
    if methods:
        return _coverage_from_methods(methods, filename)
    covered = sum(1 for hits in line_hits.values() if hits > 0)
    total = len(line_hits) or 1
    return [
        FunctionCoverage(
            file=filename,
            function=_MODULE,
            line_rate=covered / total,
            lines_covered=covered,
            lines_total=total,
        )
    ]


def parse_coverage_xml(
    xml_path: str | Path,
    source_roots: list[str | Path] | None = None,
    language: str = "python",
) -> list[FunctionCoverage]:
    """Parses a Cobertura or JaCoCo XML report and returns per-function coverage.

    See ``parse_coverage_report`` for the same report with each file's line counters.
    """
    return parse_coverage_report(xml_path, source_roots, language).functions


def parse_coverage_report(
    xml_path: str | Path,
    source_roots: list[str | Path] | None = None,
    language: str = "python",
    base_dir: str | Path | None = None,
) -> CoverageReport:
    """Parses a Cobertura or JaCoCo XML report: per-function coverage and file lines.

    Args:
        xml_path: Path to the ``coverage.xml`` file.
        source_roots: Source root directories used to locate source files.
            If ``None``, the parent directory of ``coverage.xml`` is used.
        language: Source language to use, or ``auto`` to detect by extension.
        base_dir: Directory the located files are named relative to (the repository:
            ``PROJECT_DIR`` or the current directory, the default).
    """
    path = Path(xml_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"coverage.xml not found: {path}")

    xml_dir = path.parent
    scanned_roots = [Path(item).resolve() for item in source_roots] if source_roots else [xml_dir]
    base = Path(base_dir) if base_dir is not None else Path.cwd()
    namer = DisplayPaths(base, scanned_roots)
    streamed = _stream_cobertura(path)
    first = next(streamed)
    if isinstance(first, ET.Element) and first.tag == "report":
        streamed.close()
        root = ET.parse(path).getroot()
        return parse_jacoco_report(root, ReportFileLocator([], scanned_roots, base), namer)
    reader = _ClassReader(language, xml_dir, scanned_roots, namer, base, lambda: _class_filenames(path))
    try:
        for item in streamed:
            if isinstance(item, str):
                reader.add_source(item)
            else:
                reader.add_class(item)
                item.clear()  # Read: free it, the report may be large.
    except _SourcesAfterClasses:
        # A ``<sources>`` written after the classes (no known tool does it): read the
        # whole report at once instead, sources first.
        root = ET.parse(path).getroot()
        filenames = [cls.get("filename", "") for cls in root.iter("class")]
        namer = DisplayPaths(base, scanned_roots)  # Fresh: the aborted pass named files.
        reader = _ClassReader(language, xml_dir, scanned_roots, namer, base, lambda: filenames)
        for source in root.findall(".//sources/source"):
            if source.text and source.text.strip():
                reader.add_source(source.text.strip())
        for package in root.iter("package"):
            for cls in package.iter("class"):
                reader.add_class(cls)
    results, generated, hits_by_file = reader.results, reader.generated, reader.hits_by_file
    file_lines: dict[str, tuple[int, int]] = {}
    for entry, line_hits in hits_by_file.items():
        if not line_hits:
            continue
        filename = reader.entry_files.get(entry, entry)
        covered, total = file_lines.get(filename, (0, 0))
        file_lines[filename] = (
            covered + sum(1 for hits in line_hits.values() if hits > 0),
            total + len(line_hits),
        )
    functions: list[FunctionCoverage] = []
    for item in results:
        if isinstance(item, str):
            jvm = reader.styles[item] == "jvm"
            functions.extend(
                merge_methods(
                    reader.entry_files[item],
                    generated[item],
                    qualified=jvm,
                    constructors=JAVA_CONSTRUCTORS if jvm else CSHARP_CONSTRUCTORS,
                )
            )
        else:
            functions.append(item)
    return CoverageReport(
        functions,
        file_lines,
        frozenset(reader.entry_files.values()) & frozenset(file_lines),
        dict(namer.located),
        frozenset(reader.unlocated - namer.located.keys()),
    )


def _class_filenames(path: Path) -> Iterator[str]:
    """The ``filename`` of every class of a Cobertura report, read one at a time."""
    for _, element in ET.iterparse(path, events=("end",)):
        if element.tag == "class":
            yield element.get("filename", "")
            element.clear()
        elif element.tag == "package":
            element.clear()


class _SourcesAfterClasses(Exception):
    """A ``<source>`` ends after a class was read: classes were named without it."""


def _stream_cobertura(path: Path) -> Iterator[ET.Element | str]:
    """Yield the root element, then the report ``<source>`` texts and the classes of
    ``<package>`` elements in document order, each class once it is complete.

    Elements are read one at a time instead of building the whole tree: the caller
    clears each class once read, and packages are cleared here, so memory stays low on
    large reports.
    """
    tags: list[str] = []
    classes_read = False
    for event, element in ET.iterparse(path, events=("start", "end")):
        if event == "start":
            if not tags:
                yield element
            tags.append(element.tag)
            continue
        tags.pop()
        if element.tag == "source" and tags and tags[-1] == "sources":
            if classes_read:
                raise _SourcesAfterClasses
            text = (element.text or "").strip()
            if text:
                yield text
        elif element.tag == "class" and "package" in tags:
            classes_read = True
            yield element
        elif element.tag == "package" and "package" not in tags:
            element.clear()


class _ClassReader:
    """Coverage of the classes of a Cobertura report, read one class at a time."""

    def __init__(
        self,
        language: str,
        xml_dir: Path,
        scanned_roots: list[Path],
        namer: DisplayPaths,
        base: Path,
        entries: Callable[[], Iterable[str]],
    ) -> None:
        self.language = language
        self.base = base
        self.entries = entries
        self.xml_dir = xml_dir
        self.scanned_roots = scanned_roots
        self.namer = namer
        self.sources: list[str] = []
        self.results: list[FunctionCoverage | str] = []
        self.generated: dict[str, list[ReportedMethod]] = {}
        #: How the methods of each file of ``generated`` are named (``"coverlet"``, ``"jvm"``).
        self.styles: dict[str, str] = {}
        #: The file each key of ``generated`` describes (see ``_entry``).
        self.entry_files: dict[str, str] = {}
        #: Report names of the entries searched among the scanned files and not found.
        self.unlocated: set[str] = set()
        #: Per Java file, the class names of each copy of the file read so far.
        self._java_copies: dict[str, list[set[str]]] = {}
        self.hits_by_file: dict[str, dict[int, int]] = {}
        self._locator: ReportFileLocator | None = None
        self._signatures: dict[Path, list[MethodSignature]] = {}

    def add_source(self, source: str) -> None:
        self.sources.append(source)
        self._locator = None

    def add_class(self, cls: ET.Element) -> None:
        if self._locator is None:
            self._report_roots = [_report_source_root(source, self.xml_dir) for source in self.sources]
            self._roots = self.scanned_roots + self._report_roots
            self._locator = ReportFileLocator(self.sources, self.scanned_roots, self.base, self.entries)
        raw = cls.get("filename", "<unknown>")
        located = _report_file(raw, self.language, self._locator, self._report_roots, self.xml_dir)
        filename = self.namer.name(located) if located is not None else raw
        adapter = detect_language_adapter(raw, self.language)
        if located is None and adapter is not None and adapter.locates_report_files:
            self.unlocated.add(raw)
        reported = _reported_methods(cls, adapter)
        if reported and located is not None and adapter is not None:
            reported = [
                self._with_source_parameters(method, located, adapter) for method in reported
            ]
        entry = filename
        if reported is not None:
            # Merged per file at the end: generated members live in their own classes.
            entry = self._entry(filename, cls.get("name", ""), adapter.report_method_names)
            if entry not in self.generated:
                self.generated[entry] = []
                self.styles[entry] = adapter.report_method_names
                self.entry_files[entry] = filename
                self.results.append(entry)
            self.generated[entry].extend(reported)
        else:
            self.results.extend(
                _class_coverage(cls, filename, self.xml_dir, self._roots, self.language, located)
            )
        # Per copy of a Java file: each copy's lines count apart in the file's lines.
        file_hits = self.hits_by_file.setdefault(entry, {})
        for number, hits in _line_hits_from_element(cls).items():
            file_hits[number] = max(hits, file_hits.get(number, 0))

    def _entry(self, filename: str, class_name: str, style: str) -> str:
        """The key of ``generated`` a class's methods are merged under.

        A Java class is never merged with a class of the same name: in a Cobertura
        report converted from a multi-module build (cover2cover), two modules' copies
        of ``com.acme.AppConfig`` share the ``filename`` ``com/acme/AppConfig.java``.
        Each repeat opens a new copy of the file, which the next classes of that file
        (its nested and anonymous classes) join, until one of their names repeats in it.
        The first copy is keyed by the filename itself, the others by the filename and
        their rank, joined by a NUL that no path holds.
        """
        if style != "jvm":
            return filename
        copies = self._java_copies.setdefault(filename, [set()])
        if class_name in copies[-1]:
            copies.append(set())
        copies[-1].add(class_name)
        rank = len(copies) - 1
        return filename if rank == 0 else f"{filename}\0{rank}"

    def _with_source_parameters(
        self, method: ReportedMethod, located: Path, adapter: LanguageAdapter
    ) -> ReportedMethod:
        """A state machine's method with the parameters of its source method.

        ``MoveNext()`` has none: they are read in the source, on the only method of that
        name whose lines hold the machine's first line.
        """
        if not method.machine or method.first_line is None:
            return method
        if located not in self._signatures:
            try:
                source = located.read_text(encoding="utf-8", errors="replace")
            except OSError:
                source = ""
            self._signatures[located] = adapter.method_signatures(source) if source else []
        found = [
            signature
            for signature in self._signatures[located]
            if signature.name == method.name and signature.start <= method.first_line <= signature.end
        ]
        if len(found) != 1:
            return method
        return replace(
            method,
            parameters=found[0].parameters,
            detailed_parameters=(found[0].written,),
        )


def _reported_methods(
    cls: ET.Element, adapter: LanguageAdapter | None
) -> list[ReportedMethod] | None:
    """The methods of a class with their source methods, for the languages whose
    compiler names them (``report_method_names``: coverlet for C#, the JVM for Java);
    ``None`` for the other languages or a class without per-method rates."""
    style = adapter.report_method_names if adapter is not None else None
    if style is None:
        return None
    methods_el = cls.find("methods")
    methods = methods_el.findall("method") if methods_el is not None else []
    if not methods and not _line_hits_from_element(cls):
        # An empty class (a lambda's state machine coverlet lists without any method or
        # line) adds nothing: it must not repeat the file's functions with 0 lines.
        return []
    if not methods or any(method.get("line-rate") is None for method in methods):
        return None
    reported: list[ReportedMethod] = []
    for method in methods:
        line_rate, covered, total = _method_coverage(method)
        common = {
            "first_line": _method_line(method),
            "line_rate": line_rate,
            "covered": covered,
            "total": total,
            "line_hits": _line_hits_from_element(method),
        }
        if style == "jvm":
            name, is_generated = java_source_method(method.get("name", "<unknown>"))
            descriptor = method.get("signature")
            reported.append(
                ReportedMethod(
                    owner=java_class_name(cls.get("name", "<unknown>")),
                    name=name,
                    parameters=java_parameters(descriptor),
                    detailed_parameters=(java_parameters(descriptor, qualified=True),),
                    generated=is_generated,
                    **common,
                )
            )
            continue
        owner, name, is_generated = csharp_source_method(
            cls.get("name", ""), method.get("name", "<unknown>")
        )
        reported.append(
            ReportedMethod(
                owner=owner,
                name=name,
                parameters=csharp_parameters(method.get("signature")),
                detailed_parameters=csharp_detailed_parameters(method.get("signature")),
                generated=is_generated,
                qualified_owner=csharp_qualified_owner(cls.get("name", "")),
                machine=csharp_state_machine(cls.get("name", "")) if is_generated else "",
                **common,
            )
        )
    return reported


def _report_source_root(source: str, xml_dir: Path) -> Path:
    """A report ``<source>`` as a directory, relative ones read from the report's folder."""
    candidate = Path(source).expanduser()
    return candidate if candidate.is_absolute() else (xml_dir / candidate).resolve()


def _report_file(
    filename: str,
    language: str,
    locator: ReportFileLocator,
    report_roots: list[Path],
    xml_dir: Path,
) -> Path | None:
    """The scanned file a report entry describes, for languages whose tools run in
    containers; ``None`` for the other languages and for unmatched entries.

    A path that exists as written, or below a report ``<source>`` or the report's
    folder, is not a container path: it is used as is. An entry that names a file below
    several ``<source>``s is given to none of them. Otherwise the entry is matched by its
    path among the scanned files (see ``ReportFileLocator``).
    """
    adapter = detect_language_adapter(filename, language)
    if adapter is None or not adapter.locates_report_files:
        return None
    written = Path(filename.replace("\\", "/")).expanduser()
    if written.is_absolute():
        if written.is_file():
            return written
    else:
        found = {
            (root / written).resolve() for root in report_roots if (root / written).is_file()
        }
        if found:
            return found.pop() if len(found) == 1 else None
        if (xml_dir / written).is_file():
            return (xml_dir / written).resolve()
    return locator.locate(filename)
