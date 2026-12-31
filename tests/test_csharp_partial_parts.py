"""C# partial types: every part counts, however many files declare it (PR #9 review).

A single use of a partial type split over more files than any fixed reserve of
references must still count once for each file declaring one of its parts.
"""

from __future__ import annotations

from pathlib import Path

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages.csharp import CSharpLanguageAdapter
from better_cov.models import FunctionCoverage
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage

_PARTS = 20


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def _part(index: int) -> str:
    return (
        "namespace Acme.Billing;\n\npublic partial class Pricing\n{\n"
        f"    public int Part{index}()\n    {{\n        return {index};\n    }}\n}}\n"
    )


def _project(tmp_path: Path) -> tuple[list[Path], Path]:
    parts = [
        _write(tmp_path / "Billing" / f"Pricing.Part{index:02d}.cs", _part(index))
        for index in range(_PARTS)
    ]
    discount = _write(
        tmp_path / "Billing" / "Discount.cs",
        "namespace Acme.Billing;\n\npublic class Discount\n{\n"
        "    public int Apply()\n    {\n        return 1;\n    }\n}\n",
    )
    _write(
        tmp_path / "Shop" / "Invoice.cs",
        "namespace Acme.Billing;\n\npublic class Invoice\n{\n"
        "    public int Amount()\n    {\n"
        "        return new Pricing().Part0() + new Discount().Apply();\n    }\n}\n",
    )
    return parts, discount


def test_every_part_of_a_large_partial_type_gets_the_same_importance(tmp_path) -> None:
    """A partial type split over 20 files of one directory, used once from another
    file: every part's functions get the same importance as a single-file type."""
    parts, discount = _project(tmp_path)
    functions = [
        FunctionCoverage(str(path), f"Part{index}", 1.0, 1, 1) for index, path in enumerate(parts)
    ]
    functions.append(FunctionCoverage(str(discount), "Apply", 1.0, 1, 1))

    result = compute_weighted_coverage(
        functions=functions,
        indicator_configs=[IndicatorConfig(ImportCountIndicator(language="csharp"))],
        source_dirs=[str(tmp_path)],
    )

    importance = {score.function: score.importance for score in result.functions}
    assert set(importance) == {f"Part{index}" for index in range(_PARTS)} | {"Apply"}
    assert set(importance.values()) == {1.0}


def test_each_part_is_counted_once_per_use(tmp_path) -> None:
    """The indicator counts each declaring file exactly once for the using file."""
    parts, discount = _project(tmp_path)

    scores = ImportCountIndicator(language="csharp").compute([str(tmp_path)])

    expected = {str(path).replace("\\", "/"): 1.0 for path in (*parts, discount)}
    assert scores == expected


def test_resolve_targets_lists_every_part_sorted(tmp_path) -> None:
    """The adapter resolves the use to all the declaring files, in a stable order."""
    parts, discount = _project(tmp_path)
    invoice = (tmp_path / "Shop" / "Invoice.cs").resolve()
    adapter = CSharpLanguageAdapter()
    source_files = sorted(tmp_path.rglob("*.cs"))
    source_files = [path.resolve() for path in source_files]
    (reference,) = adapter.extract_imports(invoice.read_text(encoding="utf-8"), ".cs")

    targets = adapter.resolve_targets(reference.module, invoice, source_files, [tmp_path])

    assert targets == sorted([*parts, discount])
    assert adapter.resolve_import(reference.module, invoice, source_files, [tmp_path]) == targets[0]
