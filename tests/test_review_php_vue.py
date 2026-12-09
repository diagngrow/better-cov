"""Regression tests for review findings on the PHP and Vue adapters (PR #9)."""

from __future__ import annotations

import json
from pathlib import Path

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages import (
    FunctionRange,
    detect_language_adapter,
    get_language_adapters,
)
from better_cov.models import FunctionCoverage
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def _php_class(namespace: str, name: str) -> str:
    return (
        f"<?php\n\nnamespace {namespace};\n\nfinal class {name}\n{{\n"
        "    public function value(): int\n    {\n        return 1;\n    }\n}\n"
    )


def _weighted(tmp_path: Path, functions: list[FunctionCoverage], language: str) -> dict:
    result = compute_weighted_coverage(
        functions=functions,
        indicator_configs=[IndicatorConfig(ImportCountIndicator(language=language))],
        source_dirs=[str(tmp_path)],
    )
    return {Path(score.file).name: score.importance for score in result.functions}


def test_php_grouped_use_skips_function_and_const_items() -> None:
    """``function`` and ``const`` items of a grouped class ``use`` import no class."""
    adapter = get_language_adapters("php")[0]
    source = (
        "<?php\n"
        "use App\\Support\\{Clock, function now, const VERSION};\n"
        "use function App\\Helpers\\{format, parse};\n"
    )

    modules = [reference.module for reference in adapter.extract_imports(source, ".php")]

    assert modules == ["App\\Support\\Clock"]


def test_php_grouped_function_item_does_not_weigh_a_same_named_file(tmp_path) -> None:
    """A file named like an imported function is not counted as an imported class."""
    _write(tmp_path / "composer.json", json.dumps({"autoload": {"psr-4": {"App\\": "src/"}}}))
    clock = _write(tmp_path / "src" / "Support" / "Clock.php", _php_class("App\\Support", "Clock"))
    now = _write(tmp_path / "src" / "Support" / "now.php", _php_class("App\\Support", "now"))
    _write(
        tmp_path / "src" / "Service.php",
        "<?php\n\nnamespace App;\n\nuse App\\Support\\{Clock, function now};\n\n"
        "final class Service {}\n",
    )

    importance = _weighted(
        tmp_path,
        [
            FunctionCoverage(str(clock), "value", 1.0, 1, 1),
            FunctionCoverage(str(now), "value", 1.0, 1, 1),
        ],
        "php",
    )

    assert importance["Clock.php"] == 1.0
    assert importance["now.php"] == 0.1


def test_php_psr4_values_of_another_type_are_ignored(tmp_path) -> None:
    """A PSR-4 value that is neither a string nor a list is skipped, valid rules still apply."""
    _write(
        tmp_path / "composer.json",
        json.dumps(
            {
                "autoload": {"psr-4": {"Broken\\": 1, "Other\\": {"dir": "x/"}, "App\\": "src/"}},
                "autoload-dev": {"psr-4": {"Tests\\": True}},
            }
        ),
    )
    money = _write(tmp_path / "src" / "Money.php", _php_class("App", "Money"))
    _write(tmp_path / "src" / "Invoice.php", "<?php\n\nnamespace App;\n\nuse App\\Money;\n")

    importance = _weighted(tmp_path, [FunctionCoverage(str(money), "value", 1.0, 1, 1)], "php")

    assert importance["Money.php"] == 1.0


_GENERIC_COMPONENT = """<template><div /></template>

<script setup generic="T extends Record<string, unknown>" lang="ts">
const identity = <T,>(value: T): T => value

function run(): void {
  identity(1)
}
</script>
"""


def test_vue_quoted_attribute_with_angle_bracket_keeps_typescript() -> None:
    """A ``>`` inside a quoted attribute value does not end the ``<script>`` tag."""
    adapter = detect_language_adapter("Generic.vue", "auto")

    assert adapter is not None
    ranges = adapter.extract_function_ranges(_GENERIC_COMPONENT, ".vue")

    assert FunctionRange("identity", 4, 4) in ranges
    assert FunctionRange("run", 6, 8) in ranges


_COMMENTED_COMPONENT = """<template><div /></template>
<!--
<script>
import dead from './dead'
export function old() {
  return dead
}
</script>
-->
<script setup lang="ts">
import { live } from './live'

function current(): number {
  return live
}
</script>
"""


def test_vue_scripts_inside_html_comments_are_ignored() -> None:
    """A commented-out script yields neither functions nor imports; lines are kept."""
    adapter = detect_language_adapter("Commented.vue", "auto")

    assert adapter is not None
    assert adapter.extract_function_ranges(_COMMENTED_COMPONENT, ".vue") == [
        FunctionRange("current", 13, 15)
    ]
    modules = [ref.module for ref in adapter.extract_imports(_COMMENTED_COMPONENT, ".vue")]
    assert modules == ["./live"]


def test_vue_commented_import_does_not_weigh_its_target(tmp_path) -> None:
    """Only the active script's import counts towards module importance."""
    _write(tmp_path / "Commented.vue", _COMMENTED_COMPONENT)
    dead = _write(tmp_path / "dead.ts", "export default function dead(): number {\n  return 0\n}\n")
    live = _write(tmp_path / "live.ts", "export function live(): number {\n  return 1\n}\n")

    importance = _weighted(
        tmp_path,
        [
            FunctionCoverage(str(dead), "dead", 1.0, 1, 1),
            FunctionCoverage(str(live), "live", 1.0, 1, 1),
        ],
        "auto",
    )

    assert importance["live.ts"] == 1.0
    assert importance["dead.ts"] == 0.1
