"""Members of a report that share a name stay distinct functions."""

from __future__ import annotations

from pathlib import Path

from better_cov.languages.csharp import method_signatures
from better_cov.parsers.cobertura import parse_coverage_report


def _method(name: str, signature: str, line: int, hits: int) -> str:
    name = name.replace("<", "&lt;").replace(">", "&gt;")
    return (
        f'<method name="{name}" signature="{signature}" line-rate="{hits}" branch-rate="1">'
        f'<lines><line number="{line}" hits="{hits}"/></lines></method>'
    )


def _class(name: str, filename: str, *methods: str) -> str:
    name = name.replace("<", "&lt;").replace(">", "&gt;")
    return (
        f'<class name="{name}" filename="{filename}" line-rate="0">'
        f"<methods>{''.join(methods)}</methods><lines/></class>"
    )


def _functions(root: Path, language: str, *classes: str) -> dict[str, tuple[int, int]]:
    report = root / "coverage.xml"
    report.write_text(
        "<coverage><sources><source>.</source></sources><packages><package name='p'><classes>"
        + "".join(classes)
        + "</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    found = parse_coverage_report(report, source_roots=[root / "src"], language=language).functions
    assert len({f.function for f in found}) == len(found)
    return {f.function: (f.lines_covered, f.lines_total) for f in found}


_STORE = """namespace Acme;
public class Store
{
    public int GetAsync(int key)
    {
        return key;
    }
    public async Task<int> GetAsync(string key)
    {
        await Task.Yield();
        Run(() => 1);
        return 2;
    }
}
"""


def _store(root: Path, *extra: str) -> dict[str, tuple[int, int]]:
    (root / "src").mkdir()
    (root / "src" / "Store.cs").write_text(_STORE, encoding="utf-8")
    return _functions(
        root,
        "csharp",
        _class("Acme.Store", "src/Store.cs", _method("GetAsync", "(System.Int32)", 6, 1)),
        _class("Acme.Store/<GetAsync>d__1", "src/Store.cs", _method("MoveNext", "()", 10, 0)),
        *extra,
    )


def test_an_async_overload_is_not_merged_into_an_ordinary_one(tmp_path) -> None:
    assert _store(tmp_path) == {
        "Store.GetAsync(int)": (1, 1),
        "Store.GetAsync(string)": (0, 1),
    }


def test_the_lambda_of_an_async_overload_joins_it(tmp_path) -> None:
    lambda_class = _class("Acme.Store/<>c", "src/Store.cs", _method("<GetAsync>b__1_0", "()", 11, 0))

    assert _store(tmp_path, lambda_class) == {
        "Store.GetAsync(int)": (1, 1),
        "Store.GetAsync(string)": (0, 2),
    }


def test_a_java_method_named_after_its_class_is_not_its_constructor(tmp_path) -> None:
    (tmp_path / "src").mkdir()

    report = tmp_path / "coverage.xml"
    report.write_text(
        "<coverage><packages><package name='p'><classes>"
        + _class("Cart", "Cart.java", _method("<init>", "()V", 2, 1), _method("Cart", "()I", 4, 0))
        + "</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    found = parse_coverage_report(report, source_roots=[tmp_path / "src"], language="java").functions

    assert [(f.lines_covered, f.lines_total) for f in found] == [(1, 1), (0, 1)]


def test_a_tuple_parameter_keeps_its_written_type() -> None:
    found = method_signatures("class A { void Run((int, System.String) key, List<int> l) { } }")

    assert found[0].parameters == ("(int, System.String)", "List")
