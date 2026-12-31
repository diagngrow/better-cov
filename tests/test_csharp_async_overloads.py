"""``async`` overloads stay two functions (spec #147: AC-10, D-1).

Coverlet lists an ``async`` (or iterator) method only through its state machine, whose
``MoveNext()`` has no parameter: ``<GetAsync>d__1`` and ``<GetAsync>d__2`` are two
overloads, never merged; their parameters are read in the source.
"""

from __future__ import annotations

from pathlib import Path

from better_cov.parsers.cobertura import parse_coverage_xml
from better_cov.parsers.method_names import (
    CSHARP_CONSTRUCTORS,
    ReportedMethod,
    csharp_state_machine,
    merge_methods,
)

_SOURCE = """namespace Acme;

public class Store
{
    public async Task<int> GetAsync(int id)
    {
        await Task.Yield();
        return id;
    }

    public async Task<int> GetAsync(string key)
    {
        await Task.Yield();
        return key.Length;
    }
}
"""


def _machine(number: int, first: int, hits: int) -> str:
    lines = "".join(
        f'<line number="{line}" hits="{hits}" branch="False"/>' for line in range(first, first + 3)
    )
    rate = "1" if hits else "0"
    return f"""
        <class name="Acme.Store/&lt;GetAsync&gt;d__{number}" filename="Store.cs" line-rate="{rate}">
          <methods>
            <method name="MoveNext" signature="()" line-rate="{rate}">
              <lines>{lines}</lines>
            </method>
          </methods>
          <lines>{lines}</lines>
        </class>"""


def _parse(tmp_path: Path, source: str = _SOURCE) -> dict[str, tuple[float, int, int]]:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "Store.cs").write_text(source, encoding="utf-8")
    report = tmp_path / "coverage.cobertura.xml"
    report.write_text(
        f"""<?xml version="1.0" encoding="utf-8"?>
<coverage line-rate="0.5" version="1.9">
  <sources><source>{tmp_path / "src"}/</source></sources>
  <packages>
    <package name="Acme" line-rate="0.5">
      <classes>{_machine(1, 6, 1)}{_machine(2, 12, 0)}
      </classes>
    </package>
  </packages>
</coverage>
""",
        encoding="utf-8",
    )
    functions = parse_coverage_xml(report, source_roots=[tmp_path / "src"], language="csharp")
    return {item.function: (item.line_rate, item.lines_covered, item.lines_total) for item in functions}


def test_async_overloads_are_two_functions_named_by_their_parameters(tmp_path) -> None:
    """The called overload is covered, the other one stays at 0 %: never one
    ``GetAsync`` at 50 %."""
    functions = _parse(tmp_path)

    assert functions == {
        "Store.GetAsync(int)": (1.0, 3, 3),
        "Store.GetAsync(string)": (0.0, 0, 3),
    }


def test_an_overload_taking_a_tuple_is_named_by_the_tuple(tmp_path) -> None:
    source = _SOURCE.replace("string key", "(int, System.String) key")

    assert _parse(tmp_path, source) == {
        "Store.GetAsync(int)": (1.0, 3, 3),
        "Store.GetAsync((int, System.String))": (0.0, 0, 3),
    }


def _member(machine: str, first: int, covered: int) -> ReportedMethod:
    return ReportedMethod(
        owner="Store",
        name="GetAsync",
        parameters=(),
        generated=True,
        first_line=first,
        line_rate=covered / 3,
        covered=covered,
        total=3,
        machine=machine,
    )


def test_async_overloads_without_readable_source_stay_apart() -> None:
    """Without the source, the two machines are still two functions, numbered."""
    functions = merge_methods(
        "Store.cs",
        [_member("<GetAsync>d__1", 6, 3), _member("<GetAsync>d__2", 12, 0)],
        qualified=False,
        constructors=CSHARP_CONSTRUCTORS,
    )

    assert [(item.function, item.line_rate) for item in functions] == [
        ("GetAsync", 1.0),
        ("GetAsync#2", 0.0),
    ]


def test_lambda_of_an_async_overload_counts_in_that_overload() -> None:
    """A lambda's state machine (``<<GetAsync>b__2_0>d``) goes to the overload whose
    machine starts last before it."""
    lambda_member = ReportedMethod(
        owner="Store",
        name="GetAsync",
        parameters=(),
        generated=True,
        first_line=13,
        line_rate=0.0,
        covered=0,
        total=1,
        line_hits={13: 0},
    )
    functions = merge_methods(
        "Store.cs",
        [_member("<GetAsync>d__1", 6, 3), _member("<GetAsync>d__2", 12, 0), lambda_member],
        qualified=False,
        constructors=CSHARP_CONSTRUCTORS,
    )

    assert {item.function: item.lines_total for item in functions} == {"GetAsync": 3, "GetAsync#2": 4}


def test_the_state_machine_of_a_generic_method_keeps_its_arity_suffix() -> None:
    """The compiler suffixes the machine of a generic method with its arity
    (``<GetAsync>d__1`1``): it is still the machine of that method."""
    assert csharp_state_machine("Acme.Store/<GetAsync>d__1`1") == "<GetAsync>d__1`1"
    assert csharp_state_machine("Acme.Store/<GetAsync>d__1") == "<GetAsync>d__1"
    assert csharp_state_machine("Acme.Store/<>c__DisplayClass1_0`1") == ""


_GENERIC_SOURCE = """namespace Acme;

public class Store
{
    public async Task<T> GetAsync<T>(int id)
    {
        await Task.Yield();
        return default;
    }

    public async Task<T> GetAsync<T>(string key)
    {
        await Task.Yield();
        return default;
    }
}
"""


def test_generic_async_overloads_are_two_functions(tmp_path) -> None:
    """Two generic ``async`` overloads stay apart, named by their parameters (AC-10)."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "Store.cs").write_text(_GENERIC_SOURCE, encoding="utf-8")
    classes = _machine(1, 6, 1).replace("d__1", "d__1`1") + _machine(2, 12, 0).replace("d__2", "d__2`1")
    report = tmp_path / "coverage.cobertura.xml"
    report.write_text(
        f"""<?xml version="1.0" encoding="utf-8"?>
<coverage line-rate="0.5" version="1.9">
  <sources><source>{tmp_path / "src"}/</source></sources>
  <packages>
    <package name="Acme" line-rate="0.5">
      <classes>{classes}
      </classes>
    </package>
  </packages>
</coverage>
""",
        encoding="utf-8",
    )

    functions = parse_coverage_xml(report, source_roots=[tmp_path / "src"], language="csharp")

    assert {item.function: item.line_rate for item in functions} == {
        "Store.GetAsync(int)": 1.0,
        "Store.GetAsync(string)": 0.0,
    }


_PARAMS_SOURCE = """namespace Acme;

public class Store
{
    public async Task GetAsync(int a)
    {
        await Task.Yield();
        return;
    }

    public async Task GetAsync(int a, params string[] rest)
    {
        await Task.Yield();
        return;
    }
}
"""


def test_async_overloads_differing_by_a_params_argument_are_named_by_it(tmp_path) -> None:
    """A ``params`` argument is a parameter of the signature: the two overloads are
    ``GetAsync(int)`` and ``GetAsync(int, string[])``, not ``GetAsync`` / ``GetAsync#2``."""
    functions = _parse(tmp_path, _PARAMS_SOURCE)

    assert functions == {
        "Store.GetAsync(int)": (1.0, 3, 3),
        "Store.GetAsync(int, string[])": (0.0, 0, 3),
    }


def test_params_argument_is_read_in_the_source_signatures() -> None:
    """``method_signatures`` keeps the ``params`` argument, with its type as written."""
    from better_cov.languages.csharp import method_signatures

    signatures = method_signatures(
        "class A { void M(params List<int>[] items) {} void N(ref int a, params object[] rest) {} }"
    )

    assert [(s.name, s.parameters, s.written) for s in signatures] == [
        ("M", ("List[]",), ("List<int>[]",)),
        ("N", ("int", "object[]"), ("ref int", "object[]")),
    ]
