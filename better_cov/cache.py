"""On-disk reuse of per-file source analyses between runs.

Each entry stores the imports, function ranges and exports extracted from one file:
a file whose analysis is reused is not read again. Its key hashes
the file text, the adapters that analysed it, the file suffix and the better-cov
version, so a modified file, a different language selection or a new release never
reuses a stale analysis. A missing or unreadable entry is simply recomputed.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from better_cov.languages.base import FileAnalysis, FunctionRange, ImportReference

_FORMAT = 3


def better_cov_version() -> str:
    """Return the installed better-cov version, or ``unknown`` from a source tree."""
    # Imported lazily: importlib.metadata is slow to import and only the cache needs it.
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("better-cov")
    except PackageNotFoundError:
        return "unknown"


@dataclass(frozen=True)
class AnalysisCache:
    """Directory of file analyses keyed by content and analyser identity.

    Instances only hold paths and strings, so they can be sent to worker processes.
    """

    directory: Path
    version: str = field(default_factory=better_cov_version)

    def key(self, source: str, suffix: str, adapter_names: tuple[str, ...]) -> str:
        """Hash everything an analysis depends on."""
        digest = hashlib.sha256()
        for part in (str(_FORMAT), self.version, suffix, *adapter_names):
            digest.update(part.encode("utf-8"))
            digest.update(b"\0")
        digest.update(source.encode("utf-8", errors="surrogatepass"))
        return digest.hexdigest()

    def load(self, key: str) -> FileAnalysis | None:
        """Return a stored analysis, or ``None`` when absent or unreadable."""
        try:
            data = json.loads(self._path(key).read_text(encoding="utf-8"))
            return FileAnalysis(
                imports=tuple(
                    ImportReference(
                        module=item["module"],
                        symbols=tuple(item["symbols"]),
                        level=item["level"],
                    )
                    for item in data["imports"]
                ),
                functions=None
                if data["functions"] is None
                else tuple(
                    FunctionRange(item["name"], item["start"], item["end"])
                    for item in data["functions"]
                ),
                exports=None
                if data["exports"] is None
                else tuple((name, local) for name, local in data["exports"]),
            )
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def store(self, key: str, analysis: FileAnalysis) -> None:
        """Write an analysis atomically; a failed write only loses reuse."""
        data = {
            "imports": [
                {"module": item.module, "symbols": list(item.symbols), "level": item.level}
                for item in analysis.imports
            ],
            "functions": None
            if analysis.functions is None
            else [
                {"name": item.name, "start": item.start, "end": item.end}
                for item in analysis.functions
            ],
            "exports": None
            if analysis.exports is None
            else [list(pair) for pair in analysis.exports],
        }
        path = self._path(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        except OSError:
            return
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            os.replace(temporary, path)
        except OSError:
            Path(temporary).unlink(missing_ok=True)

    def _path(self, key: str) -> Path:
        return self.directory / key[:2] / f"{key}.json"
