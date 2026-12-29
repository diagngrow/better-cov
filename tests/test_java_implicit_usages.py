"""Java classes used without an import (spec #147: AC-2).

A class counts for every file that uses it: through an import, but also from the same
package (no import needed), by its fully qualified name, or through an on-demand import
``import a.b.*``. A class of the same package that nobody uses stays at 0.
"""

from __future__ import annotations

from pathlib import Path

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.models import FunctionCoverage
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def _class(root: Path, package: str, name: str, body: str = "", imports: str = "") -> Path:
    directory = root.joinpath(*package.split("."))
    return _write(
        directory / f"{name}.java",
        f"package {package};\n\n{imports}public class {name} {{\n"
        f"    public int value() {{\n        return 1;\n    }}\n{body}}}\n",
    )


def _import_scores(root: Path, classes: list[Path]) -> dict[str, float]:
    """The raw ``import_count`` score of each class's ``value`` method, by class name."""
    result = compute_weighted_coverage(
        functions=[
            FunctionCoverage(str(path), f"{path.stem}.value", 1.0, 1, 1) for path in classes
        ],
        indicator_configs=[IndicatorConfig(ImportCountIndicator(language="java"))],
        source_dirs=[str(root)],
    )
    return {
        Path(score.file).stem: score.indicator_scores["import_count"] for score in result.functions
    }


def test_class_used_from_its_own_package_counts_without_import(tmp_path) -> None:
    """TEST-BCOV-16 — AC-2: ``Wallet`` and ``Bank`` use ``Money`` of their own package,
    which needs no import: ``Money`` is important."""
    money = _class(tmp_path, "com.acme.core", "Money")
    wallet = _class(tmp_path, "com.acme.core", "Wallet", "    private Money balance;\n")
    bank = _class(
        tmp_path, "com.acme.core", "Bank", "    Object open() {\n        return new Money();\n    }\n"
    )

    scores = _import_scores(tmp_path, [money, wallet, bank])

    assert scores["Money"] > 0


def test_fully_qualified_name_counts_without_import(tmp_path) -> None:
    """TEST-BCOV-17 — AC-2: ``new com.acme.core.Bank()`` written in another package,
    without import, counts for ``Bank``."""
    bank = _class(tmp_path, "com.acme.core", "Bank")
    teller = _class(
        tmp_path,
        "com.acme.app",
        "Teller",
        "    Object serve() {\n        return new com.acme.core.Bank();\n    }\n",
    )

    scores = _import_scores(tmp_path, [bank, teller])

    assert scores["Bank"] > 0


def test_on_demand_import_counts_only_the_classes_used(tmp_path) -> None:
    """TEST-BCOV-18 — AC-2: after ``import com.acme.core.*;``, ``Bank b;`` counts for
    ``Bank``; ``Other``, in the same package but never used, stays at 0."""
    bank = _class(tmp_path, "com.acme.core", "Bank")
    other = _class(tmp_path, "com.acme.core", "Other")
    teller = _class(
        tmp_path,
        "com.acme.app",
        "Teller",
        "    private Bank b;\n",
        imports="import com.acme.core.*;\n\n",
    )

    scores = _import_scores(tmp_path, [bank, other, teller])

    assert scores["Bank"] > 0
    assert scores["Other"] == 0


def test_static_import_still_counts(tmp_path) -> None:
    """TEST-BCOV-19 (non-régression) — AC-2: ``import static com.acme.core.Rates.rate;``
    counts for ``Rates``."""
    rates = _write(
        tmp_path / "com" / "acme" / "core" / "Rates.java",
        "package com.acme.core;\n\npublic final class Rates {\n"
        "    public static int rate() {\n        return 1;\n    }\n\n"
        "    public int value() {\n        return 1;\n    }\n}\n",
    )
    teller = _class(
        tmp_path,
        "com.acme.app",
        "Teller",
        "    int fee() {\n        return rate();\n    }\n",
        imports="import static com.acme.core.Rates.rate;\n\n",
    )

    scores = _import_scores(tmp_path, [rates, teller])

    assert scores["Rates"] > 0


def test_fully_qualified_name_in_a_static_call_counts(tmp_path) -> None:
    """AC-2: ``com.acme.core.Rates.rate()`` written without import counts for ``Rates``."""
    rates = _class(tmp_path, "com.acme.core", "Rates")
    teller = _class(
        tmp_path,
        "com.acme.app",
        "Teller",
        "    int serve() {\n        return com.acme.core.Rates.rate();\n    }\n",
    )

    scores = _import_scores(tmp_path, [rates, teller])

    assert scores["Rates"] > 0


def test_fully_qualified_name_in_a_field_access_counts(tmp_path) -> None:
    """AC-2: ``com.acme.core.Limits.MAX`` written without import counts for ``Limits``."""
    limits = _class(tmp_path, "com.acme.core", "Limits")
    teller = _class(
        tmp_path,
        "com.acme.app",
        "Teller",
        "    int serve() {\n        return com.acme.core.Limits.MAX;\n    }\n",
    )

    scores = _import_scores(tmp_path, [limits, teller])

    assert scores["Limits"] > 0


def test_a_variable_chain_counts_no_class(tmp_path) -> None:
    """``order.lines.size()`` names no class: ``Lines`` of the same package stays at 0."""
    lines = _class(tmp_path, "com.acme.core", "Lines")
    teller = _class(
        tmp_path,
        "com.acme.app",
        "Teller",
        "    Object order;\n    int serve() {\n        return order.lines.size();\n    }\n",
    )

    scores = _import_scores(tmp_path, [lines, teller])

    assert scores["Lines"] == 0


def test_a_static_call_inside_a_field_access_still_counts(tmp_path) -> None:
    """``com.acme.core.Rates.rate().scale``: the call sits inside a field access."""
    rates = _class(tmp_path, "com.acme.core", "Rates")
    teller = _class(
        tmp_path,
        "com.acme.app",
        "Teller",
        "    Object serve() {\n        return com.acme.core.Rates.rate().scale;\n    }\n",
    )

    scores = _import_scores(tmp_path, [rates, teller])

    assert scores["Rates"] > 0


def test_class_of_the_default_package_counts_without_import(tmp_path) -> None:
    """AC-2: in the default package (no ``package`` line), ``Teller`` uses ``Bank`` of the
    same directory without an import: ``Bank`` counts, ``Other`` stays at 0."""
    bank = _write(
        tmp_path / "Bank.java",
        "public class Bank {\n    public int value() {\n        return 1;\n    }\n}\n",
    )
    other = _write(
        tmp_path / "Other.java",
        "public class Other {\n    public int value() {\n        return 1;\n    }\n}\n",
    )
    teller = _write(
        tmp_path / "Teller.java",
        "public class Teller {\n    private Bank bank;\n\n"
        "    public int value() {\n        return 1;\n    }\n}\n",
    )

    scores = _import_scores(tmp_path, [bank, other, teller])

    assert scores["Bank"] > 0
    assert scores["Other"] == 0


def test_bare_name_does_not_resolve_to_a_class_of_a_named_package(tmp_path) -> None:
    """AC-2: a default-package ``Teller`` naming ``Bank`` does not count for
    ``com.acme.core.Bank``, which it cannot see without an import."""
    bank = _class(tmp_path, "com.acme.core", "Bank")
    teller = _write(
        tmp_path / "Teller.java",
        "public class Teller {\n    private Bank bank;\n\n"
        "    public int value() {\n        return 1;\n    }\n}\n",
    )

    scores = _import_scores(tmp_path, [bank, teller])

    assert scores["Bank"] == 0


def _modules(source: str) -> list[str]:
    from better_cov.languages.java import JavaLanguageAdapter

    return [reference.module for reference in JavaLanguageAdapter().extract_imports(source, ".java")]


def test_class_used_only_through_a_method_reference_counts(tmp_path) -> None:
    """``list.forEach(Helper::run)``: ``Helper`` of the same package is used, without
    import and without any other mention."""
    helper = _class(tmp_path, "com.acme.app", "Helper", "    public static void run(Object o) {}\n")
    job = _class(
        tmp_path,
        "com.acme.app",
        "Job",
        "    void all(java.util.List<Object> list) {\n        list.forEach(Helper::run);\n    }\n",
    )

    scores = _import_scores(tmp_path, [helper, job])

    assert scores["Helper"] > 0


def test_method_references_give_their_class() -> None:
    """A simple class, a qualified class, a nested class; ``this::``, ``super::`` and a
    variable give none."""
    modules = _modules(
        "package com.acme.app;\n"
        "class Job {\n"
        "    void all(java.util.List<Object> list) {\n"
        "        list.forEach(Helper::run);\n"
        "        list.forEach(com.acme.util.Util::go);\n"
        "        list.forEach(Outer.Inner::m);\n"
        "        list.forEach(this::m);\n"
        "        list.forEach(super::m);\n"
        "        list.forEach(list::add);\n"
        "    }\n"
        "}\n"
    )

    assert "com.acme.app.Helper" in modules
    assert "com.acme.util.Util" in modules
    assert "com.acme.app.Outer" in modules
    assert not any(module.endswith(("app.list", "app.this", "app.super")) for module in modules)


def test_chain_on_a_variable_is_not_a_qualified_class() -> None:
    """``config.Defaults.load()`` on a field ``config`` (declared after its use) or a
    parameter names no class ``config.Defaults``; on a package, it does."""
    modules = _modules(
        "package com.acme.app;\n"
        "class Job {\n"
        "    void run(Settings settings) {\n"
        "        config.Defaults.load();\n"
        "        settings.Values.read();\n"
        "        list.forEach(config.Defaults::load);\n"
        "        com.acme.core.Rates.rate();\n"
        "    }\n"
        "    private Config config;\n"
        "}\n"
    )

    assert "config.Defaults" not in modules
    assert "settings.Values" not in modules
    assert "com.acme.core.Rates" in modules


def test_chain_on_a_variable_does_not_count_for_an_unrelated_file(tmp_path) -> None:
    """End to end: ``config.Defaults.load()`` on a field does not make an unrelated
    ``…/config/Defaults.java`` important."""
    defaults = _class(tmp_path, "com.other.config", "Defaults")
    job = _class(
        tmp_path,
        "com.acme.app",
        "Job",
        "    private Object config;\n    void run() {\n        config.Defaults.load();\n    }\n",
    )

    scores = _import_scores(tmp_path, [defaults, job])

    assert scores["Defaults"] == 0


def test_chain_on_a_pattern_variable_is_not_a_qualified_class() -> None:
    """Variables declared by ``instanceof`` and ``switch`` patterns (type and record
    patterns) are variables too: ``config.Defaults``, ``s.Values`` and ``a.X`` name no
    class."""
    modules = _modules(
        "package com.acme.app;\n"
        "class Job {\n"
        "    Object run(Object o) {\n"
        "        if (o instanceof Config config) config.Defaults.load();\n"
        "        return switch (o) {\n"
        "            case Settings s -> s.Values.read();\n"
        "            case Pair(Foo a, var b) -> a.X.y();\n"
        "            default -> com.acme.core.Rates.rate();\n"
        "        };\n"
        "    }\n"
        "}\n"
    )

    assert "config.Defaults" not in modules
    assert "s.Values" not in modules
    assert "a.X" not in modules
    assert "com.acme.core.Rates" in modules


def test_chain_on_an_inherited_field_does_not_count_for_an_unrelated_file(tmp_path) -> None:
    """Review: ``log.Level.info()`` on a field ``log`` inherited from a superclass (not
    declared in the file) does not make an unrelated ``com/other/log/Level.java``
    important: no class ``Level`` is declared in a package ``log``."""
    level = _class(tmp_path, "com.other.log", "Level")
    job = _class(
        tmp_path,
        "com.acme.app",
        "Job",
        "    void run() {\n        log.Level.info();\n    }\n",
    )

    scores = _import_scores(tmp_path, [level, job])

    assert scores["Level"] == 0


def test_a_real_fully_qualified_call_still_counts_beside_an_inherited_chain(tmp_path) -> None:
    """``com.acme.util.Helper.run()`` names the class of package ``com.acme.util``: it
    counts, while ``log.Level.info()`` on an inherited field does not."""
    helper = _class(tmp_path, "com.acme.util", "Helper")
    level = _class(tmp_path, "com.other.log", "Level")
    job = _class(
        tmp_path,
        "com.acme.app",
        "Job",
        "    void run() {\n        log.Level.info();\n        com.acme.util.Helper.run();\n    }\n",
    )

    scores = _import_scores(tmp_path, [helper, level, job])

    assert scores["Helper"] > 0
    assert scores["Level"] == 0


def test_the_package_of_a_candidate_is_read_past_comments_and_annotations(tmp_path) -> None:
    """The package check reads the declaration after a license comment, a BOM and a
    package annotation; a file without one is in the default package."""
    from better_cov.languages.java import _file_package

    annotated = _write(
        tmp_path / "A.java",
        "\ufeff/* License\n * package wrong.one;\n */\n// package wrong.two;\n"
        '@Deprecated @SuppressWarnings("x")\npackage com . acme.util ;\nclass A {}\n',
    )
    bare = _write(tmp_path / "B.java", "class B {}\n")

    assert _file_package(annotated) == "com.acme.util"
    assert _file_package(bare) == ""
    assert _file_package(tmp_path / "missing.java") is None


def test_a_type_brought_by_a_static_import_shadows_a_same_package_homonym() -> None:
    """``import static com.lib.Outer.Inner;`` brings the nested type ``Inner``: javac uses
    it, not ``com.app.Inner`` (JLS 6.4.1). No implicit reference to the package is made."""
    modules = _modules(
        "package com.app;\n"
        "import static com.lib.Outer.Inner;\n"
        "class Job {\n"
        "    private Inner inner;\n"
        "}\n"
    )

    assert "com.lib.Outer" in modules
    assert not any(module.startswith("com.app.Inner") for module in modules)


def test_a_static_import_does_not_make_a_same_package_homonym_important(tmp_path) -> None:
    """End to end: ``com/app/Inner.java`` stays at 0 when ``Job`` uses the ``Inner`` of a
    static import."""
    inner = _class(tmp_path, "com.app", "Inner")
    outer = _class(tmp_path, "com.lib", "Outer", "    public static class Inner {}\n")
    job = _class(
        tmp_path,
        "com.app",
        "Job",
        "    private Inner inner;\n",
        imports="import static com.lib.Outer.Inner;\n\n",
    )

    scores = _import_scores(tmp_path, [inner, outer, job])

    assert scores["Inner"] == 0
    assert scores["Outer"] > 0


def test_fully_qualified_annotations_give_their_class() -> None:
    """``@com.acme.Ann`` and ``@com.acme.Tag(1)`` name their class; ``@Outer.Ann`` names the
    file of ``Outer``."""
    modules = _modules(
        "package com.app;\n"
        "@com.acme.Ann\n"
        "class Job {\n"
        "    @com.acme.Tag(1)\n"
        "    void run() {}\n"
        "    @Outer.Ann\n"
        "    void go() {}\n"
        "}\n"
    )

    assert "com.acme.Ann" in modules
    assert "com.acme.Tag" in modules
    assert "com.app.Outer" in modules


def test_a_fully_qualified_annotation_counts(tmp_path) -> None:
    """End to end: ``@com.acme.core.Audited`` makes the file of ``Audited`` important (it
    declares a method here so that it has a score to read)."""
    audited = _class(tmp_path, "com.acme.core", "Audited")
    job = _class(tmp_path, "com.acme.app", "Job", "    @com.acme.core.Audited\n    void run() {}\n")

    scores = _import_scores(tmp_path, [audited, job])

    assert scores["Audited"] > 0


def test_the_package_is_read_after_many_annotations_each_followed_by_a_blank_line(
    tmp_path,
) -> None:
    """Forty annotations, each followed by a blank line, before the package or the
    first class. The regex reads the whitespace after an annotation one way only: with
    two ``\\s*`` around the optional arguments it backtracked exponentially, and this
    file would not have been read in any reasonable time."""
    from better_cov.languages.java import _file_package

    annotations = "".join(f"@A{n}\n\n" for n in range(40))
    bare = _write(tmp_path / "A.java", annotations + "class A {}\n")
    declared = _write(tmp_path / "B.java", annotations + "package com.acme;\nclass B {}\n")

    assert _file_package(bare) == ""
    assert _file_package(declared) == "com.acme"
