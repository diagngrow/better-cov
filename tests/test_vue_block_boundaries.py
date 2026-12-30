"""Where the root blocks of a Vue component start and end, and the language they declare."""

from __future__ import annotations

import pytest

from better_cov.languages.vue import extract_scripts

_SCRIPT = '<script setup lang="ts">\nfunction run(): number { return 1 }\n</script>\n'


def _scripts(source: str) -> list[tuple[str, bool]]:
    return [(script.lang, "function run()" in script.source) for script in extract_scripts(source)]


@pytest.mark.parametrize(
    "before",
    [
        '<template><p>{{ "</template><script>" }}</p></template>\n',
        "<template><p>{{ '</template><script>' }}</p></template>\n",
        '<template><div/></template><style>\n.a::before { content: "<template>"; }\n</style>\n',
        "  <docs>\n  Use `<template>` here.\n  </docs>\n",
        '<template><p v-pre>{{ don\'t "close</p></template>\n',
    ],
    ids=["double-quoted", "single-quoted", "style-on-the-template-line", "indented-docs", "unclosed"],
)
def test_the_script_after_a_misleading_block_is_read(before) -> None:
    assert _scripts(before + _SCRIPT) == [("ts", True)]


@pytest.mark.parametrize(
    "attributes",
    ["data-note='lang=\"js\"' lang=\"ts\"", 'lang="ts" data-lang="js"', "setup lang=ts", 'LANG = "ts"'],
)
def test_the_language_is_the_lang_attribute_itself(attributes) -> None:
    source = f"<script {attributes}>\nfunction run() {{}}\n</script>\n"

    assert _scripts(source) == [("ts", True)]


def test_an_unclosed_interpolation_full_of_quotes_is_scanned() -> None:
    """The scan stays linear: an exponential one would never end."""
    source = "<template>{{ " + "a ' \" " * 3000 + "</template>\n" + _SCRIPT

    assert _scripts(source) == [("ts", True)]
