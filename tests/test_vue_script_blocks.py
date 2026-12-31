"""Script blocks of Vue components next to tricky templates (spec #147: AC-1).

A ``'<script>'`` or ``'<!--'`` written in a template expression (``{{ }}`` or a bound
attribute) is text, not a tag: the real ``<script setup>`` block keeps its functions, at
their lines in the ``.vue`` file. Only the ``lang`` attribute sets a block's language,
never an attribute that merely ends with ``lang`` (``data-lang``).
"""

from __future__ import annotations

import pytest

from better_cov.languages import FunctionRange, detect_language_adapter
from better_cov.languages.vue import extract_scripts

_SETUP_BLOCK = """<script setup lang="ts">
let count: number = 0

function increment(): void {
  count += 1
}
</script>
"""


def _ranges(component: str) -> list[FunctionRange]:
    adapter = detect_language_adapter("Counter.vue", "auto")
    assert adapter is not None
    return adapter.extract_function_ranges(component, ".vue")


def test_script_tag_in_a_template_interpolation_is_text() -> None:
    """TEST-BCOV-32 — AC-1: ``{{ '<script>' }}`` in the template does not hide the real
    ``<script setup lang="ts">`` block: it stays one TypeScript block, and ``increment``
    keeps lines 9-11 of the ``.vue`` file."""
    component = (
        "<template>\n"
        "  <p>{{ '<script>' }}</p>\n"
        "  <button @click=\"increment\">+</button>\n"
        "</template>\n\n"
        + _SETUP_BLOCK
    )

    assert [script.lang for script in extract_scripts(component)] == ["ts"]
    assert _ranges(component) == [FunctionRange("increment", 9, 11)]


@pytest.mark.parametrize(
    "template_line",
    [
        "  <button :title=\"'<!--'\" @click=\"increment\">+</button>\n",
        "  <p>{{ '<!--' }}</p>\n",
    ],
    ids=["bound-attribute", "interpolation"],
)
def test_comment_opener_in_a_template_expression_is_text(template_line) -> None:
    """TEST-BCOV-33 — AC-1: ``'<!--'`` in a bound attribute or an interpolation does not
    open an HTML comment that would swallow the ``<script setup>`` block (the bound
    attribute was already handled: non-régression)."""
    component = "<template>\n" + template_line + "</template>\n\n" + _SETUP_BLOCK

    assert [script.lang for script in extract_scripts(component)] == ["ts"]
    assert _ranges(component) == [FunctionRange("increment", 8, 10)]


@pytest.mark.parametrize(
    "tag",
    ['<script setup data-lang="ts" lang="js">', '<script data-lang="ts">'],
    ids=["data-lang-then-lang", "data-lang-only"],
)
def test_only_the_lang_attribute_sets_the_language(tag) -> None:
    """TEST-BCOV-34 — AC-1: ``data-lang="ts"`` is not ``lang``: the block is read as
    JavaScript (its ``lang="js"``, or the default)."""
    component = f"{tag}\nexport function helper() {{\n  return 1\n}}\n</script>\n"

    assert [script.lang for script in extract_scripts(component)] == ["js"]
