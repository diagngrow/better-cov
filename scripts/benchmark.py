#!/usr/bin/env python3
"""Time and memory benchmark of better-cov on repositories passed as arguments.

Each variant is a command line that runs better-cov (an installed version, another
virtual environment, ``uvx --from better-cov==0.3.0 better-cov``...). For every
repository, the variants run in turn ``--repeat`` times, each in a fresh process; the
median wall time, user and system CPU time and peak memory (peak RSS of the largest
child process, not the sum of the ``--jobs`` workers) of each variant are printed as a Markdown table. A variant whose label
contains ``cache`` uses its own directory below ``--cache-dir``, emptied before each run
when the label also contains ``cold``; a ``warm`` one is filled by its first run. Repositories are named by their main language and
their number of source files only: the table can be published without naming them.

The sources are the repository's ``src/`` directory when it has one (as the CLI does
with ``PROJECT_DIR``), else the whole repository. A repository without a coverage
report gets a minimal Cobertura report (every
non-empty line of every source file, never hit): only the analysis of the sources is
measured then. No data of the measured repositories is written in this repository.

Each variant runs from a temporary directory: give the working copy by an absolute
path (``--project "$PWD"``), a relative one would name that empty directory. Example::

    python scripts/benchmark.py ~/work/repo-a ~/work/repo-b \\
        --variant "0.3.0=uvx --from better-cov==0.3.0 better-cov" \\
        --variant "new=uv run --project $PWD better-cov" \\
        --variant "new, --jobs 1=uv run --project $PWD better-cov --jobs 1" \\
        --repeat 3
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

_IGNORED = {".git", ".venv", "node_modules", "vendor", "bin", "obj", "target", "build", "dist"}
_LANGUAGES = {
    ".py": "Python",
    ".js": "JS/TS",
    ".jsx": "JS/TS",
    ".mjs": "JS/TS",
    ".cjs": "JS/TS",
    ".ts": "JS/TS",
    ".tsx": "JS/TS",
    ".mts": "JS/TS",
    ".cts": "JS/TS",
    ".vue": "JS/TS",
    ".java": "Java",
    ".php": "PHP",
    ".cs": "C#",
}
_REPORTS = (
    "coverage.xml",
    "coverage/cobertura-coverage.xml",
    "coverage/cobertura.xml",
    "coverage/coverage.cobertura.xml",
    "target/site/jacoco/jacoco.xml",
    "build/reports/jacoco/test/jacocoTestReport.xml",
    "build/jacoco/report.xml",
)


@dataclass(frozen=True)
class Measure:
    wall: float
    user: float
    system: float
    rss_mb: float


def source_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for current, directories, names in os.walk(root):
        directories[:] = sorted(d for d in directories if d not in _IGNORED)
        found.extend(Path(current, name) for name in sorted(names) if Path(name).suffix in _LANGUAGES)
    return found


def describe(files: list[Path]) -> str:
    """``JS/TS, 1234 files``: the main language and the number of source files."""
    if not files:
        return "no source file"
    language, _ = Counter(_LANGUAGES[path.suffix] for path in files).most_common(1)[0]
    return f"{language}, {len(files)} files"


def minimal_report(root: Path, files: list[Path], target: Path) -> Path:
    """Write a Cobertura report listing every non-empty line of ``files``, never hit."""
    classes = []
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        numbers = [index for index, line in enumerate(lines, start=1) if line.strip()]
        line_xml = "".join(f'<line number="{number}" hits="0"/>' for number in numbers)
        relative = path.relative_to(root).as_posix()
        classes.append(
            f"<class name={quoteattr(relative)} filename={quoteattr(relative)} line-rate=\"0\">"
            f"<methods/><lines>{line_xml}</lines></class>"
        )
    target.write_text(
        f"<coverage><sources><source>{escape(str(root))}</source></sources><packages><package name=\"all\">"
        f"<classes>{''.join(classes)}</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    return target


def find_report(root: Path) -> Path | None:
    return next((root / name for name in _REPORTS if (root / name).is_file()), None)


def measure_once(command: list[str], cwd: Path) -> Measure:
    """Run ``command`` from ``cwd`` in a fresh measuring process and return its measures."""
    # Running the operator's own command lines is the purpose of this local script: they come
    # from its arguments, never from a remote input, and no shell interprets them.
    probe = subprocess.run(  # NOSONAR
        [sys.executable, str(Path(__file__).resolve()), "--measure", "--", *command],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
    )
    if probe.returncode != 0:
        raise RuntimeError(f"command failed: {shlex.join(command)}\n{probe.stderr[-2000:]}")  # NOSONAR
    data = json.loads(probe.stdout.strip().splitlines()[-1])
    return Measure(data["wall"], data["user"], data["system"], data["rss_mb"])


def _measure_child(command: list[str]) -> int:
    import resource

    start = time.perf_counter()
    # Same command, passed by measure_once: a list of arguments, without a shell.
    completed = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=False)  # NOSONAR
    wall = time.perf_counter() - start
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    # ru_maxrss is in bytes on macOS, in kilobytes on Linux.
    divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
    if completed.returncode != 0:
        sys.stderr.write(completed.stderr.decode("utf-8", errors="replace"))
        return completed.returncode
    print(
        json.dumps(
            {
                "wall": wall,
                "user": usage.ru_utime,
                "system": usage.ru_stime,
                "rss_mb": usage.ru_maxrss / divisor,
            }
        )
    )
    return 0


def _positive_int(value: str) -> int:
    """``--repeat`` needs at least one run: the median of no run is undefined."""
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {number}")
    return number


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--measure"]:
        return _measure_child(argv[2:] if argv[1:2] == ["--"] else argv[1:])
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("repositories", nargs="+", type=Path)
    parser.add_argument(
        "--variant",
        action="append",
        required=True,
        metavar="LABEL=COMMAND",
        help="Label and command line running better-cov (repeatable)",
    )
    parser.add_argument("--repeat", type=_positive_int, default=3)
    parser.add_argument("--language", default="auto")
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=None,
        help="Directory for variants whose label contains 'cache' (emptied before a cold run)",
    )
    args = parser.parse_args(argv)
    # The variants run from another directory, and a label may hold any character: each
    # one's cache is named by its rank, below one absolute path.
    cache_root = args.cache_dir.expanduser().resolve() if args.cache_dir is not None else None

    variants = []
    for raw in args.variant:
        label, _, command = raw.partition("=")
        variants.append((label.strip(), shlex.split(command)))

    print("| Repository | Variant | Wall (s) | User CPU (s) | System CPU (s) | Peak RSS (MB) |")
    print("| --- | --- | ---: | ---: | ---: | ---: |")
    with tempfile.TemporaryDirectory() as scratch:
        for index, repository in enumerate(args.repositories):
            root = repository.expanduser().resolve()
            # Like the CLI with PROJECT_DIR: the root ``src/`` directory when there is one.
            sources = root / "src" if (root / "src").is_dir() else root
            files = source_files(sources)
            report = find_report(root) or minimal_report(
                root, files, Path(scratch) / f"report-{index}.xml"
            )
            # better-cov only writes its output below the current directory.
            output = Path("out.json")
            commands = []
            for rank, (label, command) in enumerate(variants):
                full = [
                    *command,
                    "--coverage-xml", str(report),
                    "--source-dirs", str(sources),
                    "--language", args.language,
                    "--output", str(output),
                    "--top-n", "0",
                ]
                cache = cache_root / f"variant-{rank}" if cache_root and "cache" in label else None
                if cache is not None:
                    full += ["--cache-dir", str(cache)]
                commands.append((label, full, cache))
            # Variants alternate within each repetition: a warm-up or a busy moment of
            # the machine does not favour one of them.
            measures: dict[str, list[Measure]] = {label: [] for label, _, _ in commands}
            for _ in range(args.repeat):
                for label, full, cache in commands:
                    if "cold" in label and cache is not None:
                        shutil.rmtree(cache, ignore_errors=True)
                    measures[label].append(measure_once(full, Path(scratch)))
            for label, _, _ in commands:
                runs = measures[label]
                print(
                    f"| {describe(files)} | {label} "
                    f"| {statistics.median(m.wall for m in runs):.2f} "
                    f"| {statistics.median(m.user for m in runs):.2f} "
                    f"| {statistics.median(m.system for m in runs):.2f} "
                    f"| {statistics.median(m.rss_mb for m in runs):.0f} |",
                    flush=True,
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())
