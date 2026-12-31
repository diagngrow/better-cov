"""A warm cache is read in the main process: no worker starts for analyses already
stored, and the result does not change (spec #147: AC-15, AC-17)."""

from __future__ import annotations

import concurrent.futures
import json
from pathlib import Path

from better_cov.cli import main
from better_cov.indicators.import_count import ImportCountIndicator

_MODULES = 70


def _project(tmp_path: Path) -> Path:
    package = tmp_path / "src" / "pkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    for index in range(_MODULES):
        imports = "from pkg.mod0 import run as first\n" if index else ""
        (package / f"mod{index}.py").write_text(
            imports + "def run():\n    return 1\n", encoding="utf-8"
        )
    classes = "".join(
        f'<class filename="pkg/mod{index}.py"><lines><line number="2" hits="1"/></lines></class>'
        for index in range(_MODULES)
    )
    (tmp_path / "coverage.xml").write_text(
        f"<coverage><packages><package><classes>{classes}</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    return tmp_path / "src"


def _run(tmp_path: Path, source: Path, output: str) -> dict:
    assert (
        main(
            [
                "--coverage-xml", str(tmp_path / "coverage.xml"),
                "--source-dirs", str(source),
                "--language", "python",
                "--output", output,
                "--jobs", "4",
                "--cache-dir", str(tmp_path / "cache"),
            ]
        )
        == 0
    )
    data = json.loads((tmp_path / output).read_text(encoding="utf-8"))
    data.pop("generated_at")
    return data


def test_warm_cache_starts_no_worker_and_changes_nothing(tmp_path, monkeypatch, capsys) -> None:
    assert _MODULES > ImportCountIndicator.PARALLEL_MIN_FILES
    source = _project(tmp_path)
    monkeypatch.chdir(tmp_path)
    pools: list[int] = []
    real_pool = concurrent.futures.ProcessPoolExecutor

    class SpyPool(real_pool):  # type: ignore[misc,valid-type]
        def __init__(self, *args, **kwargs) -> None:
            pools.append(kwargs.get("max_workers") or 0)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", SpyPool)

    cold = _run(tmp_path, source, "cold.json")
    assert pools == [4]

    warm = _run(tmp_path, source, "warm.json")
    assert pools == [4]
    assert warm == cold


def test_a_partly_warm_cache_only_sends_the_changed_files_to_workers(
    tmp_path, monkeypatch, capsys
) -> None:
    """After 5 files change, only they are analysed again: too few for workers."""
    source = _project(tmp_path)
    monkeypatch.chdir(tmp_path)
    _run(tmp_path, source, "first.json")
    for index in range(1, 6):
        path = source / "pkg" / f"mod{index}.py"
        path.write_text(path.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    pools: list[int] = []
    real_pool = concurrent.futures.ProcessPoolExecutor

    class SpyPool(real_pool):  # type: ignore[misc,valid-type]
        def __init__(self, *args, **kwargs) -> None:
            pools.append(kwargs.get("max_workers") or 0)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", SpyPool)

    data = _run(tmp_path, source, "second.json")

    assert pools == []
    importance = {item["file"]: item["importance"] for item in data["functions"]}
    assert importance["pkg/mod0.py"] == 1.0
