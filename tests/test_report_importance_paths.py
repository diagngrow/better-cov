"""A report file gets the importance of its own scanned file (spec #147: AC-7, D-2).

The JSON export names located files relative to the repository, but importance is
looked up with their complete path: a short name such as ``Pricing.php`` must not take
the importance of ``Legacy/Pricing.php``, of which it is a path suffix.
"""

from __future__ import annotations

import json
from pathlib import Path

from better_cov.cli import main


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _php_class(namespace: str, name: str, head: str = "") -> str:
    return (
        f"<?php\n\nnamespace {namespace};\n\n{head}class {name}\n{{\n"
        "    public function value(): int\n    {\n        return 1;\n    }\n}\n"
    )


def _class_entry(filename: str) -> str:
    return (
        f'<class name="{filename}" filename="{filename}" line-rate="0">'
        '<methods><method name="value" signature="()" line-rate="0"><lines>'
        '<line number="9" hits="0"/></lines></method></methods>'
        '<lines><line number="9" hits="0"/></lines></class>'
    )


def test_a_short_file_name_does_not_take_the_importance_of_a_longer_homonym(
    tmp_path, monkeypatch
) -> None:
    """Run from the project root with ``--source-dirs .``: ``Pricing.php`` (used by no
    one) stays unimportant, ``Legacy/Pricing.php`` (three importers) is the most
    important file."""
    _write(tmp_path / "composer.json", json.dumps({"autoload": {"psr-4": {"App\\": ""}}}))
    _write(tmp_path / "Pricing.php", _php_class("App", "Pricing"))
    _write(tmp_path / "Legacy" / "Pricing.php", _php_class("App\\Legacy", "Pricing"))
    for user in ("Cart", "Order", "Invoice"):
        _write(
            tmp_path / "Users" / f"{user}.php",
            _php_class("App\\Users", user, "use App\\Legacy\\Pricing;\n\n"),
        )
    classes = "".join(_class_entry(name) for name in ("Pricing.php", "Legacy/Pricing.php"))
    _write(
        tmp_path / "coverage.xml",
        f"<coverage><sources><source>{tmp_path}</source></sources><packages>"
        f'<package name="p"><classes>{classes}</classes></package></packages></coverage>',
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
    assert set(files) == {"Pricing.php", "Legacy/Pricing.php"}
    assert files["Legacy/Pricing.php"]["importance_percentile"] == 1.0
    assert files["Legacy/Pricing.php"]["untested_core"] is True
    assert files["Pricing.php"]["importance_percentile"] == 0.0
    assert files["Pricing.php"]["untested_core"] is False
    functions = {item["file"]: item for item in data["functions"]}
    assert functions["Pricing.php"]["indicator_scores"]["import_count"] == 0.0
    assert functions["Legacy/Pricing.php"]["indicator_scores"]["import_count"] > 0.0
