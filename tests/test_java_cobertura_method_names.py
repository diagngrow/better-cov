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
