"""Java adapter: regressions found in review (spec #147, AC-7).

Imports are resolved through the public adapter and import-count indicator APIs.
"""

from __future__ import annotations

from pathlib import Path

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages import ImportReference, get_language_adapters
from better_cov.models import FunctionCoverage
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage

_PRICING = "package p;\n\npublic class Pricing {\n    int compute() {\n        return 1;\n    }\n}\n"


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def _java_adapter():
    """Return the adapter selected by ``--language java``."""
    return get_language_adapters("java")[0]


class _CountingList(list):
    """A file list that counts how many times it is traversed."""

    def __init__(self, items) -> None:
        super().__init__(items)
        self.iterations = 0

    def __iter__(self):
        self.iterations += 1
        return super().__iter__()


def test_spaced_import_names_the_class_from_its_identifiers() -> None:
    """``import p . Pricing;`` names ``p.Pricing``, spaces and comments aside."""
    source = "import p . /* billing */ Pricing;\nimport static p . Discounts . apply;\n"

    imports = _java_adapter().extract_imports(source, ".java")

    assert imports == [ImportReference("p.Pricing"), ImportReference("p.Discounts")]


def test_same_class_in_several_modules_counts_for_the_importers_module(tmp_path) -> None:
    """Each module's import counts for its own ``p/Pricing.java``, whatever the scan order."""
    pricing_a = _write(tmp_path / "a" / "src" / "main" / "java" / "p" / "Pricing.java", _PRICING)
    pricing_b = _write(tmp_path / "b" / "src" / "main" / "java" / "p" / "Pricing.java", _PRICING)
    _write(
        tmp_path / "b" / "src" / "main" / "java" / "q" / "Checkout.java",
        "package q;\n\nimport p.Pricing;\n\npublic class Checkout {\n}\n",
    )
    functions = [
        FunctionCoverage(str(pricing_a), "Pricing.compute", 1.0, 1, 1),
        FunctionCoverage(str(pricing_b), "Pricing.compute", 1.0, 1, 1),
    ]

    result = compute_weighted_coverage(
        functions=functions,
        indicator_configs=[IndicatorConfig(ImportCountIndicator(language="java"))],
        source_dirs=[str(tmp_path)],
    )

    importance = {score.file: score.importance for score in result.functions}
    assert importance[str(pricing_b)] == 1.0
    assert importance[str(pricing_a)] == 0.1  # never imported: floor importance


def test_nearest_module_wins_regardless_of_file_order(tmp_path) -> None:
    """The resolution does not depend on the order of the scanned files."""
    pricing_a = tmp_path / "a" / "p" / "Pricing.java"
    pricing_b = tmp_path / "b" / "p" / "Pricing.java"
    importer = tmp_path / "b" / "q" / "Checkout.java"
    adapter = _java_adapter()

    for files in ([pricing_a, pricing_b, importer], [importer, pricing_b, pricing_a]):
        assert adapter.resolve_import("p.Pricing", importer, files, [tmp_path]) == pricing_b


def test_index_is_built_once_per_scan(tmp_path) -> None:
    """Resolutions of one scan reuse the index instead of traversing every file again."""
    files = _CountingList(tmp_path / f"m{number}" / "p" / f"C{number}.java" for number in range(50))
    adapter = _java_adapter()

    resolved = [
        adapter.resolve_import(f"p.C{number}", files[0], files, [tmp_path]) for number in range(50)
    ]

    assert resolved == list(files)
    assert files.iterations <= 2  # one index build, plus the comparison above


def test_index_follows_a_new_file_list(tmp_path) -> None:
    """A different scan, or a list that grew, is indexed again."""
    first = [tmp_path / "p" / "Pricing.java"]
    adapter = _java_adapter()
    assert adapter.resolve_import("p.Pricing", first[0], first, [tmp_path]) == first[0]

    second = [tmp_path / "p" / "Invoice.java"]
    assert adapter.resolve_import("p.Pricing", second[0], second, [tmp_path]) is None
    second.append(tmp_path / "p" / "Pricing.java")
    assert adapter.resolve_import("p.Pricing", second[0], second, [tmp_path]) == second[1]


def test_nested_class_of_a_lowercase_outer_class_resolves_to_its_file(tmp_path) -> None:
    """``p.outer.Inner`` counts for ``p/outer.java``: casing is a convention, not a rule."""
    outer = tmp_path / "p" / "outer.java"
    importer = tmp_path / "q" / "Checkout.java"

    resolved = _java_adapter().resolve_import("p.outer.Inner", importer, [outer, importer], [tmp_path])

    assert resolved == outer
