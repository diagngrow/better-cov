"""Scanning the tags of Vue components: comments in attribute values, unfinished
files (review of PR #9)."""

from __future__ import annotations

import pytest

from better_cov.languages.vue import extract_scripts


def test_a_comment_marker_inside_an_attribute_value_is_not_a_comment() -> None:
    """``<!--`` inside a quoted attribute value must not hide the following script."""
    source = (
        "<template>\n"
        '  <div title="before <!-- after">{{ value }}</div>\n'
        "</template>\n"
        '<script setup lang="ts">\n'
        "function run(): number {\n"
        "  return 1\n"
        "}\n"
        "</script>\n"
    )

    scripts = extract_scripts(source)

    assert [script.lang for script in scripts] == ["ts"]
    assert scripts[0].source.splitlines()[4] == "function run(): number {"


def test_an_unfinished_tag_at_the_end_gives_no_script() -> None:
    """An incomplete ``.vue`` file ending with ``<`` and many letters has no script
    (the scan stays linear: no duration is asserted, spec #147 D-7)."""
    source = "<template><div></div></template>\n<" + "a" * 20000

    scripts = extract_scripts(source)

    assert scripts == []


@pytest.mark.parametrize(
    ("unit", "langs"), [("<a", []), ("<script", []), ("<script>", ["js"])]
)
def test_many_unfinished_tags_give_at_most_one_script(unit, langs) -> None:
    """Thousands of ``<`` without ``>`` give no script; unclosed scripts give one block
    running to the end of the file (the scan stays linear: no duration is asserted,
    spec #147 D-7)."""
    source = unit * 8000

    scripts = extract_scripts(source)

    assert [script.lang for script in scripts] == langs



def test_a_less_than_sign_in_a_nested_template_attribute_keeps_the_root_open() -> None:
    """``<template v-if="a < b">`` nests in the root template: its ``</template>`` does
    not close the root, so ``'<script>'`` in a later expression stays template text."""
    source = (
        "<template>\n"
        '  <template v-if="a < b"><span>small</span></template>\n'
        "  <div>{{ '<script>' }}</div>\n"
        "</template>\n"
        '<script setup lang="ts">\n'
        "function run(): number {\n"
        "  return 1\n"
        "}\n"
        "</script>\n"
    )

    scripts = extract_scripts(source)

    assert [script.lang for script in scripts] == ["ts"]
    assert scripts[0].source.splitlines()[5] == "function run(): number {"


@pytest.mark.parametrize(
    "comment",
    [
        '<!-- <template v-if="old"> removed -->',
        "<!-- </template> -->",
        "<!--\n    <template #header>\n  -->",
    ],
)
def test_a_commented_out_template_tag_inside_the_template_keeps_the_script(comment: str) -> None:
    """A ``<template>`` or ``</template>`` tag inside an HTML comment of the root template
    does not move its end: the ``<script setup>`` after it is still read (AC-1)."""
    source = (
        "<template>\n"
        "  <div>\n"
        f"    {comment}\n"
        "    <p>hi</p>\n"
        "  </div>\n"
        "</template>\n"
        '<script setup lang="ts">\n'
        "function f() { return 1 }\n"
        "</script>\n"
    )

    scripts = extract_scripts(source)

    assert [script.lang for script in scripts] == ["ts"]
    assert "function f() { return 1 }" in scripts[0].source.splitlines()


def test_an_unclosed_interpolation_stops_at_the_end_of_the_template() -> None:
    """A lone ``{{`` (text under ``v-pre``) does not hide the ``<script>`` after the
    template: the component keeps its functions."""
    source = (
        "<template><p v-pre>Write {{ to start a mustache</p></template>\n"
        '<script setup lang="ts">\n'
        "function run() {}\n"
        "</script>\n"
    )

    scripts = extract_scripts(source)

    assert [script.lang for script in scripts] == ["ts"]
    assert "function run() {}" in scripts[0].source


def test_an_unclosed_interpolation_in_a_nested_template_keeps_the_root_open() -> None:
    """The unclosed ``{{`` stops at the nested ``</template>``: the root template still
    ends at its own closing tag, and a ``<script>`` written as text inside it is skipped."""
    source = (
        "<template><template v-if=\"ok\">{{ </template>"
        "<p>'<script>fake()</script>'</p></template>\n"
        "<script>\nfunction real() {}\n</script>\n"
    )

    scripts = extract_scripts(source)

    assert len(scripts) == 1
    assert "real" in scripts[0].source and "fake" not in scripts[0].source


def test_a_closing_template_tag_inside_an_interpolation_is_text() -> None:
    """``{{ "</template>" }}`` is one interpolation: the root template does not close
    there, so ``'<script>'`` in a later expression stays template text."""
    source = (
        "<template><div>{{ \"</template>\" }}<p v-if=\"x\">{{ '<script>' }}</p></div></template>\n"
        '<script setup lang="ts">\n'
        "function run(): number { return 1 }\n"
        "</script>\n"
    )

    scripts = extract_scripts(source)

    assert [script.lang for script in scripts] == ["ts"]
    assert "function run(): number { return 1 }" in scripts[0].source


def test_an_unclosed_interpolation_is_not_closed_by_the_script_code() -> None:
    """A lone ``{{`` is not closed by a ``}}`` of the script code after the template: it
    stops at ``</template>`` and the script is read whole."""
    source = (
        "<template><p v-pre>Write {{ to start</p></template>\n"
        '<script setup lang="ts">\n'
        "const options = { nested: { a: 1 }}\n"
        "function run() {}\n"
        "</script>\n"
    )

    scripts = extract_scripts(source)

    assert [script.lang for script in scripts] == ["ts"]
    assert "function run() {}" in scripts[0].source


def test_an_unclosed_interpolation_does_not_run_into_a_custom_block() -> None:
    """The ``}}`` of a custom block (``<i18n>``) after the template does not close a lone
    ``{{``: the root template ends at its own closing tag and the script is read."""
    source = (
        "<template>\n"
        "  <p v-pre>Write {{ to start</p>\n"
        "</template>\n"
        "\n"
        '<i18n lang="json">\n'
        '{ "en": { "hello": "Hi" }}\n'
        "</i18n>\n"
        "\n"
        '<script setup lang="ts">\n'
        "function run() {}\n"
        "</script>\n"
    )

    scripts = extract_scripts(source)

    assert [script.lang for script in scripts] == ["ts"]
    assert "function run() {}" in scripts[0].source


def test_an_unclosed_interpolation_does_not_run_past_a_comment_into_a_custom_block() -> None:
    """A comment between the root ``</template>`` and a custom block does not let a lone
    ``{{`` run on to the ``}}`` of that block (review round 4)."""
    source = (
        "<template>\n"
        "  <p v-pre>Write {{ to start</p>\n"
        "</template>\n"
        "\n"
        "<!-- translations -->\n"
        '<i18n lang="json">\n'
        '{ "en": { "hello": "Hi" }}\n'
        "</i18n>\n"
        "\n"
        '<script setup lang="ts">\n'
        "function run() {}\n"
        "</script>\n"
    )

    scripts = extract_scripts(source)

    assert [script.lang for script in scripts] == ["ts"]
    assert "function run() {}" in scripts[0].source


@pytest.mark.parametrize(
    "between",
    [
        "",
        "<!-- translations -->\n",
        '<i18n lang="json">\n{ "en": { "hello": "Hi" }}\n</i18n>\n',
        '<!-- translations -->\n<i18n lang="json">\n{ "en": { "hello": "Hi" }}\n</i18n>\n',
        "<docs>\nWrite {{ name }} or {{ count }} in the template.\n</docs>\n",
        "<style>\n.a { color: red }}\n</style>\n",
        'Translations below.\n<i18n lang="json">\n{ "en": { "hello": "Hi" }}\n</i18n>\n',
    ],
    ids=["nothing", "comment", "i18n", "comment-then-i18n", "docs", "style", "text-then-i18n"],
)
def test_an_unclosed_interpolation_never_loses_the_root_script(between: str) -> None:
    """Whatever comes between the root ``</template>`` and the ``<script setup>``, a lone
    ``{{`` (text under ``v-pre``) does not hide the script nor change its language."""
    source = (
        "<template>\n"
        "  <p v-pre>Write {{ to start</p>\n"
        "</template>\n"
        "\n"
        f"{between}"
        "\n"
        '<script setup lang="ts">\n'
        "function run() {}\n"
        "</script>\n"
    )

    scripts = extract_scripts(source)

    assert [script.lang for script in scripts] == ["ts"]
    assert "function run() {}" in scripts[0].source


@pytest.mark.parametrize(
    "block",
    [
        "<docs>\nWrap the slot in a <template #header> element.\n</docs>\n",
        '<i18n>{"en":{"hint":"Use <template> tags"}}</i18n>\n',
        "<docs>\n<template #header>\n  <h1>Title</h1>\n</docs>\n",
    ],
)
def test_a_template_written_in_a_custom_block_does_not_hide_the_script(block) -> None:
    """Only a root ``<template>`` is skipped: one written as text in a custom block
    (``<docs>``, ``<i18n>``) never swallows the script blocks that follow."""
    source = "<template><div/></template>\n" + block + "<script setup>\nimport X from './x'\n</script>\n"

    scripts = extract_scripts(source)

    assert [script.lang for script in scripts] == ["js"]
    assert "import X from './x'" in scripts[0].source


def test_a_script_written_in_a_custom_block_is_not_read() -> None:
    """A ``<script>`` quoted in a ``<docs>`` block is documentation, not code."""
    source = (
        "<docs>\nExample:\n<script>\nimport Doc from './doc'\n</script>\n</docs>\n"
        "<script setup>\nimport X from './x'\n</script>\n"
    )

    scripts = extract_scripts(source)

    assert len(scripts) == 1
    assert "import X from './x'" in scripts[0].source
    assert "Doc" not in scripts[0].source


def test_unclosed_custom_blocks_do_not_hide_the_script() -> None:
    """Root blocks that never close are not skipped (and many of them keep the scan
    linear: no duration is asserted, spec #147 D-7)."""
    source = "".join(f"<block{i}>\n" for i in range(5000)) + "<script>\nimport X from './x'\n</script>\n"

    scripts = extract_scripts(source)

    assert len(scripts) == 1
    assert "import X from './x'" in scripts[0].source
