"""Registry and detection helpers for source-language adapters.

Adding a language takes two steps: write its adapter module, then declare it once in
``_ADAPTER_CLASSES``. ``LANGUAGE_NAMES`` lists the values accepted by ``--language``.
"""

from __future__ import annotations

from functools import cache
from importlib import import_module
from pathlib import Path

from better_cov.languages.base import LanguageAdapter

LANGUAGE_NAMES = ("auto", "python", "javascript", "typescript", "java", "php", "csharp")

# Language name -> "module:Class". Order matters for ``auto`` detection by suffix.
_ADAPTER_CLASSES: dict[str, str] = {
    "python": "better_cov.languages.python:PythonLanguageAdapter",
    "javascript": "better_cov.languages.javascript:JavaScriptLanguageAdapter",
    "typescript": "better_cov.languages.typescript:TypeScriptLanguageAdapter",
    "java": "better_cov.languages.java:JavaLanguageAdapter",
    "php": "better_cov.languages.php:PhpLanguageAdapter",
    "csharp": "better_cov.languages.csharp:CSharpLanguageAdapter",
}


@cache
def _adapters() -> tuple[LanguageAdapter, ...]:
    """Instantiate every declared adapter once."""
    adapters: list[LanguageAdapter] = []
    for target in _ADAPTER_CLASSES.values():
        module_name, class_name = target.split(":")
        adapters.append(getattr(import_module(module_name), class_name)())
    return tuple(adapters)


def get_language_adapters(language: str = "auto") -> list[LanguageAdapter]:
    """Return the adapters enabled by a CLI or API language selection."""
    adapters = _adapters()
    if language == "auto":
        return list(adapters)
    selected = [adapter for adapter in adapters if adapter.name == language]
    if not selected:
        raise ValueError(f"Unsupported language: {language}")
    return selected


def detect_language_adapter(
    filename: str | Path,
    language: str = "auto",
) -> LanguageAdapter | None:
    """Select an adapter explicitly or from a source filename suffix."""
    adapters = get_language_adapters(language)
    if language != "auto":
        return adapters[0]
    suffix = Path(str(filename).replace("\\", "/")).suffix.lower()
    return next((adapter for adapter in adapters if suffix in adapter.extensions), None)
