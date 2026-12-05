#!/usr/bin/env bash
# Reads the catalog of apps (kubernetes/apps/catalog/<app>.yaml, docs/adr/033) from scripts. Source it, never run it.
# The files are flat YAML, and the control node has no YAML tool for scripts, so the few keys that matter are read with
# grep (the schema of the platform chart, kubernetes/platform/app/values.schema.json, checks everything else).
CATALOG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/kubernetes/apps/catalog"
readonly CATALOG_DIR

catalog_apps() { # prints the names, one per line
  local file
  for file in "${CATALOG_DIR}"/*.yaml; do
    [[ -e "${file}" ]] || continue
    basename "${file}" .yaml
  done
}

catalog_has_key() { # <app> <key>
  grep -qE "^$2:" "${CATALOG_DIR}/$1.yaml"
}

catalog_value() { # <app> <key> <default>; a plain scalar, without quotes or a trailing comment
  local value
  value="$(grep -E "^$2:[[:space:]]" "${CATALOG_DIR}/$1.yaml" | head -n 1 | sed -E 's/^[^:]+:[[:space:]]*//; s/[[:space:]]+#.*$//; s/^"(.*)"$/\1/' || true)"
  echo "${value:-$3}"
}

# The sign-in is on unless the file says `sso: false`.
catalog_has_sso() { # <app>
  [[ "$(catalog_value "$1" sso true)" != "false" ]]
}
