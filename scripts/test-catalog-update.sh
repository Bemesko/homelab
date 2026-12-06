#!/usr/bin/env bash
# Tests of scripts/catalog-update.sh against a throwaway catalog.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly ROOT
readonly SCRIPT="${ROOT}/scripts/catalog-update.sh"
D1="sha256:$(printf 'a%.0s' {1..64})"
D2="sha256:$(printf 'b%.0s' {1..64})"
readonly D1 D2

CATALOG_DIR="$(mktemp -d)"
export CATALOG_DIR
trap 'rm -rf "${CATALOG_DIR}"' EXIT

failures=0
ok() { echo "ok   $1"; }
bad() {
  echo "FAIL $1" >&2
  failures=$((failures + 1))
}

# expect_ok <title> <expected stdout> <args...>
expect_ok() {
  local title="$1" want="$2" out
  shift 2
  if out="$("${SCRIPT}" "$@" 2>/dev/null)" && [[ "${out//$'\n'/ }" == "${want}" ]]; then ok "${title}"; else bad "${title}: got '${out:-}'"; fi
}
# expect_fail <title> <text of the error> <args...>
expect_fail() {
  local title="$1" want="$2" err
  shift 2
  if err="$("${SCRIPT}" "$@" 2>&1 >/dev/null)"; then bad "${title}: it passed"; elif grep -qF -- "${want}" <<<"${err}"; then ok "${title}"; else bad "${title}: '${err}'"; fi
}

expect_ok "a new app" "name=demo mode=onboard" Bemesko/demo v0.1.0 "${D1}"
if [[ "$(cat "${CATALOG_DIR}/demo.yaml")" == "repoURL: https://github.com/Bemesko/demo
targetRevision: v0.1.0
imageDigest: ${D1}
database: {}" ]]; then ok "the new file"; else bad "the new file"; fi

expect_ok "the same release again" "name=demo mode=noop" Bemesko/demo v0.1.0 "${D1}"
expect_fail "the same tag, another digest" "does not move" Bemesko/demo v0.1.0 "${D2}"
expect_fail "an older tag" "older than v0.1.0" Bemesko/demo v0.0.9 "${D2}"
expect_ok "a newer tag" "name=demo mode=bump" Bemesko/demo v0.10.0 "${D2}"
if grep -qx "targetRevision: v0.10.0" "${CATALOG_DIR}/demo.yaml" && grep -qx "imageDigest: ${D2}" "${CATALOG_DIR}/demo.yaml" &&
  grep -qx "database: {}" "${CATALOG_DIR}/demo.yaml"; then ok "the bumped file keeps its keys"; else bad "the bumped file"; fi
expect_fail "0.10 is newer than 0.9 (not a text sort)" "older than v0.10.0" Bemesko/demo v0.9.0 "${D1}"

# Comments and other keys survive a bump.
cat >"${CATALOG_DIR}/kept.yaml" <<YAML
# why this app is special
repoURL: https://github.com/bernats-homelab/kept   # the repository
targetRevision: v1.0.0 # bumped by the release
imageDigest: ${D1}
host: kept-host
sso: false
ssoReason: it has its own login page
database:
  size: 5Gi
YAML
expect_ok "an app with comments" "name=kept mode=bump" bernats-homelab/kept v1.0.1 "${D2}"
if grep -qx "targetRevision: v1.0.1 # bumped by the release" "${CATALOG_DIR}/kept.yaml" &&
  grep -qx "imageDigest: ${D2}" "${CATALOG_DIR}/kept.yaml" && grep -qx "  size: 5Gi" "${CATALOG_DIR}/kept.yaml" &&
  grep -qx "# why this app is special" "${CATALOG_DIR}/kept.yaml"; then ok "comments and keys kept"; else bad "comments and keys kept"; fi

expect_ok "the name of the repository is not the name of the app" "name=nuxt-app mode=onboard" Bemesko/repo-with-another-name v0.1.0 "${D1}" nuxt-app
expect_fail "a name that is another app" "not 'other'" Bemesko/demo v0.11.0 "${D1}" other
expect_fail "a name taken by another repository" "another repository" Bemesko/elsewhere v0.1.0 "${D1}" demo
expect_fail "a repository of someone else" "not bernats-homelab" evil/demo v0.1.0 "${D1}"
expect_fail "a branch is not a tag" "not vMAJOR" Bemesko/new main "${D1}"
expect_fail "a pre-release" "not vMAJOR" Bemesko/new v1.0.0-rc1 "${D1}"
expect_fail "a bad digest" "not sha256" Bemesko/new v1.0.0 "sha256:abc"
expect_fail "an upper case repository gives a name that must be passed" "cannot be the name" Bemesko/New_App v1.0.0 "${D1}"
expect_ok "a name passed for it" "name=new-app mode=onboard" Bemesko/New_App v1.0.0 "${D1}" new-app

if [[ ${failures} -gt 0 ]]; then
  echo "${failures} test(s) failed" >&2
  exit 1
fi
echo "all catalog-update tests passed"
