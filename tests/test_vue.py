"""Vue single-file components (spec #147: AC-4, AC-6).

Vue scripts are JavaScript or TypeScript: they are read with ``javascript``,
``typescript`` and ``auto``, without a dedicated ``vue`` language value.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages import FunctionRange, detect_language_adapter
from better_cov.models import FunctionCoverage
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage

# Lines 1-4 are the template: function lines must stay those of the .vue file.
_SETUP_COMPONENT = """<template>
  <button @click="increment">{{ label }}</button>
</template>

<script setup lang="ts">
import { formatCount } from '../utils/format'

let count = 0

function increment(): void {
  count += 1
}

const label = formatCount(count)
</script>
"""

_CLASSIC_COMPONENT = """<script>
export function helper() {
  return 1
}
</script>

<template><div /></template>
"""


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


@pytest.mark.parametrize("language", ["auto", "javascript", "typescript"])
def test_vue_files_are_read_with_javascript_typescript_and_auto(language) -> None:
    """AC-4: a .vue file gets an adapter for auto, javascript and typescript."""
    adapter = detect_language_adapter("src/components/Counter.vue", language)

    assert adapter is not None
    assert ".vue" in adapter.extensions


def test_script_setup_functions_keep_vue_file_line_numbers() -> None:
    """AC-6: functions of a TS ``<script setup>`` block keep their lines in the .vue file."""
    adapter = detect_language_adapter("Counter.vue", "auto")

    assert adapter is not None
    assert adapter.extract_function_ranges(_SETUP_COMPONENT, ".vue") == [
        FunctionRange("increment", 10, 12)
    ]


def test_classic_script_functions_are_extracted() -> None:
    """AC-6: functions of a classic JS ``<script>`` block are extracted too."""
    adapter = detect_language_adapter("Helper.vue", "auto")

    assert adapter is not None
    assert adapter.extract_function_ranges(_CLASSIC_COMPONENT, ".vue") == [
        FunctionRange("helper", 2, 4)
    ]


@pytest.mark.parametrize("language", ["auto", "typescript"])
def test_components_and_their_imports_are_weighted(tmp_path, language) -> None:
    """AC-6: a component imported with or without extension weighs by its importers,
    and imports written inside a component count for the module they target."""
    src = tmp_path / "src"
    counter = _write(src / "components" / "Counter.vue", _SETUP_COMPONENT)
    fmt = _write(
        src / "utils" / "format.ts",
        "export function formatCount(value: number): string {\n  return `${value}`\n}\n",
    )
    app = _write(
        src / "App.vue",
        "<script setup lang=\"ts\">\n"
        "import Counter from './components/Counter.vue'\n"
        "import { formatCount } from './utils/format'\n"
        "function title(): string {\n  return formatCount(0)\n}\n"
        "</script>\n",
    )
    _write(
        src / "main.ts",
        "import App from './App.vue'\nimport Counter from './components/Counter'\n",
    )
    functions = [
        FunctionCoverage(str(counter), "increment", 1.0, 2, 2),
        FunctionCoverage(str(fmt), "formatCount", 1.0, 1, 1),
        FunctionCoverage(str(app), "title", 0.0, 0, 1),
    ]

    result = compute_weighted_coverage(
        functions=functions,
        indicator_configs=[IndicatorConfig(ImportCountIndicator(language=language))],
        source_dirs=[str(src)],
    )

    importance = {score.function: score.importance for score in result.functions}
    # Counter.vue: 2 importers (App.vue with extension, main.ts without).
    assert importance["increment"] == 1.0
    # format.ts: imported twice, from inside .vue components only.
    assert importance["formatCount"] == 1.0
    # App.vue: 1 importer.
    assert importance["title"] == 0.5
