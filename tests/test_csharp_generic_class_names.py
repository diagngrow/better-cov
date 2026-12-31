"""C# generic classes are shown without the arity suffix coverlet gives them
(``Acme.Repo`1`` → ``Repo``), as documented for constructors (``Repo.Repo``)."""

from __future__ import annotations

from better_cov.parsers.method_names import (
    CSHARP_CONSTRUCTORS,
    ReportedMethod,
    csharp_qualified_owner,
    csharp_source_method,
    merge_methods,
)


def _method(class_name: str, name: str, covered: int = 1) -> ReportedMethod:
    owner, source, generated = csharp_source_method(class_name, name)
    return ReportedMethod(
        owner,
        source,
        (),
        generated,
        1,
        float(covered),
        covered,
        1,
        qualified_owner=csharp_qualified_owner(class_name),
    )


def test_the_owner_of_a_generic_class_has_no_arity_suffix() -> None:
    assert csharp_source_method("Acme.Repo`1", ".ctor")[0] == "Repo"
    assert csharp_source_method("Acme.Outer`2/Inner`1", "Run")[0] == "Outer.Inner"
    assert csharp_source_method("Acme.Repo`1/<GetAsync>d__3", "MoveNext") == ("Repo", "GetAsync", True)


def test_a_generic_constructor_is_named_like_a_plain_one() -> None:
    functions = merge_methods(
        "Repo.cs",
        [_method("Acme.Repo`1", ".ctor"), _method("Acme.Repo`1", "Find")],
        qualified=False,
        constructors=CSHARP_CONSTRUCTORS,
    )

    assert [f.function for f in functions] == ["Repo.Repo", "Find"]


def test_two_generic_classes_of_one_name_and_namespace_keep_their_arity() -> None:
    """``Repo<T>`` and ``Repo<T, U>`` of one file are two classes: their methods are never
    merged, and their full names keep the suffix that tells them apart."""
    functions = merge_methods(
        "Repo.cs",
        [_method("Acme.Repo`1", "Find", 1), _method("Acme.Repo`2", "Find", 0)],
        qualified=False,
        constructors=CSHARP_CONSTRUCTORS,
    )

    assert [(f.function, f.lines_covered) for f in functions] == [
        ("Acme.Repo`1.Find", 1),
        ("Acme.Repo`2.Find", 0),
    ]


def test_homonymous_generic_classes_of_two_namespaces_show_no_arity() -> None:
    functions = merge_methods(
        "Repo.cs",
        [_method("A.Repo`1", "Find", 1), _method("B.Repo", "Find", 0)],
        qualified=False,
        constructors=CSHARP_CONSTRUCTORS,
    )

    assert [f.function for f in functions] == ["A.Repo.Find", "B.Repo.Find"]
