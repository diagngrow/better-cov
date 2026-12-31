"""C# support (spec #147: AC-4, AC-9).

A type counts for the file that defines it, whether it is made visible by a ``using``
directive or belongs to the same namespace, across the projects of a solution.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages import FunctionRange, get_language_adapters
from better_cov.models import FunctionCoverage
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage

_PRICING = """namespace Acme.Billing;

public class Pricing
{
    public Pricing(int rate)
    {
        Rate = rate;
    }

    public int Rate { get; }

    public int Compute(int quantity)
    {
        return Rate * quantity;
    }
}
"""

_PROJECT = '<Project Sdk="Microsoft.NET.Sdk">\n  <PropertyGroup>\n' \
    "    <TargetFramework>net8.0</TargetFramework>\n  </PropertyGroup>\n</Project>\n"


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def test_csharp_function_ranges_use_class_qualified_names() -> None:
    """AC-9: methods are extracted with their class name."""
    ranges = get_language_adapters("csharp")[0].extract_function_ranges(_PRICING, ".cs")

    assert FunctionRange("Pricing.Compute", 12, 15) in ranges


def test_auto_detects_csharp_sources() -> None:
    """AC-4: ``auto`` selects the C# adapter from the ``.cs`` extension."""
    assert any(".cs" in adapter.extensions for adapter in get_language_adapters("auto"))


@pytest.mark.parametrize("language", ["csharp", "auto"])
def test_used_types_weigh_by_the_files_that_use_them(tmp_path, language) -> None:
    """AC-9: a type used through ``using`` in another project, or from the same
    namespace without ``using``, counts for the file that defines it."""
    billing = tmp_path / "src" / "Acme.Billing"
    shop = tmp_path / "src" / "Acme.Shop"
    _write(billing / "Acme.Billing.csproj", _PROJECT)
    _write(shop / "Acme.Shop.csproj", _PROJECT)
    pricing = _write(billing / "Pricing.cs", _PRICING)
    discount = _write(
        billing / "Discount.cs",
        "namespace Acme.Billing;\n\npublic static class Discount\n{\n"
        "    public static int Apply(int value)\n    {\n        return value - 1;\n    }\n}\n",
    )
    invoice = _write(
        billing / "Invoice.cs",
        "namespace Acme.Billing;\n\npublic class Invoice\n{\n"
        "    public int Amount()\n    {\n        return new Pricing(1).Compute(1);\n    }\n}\n",
    )
    _write(
        shop / "Checkout.cs",
        "using Acme.Billing;\n\nnamespace Acme.Shop;\n\npublic class Checkout\n{\n"
        "    public int Total()\n    {\n"
        "        return Discount.Apply(new Pricing(2).Compute(3));\n    }\n}\n",
    )
    _write(
        shop / "Cart.cs",
        "using Acme.Billing;\n\nnamespace Acme.Shop;\n\npublic class Cart\n{\n"
        "    private readonly Pricing _pricing = new Pricing(1);\n}\n",
    )
    functions = [
        FunctionCoverage(str(pricing), "Compute", 1.0, 1, 1),
        FunctionCoverage(str(discount), "Apply", 1.0, 1, 1),
        FunctionCoverage(str(invoice), "Amount", 0.0, 0, 1),
    ]

    result = compute_weighted_coverage(
        functions=functions,
        indicator_configs=[IndicatorConfig(ImportCountIndicator(language=language))],
        source_dirs=[str(tmp_path)],
    )

    importance = {score.function: score.importance for score in result.functions}
    assert importance["Compute"] == 1.0  # Invoice (same namespace), Checkout and Cart
    assert importance["Apply"] == pytest.approx(1 / 3)  # Checkout only
    assert importance["Amount"] == 0.1  # never used: floor importance
