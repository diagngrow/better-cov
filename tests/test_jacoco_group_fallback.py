"""JaCoCo groups never borrow another module's file (spec #147: AC-4, AC-7).

A ``<group>`` matching no directory falls back to the ungrouped search only when no
other group holds the same path, and never among other groups' directories."""

from __future__ import annotations

import json
from pathlib import Path

from better_cov.cli import main
from better_cov.languages.base import ReportFileLocator


def _write(path: Path, content: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


_APP_CONFIG = """package com.acme.config;

public final class AppConfig {
    public int port() {
        return 8080;
    }
}
"""


def _group(name: str, covered: int) -> str:
    missed = 1 - covered
    return (
        f'<group name="{name}"><package name="com/acme/config">'
        '<class name="com/acme/config/AppConfig" sourcefilename="AppConfig.java">'
        '<method name="port" desc="()I" line="4">'
        f'<counter type="LINE" missed="{missed}" covered="{covered}"/>'
        f'<counter type="METHOD" missed="{missed}" covered="{covered}"/></method>'
        f'<counter type="LINE" missed="{missed}" covered="{covered}"/></class>'
        f'<sourcefile name="AppConfig.java"><line nr="4" mi="{2 * missed}" ci="{2 * covered}"'
        ' mb="0" cb="0"/>'
        f'<counter type="LINE" missed="{missed}" covered="{covered}"/></sourcefile>'
        "</package></group>"
    )


def _run_java(tmp_path: Path, monkeypatch, groups: str, source_dirs: list[str]) -> dict:
    report = _write(
        tmp_path / "target/site/jacoco-aggregate/jacoco.xml",
        f'<?xml version="1.0" encoding="UTF-8"?>\n<report name="acme">{groups}</report>\n',
    )
    monkeypatch.chdir(tmp_path)
    code = main(
        [
            "--coverage-xml",
            str(report),
            "--source-dirs",
            *source_dirs,
            "--language",
            "java",
            "--output",
            "out.json",
        ]
    )
    assert code == 0
    return json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))


def _counters(data: dict) -> dict[str, tuple[int, int]]:
    return {
        item["file"]: (item["lines_covered"], item["lines_total"])
        for item in data["files"]
        if item["file"].endswith("AppConfig.java")
    }


def _functions(data: dict) -> dict[str, tuple[int, int]]:
    return {
        item["file"]: (item["lines_covered"], item["lines_total"])
        for item in data["functions"]
        if item["file"].endswith("AppConfig.java")
    }


def _two_modules(tmp_path: Path, directories: tuple[str, str]) -> None:
    _write(
        tmp_path / "pom.xml",
        "<project><modules>"
        + "".join(f"<module>{d}</module>" for d in directories)
        + "</modules></project>\n",
    )
    for directory in directories:
        _write(tmp_path / directory / "pom.xml", "<project></project>\n")
        _write(
            tmp_path / directory / "src/main/java/com/acme/config/AppConfig.java",
            _APP_CONFIG,
        )


def test_a_group_whose_module_is_not_scanned_never_borrows_the_scanned_file(
    tmp_path, monkeypatch
) -> None:
    """Only ``service-a`` is scanned: ``service-b``'s covered ``AppConfig.java`` keeps
    its ``<group>/<path>`` name and never adds its coverage to ``service-a``'s file."""
    _two_modules(tmp_path, ("service-a", "service-b"))

    data = _run_java(
        tmp_path,
        monkeypatch,
        _group("service-a", 0) + _group("service-b", 1),
        ["service-a"],
    )

    expected = {
        "service-a/src/main/java/com/acme/config/AppConfig.java": (0, 1),
        "service-b/com/acme/config/AppConfig.java": (1, 1),
    }
    assert _counters(data) == expected
    assert _functions(data) == expected


def test_two_groups_named_after_their_artifact_id_keep_homonymous_files_apart(
    tmp_path, monkeypatch
) -> None:
    """Groups ``acme-a`` and ``acme-b`` (directories ``a/`` and ``b/``) both hold
    ``AppConfig.java``: neither can tell which scanned file is its own, so each keeps
    ``<group>/<path>`` with its own counters."""
    _two_modules(tmp_path, ("a", "b"))

    data = _run_java(
        tmp_path, monkeypatch, _group("acme-a", 1) + _group("acme-b", 0), ["."]
    )

    expected = {
        "acme-a/com/acme/config/AppConfig.java": (1, 1),
        "acme-b/com/acme/config/AppConfig.java": (0, 1),
    }
    assert _counters(data) == expected
    assert _functions(data) == expected


def test_the_group_fallback_skips_the_directories_of_other_groups(tmp_path) -> None:
    """``acme-billing`` is the only group holding the path: the scanned file in
    ``legacy/``, another group's directory, is not a candidate, so ``billing/`` wins."""
    billing = _write(tmp_path / "billing/src/main/java/com/acme/Pricing.java").resolve()
    _write(tmp_path / "legacy/src/main/java/com/acme/Pricing.java")
    locator = ReportFileLocator([], [tmp_path])

    assert (
        locator.locate(
            "com/acme/Pricing.java", module="acme-billing", other_groups={"legacy"}
        )
        == billing
    )
    assert (
        locator.locate(
            "com/acme/Pricing.java",
            module="acme-billing",
            other_groups={"x"},
            shared=True,
        )
        is None
    )


def test_a_group_is_never_matched_against_directories_above_the_source_root(
    tmp_path,
) -> None:
    """The checkout itself is named ``shop`` (``/app`` in Docker, ``<repo>/<repo>`` on
    GitHub Actions), like one of its modules: only ``shop/shop/`` belongs to the
    ``shop`` group, and ``admin/`` stays the ``admin`` group's file."""
    checkout = tmp_path / "shop"
    shop = _write(checkout / "shop/src/main/java/com/acme/Config.java").resolve()
    admin = _write(checkout / "admin/src/main/java/com/acme/Config.java").resolve()
    locator = ReportFileLocator([], [checkout])

    assert locator.locate("com/acme/Config.java", module="shop") == shop
    assert locator.locate("com/acme/Config.java", module="admin") == admin


def test_the_group_fallback_ignores_a_checkout_named_like_another_group(tmp_path) -> None:
    """``acme-billing`` names no directory and the other group ``shop`` is also the
    checkout's name: only ``shop/`` below the checkout is excluded, so ``billing/``
    is still located."""
    checkout = tmp_path / "shop"
    billing = _write(checkout / "billing/src/main/java/com/acme/Pricing.java").resolve()
    _write(checkout / "shop/src/main/java/com/acme/Pricing.java")
    locator = ReportFileLocator([], [checkout])

    assert (
        locator.locate("com/acme/Pricing.java", module="acme-billing", other_groups={"shop"})
        == billing
    )


def test_a_source_root_named_like_the_group_still_counts(tmp_path) -> None:
    """``--source-dirs service-a service-b``: the module directories are the roots
    themselves, so each group finds its file by its root's name."""
    service_a = _write(tmp_path / "service-a/src/main/java/com/acme/Config.java").resolve()
    service_b = _write(tmp_path / "service-b/src/main/java/com/acme/Config.java").resolve()
    locator = ReportFileLocator([], [tmp_path / "service-a", tmp_path / "service-b"])

    assert locator.locate("com/acme/Config.java", module="service-a") == service_a
    assert locator.locate("com/acme/Config.java", module="service-b") == service_b
