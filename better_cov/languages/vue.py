"""Script blocks of Vue single-file components.

A ``.vue`` file is analysed through its ``<script>`` and ``<script setup>`` blocks. Each
block keeps its position: everything outside the blocks is blanked out (newlines kept),
so syntax-tree rows are the rows of the ``.vue`` file and function ranges match the
coverage report. Blocks are grouped by ``lang`` because each group needs its own grammar.
"""

from __future__ import annotations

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
#: of the file, for the same reason.
_SCRIPT = re.compile(
    r"<!--.*?(?:-->|\Z)"
    r"|<script\b(?P<attrs>(?:[^<>\"']|\"[^\"]*\"|'[^']*')*?)(?:/>|>(?P<body>.*?)(?:</script\s*>|\Z))"
    r"|<[a-z][^\s/<>\"']*(?:[\s/](?:[^<>\"']|\"[^\"]*\"|'[^']*')*)?>",
    re.DOTALL | re.IGNORECASE,
)
_LANG = re.compile(r"""\blang\s*=\s*["']?(?P<lang>[a-z]+)""", re.IGNORECASE)
_NOT_LINE_BREAK = re.compile(r"[^\r\n]")


@dataclass(frozen=True)
class VueScript:
    """The script blocks of one ``lang``, laid out at their place in the ``.vue`` file."""

    source: str
    lang: str


def _lang(attrs: str) -> str:
    """Return the script language declared by a ``<script>`` tag's attributes."""
    match = _LANG.search(attrs)
    lang = match.group("lang").lower() if match else _DEFAULT_LANG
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
    for match in _SCRIPT.finditer(source):
        if match.group("body") is not None:
            spans_by_lang.setdefault(_lang(match.group("attrs")), []).append(match.span("body"))
    return [VueScript(_keep_spans(source, spans), lang) for lang, spans in spans_by_lang.items()]


def is_vue(suffix: str) -> bool:
    """Return whether a file suffix designates a Vue single-file component."""
    return suffix.lower() == VUE_EXTENSION
