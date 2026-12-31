"""Functions reported as never called (spec #147: AC-9).

Istanbul (Jest, Vitest) writes a hits-only ``<method>`` for every function, anonymous
callbacks included. A function that ran is never shown at 0 % because an anonymous
callback written on the same line never ran.
"""

from __future__ import annotations

from pathlib import Path

from better_cov.parsers.cobertura import parse_coverage_xml

_TOTAL = (
    "export const total = (items: number[]) => items.reduce((s, x) => s + x, 0)\n"
    "\n"
    "export function unused(value: number): number {\n"
    "  return value\n"
    "}\n"
)


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _istanbul_report(tmp_path: Path, unused_line_hits: int = 0) -> Path:
    """The shape Vitest's ``cobertura`` reporter writes for ``src/total.ts``."""
    return _write(
        tmp_path / "coverage" / "cobertura-coverage.xml",
        f"""<?xml version="1.0" ?>
<coverage lines-valid="3" lines-covered="1" line-rate="0.3333" version="0.1">
  <sources><source>src</source></sources>
  <packages>
    <package name="src" line-rate="0.3333">
      <classes>
        <class name="total.ts" filename="total.ts" line-rate="0.3333">
          <methods>
            <method name="total" hits="3" signature="()V">
              <lines><line number="1" hits="3"/></lines>
            </method>
            <method name="(anonymous_1)" hits="0" signature="()V">
              <lines><line number="1" hits="0"/></lines>
            </method>
            <method name="unused" hits="0" signature="()V">
              <lines><line number="3" hits="0"/></lines>
            </method>
          </methods>
          <lines>
            <line number="1" hits="3"/>
            <line number="3" hits="{unused_line_hits}"/>
            <line number="4" hits="{unused_line_hits}"/>
          </lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
""",
    )


def _functions(tmp_path: Path, unused_line_hits: int = 0) -> dict[str, tuple[float, int, int]]:
    _write(tmp_path / "src" / "total.ts", _TOTAL)
    functions = parse_coverage_xml(
        _istanbul_report(tmp_path, unused_line_hits), source_roots=[tmp_path / "src"], language="typescript"
    )
    return {item.function: (item.line_rate, item.lines_covered, item.lines_total) for item in functions}


def test_called_function_is_covered_despite_an_uncalled_callback_on_its_line(tmp_path) -> None:
    """TEST-BCOV-05 — AC-9: ``total`` ran 3 times; the anonymous ``reduce`` callback
    written on the same line reported ``hits="0"`` does not put it at 0 %."""
    functions = _functions(tmp_path)

    assert functions["total"] == (1.0, 1, 1)


def test_named_function_never_called_stays_uncovered(tmp_path) -> None:
    """TEST-BCOV-06 (non-régression) — AC-9: a named function reported ``hits="0"``
    stays at 0 %, whatever its line hits."""
    functions = _functions(tmp_path)

    assert functions["unused"][0] == 0.0


def test_named_function_never_called_ignores_the_hits_of_its_lines(tmp_path) -> None:
    """Its ``hits="0"`` decides even when the report counts its lines as run."""
    functions = _functions(tmp_path, unused_line_hits=5)

    assert functions["unused"][0] == 0.0


_NAMELESS = (
    "export default function () {\n"
    "  return 1\n"
    "}\n"
    "\n"
    "export class Box {\n"
    "  handler = () => {\n"
    "    return 2\n"
    "  }\n"
    "}\n"
)


def _nameless_report(tmp_path: Path, extra_method: str = "") -> Path:
    """Vitest calls the default export and the class-field arrow ``(anonymous_N)``."""
    return _write(
        tmp_path / "coverage" / "cobertura-coverage.xml",
        f"""<?xml version="1.0" ?>
<coverage lines-valid="4" lines-covered="2" line-rate="0.5" version="0.1">
  <sources><source>src</source></sources>
  <packages>
    <package name="src" line-rate="0.5">
      <classes>
        <class name="a.ts" filename="a.ts" line-rate="0.5">
          <methods>
            <method name="(anonymous_0)" hits="0" signature="()V">
              <lines><line number="1" hits="0"/></lines>
            </method>
            <method name="(anonymous_1)" hits="0" signature="()V">
              <lines><line number="6" hits="0"/></lines>
            </method>{extra_method}
          </methods>
          <lines>
            <line number="1" hits="1"/>
            <line number="2" hits="0"/>
            <line number="6" hits="1"/>
            <line number="7" hits="0"/>
          </lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
""",
    )


def _nameless_functions(tmp_path: Path, extra_method: str = "") -> dict[str, tuple[float, int, int]]:
    _write(tmp_path / "src" / "a.ts", _NAMELESS)
    functions = parse_coverage_xml(
        _nameless_report(tmp_path, extra_method), source_roots=[tmp_path / "src"], language="typescript"
    )
    return {item.function: (item.line_rate, item.lines_covered, item.lines_total) for item in functions}


def test_function_istanbul_calls_anonymous_but_never_called_stays_uncovered(tmp_path) -> None:
    """AC-9 (revue) — the default export and a class-field arrow carry a name in
    better-cov but are ``(anonymous_N)`` for Istanbul: reported ``hits="0"``, they stay
    at 0 % even though their declaration line is hit."""
    functions = _nameless_functions(tmp_path)

    assert functions["default"][0] == 0.0
    assert functions["Box.handler"][0] == 0.0


def test_second_anonymous_method_on_a_line_is_a_callback(tmp_path) -> None:
    """AC-9 (revue) — Istanbul lists the outer function first: a later anonymous method
    on the same line is a callback and does not put the outer function at 0 %."""
    called_outer = _nameless_report(tmp_path).read_text(encoding="utf-8").replace(
        '<method name="(anonymous_1)" hits="0"', '<method name="(anonymous_1)" hits="4"'
    )
    callback = (
        '\n            <method name="(anonymous_2)" hits="0" signature="()V">'
        '\n              <lines><line number="6" hits="0"/></lines>'
        "\n            </method>"
    )
    report = called_outer.replace("</methods>", callback.lstrip("\n") + "\n          </methods>")
    _write(tmp_path / "src" / "a.ts", _NAMELESS)
    _write(tmp_path / "coverage" / "cobertura-coverage.xml", report)
    functions = {
        item.function: item.line_rate
        for item in parse_coverage_xml(
            tmp_path / "coverage" / "cobertura-coverage.xml",
            source_roots=[tmp_path / "src"],
            language="typescript",
        )
    }

    assert functions["Box.handler"] == 0.5
