"""Names of the located source files in the exports."""

from __future__ import annotations

from pathlib import Path


class DisplayPaths:
    """Names located files for the JSON export (decision D-2 of spec #147).

    Relative to ``base`` (the repository: ``PROJECT_DIR`` or the current directory)
    when the file is below it; else relative to the parent of the source root that
    holds it; a file outside both keeps its complete path.

    A name designates one file (AC-7). Source roots outside ``base`` that end alike
    (``/a/src`` and ``/b/src``) are named with enough of their parent directories to
    tell them apart (``a/src/P.php``, ``b/src/P.php``); a name still taken by another
    file gets parent directories of the file until it is free. A file of the repository
    always keeps its relative name: a file from outside never takes the name of one,
    whatever the order the report names them in.

    ``located`` keeps the complete path behind each short name: importance is looked
    up with it, so that ``Pricing.php`` never matches ``Legacy/Pricing.php`` as a path
    suffix.
    """

    def __init__(self, base: Path, roots: list[Path]) -> None:
        self._base = base.expanduser().resolve()
        resolved = dict.fromkeys(root.expanduser().resolve() for root in roots)
        self._roots = sorted(resolved, key=lambda root: len(root.parts), reverse=True)
        outside = [root for root in self._roots if not root.is_relative_to(self._base)]
        self._labels = {root: _label(root, outside) for root in outside}
        self.located: dict[str, str] = {}
        self._names: dict[Path, str] = {}

    def name(self, path: Path) -> str:
        resolved = path.expanduser().resolve()
        if resolved not in self._names:
            short = self._short_name(resolved)
            if short is None:
                return str(path)
            inside = resolved.is_relative_to(self._base)
            name = short.as_posix() if inside else self._free_name(resolved, short)
            self._names[resolved] = name
            self.located[name] = str(resolved)
        return self._names[resolved]

    def _short_name(self, resolved: Path) -> Path | None:
        """The name relative to the repository or to a source root, ``None`` outside both."""
        if resolved.is_relative_to(self._base) and resolved != self._base:
            return resolved.relative_to(self._base)
        for root in self._roots:
            if resolved.is_relative_to(root) and resolved != root:
                label = self._labels.get(root, Path(root.name))
                return label / resolved.relative_to(root)
        return None

    def _free_name(self, resolved: Path, short: Path) -> str:
        """``short``, lengthened with the file's parent directories while another file
        holds it; the complete path when nothing shorter is free."""
        parts = resolved.parts
        for size in range(len(short.parts), len(parts)):
            name = Path(*parts[len(parts) - size :]).as_posix()
            if name not in self.located and not self._base.joinpath(name).exists():
                return name
        return str(resolved)


def _label(root: Path, roots: list[Path]) -> Path:
    """The last directories of ``root``, as few as tell it apart from the other ``roots``."""
    others = [other for other in roots if other != root]
    for size in range(1, len(root.parts)):
        tail = root.parts[-size:]
        if all(other.parts[-size:] != tail for other in others):
            return Path(*tail)
    return root
