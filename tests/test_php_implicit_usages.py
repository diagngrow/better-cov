"""PHP classes used without a ``use`` import (spec #147: AC-5).

A class counts for every file that uses it: through ``use``, but also from the same
namespace (no import needed), by its fully qualified name ``\\App\\...``, or as a trait
pulled into a class body.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.languages.php import PhpLanguageAdapter
from better_cov.models import FunctionCoverage
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def _composer(root: Path) -> None:
    _write(root / "composer.json", json.dumps({"autoload": {"psr-4": {"App\\": "src/"}}}))


def _class(root: Path, namespace: str, name: str, body: str = "", head: str = "", kind: str = "class") -> Path:
    relative = namespace.removeprefix("App\\").replace("\\", "/")
    return _write(
        root / "src" / relative / f"{name}.php",
        f"<?php\n\nnamespace {namespace};\n\n{head}{kind} {name}\n{{\n"
        f"    public function value(): int\n    {{\n        return 1;\n    }}\n{body}}}\n",
    )


def _import_scores(root: Path, classes: list[Path]) -> dict[str, float]:
    """The raw ``import_count`` score of each class's ``value`` method, by class name."""
    result = compute_weighted_coverage(
        functions=[FunctionCoverage(str(path), "value", 1.0, 1, 1) for path in classes],
        indicator_configs=[IndicatorConfig(ImportCountIndicator(language="php"))],
        source_dirs=[str(root / "src")],
    )
    return {
        Path(score.file).stem: score.indicator_scores["import_count"] for score in result.functions
    }


def test_class_of_the_same_namespace_counts_without_use(tmp_path) -> None:
    """TEST-BCOV-22 — AC-5: ``App\\Billing\\Invoice`` uses ``Money`` of its own
    namespace, without ``use``: ``Money`` is important."""
    _composer(tmp_path)
    money = _class(tmp_path, "App\\Billing", "Money")
    invoice = _class(
        tmp_path,
        "App\\Billing",
        "Invoice",
        "\n    public function total(Money $amount): Money\n    {\n"
        "        return new Money();\n    }\n",
    )

    scores = _import_scores(tmp_path, [money, invoice])

    assert scores["Money"] > 0


def test_fully_qualified_name_counts_without_use(tmp_path) -> None:
    """TEST-BCOV-23 — AC-5: ``new \\App\\Billing\\Money()`` written in another
    namespace, without ``use``, counts for ``Money``."""
    _composer(tmp_path)
    money = _class(tmp_path, "App\\Billing", "Money")
    cart = _class(
        tmp_path,
        "App\\Shop",
        "Cart",
        "\n    public function price(): object\n    {\n"
        "        return new \\App\\Billing\\Money();\n    }\n",
    )

    scores = _import_scores(tmp_path, [money, cart])

    assert scores["Money"] > 0


def test_trait_used_in_a_class_body_counts(tmp_path) -> None:
    """TEST-BCOV-24 — AC-5: ``use Loggable;`` inside a class body pulls in the trait of
    the same namespace: ``Loggable`` is important."""
    _composer(tmp_path)
    loggable = _class(tmp_path, "App\\Billing", "Loggable", kind="trait")
    invoice = _class(tmp_path, "App\\Billing", "Invoice", "\n    use Loggable;\n")

    scores = _import_scores(tmp_path, [loggable, invoice])

    assert scores["Loggable"] > 0


def test_grouped_use_still_counts(tmp_path) -> None:
    """TEST-BCOV-25 (non-régression) — AC-5: ``use App\\Billing\\{Money, Tax};``
    counts for both classes."""
    _composer(tmp_path)
    money = _class(tmp_path, "App\\Billing", "Money")
    tax = _class(tmp_path, "App\\Billing", "Tax")
    cart = _class(tmp_path, "App\\Shop", "Cart", head="use App\\Billing\\{Money, Tax};\n\n")

    scores = _import_scores(tmp_path, [money, tax, cart])

    assert scores["Money"] > 0
    assert scores["Tax"] > 0


@pytest.mark.parametrize(
    "source",
    [
        "<?php\nnamespace A {\n    use Lib\\Helper as H;\n}\nnamespace B {\n    new H();\n}\n",
        "<?php\nnamespace A;\nuse Lib\\Helper as H;\nnamespace B;\nnew H();\n",
    ],
    ids=["bracketed", "statement"],
)
def test_use_aliases_stay_in_their_namespace_block(source) -> None:
    """A ``use`` of namespace ``A`` does not apply in namespace ``B`` of the same file:
    ``new H()`` in ``B`` is ``B\\H``, not ``Lib\\Helper``."""
    names = [reference.module for reference in PhpLanguageAdapter().extract_imports(source, ".php")]

    assert "B\\H" in names
    assert names.count("Lib\\Helper") == 1  # the ``use`` line only


def test_namespace_relative_names_count() -> None:
    """``namespace\\Sub\\R`` names a class below the current namespace: in ``new``, a
    static call, an ``instanceof`` and a parameter type."""
    source = (
        "<?php\nnamespace App;\n"
        "function f(namespace\\Sub\\P $p) {\n"
        "    new namespace\\Sub\\R();\n"
        "    namespace\\Sub\\Q::make();\n"
        "    return $p instanceof namespace\\T;\n"
        "}\n"
    )
    names = [reference.module for reference in PhpLanguageAdapter().extract_imports(source, ".php")]

    assert {"App\\Sub\\P", "App\\Sub\\R", "App\\Sub\\Q", "App\\T"} <= set(names)
    assert not any("namespace" in name.lower() for name in names)


def test_namespace_relative_name_counts_for_its_class(tmp_path) -> None:
    """End to end: ``new namespace\\Billing\\Money()`` from ``App`` counts for
    ``App\\Billing\\Money``."""
    _composer(tmp_path)
    money = _class(tmp_path, "App\\Billing", "Money")
    shop = _class(
        tmp_path,
        "App",
        "Shop",
        "\n    public function price(): object\n    {\n"
        "        return new namespace\\Billing\\Money();\n    }\n",
    )

    scores = _import_scores(tmp_path, [money, shop])

    assert scores["Money"] > 0


def test_a_comment_before_the_class_name_does_not_hide_it() -> None:
    adapter = PhpLanguageAdapter()
    found = [
        [reference.module for reference in adapter.extract_imports(source, ".php")]
        for source in (
            "<?php\nnamespace App;\n$a = new Money();\n",
            "<?php\nnamespace App;\n$a = new /* why */ Money();\n",
        )
    ]

    assert found[0] == found[1] != []
