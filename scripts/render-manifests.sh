#!/usr/bin/env bash
# Renders manifests for validation (stdout, multi-document).
#   render-manifests.sh local     -> app-of-apps chart (Tailscale/NAS on/off) + workload kustomize (offline, KSOPS through the stub)
#   render-manifests.sh upstream  -> upstream charts (argo-cd, tailscale-operator, cloudnative-pg, immich, nextcloud, reloader, prometheus, loki, tempo, grafana, otel-agent/otel-gateway, opencost) with our values (needs network)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly REPO_ROOT
readonly APPS_CHART="${REPO_ROOT}/kubernetes/apps"
# shellcheck source=lib/catalog.sh
source "${REPO_ROOT}/scripts/lib/catalog.sh"

# chart_field <chart-key> <field> -> reads kubernetes/apps/values.yaml (single source of the versions)
chart_field() {
  helm show values "${APPS_CHART}" | awk -v chart="$1" -v field="$2" '
    /^charts:/ { in_charts = 1; next }
    in_charts && /^[^[:space:]]/ { in_charts = 0 }
    in_charts && $0 ~ "^  " chart ":" { in_chart = 1; next }
    in_chart && /^  [^[:space:]]/ { in_chart = 0 }
    in_chart && $1 == field ":" { print $2; exit }
  '
}

# workload_dirs -> every kustomization in kubernetes/workloads/<app>/{base,overlays/*}
workload_dirs() {
  find "${REPO_ROOT}/kubernetes/workloads" -name kustomization.yaml -printf '%h\n' | sort
}

# check_own_secrets <app> -> every name under `secrets` in its catalog file is a Secret <app>-<name> its directory renders,
# and so is the one of the read-only role.
# Without it a forgotten file only shows up in the cluster, as an app that starts without its settings.
check_own_secrets() {
  local app="$1" rendered names name
  names="$(catalog_list "${app}" secrets)"
  [[ -z "$(catalog_read_only_role "${app}")" ]] || names+="${names:+$'\n'}postgres-readonly"
  [[ -n "${names}" ]] || return 0
  rendered="$("${REPO_ROOT}/scripts/kustomize-build.sh" "${REPO_ROOT}/kubernetes/workloads/apps/${app}")"
  while read -r name; do
    grep -qxF "  name: ${app}-${name}" <<<"${rendered}" ||
      {
        echo "catalog/${app}.yaml needs the secret '${name}', but kubernetes/workloads/apps/${app} does not render the Secret ${app}-${name}: run scripts/app-secrets.sh ${app} on the control node" >&2
        exit 1
      }
  done <<<"${names}"
}

render_local() {
  helm template apps "${APPS_CHART}"
  echo "---"
  helm template apps "${APPS_CHART}" --set tailscaleOperator.enabled=false --set nasStorage.enabled=false \
    --set smokeApp.enabled=true
  echo "---"
  # The off-site backup Application is off by default (offsiteBackup.enabled=false, ADR 019): render it
  # anyway so its manifest keeps being validated until it is activated.
  helm template apps "${APPS_CHART}" --set offsiteBackup.enabled=true --show-only templates/backup.yaml
  echo "---"
  # An external app with other values, to validate the Application template
  helm template apps "${APPS_CHART}" \
    --set apps.bernats-finances.repoURL=https://github.com/bernats-homelab/example \
    --set apps.bernats-finances.targetRevision=v1.0.0 \
    --show-only templates/external-apps.yaml
  # The platform chart (docs/adr/033): an example app with everything on, in CI form (no tailnet, no backup), and
  # restored from the backup of an older cluster.
  local platform_chart="${REPO_ROOT}/kubernetes/platform/app"
  helm template example "${platform_chart}" -n example -f "${platform_chart}/ci/example.yaml"
  echo "---"
  helm template example "${platform_chart}" -n example -f "${platform_chart}/ci/example.yaml" \
    --set tailscaleEnabled=false --set backupEnabled=false
  echo "---"
  helm template example "${platform_chart}" -n example -f "${platform_chart}/ci/example.yaml" \
    --set app.database.restoreFrom=example-db --set app.database.readOnlyRole=reports
  # Every app of the catalog (docs/adr/033): its file is the `app` value of the platform chart, so the schema of the chart
  # checks the file, and the secrets directory the second source of its Application has to exist.
  local file app
  for file in "${REPO_ROOT}"/kubernetes/apps/catalog/*.yaml; do
    [[ -e "${file}" ]] || continue
    app="$(basename "${file}" .yaml)"
    [[ -f "${REPO_ROOT}/kubernetes/workloads/apps/${app}/kustomization.yaml" ]] ||
      {
        echo "catalog/${app}.yaml: kubernetes/workloads/apps/${app}/kustomization.yaml is missing" >&2
        exit 1
      }
    check_own_secrets "${app}"
    echo "---"
    helm template "${app}" "${platform_chart}" -n "${app}" --set name="${app}" \
      --set-json "app=$(python3 -c 'import json, sys, yaml; print(json.dumps(yaml.safe_load(open(sys.argv[1]))))' "${file}")"
  done
  # The smoke app of the CI (smokeApp): the platform chart with the values its list generator hands over, as in the e2e.
  echo "---"
  helm template app-template "${platform_chart}" -n app-template --set name=app-template \
    --set tailscaleEnabled=false --set backupEnabled=false \
    --set-json "app=$(python3 -c 'import json, sys, yaml; s = yaml.safe_load(open(sys.argv[1]))["smokeApp"]; print(json.dumps({"repoURL": s["repoURL"], "targetRevision": s["targetRevision"], "imageDigest": s["imageDigest"], "database": {}, "sso": False, "ssoReason": "the smoke app of the CI has no one to sign in"}))' "${REPO_ROOT}/kubernetes/apps/values.yaml")"
  # The restore chart (docs/runbooks/restore-postgres.md), as the role renders it.
  local restore_chart="${REPO_ROOT}/kubernetes/platform/restore"
  echo "---"
  helm template restore "${restore_chart}" -n example-restore -f "${restore_chart}/ci/example.yaml"
  local dir
  while read -r dir; do
    echo "---"
    "${REPO_ROOT}/scripts/kustomize-build.sh" "${dir}"
  done < <(workload_dirs)
}

render_upstream() {
  # Isolates helm from the repos configured by the user (hermetic render).
  local helm_home
  helm_home="$(mktemp -d)"
  trap 'rm -rf "${helm_home}"' RETURN
  export HELM_REPOSITORY_CONFIG="${helm_home}/repositories.yaml"
  export HELM_REPOSITORY_CACHE="${helm_home}/cache"
  export HELM_REGISTRY_CONFIG="${helm_home}/registry.json"

  # chart-key:release:namespace, same as the Applications in kubernetes/apps/templates.
  # A chart can have more than one release (opentelemetryCollector: agent and gateway).
  local entry key release namespace repo chart
  local releases=(
    argocd:argocd:argocd
    tailscaleOperator:tailscale-operator:tailscale
    cloudnativePg:cloudnative-pg:cnpg-system
    barmanCloudPlugin:barman-cloud-plugin:cnpg-system
    certManager:cert-manager:cert-manager
    reloader:reloader:reloader
    rustfs:rustfs:rustfs
    immich:immich:immich
    nextcloud:nextcloud:nextcloud
    prometheus:prometheus:observability
    loki:loki:observability
    tempo:tempo:observability
    grafana:grafana:observability
    opentelemetryCollector:otel-agent:observability
    opentelemetryCollector:otel-gateway:observability
    opencost:opencost:opencost
  )
  for entry in "${releases[@]}"; do
    IFS=: read -r key release namespace <<<"${entry}"
    repo="$(chart_field "${key}" repoURL)"
    chart="$(chart_field "${key}" chart)"
    # OCI charts are referenced directly (oci://registry/path/chart), without --repo.
    local source=(--repo "${repo}" "${chart}")
    [[ "${repo}" == oci://* ]] && source=("${repo}/${chart}")
    echo "---"
    helm template "${release}" "${source[@]}" \
      --namespace "${namespace}" \
      --version "$(chart_field "${key}" version)" \
      --values "${REPO_ROOT}/kubernetes/values/${release}.yaml" \
      --include-crds
  done
}

case "${1:-}" in
  local) render_local ;;
  upstream) render_upstream ;;
  *)
    echo "usage: $0 local|upstream" >&2
    exit 2
    ;;
esac
