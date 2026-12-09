"""Benchmark better-cov wall time and peak memory on real repositories.

For each repository the script synthesizes a minimal Cobertura report that
lists every source file better-cov could analyse (no test suite runs: the
benchmark measures parsing and importance computation, which dominate), then
runs better-cov several times and records the median wall time and the peak
resident set size (max RSS) of the better-cov process.

Two kinds of better-cov can be measured:

* a published release (``--version 0.3.0``), installed once into an isolated
  virtual environment with ``uv``;
* the local working tree (``--local``), run with the project's ``.venv``
  interpreter, which is what ``uv run --no-sync python -m better_cov`` does.

Repositories come from positional directories and/or a JSON manifest::

    {"repos": [{"name": "typescript-express", "path": "typescript-express",
                "origin": "https://github.com/org/repo", "commit": "<sha>"}]}

Relative ``path`` values are resolved against the manifest's directory. With
``--fetch``, missing repositories are shallow-cloned at ``commit``.

Every path given to the script (repositories, manifest, work directory, outputs)
must lie inside the directory it is run from.

Examples::

    python scripts/benchmark.py --manifest corpus.json --version 0.3.0
    python scripts/benchmark.py --manifest corpus.json --local --runs 5 \\
        --json-output results.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from xml.sax.saxutils import quoteattr

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "better-cov-benchmark"

LANGUAGE_EXTENSIONS: dict[str, frozenset[str]] = {
    "python": frozenset({".py"}),
    "javascript": frozenset({".js", ".jsx", ".mjs", ".cjs"}),
    "typescript": frozenset({".ts", ".tsx", ".mts", ".cts"}),
    "vue": frozenset({".vue"}),
    "java": frozenset({".java"}),
    "php": frozenset({".php"}),
    "csharp": frozenset({".cs"}),
}
EXTENSION_LANGUAGE: dict[str, str] = {
    extension: language
    for language, extensions in LANGUAGE_EXTENSIONS.items()
    for extension in extensions
}
# Values accepted by better-cov's --language, and the shape of a published version.
LANGUAGE_CHOICES = ("auto", "python", "javascript", "typescript", "java", "php", "csharp")
_VERSION_PATTERN = re.compile(r"\d+\.\d+\.\d+")
# Directories better-cov itself skips while collecting sources.
IGNORED_PARTS = frozenset({".git", ".venv", "node_modules"})


@dataclass
class RepoSpec:
    """A repository to benchmark."""

    name: str
    path: Path
    origin: str = ""
    commit: str = ""


@dataclass
class RepoInventory:
    """Source files of a repository grouped by language."""

    files: list[Path]
    lines: int
    languages: dict[str, int]

    @property
    def language_label(self) -> str:
        """Languages ordered by file count, e.g. ``typescript+javascript``."""
        ordered = sorted(self.languages.items(), key=lambda item: (-item[1], item[0]))
        return "+".join(language for language, _ in ordered) or "-"


@dataclass
class BenchmarkResult:
    """Measurements of one better-cov flavour on one repository."""

    repo: str
    language: str
    files: int
    lines: int
    version: str
    runs: int
    median_seconds: float | None
    peak_mb: float | None
    wall_seconds: list[float] = field(default_factory=list)
    exit_codes: list[int] = field(default_factory=list)
    origin: str = ""
    commit: str = ""
    error: str = ""


@dataclass
class Runner:
    """A better-cov command line (without arguments) and its label."""

    label: str
    command: list[str]


def contained(path: Path, root: Path) -> Path:
    """Resolve ``path`` and refuse it unless it lies inside ``root``.

    Every path the benchmark reads, writes or runs comes from its command line or
    from a manifest: keeping them under the directory it is run from prevents a
    mistyped or crafted argument from reaching the rest of the file system.
    """
    resolved = os.path.realpath(path)
    base = os.path.realpath(root)
    if os.path.commonpath([resolved, base]) != base:
        raise SystemExit(f"{path} is outside {base}: run the benchmark from a parent directory")
    return Path(resolved)


def published_version(value: str) -> str:
    """Accept only a release number such as ``0.3.0``."""
    if not _VERSION_PATTERN.fullmatch(value):
        raise argparse.ArgumentTypeError(f"not a release number: {value!r}")
    return value


def load_manifest(manifest: Path, root: Path) -> list[RepoSpec]:
    """Read repository specs from a JSON manifest; every path stays inside ``root``."""
    manifest = contained(manifest, root)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    base = manifest.parent
    specs: list[RepoSpec] = []
    for entry in data.get("repos", []):
        path = Path(entry.get("path") or entry["name"]).expanduser()
        specs.append(
            RepoSpec(
                name=entry.get("name") or path.name,
                path=contained(path if path.is_absolute() else base / path, root),
                origin=entry.get("origin", ""),
                commit=entry.get("commit", ""),
            )
        )
    return specs


def fetch_repo(spec: RepoSpec) -> None:
    """Shallow-clone a missing repository at its frozen commit."""
    if spec.path.exists() or not spec.origin:
        return
    spec.path.mkdir(parents=True)
    git = ["git", "-C", str(spec.path)]
    subprocess.run([*git, "init", "--quiet"], check=True)
    subprocess.run([*git, "remote", "add", "origin", spec.origin], check=True)
    ref = spec.commit or "HEAD"
    subprocess.run(
        [*git, "fetch", "--quiet", "--depth", "1", "origin", ref], check=True
    )
    subprocess.run([*git, "checkout", "--quiet", "FETCH_HEAD"], check=True)


def inventory(repo: Path, languages: set[str] | None) -> RepoInventory:
    """List the source files better-cov ``--language auto`` would consider."""
    files: list[Path] = []
    counts: dict[str, int] = {}
    lines = 0
    for path in sorted(repo.rglob("*")):
        relative = path.relative_to(repo)
        if IGNORED_PARTS.intersection(relative.parts) or not path.is_file():
            continue
        language = EXTENSION_LANGUAGE.get(path.suffix.lower())
        if language is None or (languages is not None and language not in languages):
            continue
        files.append(relative)
        counts[language] = counts.get(language, 0) + 1
        lines += _count_lines(path)
    return RepoInventory(files=files, lines=lines, languages=counts)


def _count_lines(path: Path) -> int:
    """Count non-blank lines of a text file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    return sum(1 for line in text.splitlines() if line.strip())


def write_cobertura(repo: Path, files: list[Path], destination: Path) -> None:
    """Write a minimal Cobertura report covering every other non-blank line."""
    parts = [
        '<?xml version="1.0" ?>',
        '<coverage version="7.0" timestamp="0" line-rate="0.5" branch-rate="0">',
        f"<sources><source>{_escape(str(repo))}</source></sources>",
        "<packages>",
        '<package name="benchmark" line-rate="0.5" branch-rate="0">',
        "<classes>",
    ]
    for relative in files:
        text = (repo / relative).read_text(encoding="utf-8", errors="replace")
        numbers = [
            number
            for number, line in enumerate(text.splitlines(), start=1)
            if line.strip()
        ]
        filename = quoteattr(relative.as_posix())
        parts.append(
            f'<class name={filename} filename={filename} line-rate="0.5" branch-rate="0">'
        )
        parts.append("<methods/><lines>")
        parts.extend(
            f'<line number="{number}" hits="{index % 2}"/>'
            for index, number in enumerate(numbers)
        )
        parts.append("</lines></class>")
    parts.extend(["</classes>", "</package>", "</packages>", "</coverage>"])
    destination.write_text("\n".join(parts), encoding="utf-8")


def _escape(text: str) -> str:
    """Escape text content for XML."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def published_runner(version: str, cache_dir: Path) -> Runner:
    """Install a published better-cov into a cached venv and return its CLI."""
    venv = cache_dir / f"better-cov-{version}"
    binary = venv / "bin" / "better-cov"
    if not binary.exists():
        uv = shutil.which("uv")
        if uv is None:
            raise SystemExit("uv is required to install a published better-cov")
        subprocess.run([uv, "venv", "--quiet", str(venv)], check=True)
        subprocess.run(
            [
                uv,
                "pip",
                "install",
                "--quiet",
                "--python",
                str(venv / "bin" / "python"),
                f"better-cov=={version}",
            ],
            check=True,
        )
    return Runner(label=version, command=[str(binary)])


def local_runner(project: Path) -> Runner:
    """Return the working-tree CLI, as ``uv run --no-sync python -m better_cov``."""
    python = project / ".venv" / "bin" / "python"
    if not python.exists():
        raise SystemExit(f"{python} not found: run `uv sync` in {project} first")
    revision = subprocess.run(
        ["git", "-C", str(project), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "-C", str(project), "status", "--porcelain", "--", "better_cov"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    label = f"local@{revision or '?'}{'+dirty' if dirty else ''}"
    env_path = f"PYTHONPATH={project}"
    return Runner(
        label=label, command=["env", env_path, str(python), "-m", "better_cov"]
    )


_GNU_TIME = Path("/usr/bin/time")


def run_once(command: list[str], cwd: Path, log: Path) -> tuple[float, float, int]:
    """Run a command, returning wall seconds, max RSS in MB and exit code.

    On Linux a forked child starts with its parent's RSS high-water mark, so the
    ``ru_maxrss`` seen by this (growing) script would carry over between repositories.
    GNU ``time`` is a small intermediate process: its ``%M`` measures better-cov alone.
    """
    rss_file = log.with_suffix(".rss")
    gnu_time = sys.platform.startswith("linux") and _GNU_TIME.is_file()
    if gnu_time:
        command = [str(_GNU_TIME), "-f", "%M", "-o", str(rss_file), *command]
    with log.open("wb") as handle:
        start = time.perf_counter()
        process = subprocess.Popen(
            command, cwd=cwd, stdout=handle, stderr=subprocess.STDOUT
        )
        _, status, usage = os.wait4(process.pid, 0)
        elapsed = time.perf_counter() - start
    process.returncode = os.waitstatus_to_exitcode(status)
    if gnu_time:
        lines = rss_file.read_text(encoding="utf-8").split()
        rss_file.unlink(missing_ok=True)
        return elapsed, int(lines[-1]) / 1024 if lines else float("nan"), process.returncode
    # ru_maxrss is in kilobytes on Linux and in bytes on macOS.
    divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
    return elapsed, usage.ru_maxrss / divisor, process.returncode


def benchmark_repo(
    spec: RepoSpec,
    runner: Runner,
    runs: int,
    language_arg: str,
    languages: set[str] | None,
    work_root: Path,
    keep_logs: bool,
) -> BenchmarkResult:
    """Measure one better-cov flavour on one repository."""
    repo = spec.path.resolve()
    found = inventory(repo, languages)
    result = BenchmarkResult(
        repo=spec.name,
        language=found.language_label,
        files=len(found.files),
        lines=found.lines,
        version=runner.label,
        runs=runs,
        median_seconds=None,
        peak_mb=None,
        origin=spec.origin,
        commit=spec.commit,
    )
    if not found.files:
        result.error = "no supported source files"
        return result
    work = work_root / spec.name
    work.mkdir(parents=True, exist_ok=True)
    write_cobertura(repo, found.files, work / "coverage.xml")
    command = [
        *runner.command,
        "--coverage-xml",
        str(work / "coverage.xml"),
        "--source-dirs",
        str(repo),
        "--language",
        language_arg,
        "--output",
        "better_cov.json",
        "--top-n",
        "0",
    ]
    peaks: list[float] = []
    for index in range(runs):
        log = work / f"run-{index + 1}.log"
        elapsed, peak, code = run_once(command, work, log)
        result.wall_seconds.append(round(elapsed, 3))
        result.exit_codes.append(code)
        peaks.append(peak)
        if code not in (0, 1):
            tail = (
                log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            )
            result.error = tail[-1] if tail else f"exit code {code}"
            if not keep_logs:
                print(
                    log.read_text(encoding="utf-8", errors="replace"), file=sys.stderr
                )
            break
    if not result.error:
        result.median_seconds = round(statistics.median(result.wall_seconds), 3)
        result.peak_mb = round(max(peaks), 1)
    return result


def markdown_table(results: list[BenchmarkResult]) -> str:
    """Render results as a Markdown table."""
    lines = [
        "| Repo | Language | Files | Lines | Version | Median s | Peak MB |",
        "|---|---|---:|---:|---|---:|---:|",
    ]
    for item in results:
        seconds = (
            f"{item.median_seconds:.2f}" if item.median_seconds is not None else "-"
        )
        peak = f"{item.peak_mb:.1f}" if item.peak_mb is not None else "-"
        if item.error:
            peak = f"{peak} ({item.error})"
        lines.append(
            f"| {item.repo} | {item.language} | {item.files} | {item.lines} "
            f"| {item.version} | {seconds} | {peak} |"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Command-line interface of the benchmark."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("repos", nargs="*", type=Path, help="Repository directories")
    parser.add_argument("--manifest", type=Path, help="JSON manifest of repositories")
    parser.add_argument(
        "--fetch", action="store_true", help="Clone missing manifest repos"
    )
    flavour = parser.add_mutually_exclusive_group()
    flavour.add_argument(
        "--version",
        action="append",
        type=published_version,
        help="Published better-cov version",
    )
    flavour.add_argument(
        "--local", action="store_true", help="Benchmark the working tree"
    )
    parser.add_argument(
        "--project",
        type=Path,
        default=PROJECT_ROOT,
        help="better-cov working tree used by --local (default: this checkout)",
    )
    parser.add_argument("--runs", type=int, default=3, help="Runs per repository")
    parser.add_argument(
        "--language",
        default="auto",
        choices=LANGUAGE_CHOICES,
        help="Value passed to --language",
    )
    parser.add_argument(
        "--only-languages",
        help="Comma-separated languages to list in the report "
        f"(default: all of {', '.join(LANGUAGE_EXTENSIONS)})",
    )
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--work-dir", type=Path, help="Keep reports and logs here")
    parser.add_argument("--json-output", type=Path, help="Write results as JSON")
    return parser


def _specs(args: argparse.Namespace, root: Path) -> list[RepoSpec]:
    """Repositories from positional directories and the manifest, fetched if asked."""
    specs = [
        RepoSpec(name=path.resolve().name, path=contained(path, root)) for path in args.repos
    ]
    if args.manifest:
        specs.extend(load_manifest(args.manifest, root))
    if not specs:
        raise SystemExit("no repository given (positional directories or --manifest)")
    if args.fetch:
        for spec in specs:
            fetch_repo(spec)
    return specs


def _runners(args: argparse.Namespace, root: Path) -> list[Runner]:
    """The better-cov flavours to measure: the working tree or published releases."""
    if args.local:
        return [local_runner(contained(args.project, root))]
    cache_dir = (
        args.cache_dir if args.cache_dir == DEFAULT_CACHE_DIR else contained(args.cache_dir, root)
    )
    return [published_runner(version, cache_dir) for version in args.version or ["0.3.0"]]


def main(argv: list[str] | None = None) -> int:
    """Entry point. Paths given on the command line must lie inside the current directory."""
    args = build_parser().parse_args(argv)
    root = Path.cwd()
    specs = _specs(args, root)
    languages = set(args.only_languages.split(",")) if args.only_languages else None
    runners = _runners(args, root)
    work_root = (
        contained(args.work_dir, root)
        if args.work_dir
        else Path(tempfile.mkdtemp(prefix="better-cov-bench-"))
    )
    results: list[BenchmarkResult] = []
    for runner in runners:
        for spec in specs:
            print(f"[{runner.label}] {spec.name} ...", file=sys.stderr, flush=True)
            results.append(
                benchmark_repo(
                    spec,
                    runner,
                    args.runs,
                    args.language,
                    languages,
                    work_root / runner.label,
                    keep_logs=args.work_dir is not None,
                )
            )
    if args.work_dir is None:
        shutil.rmtree(work_root, ignore_errors=True)

    print(markdown_table(results))
    if args.json_output:
        payload = {"results": [asdict(item) for item in results]}
        contained(args.json_output, root).write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8"
        )
    return 1 if any(item.error for item in results) else 0


if __name__ == "__main__":
    sys.exit(main())
