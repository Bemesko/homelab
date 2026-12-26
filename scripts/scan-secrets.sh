#!/usr/bin/env bash
# Scans every versioned file with gitleaks (rules in .gitleaks.toml), as staged. The stock hook only reads the staged
# diff, which is empty in the CI, so there it checked nothing. The pre-commit hook puts the pinned gitleaks in the PATH.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
copy="$(mktemp -d)"
trap 'rm -rf "${copy}"' EXIT
# Only what git knows: the real inventory and other ignored files stay out. The paths in the allowlists still match.
git checkout-index --all --prefix="${copy}/"
cd "${copy}"
# --redact: the CI logs are public.
gitleaks dir . --config .gitleaks.toml --redact --no-banner --verbose
