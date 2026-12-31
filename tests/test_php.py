"""PHP support (spec #147: AC-4, AC-8).

Imports are resolved with the PSR-4 autoload rules declared in ``composer.json``.
Coverage comes from the Cobertura report written by PHPUnit.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages import FunctionRange, get_language_adapters
from better_cov.models import FunctionCoverage
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage

_CALCULATOR = """<?php

namespace App\\Pricing;

use App\\Support\\Money;
use App\\Support\\{Clock, Currency};

final class Calculator
{
    public function compute(int $quantity): int
    {
        return $quantity * 2;
    }
}

function helper(): int
{
    return 1;
}
"""


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def _php_class(namespace: str, name: str) -> str:
    return (
        f"<?php\n\nnamespace {namespace};\n\nfinal class {name}\n{{\n"
        "    public function value(): int\n    {\n        return 1;\n    }\n}\n"
    )


def test_php_function_ranges_cover_methods_and_functions() -> None:
    """AC-8: class methods and plain functions are extracted."""
    ranges = get_language_adapters("php")[0].extract_function_ranges(_CALCULATOR, ".php")

    assert FunctionRange("Calculator.compute", 10, 13) in ranges
    assert FunctionRange("helper", 16, 19) in ranges


def test_auto_detects_php_sources() -> None:
    """AC-4: ``auto`` selects the PHP adapter from the ``.php`` extension."""
    assert any(".php" in adapter.extensions for adapter in get_language_adapters("auto"))


@pytest.mark.parametrize("language", ["php", "auto"])
def test_imports_resolve_with_composer_psr4_rules(tmp_path, language) -> None:
    """AC-8: single and grouped ``use`` imports count for the class they target,
    resolved with the project's PSR-4 rules (development rules included)."""
    _write(
        tmp_path / "composer.json",
        json.dumps(
            {
                "autoload": {"psr-4": {"App\\": "src/"}},
                "autoload-dev": {"psr-4": {"Tests\\Support\\": "tests/support/"}},
            }
        ),
    )
    money = _write(tmp_path / "src" / "Support" / "Money.php", _php_class("App\\Support", "Money"))
    clock = _write(tmp_path / "src" / "Support" / "Clock.php", _php_class("App\\Support", "Clock"))
    _write(tmp_path / "src" / "Support" / "Currency.php", _php_class("App\\Support", "Currency"))
    calculator = _write(tmp_path / "src" / "Pricing" / "Calculator.php", _CALCULATOR)
    _write(
        tmp_path / "src" / "Billing" / "Invoice.php",
        "<?php\n\nnamespace App\\Billing;\n\nuse App\\Support\\Money;\n"
        "use Tests\\Support\\Builder;\n\nfinal class Invoice {}\n",
    )
    builder = _write(
        tmp_path / "tests" / "support" / "Builder.php", _php_class("Tests\\Support", "Builder")
    )
    functions = [
        FunctionCoverage(str(money), "value", 1.0, 1, 1),
        FunctionCoverage(str(clock), "value", 1.0, 1, 1),
        FunctionCoverage(str(calculator), "compute", 1.0, 1, 1),
        FunctionCoverage(str(builder), "value", 1.0, 1, 1),
    ]

    result = compute_weighted_coverage(
        functions=functions,
        indicator_configs=[IndicatorConfig(ImportCountIndicator(language=language))],
        source_dirs=[str(tmp_path)],
    )

    importance = {
        (Path(score.file).name, score.function): score.importance for score in result.functions
    }
    assert importance[("Money.php", "value")] == 1.0  # Calculator and Invoice
    assert importance[("Clock.php", "value")] == 0.5  # grouped import in Calculator
    assert importance[("Builder.php", "value")] == 0.5  # autoload-dev rule
    assert importance[("Calculator.php", "compute")] == 0.1  # never imported
