"""Fourth round of review findings on PR #9."""

from __future__ import annotations

import json
import time

import pytest

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages.vue import extract_scripts


def test_a_parent_config_created_later_invalidates_the_memorised_scores(tmp_path) -> None:
    """A ``composer.json`` created above ``src/`` after a first computation is seen."""
    project = tmp_path / "proj"
    source = project / "src"
    (source / "Billing").mkdir(parents=True)
    pricing = source / "Billing" / "Pricing.php"
    pricing.write_text("<?php\n\nnamespace Acme\\Billing;\n\nfinal class Pricing {}\n", encoding="utf-8")
    (source / "Checkout.php").write_text(
        "<?php\n\nnamespace Acme;\n\nuse Acme\\Billing\\Pricing;\n\nfinal class Checkout {}\n",
        encoding="utf-8",
    )
    indicator = ImportCountIndicator(language="php", jobs=1)

    before = indicator.compute([str(source)])
    (project / "composer.json").write_text(
        json.dumps({"autoload": {"psr-4": {"Acme\\": "src/"}}}), encoding="utf-8"
    )
    after = indicator.compute([str(source)])

    assert not any(key.startswith(str(pricing.resolve())) for key in before)
    assert any(key.startswith(str(pricing.resolve())) for key in after)


@pytest.mark.parametrize("unit", ["<a", "<script", "<script>"])
def test_many_unfinished_tags_are_scanned_in_linear_time(unit) -> None:
    """Thousands of ``<`` without ``>``, or unclosed scripts, do not trigger rescans."""
    source = unit * 8000

    start = time.perf_counter()
    extract_scripts(source)

    assert time.perf_counter() - start < 0.5
