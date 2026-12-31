from __future__ import annotations

from pathlib import Path

from better_cov.languages.javascript import JavaScriptLanguageAdapter
from better_cov.languages.vue import VUE_EXTENSION

_TS_EXTENSIONS = (".ts", ".tsx", ".mts", ".cts")


class TypeScriptLanguageAdapter(JavaScriptLanguageAdapter):
    """TypeScript/TSX analysis with config-aware resolution; also reads Vue components."""

    @property
    def name(self) -> str:
        """Return the stable language name used by the CLI."""
        return "typescript"

    @property
    def extensions(self) -> frozenset[str]:
        """Return supported TypeScript, TSX, module and Vue component extensions."""
        return frozenset((*_TS_EXTENSIONS, VUE_EXTENSION))

    def _lang(self, suffix: str) -> str:
        """Select TSX for `.tsx` files and TypeScript otherwise."""
        return "tsx" if suffix.lower() == ".tsx" else "ts"

    def resolve_import(
        self,
        module: str,
        importer: Path,
        source_files: list[Path],
        source_dirs: list[Path],
    ) -> Path | None:
        """Resolve imports through TypeScript configuration and extension substitution."""
        return self._resolver.resolve(module, importer, source_files, source_dirs)
