"""Two C# classes of one name in two namespaces of a file stay apart (spec #147: AC-10)."""

from __future__ import annotations

import json
from pathlib import Path

from better_cov.cli import main
from better_cov.parsers.method_names import (
    CSHARP_CONSTRUCTORS,
    ReportedMethod,
    merge_methods,
)


def _write(path: Path, content: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_homonymous_classes_of_two_namespaces_of_one_file_stay_two_functions(
    tmp_path, monkeypatch
) -> None:
    """``A.Job.Run`` covered and ``B.Job.Run`` not covered, in ``src/Two.cs``: two
    functions, named with their namespace since ``Job.Run`` alone is ambiguous."""
    _write(
        tmp_path / "src/Two.cs",
        "namespace A\n{\n    class Job\n    {\n        void Run()\n        {\n        }\n    }\n}\n"
        "namespace B\n{\n    class Job\n    {\n        void Run()\n        {\n        }\n    }\n}\n",
    )

    def cls(name: str, line: int, hits: int) -> str:
        return (
            f'<class name="{name}" filename="Two.cs" line-rate="{hits}"><methods>'
            f'<method name="Run" signature="()" line-rate="{hits}"><lines>'
            f'<line number="{line}" hits="{hits}"/></lines></method></methods>'
            f'<lines><line number="{line}" hits="{hits}"/></lines></class>'
        )

    _write(
        tmp_path / "coverage.cobertura.xml",
        "<coverage><sources><source>/work/src/</source></sources><packages><package><classes>"
        f"{cls('A.Job', 6, 1)}{cls('B.Job', 15, 0)}</classes></package></packages></coverage>",
    )
    monkeypatch.chdir(tmp_path)

    assert (
        main(
            [
                "--coverage-xml",
                "coverage.cobertura.xml",
                "--source-dirs",
                "src",
                "--language",
                "csharp",
                "--output",
                "out.json",
            ]
        )
        == 0
    )

    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    functions = sorted(
        (item["function"], item["lines_covered"], item["lines_total"])
        for item in data["functions"]
    )
    assert functions == [("A.Job.Run", 1, 1), ("B.Job.Run", 0, 1)]


def test_the_namespace_is_shown_only_when_the_short_class_name_is_ambiguous() -> None:
    """``A.Job`` and ``B.Job`` are grouped by full name; ``A.Other`` keeps its short name."""

    def method(full: str, name: str, covered: int) -> ReportedMethod:
        return ReportedMethod(
            full.rsplit(".", 1)[-1],
            name,
            (),
            False,
            1,
            float(covered),
            covered,
            1,
            qualified_owner=full,
        )

    functions = merge_methods(
        "Two.cs",
        [
            method("A.Job", "Run", 1),
            method("B.Job", "Run", 0),
            method("A.Other", "Run", 1),
            method("A.Job", "Stop", 1),
        ],
        qualified=False,
        constructors=CSHARP_CONSTRUCTORS,
    )

    assert [(f.function, f.lines_covered) for f in functions] == [
        ("A.Job.Run", 1),
        ("B.Job.Run", 0),
        ("Other.Run", 1),
        ("Stop", 1),
    ]
