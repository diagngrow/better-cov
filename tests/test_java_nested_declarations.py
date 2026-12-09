"""Java adapter: a nested-class import falls back on a file only if it declares the type.

``import p.outer.Inner`` that matches no ``p/outer/Inner.java`` may designate a nested class
of ``p/outer.java``; the fallback holds only when that file declares ``outer.Inner``.
"""

from __future__ import annotations

from pathlib import Path

from better_cov.languages import get_language_adapters


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _java_adapter():
    """Return the adapter selected by ``--language java``."""
    return get_language_adapters("java")[0]


def _importer(tmp_path: Path, module: str) -> Path:
    return _write(
        tmp_path / "q" / "Checkout.java",
        f"package q;\n\nimport {module};\n\npublic class Checkout {{}}\n",
    )


def test_import_of_a_declared_nested_class_counts_for_its_enclosing_file(tmp_path) -> None:
    outer = _write(
        tmp_path / "p" / "outer.java",
        "package p;\n\npublic class outer {\n    static class Inner {}\n}\n",
    )
    importer = _importer(tmp_path, "p.outer.Inner")

    resolved = _java_adapter().resolve_import("p.outer.Inner", importer, [outer, importer], [tmp_path])

    assert resolved == outer


def test_import_of_an_undeclared_nested_class_stays_unresolved(tmp_path) -> None:
    outer = _write(tmp_path / "p" / "outer.java", "package p;\n\npublic class outer {}\n")
    importer = _importer(tmp_path, "p.outer.Inner")

    resolved = _java_adapter().resolve_import("p.outer.Inner", importer, [outer, importer], [tmp_path])

    assert resolved is None


def test_deeper_nested_chain_must_be_declared_in_full(tmp_path) -> None:
    outer = _write(
        tmp_path / "p" / "Outer.java",
        "package p;\n\npublic class Outer {\n    static class A {\n        interface B {}\n    }\n}\n",
    )
    importer = _importer(tmp_path, "p.Outer.A.B")
    files = [outer, importer]
    adapter = _java_adapter()

    assert adapter.resolve_import("p.Outer.A.B", importer, files, [tmp_path]) == outer
    assert adapter.resolve_import("p.Outer.A.C", importer, files, [tmp_path]) is None
    assert adapter.resolve_import("p.Outer.B", importer, files, [tmp_path]) is None


def test_only_the_module_declaring_the_nested_class_is_chosen(tmp_path) -> None:
    """The nearest module is skipped when its file does not declare the nested class."""
    near = _write(tmp_path / "app" / "src" / "p" / "outer.java", "package p;\n\nclass outer {}\n")
    far = _write(
        tmp_path / "lib" / "src" / "p" / "outer.java",
        "package p;\n\nclass outer {\n    static class Inner {}\n}\n",
    )
    importer = _write(
        tmp_path / "app" / "src" / "q" / "Checkout.java",
        "package q;\n\nimport p.outer.Inner;\n\nclass Checkout {}\n",
    )

    resolved = _java_adapter().resolve_import("p.outer.Inner", importer, [near, far, importer], [tmp_path])

    assert resolved == far
