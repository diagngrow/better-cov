# better-cov

[![PyPI version](https://badge.fury.io/py/better-cov.svg)](https://pypi.org/project/better-cov/)
[![Python](https://img.shields.io/pypi/pyversions/better-cov.svg)](https://pypi.org/project/better-cov/)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)

**Coverage score weighted by function importance.**

Standard line coverage treats every function equally. `better-cov` gives a higher weight to functions that are actually used — measured by how often they are imported across your codebase — so the score reflects what matters most.

Supported source files are Python (`.py`), JavaScript (`.js`, `.jsx`, `.mjs`, `.cjs`), TypeScript (`.ts`, `.tsx`, `.mts`, `.cts`), Vue single-file components (`.vue`), Java (`.java`), PHP (`.php`), and C# (`.cs`).

## How it works

```text
weighted_score = Σ(line_rate_i × importance_i) / Σ(importance_i)
```

1. Parses a Cobertura XML coverage report (or a JaCoCo XML report for Java).
2. Extracts function-level coverage from report methods or source ranges.
3. Uses Python's AST, or Tree-sitter for JavaScript, TypeScript, Vue, Java, PHP, and C#.
4. Counts resolved runtime imports and re-exports across source files. For Java, PHP, C#, and Vue components, using a class or a component counts for its whole file — through an import, and in Java, PHP and C# also without one (same package or namespace, fully qualified name, Java `import a.b.*`).
5. Computes a weighted score, prints it, and exports JSON (and optionally Markdown), including the files that form the **untested core** of the code base.

`better-cov` accepts **Cobertura XML**, plus **JaCoCo XML** for Java. LCOV, Clover, and tool-specific JSON formats are not supported.

## Installation

```bash
# Via pip (recommended)
pip install better-cov

# Via uv
uv add better-cov

# Via pipx (isolated CLI)
pipx install better-cov
```

## Quick start

```bash
# Auto-detect the report, source directories, and languages from a project root
better-cov /path/to/your/project

# Explicit paths and language
better-cov --coverage-xml coverage.xml --source-dirs src/ --language python

# Multiple source directories
better-cov --coverage-xml coverage.xml --source-dirs packages/app/src packages/lib/src
```

With `PROJECT_DIR`, `better-cov` checks `coverage.xml` and then `coverage/cobertura-coverage.xml`. It uses the root `src/` directory when present, otherwise it discovers nested `src/` directories for monorepos.

## Generate Cobertura coverage

### Python / pytest

```bash
pytest --cov=src --cov-report=xml:coverage.xml
```

### JavaScript / TypeScript with Jest

Add Cobertura to `jest.config.js`, `jest.config.ts`, or the equivalent project configuration:

```js
module.exports = {
  collectCoverage: true,
  coverageReporters: ['text', 'cobertura'],
};
```

Jest writes `coverage/cobertura-coverage.xml` by default.

### JavaScript / TypeScript with Vitest

Set `coverage.reporter` in `vitest.config.js` or `vitest.config.ts`:

```ts
import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    coverage: {
      reporter: ['text', 'cobertura'],
    },
  },
});
```

Vitest also writes `coverage/cobertura-coverage.xml` by default.

### Vue

Vue components are read with `--language javascript`, `typescript`, or `auto`: the `<script>` and `<script setup>` blocks are analysed with the line numbers of the `.vue` file. Generate the report with Vitest as above (with `@vitejs/plugin-vue`), and include `.vue` files in `coverage.include`.

### Java with JaCoCo

`better-cov` reads the JaCoCo XML report directly, without conversion. Gradle only writes the HTML report by default: enable the XML one in `build.gradle` first:

```groovy
jacocoTestReport {
    reports {
        xml.required = true
    }
}
```

Then generate the report and run `better-cov`:

```bash
# Maven
mvn org.jacoco:jacoco-maven-plugin:prepare-agent test org.jacoco:jacoco-maven-plugin:report
better-cov --coverage-xml target/site/jacoco/jacoco.xml --source-dirs src/main/java --language java

# Gradle (with the jacoco plugin)
./gradlew test jacocoTestReport
better-cov --coverage-xml build/reports/jacoco/test/jacocoTestReport.xml --source-dirs src/main/java --language java
```

Classes used without an import count too: a class of the same package, a fully qualified name (`new com.acme.core.Bank()`), or a class of a package imported on demand (`import com.acme.core.*;`, the file's own package winning, as in Java). JaCoCo lambdas (`lambda$total$0`) count in their enclosing method; overloads are named `Pricing.round(int)` and `Pricing.round(int, int)`, constructors after their class (`Cart.Cart`, `Cart.Cart(int)`), static initializers `Cart.static`, in a JaCoCo report as in a Java Cobertura report (cover2cover, for example). The raw coverage of a file whose methods share a line (a field initializer run by two constructors) uses the report's own counter for the file, so each line counts once.

An aggregated report (`jacoco:report-aggregate`) writes one `<group>` per module: two modules holding the same package and file name stay two files, each named by the module's source file (`service-a/src/main/java/...`). In every JaCoCo report, files are named by their path in the repository (`src/main/java/com/acme/Pricing.java`), like PHP and C# files; a report file not found under `--source-dirs` keeps the report's package path (`com/acme/Pricing.java`). A Java Cobertura report keeps the package path of its entries (`com/acme/Pricing.java`); when two modules hold the same class (a report converted from a multi-module build), each copy keeps its own functions under that path, never merged with the other.

```bash
# Multi-module Maven build, from the project root. `report-aggregate` reads the modules its own
# module depends on, not the `<modules>` of the parent: add a module (`coverage-report/`) whose
# pom.xml lists service-a and service-b as <dependencies>, and add it to the parent's <modules>.
mvn org.jacoco:jacoco-maven-plugin:prepare-agent verify org.jacoco:jacoco-maven-plugin:report-aggregate
better-cov --coverage-xml coverage-report/target/site/jacoco-aggregate/jacoco.xml --language java \
  --source-dirs service-a/src/main/java service-b/src/main/java
```

Each `<group>` is matched against the module directories of the file's path relative to the repository (the current directory, or `PROJECT_DIR`), never against the directories above it, so a checkout named like a module (`/app`, `<repo>/<repo>`) changes nothing. Any of `.`, `service-a service-b`, or the modules' `src/main/java` works, relative or absolute; scanning one module only (`--source-dirs service-a/src/main/java`) leaves the other groups' files apart, under `<group>/<package path>`, never added to the scanned module. Outside the repository, files are matched relative to the common parent of the source directories, or, when no module directory lies below it, by the nearest directory named like a group above it, up to the first directory holding a build file. A group named after its artifactId (`acme-billing` for `billing/`) gets the scanned file that no other group's directory holds, unless another group of the report lists the same package path.

In multi-module builds, pass the project root (or every `src/main/java`) as `--source-dirs`. When several modules declare the same class, an import resolves to the copy that the importer's module can see (itself or the in-tree modules it depends on, transitively, read from `pom.xml` `<dependencies>` or Gradle `project(':x')` / `projects.x` references); Maven modules listed in an aggregator's `<modules>` count even without scanned `.java` files, and literal Gradle paths match exactly while `projects.x` accessors ignore case, `-` and `_`; among visible copies the copy nearest to the importer wins. When no build file applies, or when none of the copies is visible from the importer's module, every copy competes again and the nearest one wins. Dependencies inherited from a parent `pom.xml`, `<dependencyManagement>`, profiles and version catalogs are not read. Gradle references are not filtered by configuration or usage: any `project(':x')` or `projects.x` in a build file counts as a dependency, even one used only in a task. Likewise, Maven `<scope>` and `<optional>` are ignored and every in-tree dependency is followed transitively; a `<module>` naming another POM file (`mid/alternate.xml`) is read through `mid/pom.xml`; and only `${project.groupId}`, `${pom.groupId}`, `${groupId}` and `${project.parent.groupId}` are expanded in a dependency's group (other properties stay literal). A Gradle module is a directory with its own `build.gradle(.kts)`, and a Maven module without scanned sources is known only when a discovered aggregator lists it in `<modules>`. The computed visibility is therefore an approximation of the build classpath: a missed dependency can leave the right copy invisible, in which case the nearest visible copy wins, and all copies compete again only when none is visible from the importer's module.

### PHP with PHPUnit

PHPUnit 9.4 and later write Cobertura directly (Xdebug or PCOV must be enabled). Imports are resolved with the PSR-4 rules (`autoload` and `autoload-dev`) of every `composer.json` found under `--source-dirs` and in their parent directories (`vendor/`, `node_modules/` and `.git/` excluded), so a monorepo package can use a class another package declares. When several rules match a class, only those whose target file exists compete; the longest prefix wins, then the `composer.json` of the importing file or of its nearest parent directory, then the shallowest one, then the alphabetical path — never the order in which the disk lists files.

A class counts even without `use`: a class of the same namespace, a fully qualified name (`new \App\Billing\Money()`), a name relative to the namespace or to an imported alias (`Curl\Util::execute()`), and a trait pulled into a class body (`use Loggable;`). Type hints, `new`, `extends`, `implements`, static calls, `instanceof`, `catch` and attributes are read; `self`, `static`, `parent` and scalar types are not classes.

```bash
XDEBUG_MODE=coverage vendor/bin/phpunit --coverage-cobertura coverage.xml
better-cov --coverage-xml coverage.xml --source-dirs src --language php
```

### C# with coverlet

```bash
dotnet test --collect:"XPlat Code Coverage" --results-directory coverage
better-cov --coverage-xml coverage/<run-id>/coverage.cobertura.xml --source-dirs src --language csharp
```

Methods written by the compiler are attached to the method of the source code: the `MoveNext` of an `async` or iterator method (`<ComputeAsync>d__2`), lambdas (`<Run>b__1_0`, async ones included) and local functions (`<Run>g__Priced|4_1`), their lines merged. A method keeps its name when it is unique in its class, and is named after its class (`Worker.Run`) when another class of the same file has a method of that name; overloads are named `Pricing.Round(int)` and `Pricing.Round(int, int)`, constructors after their class (`Batch.Batch`), static constructors `Batch.static`.

For PHP and C#, report paths written inside a container (for example `/work/src/...`) are matched to the files found under `--source-dirs` by their path. The project's root in the container is the prefix that, once removed, makes the most report entries name files of the repository (the current directory, or `PROJECT_DIR`), provided most of the entries below that prefix do (a lone `index.php` at the repository's root matching `/var/www/index.php` does not make `/var/www` the root): an entry below it, absolute or relative to an absolute `<source>`, is attached to the scanned file at the same path in the repository, or to nothing (`/app/Program.cs` is never attached to `Services/Program.cs`, even when only `Services` is scanned). An entry outside that root (a subfolder mounted on its own, such as `./libs/shared:/shared`) can still be attached to a file of the repository, but only to one that no entry below the root describes. When no such root is found, a scanned file describes a report entry only when its path ends with every directory and the name of the entry (`Api/Program.cs` is never attached to `Worker/Program.cs`). A relative entry below an absolute `<source>` missing from this machine is read as the absolute entry `<source>/<entry>` (`<source>/</source>` with `app/Services/Foo.cs` is `/app/Services/Foo.cs`). The limit: below `<source>/</source>`, a file at the root of the mount (`app/Program.cs`) is attached to nothing. Those files are named in the JSON relative to the current directory, or to `PROJECT_DIR` when it is given; a file outside it is named relative to the parent of its source directory, and a file outside both keeps its full path.

## CLI reference

```text
usage: better_cov [-h] [--coverage-xml PATH] [--source-dirs DIR [DIR ...]]
                  [--language {auto,python,javascript,typescript,java,php,csharp}]
                  [--output PATH] [--min-score PCT] [--min-importance FLOAT]
                  [--top-n N] [--markdown-output PATH] [--jobs N]
                  [--cache-dir PATH] [--untested-core-percentile FLOAT]
                  [--untested-core-coverage FLOAT] [PROJECT_DIR]
```

| Argument | Default | Description |
|---|---|---|
| `PROJECT_DIR` | — | Project root used to auto-detect the Cobertura report and `src/` directories |
| `--coverage-xml` | `coverage.xml` | Path to a Cobertura XML report |
| `--source-dirs` | `src/` | Directories scanned to compute import counts |
| `--language` | `auto` | `auto`, `python`, `javascript`, `typescript`, `java`, `php`, or `csharp`; auto-detection uses file extensions |
| `--output` | `better_cov.json` | JSON export path |
| `--markdown-output` | — | Optional Markdown export path |
| `--min-score` | — | Fail with exit code 1 if the score is below this percentage |
| `--min-importance` | `0.1` | Floor importance for functions with zero imports |
| `--top-n` | `10` | Number of functions shown in console and Markdown reports |
| `--jobs` | `1` | Worker processes analysing source files; the result is identical whatever the value (see [Performance](#performance)) |
| `--cache-dir` | — | Reuse per-file analyses between runs (e.g. in CI): imports, and for Python, JavaScript, TypeScript, Vue and PHP also function ranges and exports, so a cached file is not read again. Modified files are analysed again. Nothing is written without it |
| `--untested-core-percentile` | `0.9` | Importance percentile (0 to 1) from which a file belongs to the core of the code base |
| `--untested-core-coverage` | `0.5` | A core file whose coverage (0 to 1) is below this rate is flagged as untested core |

Both thresholds must be numbers between 0 and 1: anything else (`1.5`, `-1`, `nan`) stops the CLI with exit code 2. The thresholds applied are written in the `config` of the JSON export.

Language selection maps to these extensions:

| Value | Extensions |
|---|---|
| `python` | `.py` |
| `javascript` | `.js`, `.jsx`, `.mjs`, `.cjs`, `.vue` |
| `typescript` | `.ts`, `.tsx`, `.mts`, `.cts`, `.vue` |
| `java` | `.java` |
| `php` | `.php` |
| `csharp` | `.cs` |
| `auto` | All of the above, selected per file |

## TypeScript module resolution

TypeScript imports are resolved against scanned source files using local `tsconfig.json` and `jsconfig.json` files. The resolver supports:

- JSONC configuration, `compilerOptions.baseUrl`, and `compilerOptions.paths`;
- relative or absolute local `extends` chains;
- project `references`, including referenced packages in monorepos;
- TypeScript equivalents for `.js`, `.jsx`, `.mjs`, and `.cjs` import specifiers.

Resolution deliberately excludes `node_modules`. Package-based `extends`, Node package resolution, and aliases defined only in bundler configuration are not supported; expose local aliases through `baseUrl`/`paths` and include their files in `--source-dirs`.

## CI integration

### GitHub Action

```yaml
- name: Run tests with coverage
  run: pytest --cov=src --cov-report=xml:coverage.xml

- name: Check weighted coverage
  uses: diagngrow/better-cov@main
  with:
    coverage-xml: coverage.xml
    source-dirs: src/
    language: auto
    min-score: 60
```

### Manual install

```yaml
- name: Check weighted coverage
  run: |
    pip install better-cov
    better-cov . --language auto --min-score 60
```

Exit codes: `0` = success, `1` = below threshold, `2` = input file not found.

## Output

The console report shows weighted and raw coverage plus the most important functions. `better_cov.json` contains the aggregate scores, configuration, and per-function coverage and importance; use `--markdown-output` for a PR-friendly report.

`better_cov.json` also lists, under `files`, every file of the coverage report with:

- `importance_percentile`: the file's rank by importance, from 0 to 1. A file's importance is the importance of the file itself (the imports of the whole file), or the highest importance of its functions — never a sum, so it does not grow with the number of methods. The percentile is the number of report files strictly less important divided by `n - 1`, where `n` is the number of report files: equally important files share the value of the bottom of their group, so a large group of equal files below the top is not flagged as a whole, while the files tied at the top, and a file alone in the report, are at `1`;
- `line_rate`, `lines_covered`, `lines_total`: the file's coverage;
- `untested_core`: `true` when the file is used (importance above 0), at or above `--untested-core-percentile` and covered below `--untested-core-coverage`; a file nobody uses is never part of the untested core;
- `uncovered_functions`: its functions with no covered line, from the most to the least imported.

Files that are missing from the coverage report are neither listed nor ranked.

## Performance

Measured on one machine (10 CPUs, median of 5 interleaved runs, `scripts/benchmark.py`) on [element-plus](https://github.com/element-plus/element-plus) at commit `d2d7112f80b2dc1c2c6b5fb142ae45a726cac07a` (2,257 TypeScript, JavaScript and Vue files, a Cobertura report listing every line):

| | Wall time | CPU time (user + system) | Peak memory (largest process) |
|---|---:|---:|---:|
| 0.3.0 (does not analyse `.vue` files) | 17.3 s | 17.1 s | 125 MB |
| 0.4.0, default (`--jobs 1`) | 4.4 s | 4.3 s | 94 MB |
| 0.4.0, `--jobs 4` | 3.9 s | 5.2 s | 95 MB |
| 0.4.0, `--jobs 10` | 3.7 s | 6.3 s | 93 MB |
| 0.4.0, warm `--cache-dir` | 3.6 s | 3.4 s | 94 MB |

Peak memory is the peak RSS of the largest process: with `--jobs N`, each of the `N` workers uses about as much again, so the total footprint is higher.

`--jobs` defaults to `1`: on a code base of a few hundred files, workers are slower than a single process and use several times its CPU time (191 files: 0.43 s with `--jobs 1`, 0.57 s with `--jobs 10`). Raise it only for large code bases, where it saves about 15 % of the wall time for more CPU time. A warm `--cache-dir` reads the stored analyses in the main process, without any worker.

## Known limits

- Importance counts the files that use a file, read statically: dynamic uses (reflection, dependency-injection containers configured by strings, `new $class` in PHP, `Class.forName` in Java) are not seen.
- A Java class is found in the file named after it: a second top-level type of a file (`class Helper` in `Types.java`) used from another file does not count for that file. Names are read per file, not per scope: a variable named like the first segment of a qualified name (`com`) hides that name in the whole file, and so does a type parameter or a statically imported member named like a class.
- Java usages without an import are found by name: a static access is recognised when the name starts with an upper-case letter (`Rates.rate()`), a lower-case first segment is read as a package (`outer.Inner` does not count for a class named `outer`), and a class with the same simple name as a class of the file's package resolves to that package, as `javac` would, unless a single import brings that name (`import static com.lib.Outer.Inner;` included). Fully qualified annotations (`@com.acme.Audited`) count like any fully qualified name. In the default package (no `package` line), a class used without an import is looked for in the importer's directory only. Names written only in comments or Javadoc do not count.
- PHP names written only in docblocks (`@param Money $amount`) do not count; a `composer.json` outside `--source-dirs` and their parents is not read.
- The coverage of a merged JaCoCo method (a method and its lambdas) adds the methods' line counters; a lambda written on the same line as its enclosing code counts that line twice for that method, never for the file or the raw coverage.
- Module visibility in multi-module Java builds is an approximation of the build classpath (see above).
- In a Vue single-file component, a custom block (`<docs>`, `<i18n>`) written after text on its line and that holds the text `<template>` hides the `<script>` that follows it.

## Project structure

```text
better_cov/
├── languages/
│   ├── base.py              # Language adapter contracts
│   ├── registry.py          # --language selection and extension detection
│   ├── python.py            # Python AST analysis and import resolution
│   ├── javascript.py        # Tree-sitter JavaScript/JSX analysis
│   ├── typescript.py        # Tree-sitter TypeScript/TSX adapter
│   ├── typescript_config.py # JSONC config and monorepo path resolution
│   ├── vue.py               # <script> blocks of Vue single-file components
│   ├── java.py              # Tree-sitter Java adapter
│   ├── php.py               # Tree-sitter PHP adapter with Composer PSR-4 resolution
│   └── csharp.py            # Tree-sitter C# adapter (types resolved across namespaces)
├── parsers/
│   ├── cobertura.py         # Cobertura parser (dispatches JaCoCo reports)
│   ├── jacoco.py            # JaCoCo XML parser (aggregated <group> reports included)
│   ├── method_names.py      # Compiler-generated members, overloads and constructors
│   └── paths.py             # Names of located files in the JSON export
├── cache.py                 # Optional on-disk reuse of per-file analyses
├── indicators/
│   ├── base.py              # ImportanceIndicator abstract interface
│   └── import_count.py      # Multi-language import-count indicator
├── models.py                # Shared coverage models
├── scorer.py                # Weighted score computation
├── reporter.py              # Console, JSON, and Markdown reports
└── cli.py                   # CLI entry point
```

## Requirements

- Python ≥ 3.10
- Runtime source analysis uses `json5`, `tree-sitter`, and the Tree-sitter grammars for JavaScript, TypeScript, Java, PHP, and C#
