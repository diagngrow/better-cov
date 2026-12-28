"""A PHP class naming itself is not its own importer (review of #147, round 2)."""

from __future__ import annotations

import json
from pathlib import Path

from better_cov.cli import main


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


_MONEY = """<?php

namespace App;

final class Money
{
    public static function of(int $amount): Money
    {
        return new Money();
    }

    public function plus(): self
    {
        return Money::of(1);
    }
}
"""


def test_a_class_naming_itself_stays_unimportant(tmp_path, monkeypatch) -> None:
    """``new Money()``, ``Money::of()`` and ``: Money`` inside ``Money.php``: no other
    file uses it, so its importance is 0 and it is not untested core."""
    _write(tmp_path / "composer.json", json.dumps({"autoload": {"psr-4": {"App\\": "src/"}}}))
    _write(tmp_path / "src" / "Money.php", _MONEY)
    entry = (
        '<class name="src/Money.php" filename="src/Money.php" line-rate="0"><methods>'
        '<method name="of" signature="()" line-rate="0"><lines><line number="9" hits="0"/>'
        "</lines></method></methods><lines><line number=\"9\" hits=\"0\"/></lines></class>"
    )
    _write(
        tmp_path / "coverage.xml",
        f"<coverage><sources><source>{tmp_path}</source></sources><packages>"
        f'<package name="p"><classes>{entry}</classes></package></packages></coverage>',
    )
    monkeypatch.chdir(tmp_path)

    code = main(
        [
            "--coverage-xml", "coverage.xml",
            "--source-dirs", ".",
            "--language", "php",
            "--output", "out.json",
        ]
    )

    assert code == 0
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    files = {item["file"]: item for item in data["files"]}
    assert files["src/Money.php"]["untested_core"] is False
    functions = {item["file"]: item for item in data["functions"]}
    assert functions["src/Money.php"]["indicator_scores"]["import_count"] == 0.0
