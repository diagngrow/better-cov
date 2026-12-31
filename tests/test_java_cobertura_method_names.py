"""A Java Cobertura report (cover2cover, for example) names its methods as JaCoCo
does: no raw ``<init>``, ``<clinit>`` or ``lambda$…`` in the results (spec #147: AC-10).

Constructors are named after their class, static initializers ``Class.static``, and a
lambda's lines are merged into the source method it is written in.
"""

from __future__ import annotations

from pathlib import Path

from better_cov.parsers.cobertura import parse_coverage_report

_CART = """package com.acme;

import java.util.List;

public class Cart {
    static int created = 0;

    private final List<Integer> prices;

    public Cart(List<Integer> prices) {
        this.prices = prices;
    }

    public int total() {
        return prices.stream().mapToInt(p -> p * 2).sum();
    }
}
"""

#: ``(name, descriptor, lines, hits)`` of each method of the report.
_METHODS = [
    ("<clinit>", "()V", (6, 6), 1),
    ("<init>", "(Ljava/util/List;)V", (10, 12), 1),
    ("total", "()I", (14, 15), 1),
    ("lambda$total$0", "(Ljava/lang/Integer;)I", (15, 15), 0),
]


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _method(name: str, descriptor: str, lines: tuple[int, int], hits: int) -> str:
    line_xml = "".join(
        f'<line number="{n}" hits="{hits}"/>' for n in range(lines[0], lines[1] + 1)
    )
    escaped = name.replace("<", "&lt;").replace(">", "&gt;")
    return (
        f'<method name="{escaped}" signature="{descriptor}" line-rate="{hits}">'
        f"<lines>{line_xml}</lines></method>"
    )


def _report(tmp_path: Path) -> Path:
    methods = "".join(_method(*method) for method in _METHODS)
    lines = "".join(
        f'<line number="{n}" hits="{hits}"/>'
        for _, _, (first, last), hits in _METHODS
        for n in range(first, last + 1)
    )
    return _write(
        tmp_path / "coverage.xml",
        f"<coverage><sources><source>{tmp_path / 'src'}</source></sources><packages>"
        '<package name="com.acme"><classes>'
        f'<class name="com.acme.Cart" filename="com/acme/Cart.java" line-rate="1">'
        f"<methods>{methods}</methods><lines>{lines}</lines></class>"
        "</classes></package></packages></coverage>",
    )


def test_a_java_cobertura_report_names_its_methods_as_jacoco(tmp_path, monkeypatch) -> None:
    _write(tmp_path / "src" / "com" / "acme" / "Cart.java", _CART)
    monkeypatch.chdir(tmp_path)

    report = parse_coverage_report(_report(tmp_path), [tmp_path / "src"], language="java")

    names = [function.function for function in report.functions]
    assert names == ["Cart.static", "Cart.Cart", "Cart.total"]
    assert not any(
        raw in name for name in names for raw in ("<init>", "<clinit>", "lambda$")
    )
    total = next(f for f in report.functions if f.function == "Cart.total")
    # The lambda's line merges into ``total``: one function, never counted twice.
    assert (total.lines_covered, total.lines_total) == (2, 2)


def _app_config_class(port_hits: int, anonymous_hits: int) -> str:
    """One module's ``com.acme.AppConfig`` with its anonymous class, as cover2cover
    writes it."""
    return (
        '<class name="com.acme.AppConfig" filename="com/acme/AppConfig.java" line-rate="0">'
        f"<methods>{_method('port', '()I', (2, 2), port_hits)}</methods>"
        f'<lines><line number="2" hits="{port_hits}"/></lines></class>'
        '<class name="com.acme.AppConfig$1" filename="com/acme/AppConfig.java" line-rate="0">'
        f"<methods>{_method('run', '()V', (4, 4), anonymous_hits)}</methods>"
        f'<lines><line number="4" hits="{anonymous_hits}"/></lines></class>'
    )


def test_homonymous_classes_of_two_modules_stay_apart(tmp_path, monkeypatch) -> None:
    """A Cobertura report converted from a multi-module build lists each module's
    ``com.acme.AppConfig`` under the same ``filename``: the uncovered copy is kept,
    never merged into the covered one, in the functions as in the file's lines."""
    monkeypatch.chdir(tmp_path)
    report_path = _write(
        tmp_path / "coverage.xml",
        "<coverage><sources>"
        f"<source>{tmp_path / 'a' / 'src'}</source><source>{tmp_path / 'b' / 'src'}</source>"
        "</sources><packages>"
        f'<package name="com.acme"><classes>{_app_config_class(1, 1)}</classes></package>'
        f'<package name="com.acme"><classes>{_app_config_class(0, 0)}</classes></package>'
        "</packages></coverage>",
    )

    report = parse_coverage_report(report_path, [tmp_path], language="java")

    found = sorted(
        (f.file, f.function, f.lines_covered, f.lines_total) for f in report.functions
    )
    assert found == [
        ("com/acme/AppConfig.java", "AppConfig.1.run", 0, 1),
        ("com/acme/AppConfig.java", "AppConfig.1.run", 1, 1),
        ("com/acme/AppConfig.java", "AppConfig.port", 0, 1),
        ("com/acme/AppConfig.java", "AppConfig.port", 1, 1),
    ]
    assert report.file_lines["com/acme/AppConfig.java"] == (2, 4)


def test_nested_classes_of_one_file_still_merge(tmp_path, monkeypatch) -> None:
    """Without a repeated class name, the classes of a file are one copy of it."""
    monkeypatch.chdir(tmp_path)
    report_path = _write(
        tmp_path / "coverage.xml",
        f"<coverage><sources><source>{tmp_path}</source></sources><packages>"
        f'<package name="com.acme"><classes>{_app_config_class(1, 0)}</classes></package>'
        "</packages></coverage>",
    )

    report = parse_coverage_report(report_path, [tmp_path], language="java")

    assert report.file_lines["com/acme/AppConfig.java"] == (1, 2)
    assert len({f.file for f in report.functions}) == 1
