"""The Cobertura report is read one class at a time (spec #147: AC-14, memory); a
report whose ``<sources>`` come after the classes gives the same result."""

from __future__ import annotations

from pathlib import Path

from better_cov.parsers.cobertura import parse_coverage_report

_CLASS = (
    '<class name="App\\Billing\\Pricing" filename="Billing/Pricing.php" line-rate="1">'
    '<methods><method name="rate" line-rate="1"><lines><line number="9" hits="1"/></lines>'
    '</method></methods><lines><line number="9" hits="1"/><line number="12" hits="0"/></lines></class>'
)


def _project(tmp_path: Path) -> Path:
    source = tmp_path / "src" / "Billing" / "Pricing.php"
    source.parent.mkdir(parents=True)
    source.write_text(
        "<?php\n\nnamespace App\\Billing;\n\nfinal class Pricing\n{\n"
        "    public function rate(): int\n    {\n        return 1;\n    }\n}\n",
        encoding="utf-8",
    )
    return tmp_path / "src"


def _parse(tmp_path: Path, name: str, body: str) -> tuple[list[tuple], dict]:
    report = tmp_path / name
    report.write_text(f"<coverage>{body}</coverage>", encoding="utf-8")
    parsed = parse_coverage_report(report, [tmp_path / "src"], language="php", base_dir=tmp_path)
    return [
        (item.file, item.function, item.lines_covered, item.lines_total) for item in parsed.functions
    ], parsed.file_lines


def test_sources_written_after_the_classes_give_the_same_result(tmp_path) -> None:
    _project(tmp_path)
    sources = "<sources><source>/work/src</source></sources>"
    packages = f"<packages><package><classes>{_CLASS}</classes></package></packages>"

    first = _parse(tmp_path, "first.xml", sources + packages)
    last = _parse(tmp_path, "last.xml", packages + sources)

    assert first == last
    assert first[0] == [("src/Billing/Pricing.php", "rate", 1, 1)]
    assert first[1] == {"src/Billing/Pricing.php": (1, 2)}


def test_a_report_read_again_keeps_no_file_named_by_the_aborted_pass(tmp_path) -> None:
    """Without its late ``<sources>``, the first pass names ``a/Billing/Pricing.php``; the
    second one, with them, ``b/Billing/Pricing.php``. Only the second name stays in
    ``file_paths``: a stale one could lengthen later names."""
    for folder in ("a", "b"):
        _project(tmp_path / folder)
    sources = f"<sources><source>{tmp_path / 'b' / 'src'}</source></sources>"
    packages = f"<packages><package><classes>{_CLASS}</classes></package></packages>"
    report = tmp_path / "late.xml"
    report.write_text(f"<coverage>{packages}{sources}</coverage>", encoding="utf-8")

    parsed = parse_coverage_report(report, [tmp_path / "a" / "src"], language="php", base_dir=tmp_path)

    assert list(parsed.file_lines) == ["b/src/Billing/Pricing.php"]
    assert list(parsed.file_paths) == ["b/src/Billing/Pricing.php"]
