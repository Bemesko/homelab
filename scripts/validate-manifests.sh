#!/usr/bin/env bash
# Validates manifests against the Kubernetes schemas and best practices.
#   validate-manifests.sh            -> repo manifests (pre-commit)
#   validate-manifests.sh upstream   -> rendered upstream charts (CI, needs network)
# The schemas are downloaded on the first run and cached in .cache/kubeconform.
# With RENDERED_DIR set, the rendered manifests stay there (<dir>/local.yaml, <dir>/upstream.yaml) for the next checks.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly REPO_ROOT
# Same minor as the k3s pinned in ansible/group_vars/all/main.yaml
# renovate: datasource=github-releases depName=kubernetes/kubernetes extractVersion=^v(?<version>.+)$
readonly KUBERNETES_VERSION="1.37.3"
readonly CACHE_DIR="${REPO_ROOT}/.cache/kubeconform"
# One address per resource: the API groups that Kubernetes serves itself, or the catalog for the custom resources.
# With "default" plus the catalog, every custom resource was first looked up in the wrong place, and kubeconform
# does not cache that 404: each run repeated the requests, until raw.githubusercontent.com refused them.
readonly NATIVE_GROUPS='"v1" "apps" "batch" "autoscaling" "policy" "admissionregistration.k8s.io" "apiextensions.k8s.io" "apiregistration.k8s.io" "authentication.k8s.io" "authorization.k8s.io" "certificates.k8s.io" "coordination.k8s.io" "discovery.k8s.io" "events.k8s.io" "flowcontrol.apiserver.k8s.io" "internal.apiserver.k8s.io" "networking.k8s.io" "node.k8s.io" "rbac.authorization.k8s.io" "resource.k8s.io" "scheduling.k8s.io" "storage.k8s.io" "storagemigration.k8s.io"'
readonly SCHEMAS="https://raw.githubusercontent.com/{{if eq .Group ${NATIVE_GROUPS}}}yannh/kubernetes-json-schema/master/{{.NormalizedKubernetesVersion}}-standalone{{.StrictSuffix}}/{{.ResourceKind}}{{.KindSuffix}}{{else}}datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}{{end}}.json"
readonly REQUEST_REFUSED='status (code )?(429|5[0-9]{2})|429 Too Many Requests|: 5[0-9]{2} [A-Z]'
readonly DOWNLOAD_FAILED='failed downloading schema at|error while downloading schema at'

mkdir -p "${CACHE_DIR}"

kubeconform_args=(
  -strict
  -summary
  -kubernetes-version "${KUBERNETES_VERSION}"
  -cache "${CACHE_DIR}"
  -schema-location "${SCHEMAS}"
  # The catalog's ObjectStore (Barman Cloud plugin) predates v0.16: it lacks
  # s3AddressingStyle and zstd for data. The CRD in the cluster validates it on apply.
  -skip ObjectStore
)

# Pauses before each new attempt when only the download of schemas failed. After a merge every open pull request
# validates at the same time, and raw.githubusercontent.com refuses some of the requests. Outside CI it fails at once.
retry_delays=()
[[ -n "${CI:-}" ]] && retry_delays=(15 30 60)
readonly retry_delays

# validate <file> [kubeconform args...]: an invalid manifest fails at once. Each attempt starts from the schemas the
# previous one left in the cache.
validate() {
  local file="$1" output delay
  shift
  for delay in "${retry_delays[@]}" last; do
    if output="$(kubeconform "${kubeconform_args[@]}" "$@" - <"${file}" 2>&1)"; then
      echo "${output}"
      return 0
    fi
    echo "${output}" >&2
    # Any line that is not a failed download is a real problem.
    if [[ "${delay}" == last ]] || grep -qvE "${DOWNLOAD_FAILED}|^Summary: " <<<"${output}" ||
      ! grep -qE "${DOWNLOAD_FAILED}" <<<"${output}"; then
      return 1
    fi
    echo "Only schema downloads failed: trying again in ${delay}s" >&2
    sleep "${delay}"
  done
}

# render <local|upstream>: writes ${manifests}. Some upstream charts also download schemas while they render.
render() {
  local delay
  for delay in "${retry_delays[@]}" last; do
    if "${REPO_ROOT}/scripts/render-manifests.sh" "$1" >"${manifests}" 2>"${work_dir}/errors"; then
      return 0
    fi
    cat "${work_dir}/errors" >&2
    if [[ "${delay}" == last ]] || ! grep -qE "${REQUEST_REFUSED}" "${work_dir}/errors"; then
      return 1
    fi
    echo "A download failed while rendering: trying again in ${delay}s" >&2
    sleep "${delay}"
  done
}

work_dir="$(mktemp -d)"
trap 'rm -rf "${work_dir}"' EXIT
manifests="${RENDERED_DIR:-${work_dir}}/${1:-local}.yaml"
mkdir -p "$(dirname "${manifests}")"

case "${1:-local}" in
  local)
    render local
    validate "${manifests}"
    while read -r dir; do
      "${REPO_ROOT}/scripts/kustomize-build.sh" "${dir}" |
        kube-linter lint --config "${REPO_ROOT}/.kube-linter.yaml" -
    done < <(find "${REPO_ROOT}/kubernetes/workloads" -name kustomization.yaml -printf '%h\n' | sort)
    ;;
  upstream)
    # Third-party CRDs without a schema in the catalog must not block; core resources stay strict.
    render upstream
    validate "${manifests}" -ignore-missing-schemas
    ;;
  *)
    echo "usage: $0 [local|upstream]" >&2
    exit 2
    ;;
esac
