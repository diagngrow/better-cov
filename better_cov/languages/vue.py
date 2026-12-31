"""Script blocks of Vue single-file components.

A ``.vue`` file is analysed through its ``<script>`` and ``<script setup>`` blocks. Each
block keeps its position: everything outside the blocks is blanked out (newlines kept),
so syntax-tree rows are the rows of the ``.vue`` file and function ranges match the
coverage report. Blocks are grouped by ``lang`` because each group needs its own grammar.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass

VUE_EXTENSION = ".vue"

#: Script languages accepted in a ``lang`` attribute; anything else is read as JavaScript.
_LANGS = frozenset({"js", "jsx", "ts", "tsx"})
_DEFAULT_LANG = "js"

#: An HTML comment (skipped: a commented-out block is not code), a ``<script>`` block, or
#: any other opening tag (skipped, so that a ``<!--`` inside one of its attribute values is
#: not read as a comment). A ``>`` ends a tag's attributes only outside a quoted value
#: (``generic="T extends X<Y>"``); an unquoted ``<`` cannot belong to a tag, which keeps
#: the scan linear on unfinished files. An unclosed comment or ``<script>`` runs to the end
#: of the file, for the same reason. A root ``<template>`` block is skipped whole (see
#: ``_TEMPLATE_TAG``): its expressions may hold ``'<script>'`` or ``'<!--'`` as text. Any
#: other block that follows no text on its line (``<docs>``, ``<i18n>``, ``<style>``) is
#: skipped up to its closing tag (see ``_block_end``): a ``<template>`` written in it is
#: text, which would otherwise open a template that never closes.
_SCRIPT = re.compile(
    r"<!--.*?(?:-->|\Z)"
    r"|<script\b(?P<attrs>(?:[^<>\"']|\"[^\"]*\"|'[^']*')*?)(?:/>|>(?P<body>.*?)(?:</script\s*>|\Z))"
    r"|<(?P<tag>[a-z][^\s/<>\"']*)(?:[\s/](?:[^<>\"']|\"[^\"]*\"|'[^']*')*)?>",
    re.DOTALL | re.IGNORECASE,
)
#: Opening and closing ``template`` tags, counted to find the end of the root template
#: (``<template v-if>`` blocks nest inside it). Self-closing tags do not nest. Quoted
#: attribute values are read whole, like in ``_SCRIPT``: ``v-if="a < b"`` stays one tag.
#: HTML comments, interpolations and the other tags are matched too, then ignored: a
#: commented-out ``<template>`` does not nest, while ``<!--`` written in an attribute
#: value or in ``{{ ... }}`` is text, not a comment. An unclosed comment runs to the end
#: of the file (the scan stays linear). An interpolation runs to its ``}}``, even past a
#: ``</template>`` written as text (``{{ "</template>" }}``), but never into a root
#: ``<script>`` or ``<style>`` block, nor past a ``</template>`` followed by a tag or a
#: comment (``_ROOT_BLOCK``), such as a custom block (``<i18n>``, ``<docs>``), even after
#: a comment (``<!-- ... -->``): an unclosed ``{{``
#: (text under ``v-pre``) stops at the next ``</template>``, so that the script blocks
#: after it are still read, and the ``}}`` of a script's or custom block's code does not
#: close it. A string of an interpolation is read whole, on one line
#: (``{{ "</template><script>" }}``); a quote without its pair is plain text.
_ROOT_BLOCK = r"(?<![^\r\n])<(?:script|style)\b|</template\s*>\s*<[a-z!]"
_STRING = r"(?:\"[^\"\r\n]*\"|'[^'\r\n]*')"
_COMMENT = r"<!--.*?(?:-->|\Z)"
_TEMPLATE_OR_OTHER_TAG = (
    r"|<(?P<close>/?)template\b(?:[^<>\"'/]|\"[^\"]*\"|'[^']*'|/(?!>))*(?P<self>/?)>"
    r"|(?P<other><[a-z][^\s/<>\"']*(?:[\s/](?:[^<>\"']|\"[^\"]*\"|'[^']*')*)?>)"
)
_TEMPLATE_TAG = re.compile(
    rf"(?P<skip>{_COMMENT}"
    rf"|\{{\{{(?:{_STRING}|(?!{_ROOT_BLOCK}|{_STRING}).)*?\}}\}}"
    rf"|\{{\{{.*?(?=</template\b|{_ROOT_BLOCK}|\Z))"
    rf"{_TEMPLATE_OR_OTHER_TAG}",
    re.DOTALL | re.IGNORECASE,
)
#: The same scan with interpolations read as plain text, used as a fallback when the root
#: template never closes with ``_TEMPLATE_TAG``: whatever an unclosed ``{{`` swallowed,
#: the root ``</template>`` is then found and the script blocks after it are kept.
_TEMPLATE_TAG_WITHOUT_INTERPOLATIONS = re.compile(
    rf"(?P<skip>{_COMMENT}){_TEMPLATE_OR_OTHER_TAG}",
    re.DOTALL | re.IGNORECASE,
)
#: One attribute of a tag, its quoted value read whole: ``lang`` is then the attribute
#: itself, neither the end of a name (``data-lang``) nor text in another one's value.
_ATTRIBUTE = re.compile(
    r"""(?P<name>[^\s"'=/]+)(?:\s*=\s*(?P<value>"[^"]*"|'[^']*'|[^\s"']+))?"""
)
_CLOSING_TAG = re.compile(r"</(?P<name>[a-z][^\s/<>\"']*)\s*>", re.IGNORECASE)
_NOT_LINE_BREAK = re.compile(r"[^\r\n]")


@dataclass(frozen=True)
class VueScript:
    """The script blocks of one ``lang``, laid out at their place in the ``.vue`` file."""

    source: str
    lang: str


def _lang(attrs: str) -> str:
    """Return the script language declared by a ``<script>`` tag's attributes."""
    lang = next(
        (
            (attribute.group("value") or "").strip("\"'").lower()
            for attribute in _ATTRIBUTE.finditer(attrs)
            if attribute.group("name").lower() == "lang"
        ),
        _DEFAULT_LANG,
    )
    return lang if lang in _LANGS else _DEFAULT_LANG


def _blank(text: str) -> str:
    """Replace every character except line breaks with a space."""
    return _NOT_LINE_BREAK.sub(" ", text)


def _keep_spans(source: str, spans: list[tuple[int, int]]) -> str:
    """Blank out ``source`` except for the given ``(start, end)`` spans."""
    parts: list[str] = []
    position = 0
    for start, end in spans:
        parts.append(_blank(source[position:start]))
        parts.append(source[start:end])
        position = end
    parts.append(_blank(source[position:]))
    return "".join(parts)


def extract_scripts(source: str) -> list[VueScript]:
    """Return the component's inline script blocks, one entry per ``lang``.

    Blocks without content (``<script src="..." />``) and blocks inside HTML comments
    are ignored.
    """
    spans_by_lang: dict[str, list[tuple[int, int]]] = {}
    closings: dict[str, list[tuple[int, int]]] | None = None
    position = 0
    while (match := _SCRIPT.search(source, position)) is not None:
        position = match.end()
        tag = (match.group("tag") or "").lower()
        if match.group("body") is not None:
            spans_by_lang.setdefault(_lang(match.group("attrs")), []).append(match.span("body"))
        elif not tag or match.group().endswith("/>"):
            continue
        elif tag == "template":
            position = _template_end(source, position)
        elif _follows_no_text(source, match.start()):
            if closings is None:
                closings = _closing_tags(source)
            position = _block_end(source, tag, position, closings)
    return [VueScript(_keep_spans(source, spans), lang) for lang, spans in spans_by_lang.items()]


def _follows_no_text(source: str, position: int) -> bool:
    """Whether a tag starts its line, indented or not, or follows another tag on it
    (``</template><style>``): a root block does, a tag quoted in a sentence does not."""
    while position > 0 and source[position - 1] in " \t":
        position -= 1
    return position == 0 or source[position - 1] in "\r\n>"


def _block_end(
    source: str, tag: str, start: int, closings: dict[str, list[tuple[int, int]]]
) -> int:
    """Return the position after the first ``</tag>`` following ``start``, which closes a
    root block following no text on its line (``<docs>``, ``<i18n>``, ``<style>``), so that
    its text is skipped whole: a ``<template>`` or ``<script>`` written in it is text. A
    block that never closes is not skipped. ``closings`` maps each closing tag name to the
    ``(start, end)`` of its occurrences, read in one pass, so that the scan stays linear."""
    spans = closings.get(tag, [])
    index = bisect.bisect_left(spans, (start, 0))
    return spans[index][1] if index < len(spans) else start


def _closing_tags(source: str) -> dict[str, list[tuple[int, int]]]:
    closings: dict[str, list[tuple[int, int]]] = {}
    for match in _CLOSING_TAG.finditer(source):
        closings.setdefault(match.group("name").lower(), []).append(match.span())
    return closings


def _template_end(source: str, start: int) -> int:
    """Return the position after the ``</template>`` closing the template opened before
    ``start``, or the end of the file when it is never closed.

    Interpolations are skipped first; if the template then never closes (an unclosed
    ``{{`` ran past its end), the search is made again with interpolations read as text.
    """
    return (
        _closing_tag_end(_TEMPLATE_TAG, source, start)
        or _closing_tag_end(_TEMPLATE_TAG_WITHOUT_INTERPOLATIONS, source, start)
        or len(source)
    )


def _closing_tag_end(scanner: re.Pattern[str], source: str, start: int) -> int | None:
    """Return the position after the ``</template>`` closing the template opened before
    ``start``, as found by ``scanner``, or ``None`` when it is never closed."""
    depth = 1
    for tag in scanner.finditer(source, start):
        if tag.group("skip") is not None or tag.group("other") is not None:
            continue
        if tag.group("close"):
            depth -= 1
            if depth == 0:
                return tag.end()
        elif not tag.group("self"):
            depth += 1
    return None


def is_vue(suffix: str) -> bool:
    """Return whether a file suffix designates a Vue single-file component."""
    return suffix.lower() == VUE_EXTENSION
