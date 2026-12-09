"""C# partial types split over several folders of one project (PR #9 review).

Every part of one type counts, whatever its folder; the importer's project only wins
when several projects declare the same fully qualified name.
"""

from __future__ import annotations

from pathlib import Path

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages.csharp import CSharpLanguageAdapter
from better_cov.models import FunctionCoverage
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage

_PROJECT = '<Project Sdk="Microsoft.NET.Sdk">\n</Project>\n'
_FLOOR = 0.1
_INVOICE = (
    "namespace Acme.Billing;\n\npublic class Invoice\n{\n"
    "    public int Amount()\n    {\n        return new Pricing().Compute();\n    }\n}\n"
)


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def _pricing(method: str, *, partial: bool = True) -> str:
    modifier = "partial " if partial else ""
    return (
        f"namespace Acme.Billing;\n\npublic {modifier}class Pricing\n{{\n"
        f"    public int {method}()\n    {{\n        return 1;\n    }}\n}}\n"
    )


def _importance(tmp_path: Path, functions: list[FunctionCoverage]) -> dict[str, float]:
    result = compute_weighted_coverage(
        functions=functions,
        indicator_configs=[IndicatorConfig(ImportCountIndicator(language="csharp"))],
        source_dirs=[str(tmp_path)],
    )
    return {score.function: score.importance for score in result.functions}


def _targets(tmp_path: Path, importer: Path) -> list[Path]:
    adapter = CSharpLanguageAdapter()
    source_files = sorted(path.resolve() for path in tmp_path.rglob("*.cs"))
    (reference,) = adapter.extract_imports(importer.read_text(encoding="utf-8"), ".cs")
    return adapter.resolve_targets(reference.module, importer, source_files, [tmp_path])


def test_parts_of_one_type_in_several_folders_all_count(tmp_path) -> None:
    """``Billing/Pricing.cs`` and ``Shared/Pricing.Extra.cs`` declare parts of the same
    type in one project: a use from ``Billing/Invoice.cs`` counts for both."""
    _write(tmp_path / "Acme.Billing.csproj", _PROJECT)
    main = _write(tmp_path / "Billing" / "Pricing.cs", _pricing("Compute"))
    extra = _write(tmp_path / "Shared" / "Pricing.Extra.cs", _pricing("Tax"))
    invoice = _write(tmp_path / "Billing" / "Invoice.cs", _INVOICE)

    importance = _importance(
        tmp_path,
        [
            FunctionCoverage(str(main), "Compute", 1.0, 1, 1),
            FunctionCoverage(str(extra), "Tax", 1.0, 1, 1),
        ],
    )

    assert importance == {"Compute": 1.0, "Tax": 1.0}
    assert _targets(tmp_path, invoice) == sorted([main, extra])


def test_parts_in_several_folders_count_without_any_project_file(tmp_path) -> None:
    """Without ``.csproj``, the scanned files form one group: every part is kept."""
    main = _write(tmp_path / "Billing" / "Pricing.cs", _pricing("Compute"))
    extra = _write(tmp_path / "Shared" / "Deep" / "Pricing.Extra.cs", _pricing("Tax"))
    invoice = _write(tmp_path / "Billing" / "Invoice.cs", _INVOICE)

    assert _targets(tmp_path, invoice) == sorted([main, extra])


def test_same_name_in_two_projects_counts_for_the_importer_project_only(tmp_path) -> None:
    """``Acme.Billing.Pricing`` declared by two projects: only the importer's project
    counts, even when the other project's file shares a longer folder prefix."""
    _write(tmp_path / "App" / "App.csproj", _PROJECT)
    own = _write(tmp_path / "App" / "Shared" / "Pricing.cs", _pricing("OwnCompute", partial=False))
    _write(tmp_path / "App" / "Billing" / "Other" / "Other.csproj", _PROJECT)
    other = _write(
        tmp_path / "App" / "Billing" / "Other" / "Pricing.cs",
        _pricing("OtherCompute", partial=False),
    )
    invoice = _write(tmp_path / "App" / "Billing" / "Invoice.cs", _INVOICE)

    importance = _importance(
        tmp_path,
        [
            FunctionCoverage(str(own), "OwnCompute", 1.0, 1, 1),
            FunctionCoverage(str(other), "OtherCompute", 1.0, 1, 1),
        ],
    )

    assert importance == {"OwnCompute": 1.0, "OtherCompute": _FLOOR}
    assert _targets(tmp_path, invoice) == [own]


def test_same_name_in_two_other_projects_keeps_the_nearest_one(tmp_path) -> None:
    """When neither declaring project is the importer's, the nearest project wins and
    keeps all its parts, whatever their folders."""
    _write(tmp_path / "Libs" / "Near" / "Near.csproj", _PROJECT)
    near_main = _write(tmp_path / "Libs" / "Near" / "A" / "Pricing.cs", _pricing("Compute"))
    near_extra = _write(tmp_path / "Libs" / "Near" / "B" / "Pricing.Extra.cs", _pricing("Tax"))
    _write(tmp_path / "Far" / "Far.csproj", _PROJECT)
    _write(tmp_path / "Far" / "Pricing.cs", _pricing("FarCompute"))
    _write(tmp_path / "Libs" / "App" / "App.csproj", _PROJECT)
    invoice = _write(tmp_path / "Libs" / "App" / "Invoice.cs", _INVOICE)

    assert _targets(tmp_path, invoice) == sorted([near_main, near_extra])
