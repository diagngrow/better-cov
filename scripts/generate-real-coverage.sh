#!/usr/bin/env bash
# Regenerate the real coverage reports of tests/fixtures/projects/real_* with the coverage
# tool of each language, in Docker. The reports are committed test data: never edit them
# by hand (spec #147, AC-10).
#
# Usage: scripts/generate-real-coverage.sh [real_vue|real_java|real_php|real_csharp ...]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROJECTS="$ROOT/tests/fixtures/projects"
USER_ID="$(id -u):$(id -g)"

run() {
  local image="$1" project="$2" command="$3"
  docker run --rm -u "$USER_ID" -e HOME=/tmp -v "$PROJECTS/$project:/work" -w /work "$image" \
    sh -c "$command"
}

generate() {
  local project="$1"
  case "$project" in
    real_vue | real_java | real_php | real_csharp) ;;
    *)
      echo "Unknown project: $project" >&2
      exit 2
      ;;
  esac
  mkdir -p "$PROJECTS/$project/coverage"
  case "$project" in
    real_vue)
      run node:22-bookworm "$project" \
        "npm install --no-audit --no-fund --loglevel=error && npx vitest run"
      rm -rf "$PROJECTS/$project/node_modules"
      ;;
    real_java)
      run maven:3.9-eclipse-temurin-21 "$project" \
        "mvn -q -B -ntp -Dmaven.repo.local=/tmp/m2 test && cp target/site/jacoco/jacoco.xml coverage/jacoco.xml"
      rm -rf "$PROJECTS/$project/target"
      ;;
    real_php)
      run composer:2 "$project" "composer install --no-interaction --quiet"
      docker run --rm -v "$PROJECTS/$project:/work" -w /work php:8.3-cli sh -c \
        "pecl install pcov >/dev/null && docker-php-ext-enable pcov \
         && php vendor/bin/phpunit --do-not-cache-result --coverage-cobertura coverage/cobertura.xml \
         && chown -R $USER_ID coverage"
      rm -rf "$PROJECTS/$project/vendor"
      ;;
    real_csharp)
      # dotnet cannot create its named mutexes as a non-root user in this image: run as root,
      # then hand the report back to the current user and drop bin/obj inside the container.
      # VSTEST_DISABLE_ARTIFACTS_DIRECTORY_VERIFICATION: without it, dotnet test fails to
      # check its artifacts directory in this image under Docker on arm64.
      docker run --rm -e DOTNET_NOLOGO=1 -e DOTNET_CLI_TELEMETRY_OPTOUT=1 \
        -e VSTEST_DISABLE_ARTIFACTS_DIRECTORY_VERIFICATION=1 \
        -v "$PROJECTS/$project:/work" -w /work mcr.microsoft.com/dotnet/sdk:8.0 sh -c \
        "dotnet test tests/Acme.Billing.Tests --collect:'XPlat Code Coverage' --results-directory /tmp/results -v q \
         && cp /tmp/results/*/coverage.cobertura.xml coverage/coverage.cobertura.xml; \
         status=\$?; find /work -type d \\( -name bin -o -name obj \\) -prune -exec rm -rf {} + \
         || { failed=\$?; [ \$status -ne 0 ] || status=\$failed; }; \
         chown -R $USER_ID coverage || { failed=\$?; [ \$status -ne 0 ] || status=\$failed; }; \
         exit \$status"
      ;;
    *)
      # Unreachable: the name was checked above, before creating any directory.
      echo "Unknown project: $project" >&2
      exit 2
      ;;
  esac
  echo "✓ $project → $(ls "$PROJECTS/$project/coverage")"
}

if [[ "$#" -eq 0 ]]; then
  set -- real_vue real_java real_php real_csharp
fi
for project in "$@"; do
  generate "$project"
done
