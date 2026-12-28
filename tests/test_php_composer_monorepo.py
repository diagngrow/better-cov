"""PHP repositories with several ``composer.json`` files (spec #147: AC-31).

Every ``composer.json`` under the source roots (and in their parent directories) gives
its PSR-4 rules, not only the one nearest to the importing file. Among the rules whose
prefix matches a class and whose target file exists: the longest prefix wins, then the
``composer.json`` of the importer or of one of its parent directories (the nearest),
then the shallowest, then the alphabetical path. The result never depends on the order
in which the disk lists directories.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from better_cov.indicators.import_count import ImportCountIndicator
from better_cov.models import FunctionCoverage
from better_cov.scorer import IndicatorConfig, compute_weighted_coverage


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def _composer(directory: Path, rules: dict[str, str]) -> None:
    _write(directory / "composer.json", json.dumps({"autoload": {"psr-4": rules}}))


def _class(path: Path, namespace: str, name: str, head: str = "") -> Path:
    return _write(
        path,
        f"<?php\n\nnamespace {namespace};\n\n{head}final class {name}\n{{\n"
        "    public function value(): int\n    {\n        return 1;\n    }\n}\n",
    )


def _user(path: Path, namespace: str, imported: str) -> Path:
    return _class(path, namespace, path.stem, head=f"use {imported};\n\n")


def _import_scores(root: Path, classes: list[Path]) -> dict[str, float]:
    """The raw ``import_count`` score of each class's ``value`` method, by path from ``root``."""
    result = compute_weighted_coverage(
        functions=[FunctionCoverage(str(path), "value", 1.0, 1, 1) for path in classes],
        indicator_configs=[IndicatorConfig(ImportCountIndicator(language="php"))],
        source_dirs=[str(root)],
    )
    return {
        Path(score.file).relative_to(root.resolve()).as_posix(): score.indicator_scores[
            "import_count"
        ]
        for score in result.functions
    }


def test_class_declared_by_another_package_composer_json(tmp_path) -> None:
    """TEST-BCOV-26 — AC-31: ``packages/billing`` uses ``Core\\Money``, whose prefix
    only ``packages/core/composer.json`` declares: ``Money`` is important."""
    _composer(tmp_path / "packages" / "billing", {"Billing\\": "src/"})
    _composer(tmp_path / "packages" / "core", {"Core\\": "src/"})
    money = _class(tmp_path / "packages/core/src/Money.php", "Core", "Money")
    _user(tmp_path / "packages/billing/src/Invoice.php", "Billing", "Core\\Money")

    scores = _import_scores(tmp_path, [money])

    assert scores["packages/core/src/Money.php"] > 0


def test_longest_prefix_wins_across_composer_files(tmp_path) -> None:
    """TEST-BCOV-27 — AC-31: ``App\\Billing\\`` (``packages/billing``) beats ``App\\``
    (root, the importer's own ``composer.json``) for ``App\\Billing\\Money``."""
    _composer(tmp_path, {"App\\": "src/"})
    _composer(tmp_path / "packages" / "billing", {"App\\Billing\\": "src/"})
    by_short = _class(tmp_path / "src/Billing/Money.php", "App\\Billing", "Money")
    by_long = _class(tmp_path / "packages/billing/src/Money.php", "App\\Billing", "Money")
    _user(tmp_path / "src/Shop/Cart.php", "App\\Shop", "App\\Billing\\Money")

    scores = _import_scores(tmp_path, [by_short, by_long])

    assert scores["packages/billing/src/Money.php"] > 0
    assert scores["src/Billing/Money.php"] == 0


def test_equal_prefix_prefers_the_importer_or_parent_composer_file(tmp_path) -> None:
    """TEST-BCOV-28 — AC-31: ``Shared\\`` is declared by ``packages/a`` and
    ``packages/b``; an importer under ``packages/b`` (its nearest ``composer.json``
    declares only ``App\\``) gets the class of ``packages/b``, its parent."""
    _composer(tmp_path / "packages" / "a", {"Shared\\": "src/"})
    _composer(tmp_path / "packages" / "b", {"Shared\\": "src/"})
    _composer(tmp_path / "packages" / "b" / "app", {"App\\": "src/"})
    in_a = _class(tmp_path / "packages/a/src/Money.php", "Shared", "Money")
    in_b = _class(tmp_path / "packages/b/src/Money.php", "Shared", "Money")
    _user(tmp_path / "packages/b/app/src/User.php", "App", "Shared\\Money")

    scores = _import_scores(tmp_path, [in_a, in_b])

    assert scores["packages/b/src/Money.php"] > 0
    assert scores["packages/a/src/Money.php"] == 0


def _distant_rules_project(root: Path) -> list[Path]:
    """``Shared\\`` declared by ``aa/bb`` (depth 2), ``zz`` and ``mm`` (depth 1); the
    importer ``app/User.php`` has no ``composer.json`` of its own."""
    _composer(root / "aa" / "bb", {"Shared\\": "src/"})
    _composer(root / "zz", {"Shared\\": "src/"})
    _composer(root / "mm", {"Shared\\": "src/"})
    classes = [
        _class(root / f"{directory}/src/Money.php", "Shared", "Money")
        for directory in ("aa/bb", "zz", "mm")
    ]
    _user(root / "app/User.php", "App", "Shared\\Money")
    return classes


def test_equal_prefix_without_near_file_prefers_shallowest_then_alphabetical(tmp_path) -> None:
    """TEST-BCOV-29 — AC-31: no ``composer.json`` near the importer declares
    ``Shared\\``: the shallowest wins (``mm`` and ``zz`` before ``aa/bb``), then the
    alphabetical path (``mm`` before ``zz``)."""
    classes = _distant_rules_project(tmp_path)

    scores = _import_scores(tmp_path, classes)

    assert scores == {
        "mm/src/Money.php": 1.0,
        "zz/src/Money.php": 0.0,
        "aa/bb/src/Money.php": 0.0,
    }


def test_longer_rule_without_target_file_does_not_win(tmp_path) -> None:
    """TEST-BCOV-30 — AC-31: the importer's own ``composer.json`` maps
    ``App\\Billing\\`` to a directory without ``Money.php``; the root's ``App\\`` rule,
    whose file exists, resolves the class."""
    _composer(tmp_path, {"App\\": "src/"})
    _composer(tmp_path / "packages" / "billing", {"App\\Billing\\": "src/"})
    money = _class(tmp_path / "src/Billing/Money.php", "App\\Billing", "Money")
    _user(tmp_path / "packages/billing/src/Invoice.php", "App\\Billing", "App\\Billing\\Money")

    scores = _import_scores(tmp_path, [money])

    assert scores["src/Billing/Money.php"] > 0


class _ReversedScandir:
    """``os.scandir`` whose entries come in reverse alphabetical order."""

    def __init__(self, entries: list[os.DirEntry]) -> None:
        self._entries = iter(entries)

    def __enter__(self):
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def __iter__(self) -> _ReversedScandir:
        return self

    def __next__(self) -> os.DirEntry:
        return next(self._entries)

    def close(self) -> None:
        return None


def test_result_does_not_depend_on_the_disk_listing_order(tmp_path, monkeypatch) -> None:
    """TEST-BCOV-31 — AC-31: the same project resolves to the same class when the disk
    lists directory entries in reverse order (``os.walk``, ``os.listdir``, ``os.scandir``)."""
    forward_root = tmp_path / "forward"
    forward = _import_scores(forward_root, _distant_rules_project(forward_root))

    walk, listdir, scandir = os.walk, os.listdir, os.scandir

    def reversed_walk(top, *args, **kwargs):
        for current, directories, names in walk(top, *args, **kwargs):
            directories.sort(reverse=True)
            yield current, directories, sorted(names, reverse=True)

    def reversed_listdir(path="."):
        return sorted(listdir(path), reverse=True)

    def reversed_scandir(path="."):
        with scandir(path) as entries:
            return _ReversedScandir(sorted(entries, key=lambda entry: entry.name, reverse=True))

    monkeypatch.setattr(os, "walk", reversed_walk)
    monkeypatch.setattr(os, "listdir", reversed_listdir)
    monkeypatch.setattr(os, "scandir", reversed_scandir)
    reverse_root = tmp_path / "reverse"
    reverse = _import_scores(reverse_root, _distant_rules_project(reverse_root))

    assert forward == reverse
    assert forward["mm/src/Money.php"] == pytest.approx(1.0)
