"""Language selection on the command line (spec #147: AC-4)."""

from __future__ import annotations

import pytest

from better_cov.cli import build_parser
from better_cov.languages import detect_language_adapter


@pytest.mark.parametrize("language", ["java", "php", "csharp"])
def test_new_languages_are_accepted(language) -> None:
    """AC-4: ``--language`` accepts java, php and csharp."""
    assert build_parser().parse_args(["--language", language]).language == language


def test_vue_is_not_a_separate_language_value() -> None:
    """AC-4: Vue is read with javascript, typescript and auto, never as its own value."""
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--language", "vue"])


def test_auto_detects_every_language_of_a_mixed_repository() -> None:
    """AC-4: in a repository mixing languages, ``auto`` picks the adapter of each file."""
    detected = {
        filename: getattr(detect_language_adapter(filename, "auto"), "name", None)
        for filename in (
            "api/app.py",
            "web/src/main.ts",
            "web/src/App.vue",
            "server/src/main/java/com/acme/App.java",
            "legacy/src/Controller.php",
            "dotnet/src/Program.cs",
        )
    }

    assert detected["api/app.py"] == "python"
    assert detected["web/src/main.ts"] == "typescript"
    assert detected["web/src/App.vue"] is not None
    assert detected["server/src/main/java/com/acme/App.java"] == "java"
    assert detected["legacy/src/Controller.php"] == "php"
    assert detected["dotnet/src/Program.cs"] == "csharp"
