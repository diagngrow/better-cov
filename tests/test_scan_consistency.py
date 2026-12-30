"""What a scan keeps for the coverage report stays true to the files on disk."""

from __future__ import annotations

from pathlib import Path

from better_cov.indicators import import_count
from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages.base import known_analysis
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_a_file_changed_during_the_scan_is_read_again(tmp_path, monkeypatch) -> None:
    source = _write(tmp_path / "src/a.py", "def before():\n    return 1\n")
    analyse = import_count.analyse_source_file

    def analyse_then_change(path, *args):
        analysis = analyse(path, *args)
        _write(path, "\n\ndef after_the_change():\n    return 2\n")
        return analysis

    monkeypatch.setattr(import_count, "analyse_source_file", analyse_then_change)
    ImportCountIndicator(language="python").compute([str(tmp_path / "src")])

    assert known_analysis(source, "python") is None


def test_linked_python_files_resolve_from_their_own_folder(tmp_path) -> None:
    """Two links to one real folder import the ``helper`` next to each link."""
    src = tmp_path / "src"
    for name in ("first", "second"):
        _write(tmp_path / f"shared/{name}.py", "from .helper import run\n\nrun()\n")
    for folder, target in (("a", "first"), ("b", "second")):
        _write(src / folder / "__init__.py", "")
        _write(src / folder / "helper.py", "def run():\n    return 1\n")
        (src / folder / "link.py").symlink_to(tmp_path / f"shared/{target}.py")

    scores = ImportCountIndicator(language="python").compute([str(src)])

    assert {Path(key.split("::")[0]).parent.name for key, score in scores.items() if score} == {"a", "b"}


class _Indicator:
    name = "fixed"

    def compute(self, source_dirs):
        return {"src/Used.java": 1.0, "src/Unused.java": 0.0}


def test_files_without_any_function_keep_their_importance() -> None:
    result = compute_weighted_coverage(
        [],
        [IndicatorConfig(_Indicator(), 1.0)],
        ["src"],
        file_lines={"src/Used.java": (0, 1), "src/Unused.java": (0, 1)},
    )

    assert {f.file: f.importance_percentile for f in result.files} == {
        "src/Unused.java": 0.0,
        "src/Used.java": 1.0,
    }
    assert [f.file for f in result.files if f.untested_core] == ["src/Used.java"]
    assert (result.global_score, result.raw_coverage, result.functions) == (0.0, 0.0, [])
