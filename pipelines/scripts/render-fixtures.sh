#!/usr/bin/env bash
# Writes the platform fixtures of the shared pipelines (pipelines/fixtures/platform) for one app: the Postgres, the Secret
# `<app>-postgres-app` and the telemetry settings that the platform gives an app in the cluster (docs/adr/033).
#   render-fixtures.sh <app> <output-directory>
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly HERE

app="${1:-}"
out="${2:-}"
if ! [[ "${app}" =~ ^[a-z0-9]([-a-z0-9]{0,38}[a-z0-9])?$ ]] || [[ -z "${out}" ]]; then
  echo "Usage: $0 <app> <output-directory>   (app: lower case letters, digits and dashes)" >&2
  exit 1
fi

mkdir -p "${out}"
for file in "${HERE}"/fixtures/platform/*.yaml; do
  sed "s/__APP__/${app}/g" "${file}" >"${out}/$(basename "${file}")"
done
