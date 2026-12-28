"""Names of the located source files in the exports."""

from __future__ import annotations

from pathlib import Path


class DisplayPaths:
    """Names located files for the JSON export (decision D-2 of spec #147).

    Relative to ``base`` (the repository: ``PROJECT_DIR`` or the current directory)
    when the file is below it; else relative to the parent of the source root that
    holds it; a file outside both keeps its complete path.

    ``located`` keeps the complete path behind each short name: importance is looked
    up with it, so that ``Pricing.php`` never matches ``Legacy/Pricing.php`` as a path
    suffix.
    """

    def __init__(self, base: Path, roots: list[Path]) -> None:
        self._base = base.expanduser().resolve()
        self._roots = sorted(
            (root.expanduser().resolve() for root in roots),
            key=lambda root: len(root.parts),
            reverse=True,
        )
        self.located: dict[str, str] = {}

    def name(self, path: Path) -> str:
        resolved = path.expanduser().resolve()
        for base in (self._base, *(root.parent for root in self._roots if resolved.is_relative_to(root))):
            if resolved.is_relative_to(base) and resolved != base:
                name = resolved.relative_to(base).as_posix()
                self.located.setdefault(name, str(resolved))
                return name
        return str(path)
