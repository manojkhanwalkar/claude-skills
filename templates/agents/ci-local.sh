#!/usr/bin/env bash
# Template: run exactly what CI's build and style jobs run, so a clean local run means a clean CI job.
# Copy to scripts/ci-local.sh, replace the COMMANDS below with the project's own CI commands
# (copy them from .github/workflows/*.yml), and keep the two in step. Exit non-zero on the first failure.
set -euo pipefail
cd "$(dirname "$0")/.."
# Example (Maven, formatter + Checkstyle + Error Prone + rules test, as the style job runs it):
#   ./mvnw -B -ntp verify -Dtest=RulesTest -Dcoverage.minimum=0 -Djacoco.skip=true
# Example (touched tests with the coverage gate):
#   ./mvnw -B -ntp verify -Dtest='<pkg>.*Test'
echo "ci-local.sh: replace this line with the project's CI commands" >&2
exit 2
