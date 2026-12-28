"""Java support (spec #147: AC-4, AC-7).

The language is selected with ``--language java`` or detected by ``auto``. JaCoCo XML
reports are read directly, without a conversion to Cobertura.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages import FunctionRange, get_language_adapters
from better_cov.models import FunctionCoverage
from better_cov.parsers.cobertura import parse_coverage_xml
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage

_PRICING = """package com.acme.billing;

import java.util.List;

public class Pricing {
    private final int base;

    public Pricing(int base) {
        this.base = base;
    }

    public int compute(int quantity) {
        return base * quantity;
    }

    static class Helper {
        int twice(int value) {
            return value * 2;
        }
    }
}
"""

# Shape of a report written by jacoco-maven-plugin 0.8 (`target/site/jacoco/jacoco.xml`).
_JACOCO_REPORT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<!DOCTYPE report PUBLIC "-//JACOCO//DTD Report 1.1//EN" "report.dtd">
<report name="billing">
  <sessioninfo id="host-1" start="1765180800000" dump="1765180801000"/>
  <package name="com/acme/billing">
    <class name="com/acme/billing/Pricing" sourcefilename="Pricing.java">
      <method name="&lt;init&gt;" desc="(I)V" line="8">
        <counter type="INSTRUCTION" missed="0" covered="6"/>
        <counter type="LINE" missed="0" covered="2"/>
        <counter type="COMPLEXITY" missed="0" covered="1"/>
        <counter type="METHOD" missed="0" covered="1"/>
      </method>
      <method name="compute" desc="(I)I" line="13">
        <counter type="INSTRUCTION" missed="4" covered="0"/>
        <counter type="LINE" missed="1" covered="0"/>
        <counter type="COMPLEXITY" missed="1" covered="0"/>
        <counter type="METHOD" missed="1" covered="0"/>
      </method>
      <counter type="INSTRUCTION" missed="4" covered="6"/>
      <counter type="LINE" missed="1" covered="2"/>
      <counter type="METHOD" missed="1" covered="1"/>
      <counter type="CLASS" missed="0" covered="1"/>
    </class>
    <sourcefile name="Pricing.java">
      <line nr="8" mi="0" ci="3" mb="0" cb="0"/>
      <line nr="9" mi="0" ci="3" mb="0" cb="0"/>
      <line nr="13" mi="4" ci="0" mb="0" cb="0"/>
      <counter type="LINE" missed="1" covered="2"/>
    </sourcefile>
  </package>
</report>
"""


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def _java_adapter():
    """Return the adapter selected by ``--language java``."""
    return get_language_adapters("java")[0]


def test_java_function_ranges_use_class_qualified_names() -> None:
    """AC-7: methods are extracted with their class, nested classes included."""
    ranges = _java_adapter().extract_function_ranges(_PRICING, ".java")

    assert FunctionRange("Pricing.compute", 12, 14) in ranges
    assert FunctionRange("Pricing.Helper.twice", 17, 19) in ranges


def test_auto_detects_java_sources() -> None:
    """AC-4: ``auto`` selects the Java adapter from the ``.java`` extension."""
    adapters = get_language_adapters("auto")

    assert any(".java" in adapter.extensions for adapter in adapters)


@pytest.mark.parametrize("language", ["java", "auto"])
def test_imported_classes_weigh_by_importers_across_maven_modules(tmp_path, language) -> None:
    """AC-7: class imports, static imports included, count for the class they target,
    in a Maven project split into several modules."""
    _write(tmp_path / "pom.xml", "<project><modules><module>billing</module>"
           "<module>app</module></modules></project>\n")
    billing = tmp_path / "billing" / "src" / "main" / "java" / "com" / "acme" / "billing"
    app = tmp_path / "app" / "src" / "main" / "java" / "com" / "acme" / "app"
    pricing = _write(billing / "Pricing.java", _PRICING)
    discounts = _write(
        billing / "Discounts.java",
        "package com.acme.billing;\n\npublic final class Discounts {\n"
        "    public static int apply(int value) {\n        return value - 1;\n    }\n}\n",
    )
    _write(
        app / "Checkout.java",
        "package com.acme.app;\n\nimport com.acme.billing.Pricing;\n"
        "import static com.acme.billing.Discounts.apply;\nimport java.util.List;\n\n"
        "public class Checkout {\n    int total() {\n"
        "        return apply(new Pricing(2).compute(3));\n    }\n}\n",
    )
    invoice = _write(
        app / "Invoice.java",
        "package com.acme.app;\n\nimport com.acme.billing.Pricing;\n\n"
        "public class Invoice {\n    int amount() {\n"
        "        return new Pricing(1).compute(1);\n    }\n}\n",
    )
    functions = [
        FunctionCoverage(str(pricing), "Pricing.compute", 1.0, 1, 1),
        FunctionCoverage(str(discounts), "Discounts.apply", 1.0, 1, 1),
        FunctionCoverage(str(invoice), "Invoice.amount", 0.0, 0, 1),
    ]

    result = compute_weighted_coverage(
        functions=functions,
        indicator_configs=[IndicatorConfig(ImportCountIndicator(language=language))],
        source_dirs=[str(tmp_path)],
    )

    importance = {score.function: score.importance for score in result.functions}
    assert importance["Pricing.compute"] == 1.0  # Checkout and Invoice
    assert importance["Discounts.apply"] == 0.5  # static import in Checkout
    assert importance["Invoice.amount"] == 0.1  # never imported: floor importance


@pytest.mark.parametrize("language", ["java", "auto"])
def test_jacoco_report_is_read_directly(tmp_path, language) -> None:
    """AC-7: a JaCoCo XML report gives per-method coverage, without conversion."""
    report = _write(tmp_path / "jacoco.xml", _JACOCO_REPORT)

    functions = parse_coverage_xml(report, source_roots=[tmp_path], language=language)

    by_method = {
        item.function.rsplit(".", 1)[-1]: (item.line_rate, item.lines_covered, item.lines_total)
        for item in functions
    }
    assert {item.file for item in functions} == {"com/acme/billing/Pricing.java"}
    # Constructors are named after their class (spec #147, AC-10: decision of the
    # developer at PAUSE-HUMAINE-1, this assertion only).
    assert by_method == {"Pricing": (1.0, 2, 2), "compute": (0.0, 0, 1)}
