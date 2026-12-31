"""Parallel analysis really runs in worker processes and changes nothing (review of PR #9)."""

from __future__ import annotations

import concurrent.futures
import json
from pathlib import Path

from better_cov.cli import main
from better_cov.indicators.import_count import ImportCountIndicator

_MODULES = 70  # above ImportCountIndicator.PARALLEL_MIN_FILES


def _project(tmp_path: Path) -> Path:
    """Write ``pkg/mod<i>.py`` where each module imports the previous ones' functions."""
    package = tmp_path / "src" / "pkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    for index in range(_MODULES):
        imports = "".join(f"from pkg.mod{other} import run as run{other}\n" for other in range(index))
        (package / f"mod{index}.py").write_text(
            imports + "def run():\n    return 1\n", encoding="utf-8"
        )
    classes = "".join(
        f'<class filename="pkg/mod{index}.py"><lines>'
        f'<line number="{index + 1}" hits="1"/><line number="{index + 2}" hits="{index % 2}"/>'
        "</lines></class>"
        for index in range(_MODULES)
    )
    (tmp_path / "coverage.xml").write_text(
        f"<coverage><packages><package><classes>{classes}</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    return tmp_path / "src"


def _json(tmp_path: Path, monkeypatch, source: Path, jobs: int) -> dict:
    monkeypatch.chdir(tmp_path)
    assert (
        main(
            [
                "--coverage-xml", str(tmp_path / "coverage.xml"),
                "--source-dirs", str(source),
                "--language", "python",
                "--output", f"out{jobs}.json",
                "--jobs", str(jobs),
            ]
        )
        == 0
    )
    data = json.loads((tmp_path / f"out{jobs}.json").read_text(encoding="utf-8"))
    data.pop("generated_at")
    return data


def test_workers_give_the_same_result_as_a_sequential_run(tmp_path, monkeypatch, capsys) -> None:
    """With more files than the parallel threshold, workers start and lose no import."""
    assert _MODULES > ImportCountIndicator.PARALLEL_MIN_FILES
    source = _project(tmp_path)
    pools: list[int] = []
    real_pool = concurrent.futures.ProcessPoolExecutor

    class SpyPool(real_pool):  # type: ignore[misc,valid-type]
        def __init__(self, *args, **kwargs) -> None:
            pools.append(kwargs.get("max_workers") or 0)
            super().__init__(*args, **kwargs)

    sequential = _json(tmp_path, monkeypatch, source, jobs=1)
    assert pools == []

    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", SpyPool)
    parallel = _json(tmp_path, monkeypatch, source, jobs=4)

    assert pools == [4]
    assert parallel == sequential
    importance = {item["file"]: item["importance"] for item in sequential["functions"]}
    # mod0 is imported by the 69 other modules, mod69 by none.
    assert importance["pkg/mod0.py"] == 1.0
    assert importance["pkg/mod69.py"] == 0.1
