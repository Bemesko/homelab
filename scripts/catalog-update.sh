#!/usr/bin/env bash
# Writes the catalog file of an app for a new release (docs/adr/033): the body of catalog-update.yaml, the workflow the
# release job of an app starts. Never run it against a catalog you have not committed: it edits the file in place.
#
#   scripts/catalog-update.sh <owner/repo> <tag> <digest> [<name>]
#
# - The repository is `bernats-homelab/*` or `Bemesko/*`, the tag is `vMAJOR.MINOR.PATCH`, the digest is `sha256:` and
#   64 hex digits.
# - The app already in the catalog (found by its repoURL): the tag must be newer than the one there, and the same tag
#   never gets a second digest (a published tag does not move). A repeat of the same release changes nothing.
# - A new app: the file gets the defaults of the golden path (a database with backup, sign-in on). The name is the
#   one given, or the repository name.
#
# Prints `name=<app>` and `mode=onboard|bump|noop` on stdout (append them to $GITHUB_OUTPUT); the reasons go to stderr.
# CATALOG_DIR overrides the folder (the tests).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly ROOT
CATALOG_DIR="${CATALOG_DIR:-${ROOT}/kubernetes/apps/catalog}"
readonly CATALOG_DIR

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

[[ $# -eq 3 || $# -eq 4 ]] || fail "usage: $0 <owner/repo> <tag> <digest> [<name>]"
repo="$1"
tag="$2"
digest="$3"
name="${4:-}"

[[ "${repo}" =~ ^(bernats-homelab|Bemesko)/[A-Za-z0-9._-]+$ ]] || fail "the repository '${repo}' is not bernats-homelab/* or Bemesko/*"
[[ "${tag}" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "the tag '${tag}' is not vMAJOR.MINOR.PATCH"
[[ "${digest}" =~ ^sha256:[a-f0-9]{64}$ ]] || fail "the digest '${digest}' is not sha256: and 64 hex digits"

url="https://github.com/${repo}"

# The app of this repository, if the catalog has it.
existing=""
for file in "${CATALOG_DIR}"/*.yaml; do
  [[ -e "${file}" ]] || continue
  if grep -qxF "repoURL: ${url}" "${file}" || grep -qE "^repoURL: ${url}[[:space:]]+#" "${file}"; then
    existing="$(basename "${file}" .yaml)"
    break
  fi
done

if [[ -n "${existing}" ]]; then
  [[ -z "${name}" || "${name}" == "${existing}" ]] || fail "${repo} is the app '${existing}' in the catalog, not '${name}'"
  name="${existing}"
  file="${CATALOG_DIR}/${name}.yaml"
  current_tag="$(grep -E '^targetRevision:' "${file}" | head -n 1 | sed -E 's/^[^:]+:[[:space:]]*//; s/[[:space:]]+#.*$//; s/"//g')"
  current_digest="$(grep -E '^imageDigest:' "${file}" | head -n 1 | sed -E 's/^[^:]+:[[:space:]]*//; s/[[:space:]]+#.*$//; s/"//g')"
  if [[ "${tag}" == "${current_tag}" ]]; then
    if [[ "${digest}" == "${current_digest}" ]]; then
      echo "${name} is already at ${tag}: nothing to do" >&2
      echo "name=${name}"
      echo "mode=noop"
      exit 0
    fi
    fail "${name} is at ${tag} with ${current_digest}: a published tag does not move, release a new version"
  fi
  newest="$(printf '%s\n%s\n' "${current_tag}" "${tag}" | sort -V | tail -n 1)"
  [[ "${newest}" == "${tag}" ]] || fail "${tag} is older than ${current_tag}, which ${name} already runs"
  sed -i -E "s|^(targetRevision:[[:space:]]*)[^[:space:]#]+|\1${tag}|; s|^(imageDigest:[[:space:]]*)[^[:space:]#]+|\1${digest}|" "${file}"
  echo "${name}: ${current_tag} -> ${tag}" >&2
  echo "name=${name}"
  echo "mode=bump"
  exit 0
fi

name="${name:-${repo#*/}}"
name="$(tr '[:upper:]' '[:lower:]' <<<"${name}")"
[[ "${name}" =~ ^[a-z0-9]([-a-z0-9]{0,38}[a-z0-9])?$ ]] || fail "'${name}' cannot be the name of an app (lower case letters, digits and dashes, 40 at most): pass one"
[[ ! -e "${CATALOG_DIR}/${name}.yaml" ]] || fail "the catalog has an app called ${name} that comes from another repository"

cat >"${CATALOG_DIR}/${name}.yaml" <<YAML
repoURL: ${url}
targetRevision: ${tag}
imageDigest: ${digest}
database: {}
YAML
echo "${name}: new app at ${tag}" >&2
echo "name=${name}"
echo "mode=onboard"
