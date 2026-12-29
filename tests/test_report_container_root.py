"""Report entries written inside a container are attached to the repository's files
through the project root in the container.

A report produced in a container names its files below the container's checkout
(``/app/Program.cs``, or ``<source>/</source>`` + ``app/Program.cs``). The root of the
project in the container is the prefix that, once removed, makes the most entries
name real files of the repository: an entry is then attached to the scanned file at
the same path relative to the repository, and to no other. In doubt, it is attached
to nothing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from better_cov.cli import main
from better_cov.parsers.cobertura import parse_coverage_report

_PROGRAM = """using App.Services;
namespace App;
public static class Program
{
    public static int Run()
    {
        return new Foo().Value();
    }
}
"""

_SERVICES_PROGRAM = """namespace App.Services;
public static class Program
{
    public static int Start()
    {
        return 2;
    }
}
"""

_FOO = """namespace App.Services;
public class Foo
{
    public int Value()
    {
        return 1;
    }
}
"""

#: Each file's method, its lines and whether the report covers them: the line counts
#: differ, so that an entry attached to the wrong file shows in its counters.
_ENTRIES = {
    "Program.cs": ("Run", (5, 8), False),
    "Services/Foo.cs": ("Value", (4, 7), True),
    "Services/Program.cs": ("Start", (4, 6), True),
}

#: Report forms: the ``<source>`` and how an entry for ``<project path>`` is written.
_FORMS = {
    "source-app-slash-relative": ("/app/", lambda path: path),
    "source-app-absolute": ("/app", lambda path: f"/app/{path}"),
    "source-root-app-relative": ("/", lambda path: f"app/{path}"),
}

_PROJECTS = {
    "single-program": ("Program.cs", "Services/Foo.cs"),
    "homonymous-programs": ("Program.cs", "Services/Foo.cs", "Services/Program.cs"),
}


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _project(root: Path, files: tuple[str, ...]) -> Path:
    contents = {
        "Program.cs": _PROGRAM,
        "Services/Foo.cs": _FOO,
        "Services/Program.cs": _SERVICES_PROGRAM,
    }
    for name in files:
        _write(root / name, contents[name])
    return root


def _cobertura_class(filename: str, method: str, lines: tuple[int, int], covered: bool) -> str:
    hits = 1 if covered else 0
    line_xml = "".join(
        f'<line number="{n}" hits="{hits}"/>' for n in range(lines[0], lines[1] + 1)
    )
    return (
        f'<class name="{method}" filename="{filename}" line-rate="{hits}">'
        f'<methods><method name="{method}" signature="()" line-rate="{hits}">'
        f"<lines>{line_xml}</lines></method></methods><lines>{line_xml}</lines></class>"
    )


def _report(path: Path, source: str, entry: callable, files: tuple[str, ...]) -> Path:
    classes = "".join(
        _cobertura_class(entry(name), *_ENTRIES[name]) for name in files
    )
    return _write(
        path,
        f"<coverage><sources><source>{source}</source></sources><packages>"
        f'<package name="p"><classes>{classes}</classes></package>'
        "</packages></coverage>",
    )


@pytest.mark.parametrize("source_dirs", [".", "Services"])
@pytest.mark.parametrize("project", list(_PROJECTS))
@pytest.mark.parametrize("form", list(_FORMS))
def test_a_container_entry_is_attached_to_its_own_file_or_to_none(
    tmp_path, monkeypatch, form, project, source_dirs
) -> None:
    """Every entry goes to the scanned file at its path below the project root in the
    container; an entry for a file that is not scanned (``Program.cs`` with
    ``--source-dirs Services``) is never merged into a homonym."""
    files = _PROJECTS[project]
    checkout = _project(tmp_path / "checkout", files)
    source, entry = _FORMS[form]
    report = _report(tmp_path / "reports" / "coverage.cobertura.xml", source, entry, files)
    monkeypatch.chdir(tmp_path)

    result = parse_coverage_report(
        report, [checkout / source_dirs], language="csharp", base_dir=checkout
    )

    scanned = [name for name in files if source_dirs == "." or name.startswith("Services/")]
    located = {
        name: Path(path).resolve() for name, path in result.file_paths.items()
    }
    assert located == {name: (checkout / name).resolve() for name in scanned}
    for name in scanned:
        _, (start, end), covered = _ENTRIES[name]
        total = end - start + 1
        assert result.file_lines[name] == (total if covered else 0, total)


def test_an_absolute_root_entry_is_never_merged_into_a_homonym_of_a_scanned_directory(
    tmp_path, monkeypatch
) -> None:
    """``<source>/app</source>`` with ``/app/Program.cs`` and ``/app/Worker/Program.cs``:
    with ``--source-dirs Worker`` only, the root entry is attached to nothing, even
    when it is the report's only entry."""
    checkout = tmp_path / "checkout"
    _write(checkout / "Program.cs", _PROGRAM)
    _write(checkout / "Worker" / "Program.cs", _SERVICES_PROGRAM.replace("Services", "Worker"))
    root_entry = _cobertura_class("/app/Program.cs", "Run", (5, 8), False)
    report = _write(
        tmp_path / "coverage.xml",
        "<coverage><sources><source>/app</source></sources><packages>"
        f'<package name="p"><classes>{root_entry}</classes></package></packages></coverage>',
    )
    monkeypatch.chdir(tmp_path)

    result = parse_coverage_report(
        report, [checkout / "Worker"], language="csharp", base_dir=checkout
    )

    assert result.file_paths == {}


def test_a_report_with_source_root_keeps_the_importance_of_a_used_file(
    tmp_path, monkeypatch
) -> None:
    """Regression: ``<source>/</source>`` with ``app/Program.cs`` and
    ``app/Services/Foo.cs``: both files are found again, and ``Foo.cs``, used by
    ``Program.cs``, keeps the highest importance."""
    files = ("Program.cs", "Services/Foo.cs")
    checkout = _project(tmp_path, files)
    report = _report(
        tmp_path / "reports" / "coverage.cobertura.xml", "/", lambda path: f"app/{path}", files
    )
    monkeypatch.chdir(checkout)

    code = main(
        [
            "--coverage-xml", str(report),
            "--source-dirs", ".",
            "--language", "csharp",
            "--output", "out.json",
        ]
    )

    assert code == 0
    data = json.loads((checkout / "out.json").read_text(encoding="utf-8"))
    assert {item["file"] for item in data["files"]} == {"Program.cs", "Services/Foo.cs"}
    foo = [item for item in data["functions"] if item["file"] == "Services/Foo.cs"]
    assert foo and foo[0]["importance"] == 1.0


def _locator(sources: list[str], roots: list[Path], base: Path, entries: list[str]):
    from better_cov.languages.base import ReportFileLocator

    return ReportFileLocator(sources, roots, base, lambda: entries)


def test_two_roots_that_tie_leave_an_ambiguous_entry_unattached(tmp_path) -> None:
    """``/app/Services/Program.cs`` alone names ``Services/Program.cs`` below ``/app``
    and ``Program.cs`` below ``/app/Services``: in doubt, it is attached to nothing."""
    _project(tmp_path, _PROJECTS["homonymous-programs"])
    entries = ["/app/Services/Program.cs"]

    assert _locator(["/app"], [tmp_path], tmp_path, entries).locate(entries[0]) is None


def test_an_entry_outside_the_project_root_never_takes_a_file_of_the_repository(
    tmp_path,
) -> None:
    """Below ``/app`` lies the repository; ``/opt/lib/Services/Foo.cs`` is outside it:
    it is not attached to the repository's ``Services/Foo.cs``, but still finds a
    scanned file outside the repository by its path."""
    repository = _project(tmp_path / "repo", ("Program.cs", "Services/Foo.cs"))
    shared = _write(tmp_path / "shared" / "Lib" / "Bar.cs", "").resolve()
    entries = [
        "/app/Program.cs",
        "/app/Services/Foo.cs",
        "/opt/lib/Services/Foo.cs",
        "/opt/shared/Lib/Bar.cs",
    ]
    locator = _locator([], [repository, tmp_path / "shared"], repository, entries)

    assert locator.locate("/app/Program.cs") == (repository / "Program.cs").resolve()
    assert locator.locate("/opt/lib/Services/Foo.cs") is None
    assert locator.locate("/opt/shared/Lib/Bar.cs") == shared


def test_drive_letters_of_any_case_vote_for_the_same_root(tmp_path) -> None:
    """``C:\\agent\\s`` and ``c:/agent/s`` are one root: both entries are attached."""
    _project(tmp_path, _PROJECTS["homonymous-programs"])
    entries = ["C:\\agent\\s\\Program.cs", "c:/agent/s/Services/Program.cs"]
    locator = _locator([], [tmp_path], tmp_path, entries)

    assert locator.locate(entries[0]) == (tmp_path / "Program.cs").resolve()
    assert locator.locate(entries[1]) == (tmp_path / "Services" / "Program.cs").resolve()


def test_a_stray_match_at_the_repository_root_does_not_make_a_root(tmp_path) -> None:
    """Regression: the app lives in ``backend/`` and is mounted at ``/var/www``; the
    repository also has an ``index.php`` at its root. ``/var/www`` explains one entry
    out of three, so it is no root: ``A.php`` and ``B.php`` are still found by their
    path suffix, and the ambiguous ``index.php`` is attached to nothing."""
    repository = tmp_path / "repo"
    for name in ("index.php", "backend/index.php", "backend/src/Billing/A.php", "backend/src/Shop/B.php"):
        _write(repository / name, "<?php\n")
    entries = ["/var/www/index.php", "/var/www/src/Billing/A.php", "/var/www/src/Shop/B.php"]
    locator = _locator([], [repository / "backend"], repository, entries)

    assert locator.locate(entries[1]) == (repository / "backend/src/Billing/A.php").resolve()
    assert locator.locate(entries[2]) == (repository / "backend/src/Shop/B.php").resolve()
    assert locator.locate(entries[0]) is None


def test_a_subfolder_mounted_on_its_own_keeps_its_unclaimed_files(tmp_path) -> None:
    """``.:/app`` plus ``./libs/shared:/shared``: ``/shared/B.php`` lies outside the
    root ``/app`` but describes ``libs/shared/B.php``, which no entry below ``/app``
    describes."""
    repository = tmp_path / "repo"
    for name in ("src/A.php", "src/C.php", "libs/shared/B.php"):
        _write(repository / name, "<?php\n")
    entries = ["/app/src/A.php", "/app/src/C.php", "/shared/B.php"]
    locator = _locator([], [repository], repository, entries)

    assert locator.locate(entries[0]) == (repository / "src/A.php").resolve()
    assert locator.locate(entries[2]) == (repository / "libs/shared/B.php").resolve()


#: The project lives in a subfolder of the repository (``backend/``), mounted at
#: ``/app`` or ``/var/www`` in the container: each language's entry file, the file it
#: uses, and their methods, lines and coverage.
_SUBFOLDER_PROJECTS = {
    "csharp": (
        "/app",
        {
            "Program.cs": (_PROGRAM, "Run", (5, 8), False),
            "Services/Foo.cs": (_FOO, "Value", (4, 7), True),
        },
    ),
    "php": (
        "/var/www",
        {
            "index.php": (
                "<?php\nuse Acme\\Billing\\A;\n\nfunction run()\n{\n    return (new A())->value();\n}\n",
                "run",
                (4, 7),
                False,
            ),
            "src/Billing/A.php": (
                (
                    "<?php\nnamespace Acme\\Billing;\n\nclass A\n{\n    public function value()\n"
                    "    {\n        return 1;\n    }\n}\n"
                ),
                "value",
                (6, 9),
                True,
            ),
        },
    ),
}


def _subfolder_forms(mount: str) -> dict[str, tuple[str, callable]]:
    """The three report forms of ``_FORMS`` for a project mounted at ``mount``."""
    relative_mount = mount.lstrip("/")
    return {
        "source-app-slash-relative": (f"{mount}/", lambda path: path),
        "source-app-absolute": (mount, lambda path: f"{mount}/{path}"),
        "source-root-app-relative": ("/", lambda path: f"{relative_mount}/{path}"),
    }


@pytest.mark.parametrize("source_dirs", ["backend", "."])
@pytest.mark.parametrize("language", list(_SUBFOLDER_PROJECTS))
@pytest.mark.parametrize("form", list(_FORMS))
def test_a_container_entry_of_a_project_in_a_subfolder_is_attached_to_its_file(
    tmp_path, monkeypatch, form, language, source_dirs
) -> None:
    """Regression: the project lives in ``backend/`` and is mounted at ``/app``
    (``/var/www`` in PHP). Whatever the report form, ``<source>/</source>`` with
    ``app/Services/Foo.cs`` included, the used file is found again in ``backend/`` and
    keeps the highest importance. The entry file (``Program.cs``, ``index.php``) is
    found when the ``<source>`` is the mount point; below ``<source>/</source>``,
    ``app/Program.cs`` names it by its name only below ``/app``, so it is attached to
    nothing, and never to another file."""
    mount, files = _SUBFOLDER_PROJECTS[language]
    source, entry = _subfolder_forms(mount)[form]
    repository = tmp_path / "repo"
    for name, (content, *_) in files.items():
        _write(repository / "backend" / name, content)
    if language == "php":
        _write(
            repository / "backend" / "composer.json",
            '{"autoload": {"psr-4": {"Acme\\\\": "src/"}}}',
        )
    classes = "".join(
        _cobertura_class(entry(name), method, lines, covered)
        for name, (_, method, lines, covered) in files.items()
    )
    report = _write(
        tmp_path / "reports" / "coverage.cobertura.xml",
        f"<coverage><sources><source>{source}</source></sources><packages>"
        f'<package name="p"><classes>{classes}</classes></package></packages></coverage>',
    )
    monkeypatch.chdir(repository)

    code = main(
        [
            "--coverage-xml", str(report),
            "--source-dirs", source_dirs,
            "--language", language,
            "--output", "out.json",
        ]
    )

    assert code == 0
    data = json.loads((repository / "out.json").read_text(encoding="utf-8"))
    entry_file, used_file = (f"backend/{name}" for name in files)
    named = {item["file"] for item in data["files"]}
    if form == "source-root-app-relative":
        # Unattached, the entry keeps its report name: it names no file of the repository.
        assert used_file in named and entry_file not in named
        assert not any((repository / name).is_file() for name in named - {used_file})
    else:
        assert named == {entry_file, used_file}
    used = [item for item in data["functions"] if item["file"] == used_file]
    assert used and used[0]["importance"] == 1.0
    # The entry file's method is never attributed to another file of the repository.
    entry_method = files[entry_file.removeprefix("backend/")][1]
    assert all(
        item["file"] == entry_file
        for item in data["functions"]
        if item["function"].endswith(entry_method)
        and (repository / item["file"]).is_file()
    )


@pytest.mark.parametrize(
    "entries",
    [
        ["app/Services/Foo.cs", "app/Program.cs", "app/Api/Program.cs", "lib/Other.cs"],
        ["Services/Foo.cs", "Api/Program.cs"],
    ],
)
def test_a_relative_entry_below_the_root_source_is_located_as_the_absolute_one(
    tmp_path, entries
) -> None:
    """``<source>/</source>`` + ``app/Services/Foo.cs`` is ``/app/Services/Foo.cs``:
    both forms of every entry are attached to the same file, or both to none."""
    _project(tmp_path / "backend", ("Program.cs", "Services/Foo.cs"))
    _write(tmp_path / "Worker" / "Program.cs", _SERVICES_PROGRAM)
    relative = _locator(["/"], [tmp_path], tmp_path, entries)
    absolute_entries = [f"/{entry}" for entry in entries]
    absolute = _locator(["/"], [tmp_path], tmp_path, absolute_entries)

    for entry, absolute_entry in zip(entries, absolute_entries):
        assert relative.locate(entry) == absolute.locate(absolute_entry)


@pytest.mark.parametrize("source", ["/", "/src/"])
def test_an_entry_of_one_project_is_never_attached_to_a_homonym_of_another(
    tmp_path, source
) -> None:
    """The README's promise: ``Api/Program.cs`` below ``/`` (``/app/Api/Program.cs``) or
    below a deeper ``<source>`` is never attached to ``Worker/Program.cs``, and below a
    deeper ``<source>`` a relative entry keeps requiring all its directories:
    ``Api/Sub/Program.cs`` is never attached to ``Worker/Sub/Program.cs``."""
    _write(tmp_path / "Worker" / "Program.cs", _PROGRAM)
    _write(tmp_path / "Worker" / "Sub" / "Program.cs", _PROGRAM)
    prefix = "app/" if source == "/" else ""
    entries = [f"{prefix}Api/Program.cs"]
    if source != "/":
        entries.append("Api/Sub/Program.cs")
    locator = _locator([source], [tmp_path], tmp_path, entries)

    for entry in entries:
        assert locator.locate(entry) is None


def test_an_entry_named_by_its_name_only_below_the_mount_is_attached_to_nothing(
    tmp_path,
) -> None:
    """``backend/`` mounted at ``/app``: ``app/Program.cs`` below ``<source>/</source>``
    only names ``Program.cs`` below ``/app``, which ``backend/Program.cs`` and the
    repository's own ``Program.cs`` both end with: it is attached to nothing, while
    ``app/Services/Foo.cs`` is still found."""
    _project(tmp_path / "backend", ("Program.cs", "Services/Foo.cs"))
    _write(tmp_path / "Program.cs", _PROGRAM)
    entries = ["app/Program.cs", "app/Services/Foo.cs"]
    locator = _locator(["/"], [tmp_path / "backend"], tmp_path, entries)

    assert locator.locate(entries[1]) == (tmp_path / "backend/Services/Foo.cs").resolve()
    assert locator.locate(entries[0]) is None


def test_an_entry_file_of_a_subfolder_is_found_beside_a_homonym_at_the_repository_root(
    tmp_path,
) -> None:
    """Regression (found in f3c28b3): the PHP project lives in ``backend/``, mounted at
    ``/var/www``, and the repository has its own ``index.php`` at its root. With
    ``--source-dirs backend``, ``/var/www/index.php`` is attached to
    ``backend/index.php``: the repository's root is not the mount point, since the
    other entry below ``/var/www`` names no file of the repository."""
    _, files = _SUBFOLDER_PROJECTS["php"]
    for name, (content, *_) in files.items():
        _write(tmp_path / "backend" / name, content)
    _write(tmp_path / "index.php", "<?php\necho 'root';\n")
    entries = ["/var/www/index.php", "/var/www/src/Billing/A.php"]
    locator = _locator(["/var/www"], [tmp_path / "backend"], tmp_path, entries)

    assert locator.locate(entries[0]) == (tmp_path / "backend/index.php").resolve()
    assert locator.locate(entries[1]) == (tmp_path / "backend/src/Billing/A.php").resolve()
