"""Second round of review findings on PR #9 (file counters, project files, Vue tags)."""

from __future__ import annotations

import json

from better_cov.cli import main
from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages.vue import extract_scripts


def test_file_coverage_counts_lines_outside_methods(tmp_path, monkeypatch, capsys) -> None:
    """A file's coverage uses the report's file lines, not only the methods' lines."""
    source = tmp_path / "src"
    source.mkdir()
    (source / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    uncovered = "".join(f'<line number="{number}" hits="0"/>' for number in range(3, 12))
    (tmp_path / "coverage.xml").write_text(
        '<coverage><packages><package><classes><class filename="app.py">'
        '<methods><method name="run" line-rate="1"><lines><line number="1" hits="1"/>'
        "</lines></method></methods>"
        f'<lines><line number="1" hits="1"/>{uncovered}</lines>'
        "</class></classes></package></packages></coverage>",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    assert main(["--coverage-xml", "coverage.xml", "--source-dirs", str(source),
                 "--language", "python", "--output", "out.json"]) == 0

    files = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))["files"]
    assert (files[0]["lines_covered"], files[0]["lines_total"]) == (1, 10)
    assert files[0]["line_rate"] == 0.1


def test_a_new_project_file_invalidates_the_memorised_scores(tmp_path) -> None:
    """Adding a ``.csproj`` changes C# project boundaries, hence the resolved imports."""
    project = tmp_path / "proj"
    (project / "First").mkdir(parents=True)
    (project / "B").mkdir()
    (project / "Proj.csproj").write_text("<Project />\n", encoding="utf-8")
    (project / "GlobalUsings.cs").write_text("global using First;\n", encoding="utf-8")
    (project / "First" / "Pricing.cs").write_text(
        "namespace First;\n\npublic class Pricing\n{\n}\n", encoding="utf-8"
    )
    (project / "B" / "Checkout.cs").write_text(
        "namespace Shop;\n\npublic class Checkout\n{\n    private Pricing _p = new Pricing();\n}\n",
        encoding="utf-8",
    )
    indicator = ImportCountIndicator(language="csharp", jobs=1)
    pricing = str((project / "First" / "Pricing.cs").resolve())

    before = indicator.compute([str(project)])
    (project / "B" / "B.csproj").write_text("<Project />\n", encoding="utf-8")
    after = indicator.compute([str(project)])

    assert any(key.startswith(pricing) for key in before)
    assert not any(key.startswith(pricing) for key in after)


def test_a_comment_marker_inside_an_attribute_value_is_not_a_comment() -> None:
    """``<!--`` inside a quoted attribute value must not hide the following script."""
    source = (
        "<template>\n"
        '  <div title="before <!-- after">{{ value }}</div>\n'
        "</template>\n"
        '<script setup lang="ts">\n'
        "function run(): number {\n"
        "  return 1\n"
        "}\n"
        "</script>\n"
    )

    scripts = extract_scripts(source)

    assert [script.lang for script in scripts] == ["ts"]
    assert scripts[0].source.splitlines()[4] == "function run(): number {"
