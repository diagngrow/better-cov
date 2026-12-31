"""C# support: regressions found in the review of PR #9 (spec #147, AC-9).

Lowercase type names, ``global using`` directives scoped to their project, property
initializers that are not getters, and partial types split over several files.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages import get_language_adapters
from better_cov.models import FunctionCoverage
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage

_PROJECT = '<Project Sdk="Microsoft.NET.Sdk">\n</Project>\n'
_FLOOR = 0.1


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def _class(namespace: str, name: str, method: str, *, partial: bool = False) -> str:
    modifier = "partial " if partial else ""
    return (
        f"namespace {namespace};\n\npublic {modifier}class {name}\n{{\n"
        f"    public int {method}()\n    {{\n        return 1;\n    }}\n}}\n"
    )


def _importance(tmp_path: Path, functions: list[FunctionCoverage]) -> dict[str, float]:
    result = compute_weighted_coverage(
        functions=functions,
        indicator_configs=[IndicatorConfig(ImportCountIndicator(language="csharp"))],
        source_dirs=[str(tmp_path)],
    )
    return {score.function: score.importance for score in result.functions}


def test_lowercase_type_names_count_in_type_positions(tmp_path) -> None:
    """A type whose name starts with a lowercase letter still counts for its file
    when it is used where only a type can stand (``new pricing()``)."""
    pricing = _write(tmp_path / "Billing" / "pricing.cs", _class("Acme.Billing", "pricing", "Compute"))
    _write(
        tmp_path / "Shop" / "Invoice.cs",
        "namespace Acme.Billing;\n\npublic class Invoice\n{\n"
        "    public int Amount()\n    {\n        return new pricing().Compute();\n    }\n}\n",
    )

    importance = _importance(tmp_path, [FunctionCoverage(str(pricing), "Compute", 1.0, 1, 1)])

    assert importance["Compute"] == 1.0


def test_lowercase_variables_do_not_count_as_types(tmp_path) -> None:
    """Outside a type position, a lowercase name is a variable, not the homonymous type."""
    pricing = _write(tmp_path / "Billing" / "pricing.cs", _class("Acme.Billing", "pricing", "Compute"))
    other = _write(tmp_path / "Billing" / "Rate.cs", _class("Acme.Billing", "Rate", "Value"))
    _write(
        tmp_path / "Shop" / "Invoice.cs",
        "namespace Acme.Billing;\n\npublic class Invoice\n{\n"
        "    public int Amount(Rate rate)\n    {\n        var pricing = rate;\n"
        "        return pricing.Value();\n    }\n}\n",
    )

    importance = _importance(
        tmp_path,
        [
            FunctionCoverage(str(pricing), "Compute", 1.0, 1, 1),
            FunctionCoverage(str(other), "Value", 1.0, 1, 1),
        ],
    )

    assert importance == {"Compute": _FLOOR, "Value": 1.0}


def test_global_usings_apply_to_their_own_project_only(tmp_path) -> None:
    """``global using First;`` in project A does not change how project B, which declares
    ``global using Second;``, resolves ``Pricing``, whatever the scan order."""
    first = _write(tmp_path / "Lib1" / "Pricing.cs", _class("First", "Pricing", "FirstCompute"))
    second = _write(tmp_path / "Lib2" / "Pricing.cs", _class("Second", "Pricing", "SecondCompute"))
    _write(tmp_path / "Lib1" / "Lib1.csproj", _PROJECT)
    _write(tmp_path / "Lib2" / "Lib2.csproj", _PROJECT)
    _write(tmp_path / "A" / "A.csproj", _PROJECT)
    _write(tmp_path / "A" / "GlobalUsings.cs", "global using First;\n")
    _write(tmp_path / "B" / "B.csproj", _PROJECT)
    _write(tmp_path / "B" / "GlobalUsings.cs", "global using Second;\n")
    _write(
        tmp_path / "B" / "Checkout.cs",
        "namespace Shop;\n\npublic class Checkout\n{\n"
        "    public int Total()\n    {\n        return new Pricing().SecondCompute();\n    }\n}\n",
    )

    importance = _importance(
        tmp_path,
        [
            FunctionCoverage(str(first), "FirstCompute", 1.0, 1, 1),
            FunctionCoverage(str(second), "SecondCompute", 1.0, 1, 1),
        ],
    )

    assert importance == {"FirstCompute": _FLOOR, "SecondCompute": 1.0}


def test_global_usings_apply_to_every_file_of_their_project(tmp_path) -> None:
    """A ``global using`` declared in one file of a project serves its other files,
    including those of subdirectories."""
    pricing = _write(tmp_path / "Lib" / "Pricing.cs", _class("Acme.Billing", "Pricing", "Compute"))
    _write(tmp_path / "App" / "App.csproj", _PROJECT)
    _write(tmp_path / "App" / "GlobalUsings.cs", "global using Acme.Billing;\n")
    _write(
        tmp_path / "App" / "Orders" / "Checkout.cs",
        "namespace Shop;\n\npublic class Checkout\n{\n"
        "    public int Total()\n    {\n        return new Pricing().Compute();\n    }\n}\n",
    )

    importance = _importance(tmp_path, [FunctionCoverage(str(pricing), "Compute", 1.0, 1, 1)])

    assert importance["Compute"] == 1.0


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ("public int Price { get; } = 5;", []),
        ("public int Price => 5;", ["Pricing.get_Price"]),
        ("public int this[int i] => i;", ["Pricing.get_Item"]),
    ],
)
def test_property_initializers_are_not_getters(declaration, expected) -> None:
    """``{ get; } = 5`` initializes an auto-property: no getter range is emitted, unlike
    an expression-bodied property or indexer."""
    source = f"public class Pricing\n{{\n    {declaration}\n}}\n"

    ranges = get_language_adapters("csharp")[0].extract_function_ranges(source, ".cs")

    assert [function.name for function in ranges] == expected


def test_every_part_of_a_partial_type_counts(tmp_path) -> None:
    """A single use of a partial type counts once for each file declaring one of its
    parts, and a type declared in one file still counts once."""
    pricing = _write(
        tmp_path / "Billing" / "Pricing.cs",
        _class("Acme.Billing", "Pricing", "Compute", partial=True),
    )
    taxes = _write(
        tmp_path / "Billing" / "Pricing.Taxes.cs",
        _class("Acme.Billing", "Pricing", "Tax", partial=True),
    )
    discount = _write(tmp_path / "Billing" / "Discount.cs", _class("Acme.Billing", "Discount", "Apply"))
    _write(
        tmp_path / "Shop" / "Invoice.cs",
        "namespace Acme.Billing;\n\npublic class Invoice\n{\n"
        "    public int Amount()\n    {\n        return new Pricing().Tax() + new Discount().Apply();\n"
        "    }\n}\n",
    )
    _write(
        tmp_path / "Shop" / "Cart.cs",
        "namespace Acme.Billing;\n\npublic class Cart\n{\n"
        "    public int Total()\n    {\n        return new Pricing().Compute();\n    }\n}\n",
    )

    importance = _importance(
        tmp_path,
        [
            FunctionCoverage(str(pricing), "Compute", 1.0, 1, 1),
            FunctionCoverage(str(taxes), "Tax", 1.0, 1, 1),
            FunctionCoverage(str(discount), "Apply", 1.0, 1, 1),
        ],
    )

    assert importance == {"Compute": 1.0, "Tax": 1.0, "Apply": 0.5}
