"""Names of compiler-generated methods and overloads (spec #147: AC-10, decision D-1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from better_cov.cli import main
from better_cov.parsers.method_names import (
    CSHARP_CONSTRUCTORS,
    JAVA_CONSTRUCTORS,
    ReportedMethod,
    csharp_detailed_parameters,
    csharp_parameters,
    csharp_source_method,
    java_parameters,
    java_source_method,
    merge_methods,
)


@pytest.mark.parametrize(
    ("class_name", "method", "expected"),
    [
        ("Acme.Pricing/<ComputeAsync>d__2", "MoveNext", ("Pricing", "ComputeAsync", True)),
        ("Acme.Batch/<<RunAsync>b__5_0>d", "MoveNext", ("Batch", "RunAsync", True)),
        ("Acme.Batch", "<Run>g__Priced|4_1", ("Batch", "Run", True)),
        ("Acme.Batch/<>c__DisplayClass1_0", "<Run>b__0", ("Batch", "Run", True)),
        ("Acme.Batch", ".ctor", ("Batch", ".ctor", False)),
        ("Acme.Outer/Inner", "Compute", ("Outer.Inner", "Compute", False)),
        ("Acme.A/Item/<>c", "<Run>b__0_0", ("A.Item", "Run", True)),
    ],
)
def test_coverlet_generated_members_name_their_source_method(class_name, method, expected) -> None:
    """A state machine, a lambda or a local function names the method it comes from."""
    assert csharp_source_method(class_name, method) == expected


@pytest.mark.parametrize(
    ("method", "expected"),
    [
        ("lambda$total$0", ("total", True)),
        ("lambda$new$1", ("<init>", True)),
        ("lambda$static$0", ("<clinit>", True)),
        ("compute", ("compute", False)),
    ],
)
def test_jacoco_lambdas_name_their_enclosing_method(method, expected) -> None:
    assert java_source_method(method) == expected


def test_signatures_give_simple_parameter_types() -> None:
    """Coverlet signatures and JVM descriptors both give readable simple types."""
    assert csharp_parameters("(System.Int32,System.String[],System.Collections.Generic.List`1<System.Int32>)") == (
        "int",
        "string[]",
        "List",
    )
    assert csharp_parameters("()") == ()
    assert java_parameters("(I[Ljava/lang/String;Lcom/acme/Outer$Inner;J)V") == (
        "int",
        "String[]",
        "Outer.Inner",
        "long",
    )


def _method(name: str, parameters: tuple[str, ...], line: int, generated: bool = False) -> ReportedMethod:
    return ReportedMethod("Pricing", name, parameters, generated, line, 1.0, 1, 1)


def test_lambda_of_an_overloaded_method_joins_the_overload_written_before_it() -> None:
    """With two ``total`` overloads, a lambda at line 25 counts in the one starting at
    line 20, not in the one at line 10."""
    functions = merge_methods(
        "Pricing.java",
        [
            _method("total", ("int",), 10),
            _method("total", ("int", "int"), 20),
            _method("total", (), 25, generated=True),
        ],
        qualified=True,
        constructors=JAVA_CONSTRUCTORS,
    )

    assert [(f.function, f.lines_total) for f in functions] == [
        ("Pricing.total(int)", 1),
        ("Pricing.total(int, int)", 2),
    ]


def test_same_method_name_in_two_csharp_classes_of_one_file_stays_two_functions() -> None:
    """``A.Run`` covered and ``B.Run`` not covered, in one C# file: two functions
    qualified by their class, each with its own coverage (0.3.0 gave two as well)."""
    def method(owner: str, covered: int) -> ReportedMethod:
        return ReportedMethod(owner, "Run", (), False, 1, float(covered), covered, 1)

    functions = merge_methods(
        "Jobs.cs",
        [method("A", 1), method("B", 0), ReportedMethod("A", "Stop", (), False, 9, 1.0, 1, 1)],
        qualified=False,
        constructors=CSHARP_CONSTRUCTORS,
    )

    assert [(f.function, f.lines_covered, f.lines_total) for f in functions] == [
        ("A.Run", 1, 1),
        ("B.Run", 0, 1),
        ("Stop", 1, 1),
    ]


def test_nested_classes_of_the_same_name_keep_their_methods_apart() -> None:
    """``A/Item.Run`` covered and ``B/Item.Run`` not covered, in one C# file: their
    owners are ``A.Item`` and ``B.Item``, so they stay two functions."""
    reported = [
        ReportedMethod(owner, name, (), generated, 1, float(hits), hits, 1)
        for class_name, hits in (("Acme.A/Item", 1), ("Acme.B/Item", 0))
        for owner, name, generated in [csharp_source_method(class_name, "Run")]
    ]

    functions = merge_methods(
        "Items.cs", reported, qualified=False, constructors=CSHARP_CONSTRUCTORS
    )

    assert [(f.function, f.lines_covered) for f in functions] == [
        ("A.Item.Run", 1),
        ("B.Item.Run", 0),
    ]


def test_relative_paths_use_the_project_dir(tmp_path, monkeypatch, capsys) -> None:
    """D-2: with ``PROJECT_DIR``, a located file is named relative to it, wherever the
    CLI runs."""
    project = tmp_path / "project"
    source = project / "src" / "Billing" / "Pricing.php"
    source.parent.mkdir(parents=True)
    source.write_text(
        "<?php\n\nnamespace App\\Billing;\n\nfinal class Pricing\n{\n"
        "    public function rate(): int\n    {\n        return 1;\n    }\n}\n",
        encoding="utf-8",
    )
    (project / "coverage.xml").write_text(
        "<coverage><sources><source>/work/src</source></sources><packages><package><classes>"
        '<class name="App\\Billing\\Pricing" filename="Billing/Pricing.php">'
        '<methods><method name="rate" line-rate="1"><lines><line number="9" hits="1"/>'
        '</lines></method></methods><lines><line number="9" hits="1"/></lines></class>'
        "</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    assert main([str(project), "--language", "php", "--output", "out.json"]) == 0

    data = json.loads((elsewhere / "out.json").read_text(encoding="utf-8"))
    assert {item["file"] for item in data["functions"]} == {"src/Billing/Pricing.php"}
    assert Path(data["files"][0]["file"]).as_posix() == "src/Billing/Pricing.php"


def test_constructors_and_static_initializers_get_readable_names() -> None:
    """No raw ``<init>``, ``<clinit>``, ``.ctor`` or ``.cctor``: ``Cart.Cart`` for a
    unique constructor in both languages, ``Cart.static`` for a static initializer."""
    def method(name: str, parameters: tuple[str, ...] = ()) -> ReportedMethod:
        return ReportedMethod("Cart", name, parameters, False, 1, 1.0, 1, 1)

    java = merge_methods(
        "Cart.java", [method("<init>"), method("<clinit>")], qualified=True,
        constructors=JAVA_CONSTRUCTORS,
    )
    csharp = merge_methods(
        "Cart.cs", [method(".ctor", ("int",)), method(".cctor"), method("Total")], qualified=False,
        constructors=CSHARP_CONSTRUCTORS,
    )

    assert [f.function for f in java] == ["Cart.Cart", "Cart.static"]
    assert [f.function for f in csharp] == ["Cart.Cart", "Cart.static", "Total"]


@pytest.mark.parametrize(
    ("report", "sources", "language"),
    [
        ("real_java/coverage/jacoco.xml", "real_java/src/main/java", "java"),
        ("real_csharp/coverage/coverage.cobertura.xml", "real_csharp/src", "csharp"),
    ],
)
def test_no_raw_constructor_name_reaches_the_json(report, sources, language, tmp_path, monkeypatch, capsys) -> None:
    projects = Path(__file__).parent / "fixtures" / "projects"
    monkeypatch.chdir(tmp_path)
    assert main(
        [
            "--coverage-xml", str(projects / report),
            "--source-dirs", str(projects / sources),
            "--language", language,
            "--output", "out.json",
        ]
    ) == 0
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    names = [item["function"] for item in data["functions"]] + [
        name for item in data["files"] for name in item["uncovered_functions"]
    ]
    raw = [name for name in names if any(token in name for token in ("<init>", "<clinit>", ".ctor", ".cctor"))]
    assert raw == []


def test_empty_coverlet_classes_add_no_function(tmp_path, monkeypatch, capsys) -> None:
    """Coverlet lists some lambda state machines (``<>c/<<MapTodos>b__0_2>d``) as classes
    without any method or line: they add no function, and ``MapTodos`` appears once."""
    source = tmp_path / "src" / "Todos" / "TodoApi.cs"
    source.parent.mkdir(parents=True)
    source.write_text(
        "namespace TodoApi;\n\npublic static class TodoApi\n{\n"
        "    public static int MapTodos(int group)\n    {\n        return group;\n    }\n}\n",
        encoding="utf-8",
    )
    empty = "".join(
        f'<class name="TodoApi.TodoApi/&lt;&gt;c/&lt;&lt;MapTodos&gt;b__0_{index}&gt;d" '
        'filename="Todos/TodoApi.cs" line-rate="1"><methods /><lines /></class>'
        for index in (2, 4)
    )
    (tmp_path / "coverage.cobertura.xml").write_text(
        "<coverage><sources><source>/work/src/</source></sources><packages><package><classes>"
        '<class name="TodoApi.TodoApi" filename="Todos/TodoApi.cs" line-rate="1"><methods>'
        '<method name="MapTodos" signature="(System.Int32)" line-rate="1"><lines>'
        '<line number="6" hits="1"/><line number="7" hits="1"/></lines></method></methods>'
        '<lines><line number="6" hits="1"/><line number="7" hits="1"/></lines></class>'
        f"{empty}</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    assert main(
        [
            "--coverage-xml", "coverage.cobertura.xml",
            "--source-dirs", "src",
            "--language", "csharp",
            "--output", "out.json",
        ]
    ) == 0

    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert [(item["function"], item["lines_total"]) for item in data["functions"]] == [("MapTodos", 2)]


def test_a_line_shared_by_two_lambdas_counts_once_when_the_method_has_no_line() -> None:
    """``Run`` lists no line, its two lambdas share line 5, hit by one of them: the
    line is covered once, not counted twice (100 %, not 50 %)."""
    def lambda_(hits: int) -> ReportedMethod:
        return ReportedMethod("Batch", "Run", (), True, 5, float(hits), hits, 1, {5: hits})

    functions = merge_methods(
        "Batch.cs",
        [ReportedMethod("Batch", "Run", (), False, 1, 0.0, 0, 0), lambda_(1), lambda_(0)],
        qualified=False,
        constructors=CSHARP_CONSTRUCTORS,
    )

    assert [(f.function, f.line_rate, f.lines_covered, f.lines_total) for f in functions] == [
        ("Run", 1.0, 1, 1),
    ]


def test_lines_of_a_part_without_line_hits_still_add_up() -> None:
    """A part reported with counters only (no per-line hits) keeps adding its counts."""
    functions = merge_methods(
        "Batch.cs",
        [
            ReportedMethod("Batch", "Run", (), False, 1, 0.5, 1, 2),
            ReportedMethod("Batch", "Run", (), True, 5, 1.0, 1, 1, {5: 1}),
        ],
        qualified=False,
        constructors=CSHARP_CONSTRUCTORS,
    )

    assert [(f.lines_covered, f.lines_total) for f in functions] == [(2, 3)]


def _csharp(name: str, signature: str, covered: int, line: int) -> ReportedMethod:
    return ReportedMethod(
        "Box", name, csharp_parameters(signature), False, line, float(covered), covered, 1,
        detailed_parameters=csharp_detailed_parameters(signature),
    )


def _java(name: str, descriptor: str, covered: int, line: int) -> ReportedMethod:
    return ReportedMethod(
        "Box", name, java_parameters(descriptor), False, line, float(covered), covered, 1,
        detailed_parameters=(java_parameters(descriptor, qualified=True),),
    )


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (
            "(System.Collections.Generic.List`1<System.Int32>)",
            "(System.Collections.Generic.List`1<System.String>)",
            ["Box.F(List<int>)", "Box.F(List<string>)"],
        ),
        ("(System.Int32)", "(System.Int32&)", ["Box.F(int)", "Box.F(ref int)"]),
        ("(Acme.A.Item)", "(Acme.B.Item)", ["Box.F(Acme.A.Item)", "Box.F(Acme.B.Item)"]),
    ],
)
def test_csharp_overloads_with_the_same_simple_types_stay_two_functions(first, second, expected) -> None:
    """AC-10: ``F(List<int>)`` covered and ``F(List<string>)`` not covered are two
    functions, named with the fuller types that tell them apart."""
    functions = merge_methods(
        "Box.cs",
        [_csharp("F", first, 1, 1), _csharp("F", second, 0, 5)],
        qualified=False,
        constructors=CSHARP_CONSTRUCTORS,
    )

    assert [(f.function, f.lines_covered) for f in functions] == list(zip(expected, (1, 0)))


def test_java_overloads_of_two_classes_with_one_simple_name_stay_two_functions() -> None:
    """AC-10: ``f(java.util.Date)`` and ``f(java.sql.Date)`` keep their package."""
    functions = merge_methods(
        "Box.java",
        [_java("f", "(Ljava/util/Date;)V", 1, 1), _java("f", "(Ljava/sql/Date;)V", 0, 5)],
        qualified=True,
        constructors=JAVA_CONSTRUCTORS,
    )

    assert [(f.function, f.lines_covered) for f in functions] == [
        ("Box.f(java.util.Date)", 1),
        ("Box.f(java.sql.Date)", 0),
    ]


def test_overloads_keep_simple_types_when_they_are_enough() -> None:
    """Fuller types are used only when the simple ones clash."""
    functions = merge_methods(
        "Box.cs",
        [
            _csharp("F", "(System.Collections.Generic.List`1<System.Int32>)", 1, 1),
            _csharp("F", "(System.Int32)", 1, 5),
        ],
        qualified=False,
        constructors=CSHARP_CONSTRUCTORS,
    )

    assert [f.function for f in functions] == ["Box.F(List)", "Box.F(int)"]


@pytest.mark.parametrize("method", ["lambda$null$0", "lambda$0", "lambda$12"])
def test_jacoco_lambdas_without_enclosing_name_are_flagged(method) -> None:
    """javac 8 nested lambdas and ecj lambdas do not name their enclosing method."""
    assert java_source_method(method) == ("", True)


@pytest.mark.parametrize("method", ["lambda$null$0", "lambda$0"])
def test_jacoco_lambda_without_enclosing_name_joins_the_method_before_it(method) -> None:
    """AC-10: a ``lambda$null$0`` (javac 8) or ``lambda$0`` (ecj) at line 25 counts in
    ``total`` (line 20), not as a function of its own."""
    name, generated = java_source_method(method)
    functions = merge_methods(
        "Cart.java",
        [
            ReportedMethod("Cart", "add", (), False, 10, 1.0, 1, 1),
            ReportedMethod("Cart", "total", (), False, 20, 1.0, 1, 1),
            ReportedMethod("Cart", name, (), generated, 25, 0.0, 0, 1),
        ],
        qualified=True,
        constructors=JAVA_CONSTRUCTORS,
    )

    assert [(f.function, f.lines_total) for f in functions] == [
        ("Cart.add", 1),
        ("Cart.total", 2),
    ]
