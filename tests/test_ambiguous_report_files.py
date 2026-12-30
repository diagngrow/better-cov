"""A report entry that may describe several files is never given to one of them."""

from __future__ import annotations

from pathlib import Path

from better_cov.parsers.cobertura import parse_coverage_report


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _php_report(root: Path, *sources: str) -> Path:
    return _write(
        root / "coverage.xml",
        "<coverage><sources>"
        + "".join(f"<source>{source}</source>" for source in sources)
        + '</sources><packages><package><classes><class name="C" filename="Config.php">'
        '<lines><line number="3" hits="1"/></lines></class></classes></package></packages></coverage>',
    )


_PHP = "<?php\nfunction run() {\n  return 1;\n}\n"


def _php_files(root: Path, report: Path) -> set[str]:
    found = parse_coverage_report(report, source_roots=[root], language="php", base_dir=root)
    return {f.file for f in found.functions} | set(found.file_lines)


def test_two_report_sources_holding_the_entry_locate_nothing(tmp_path) -> None:
    _write(tmp_path / "a/src/Config.php", _PHP)
    _write(tmp_path / "b/src/Config.php", _PHP)

    assert _php_files(tmp_path, _php_report(tmp_path, "a/src", "b/src")) == {"Config.php"}


def test_a_source_written_twice_is_not_ambiguous(tmp_path) -> None:
    _write(tmp_path / "a/src/Config.php", _PHP)

    assert _php_files(tmp_path, _php_report(tmp_path, "a/src", str(tmp_path / "a/src"))) == {
        "a/src/Config.php"
    }


def test_a_report_source_wins_over_the_folder_of_the_report(tmp_path) -> None:
    _write(tmp_path / "a/src/Config.php", _PHP)
    _write(tmp_path / "Config.php", _PHP)

    assert _php_files(tmp_path, _php_report(tmp_path, "a/src")) == {"a/src/Config.php"}


def test_a_local_source_wins_over_a_container_one(tmp_path) -> None:
    _write(tmp_path / "src/Config.php", _PHP)
    _write(tmp_path / "other/Config.php", _PHP)

    assert _php_files(
        tmp_path, _php_report(tmp_path, str(tmp_path / "src"), "/container/code")
    ) == {"src/Config.php"}


def _group(name: str, content: str) -> str:
    return f'<group name="{name}">{content}</group>'


def _package(covered: int, missed: int) -> str:
    counter = f'<counter type="LINE" missed="{missed}" covered="{covered}"/>'
    return (
        '<package name="p"><class name="p/Pricing" sourcefilename="Pricing.java">'
        f'<method name="rate" desc="()I" line="3">{counter}</method></class>'
        f'<sourcefile name="Pricing.java">{counter}</sourcefile></package>'
    )


def test_nested_groups_of_the_same_name_keep_their_own_files(tmp_path) -> None:
    _write(tmp_path / "a/shared/src/main/java/p/Pricing.java", "package p;\nclass Pricing {}\n")
    report = _write(
        tmp_path / "jacoco.xml",
        '<report name="all">'
        + _group("a", _group("shared", _package(1, 0)))
        + _group("b", _group("shared", _package(0, 4)))
        + "</report>",
    )

    found = parse_coverage_report(report, source_roots=[tmp_path], language="java", base_dir=tmp_path)

    assert found.file_lines == {
        "a/shared/src/main/java/p/Pricing.java": (1, 1),
        "b/shared/p/Pricing.java": (0, 4),
    }
