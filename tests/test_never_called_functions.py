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


def _istanbul_report(tmp_path: Path) -> Path:
    """The shape Vitest's ``cobertura`` reporter writes for ``src/total.ts``."""
    return _write(
        tmp_path / "coverage" / "cobertura-coverage.xml",
        """<?xml version="1.0" ?>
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
            <line number="3" hits="0"/>
            <line number="4" hits="0"/>
          </lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
""",
    )


def _functions(tmp_path: Path) -> dict[str, tuple[float, int, int]]:
    _write(tmp_path / "src" / "total.ts", _TOTAL)
    functions = parse_coverage_xml(
        _istanbul_report(tmp_path), source_roots=[tmp_path / "src"], language="typescript"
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
