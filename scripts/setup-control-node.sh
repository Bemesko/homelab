#!/usr/bin/env bash
# Prepares the control machine: tools with pinned version and sha256 in ~/.local/bin +
# Ansible collections.
#
#   x86_64 (WSL Ubuntu, the CI runner)  all tools: runtime + dev/test    (--full, the default)
#   aarch64 (the Raspberry Pi)          runtime only                      (--runtime, the default)
#
# Runtime = what `make plan/apply/kubeconfig` needs: ansible-core, sops, age, helm, kubectl, tofu
# (`make tofu-plan/tofu-apply`) and the collections, plus k9s (a terminal UI for the cluster). Dev/test tools (pre-commit, ansible-lint, kubeconform, kube-linter, kustomize,
# sloth, promtool, helm-unittest) stay on x86_64 and in the CI.
# SETUP_SKIP_APT=1 skips the apt step (the Ansible role control_node_toolchain installs the packages).
set -euo pipefail

readonly BIN_DIR="${HOME}/.local/bin"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly REPO_ROOT

# --- pinned versions (Renovate bumps them; after a manual edit: scripts/update-checksums.sh) ----
# renovate: datasource=pypi depName=ansible-core
readonly ANSIBLE_CORE_VERSION="2.22.1"
# renovate: datasource=pypi depName=ansible-lint
readonly ANSIBLE_LINT_VERSION="26.11.1"
# renovate: datasource=pypi depName=pre-commit
readonly PRE_COMMIT_VERSION="4.7.0"
# renovate: datasource=pypi depName=kubernetes
readonly KUBERNETES_PY_VERSION="37.0.3"
# For the Ansible OpenTelemetry callback, enabled only on the control node (see the Makefile).
# renovate: datasource=pypi depName=opentelemetry-sdk
readonly OTEL_PY_VERSION="1.45.2"

# renovate: datasource=github-releases depName=getsops/sops
readonly SOPS_VERSION="v3.13.3"
readonly SOPS_SHA256_AMD64="e5bec3346a873ae91d871550f3e698c1aad962aff462a080e40f25fde17fef6b"
readonly SOPS_SHA256_ARM64="53b0abacd38ef1b12a66d6c100956691b9cefce018d91f81e73ddf7438b94d77"
# renovate: datasource=github-releases depName=FiloSottile/age
readonly AGE_VERSION="v1.4.0"
readonly AGE_SHA256_AMD64="63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd"
readonly AGE_SHA256_ARM64="2d6f8a8c3eb30f365103993601a71fce71e57eeccf6a4c43c42192f899eab436"
# renovate: datasource=github-releases depName=helm/helm
readonly HELM_VERSION="v4.3.2"
readonly HELM_SHA256_AMD64="d1c0278d46beab79582d7e50f5b3dc206944ba8e577cde618513fd07daa53983"
readonly HELM_SHA256_ARM64="df31cb61680ef728f82c770e5280dd565617bee6b039d37e85c677288be4bbb0"
# renovate: datasource=github-releases depName=kubernetes/kubernetes
readonly KUBECTL_VERSION="v1.37.3"
readonly KUBECTL_SHA256_AMD64="9a1b55af2795b25dd288dbef62387db9b5530087ab918d28c6ad067f2e3cb07c"
readonly KUBECTL_SHA256_ARM64="da160b41491cc5c5e575d78bb665810fb900f70fad666d834094b24ec56d304f"
# OpenTofu for infra/hetzner (`make tofu-plan/tofu-apply`, ADR 019).
# renovate: datasource=github-releases depName=opentofu/opentofu
readonly TOFU_VERSION="v1.13.13"
readonly TOFU_SHA256_AMD64="a3abfbe70027d0fe860b3c47d8fb4cdc7c306a74cc7ffaf1761cd7a99234088f"
readonly TOFU_SHA256_ARM64="379df860e3b0961bb78d25762a6ef2b670a461cf40df4da9684221b4d9625a8e"
# k9s: terminal UI for the cluster, mainly for the control node (the Pi's ~/.kube/config already points at it).
# renovate: datasource=github-releases depName=derailed/k9s
readonly K9S_VERSION="v0.51.0"
readonly K9S_SHA256_AMD64="c3752ad51a5a4015a113819c4eeb6e55a4d0e4b8e652494797532f6fc8161dd7"
readonly K9S_SHA256_ARM64="3ee05c82e5f9198928a4e86133608ba6a2c10a2244d6a7789e820f78319d640c"

# Dev/test tools: x86_64 only.
# renovate: datasource=github-releases depName=yannh/kubeconform
readonly KUBECONFORM_VERSION="v0.8.0"
readonly KUBECONFORM_SHA256="9bc2bffbf71f261128533edaf912153948b7ff238f9a531ae6d34466ec287883"
# renovate: datasource=github-releases depName=stackrox/kube-linter
readonly KUBE_LINTER_VERSION="v0.8.3"
readonly KUBE_LINTER_SHA256="1a6d8419b11971372971fdbc22682b684ebfb7cf1c39591662d1b6ca736c41df"
# renovate: datasource=github-releases depName=kubernetes-sigs/kustomize extractVersion=^kustomize/(?<version>.+)$
readonly KUSTOMIZE_VERSION="v5.8.3"
readonly KUSTOMIZE_SHA256="cb9e31198d3f63b44848bd0afc4c8efc56e6cfef9c93a4a39a211940e6decd61"
# SLO recording rules (scripts/generate-slos.sh) and their tests (scripts/test-slos.sh), ADR 024.
# renovate: datasource=github-releases depName=slok/sloth
readonly SLOTH_VERSION="v0.16.0"
readonly SLOTH_SHA256="1cecaa50853abbb3669a928612b523df8174d258ea6f2a3c8f048e5fc5af90b2"
# promtool only; the server image is pinned in kubernetes/values/prometheus.yaml.
# renovate: datasource=github-releases depName=prometheus/prometheus
readonly PROMTOOL_VERSION="v3.16.0"
readonly PROMTOOL_SHA256="68727009472a2c02e1ff7f062fd5b3e637285bffc8fc2d340c76fb449d6e0f34"
# renovate: datasource=github-releases depName=helm-unittest/helm-unittest
readonly HELM_UNITTEST_VERSION="v1.3.0"
# ---------------------------------------------------------------------------------------------

log() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }

# download <url> <sha256> <dest>
download() {
  local url="$1" sha="$2" dest="$3"
  curl -fsSL --retry 3 -o "${dest}" "${url}"
  echo "${sha}  ${dest}" | sha256sum --check --quiet -
}

# install_bin <name> <version> <url> <sha256> [path-inside-tar]
install_bin() {
  local name="$1" version="$2" url="$3" sha="$4" member="${5:-}"
  local stamp="${BIN_DIR}/.${name}-${version}"
  if [[ -f "${stamp}" && -x "${BIN_DIR}/${name}" ]]; then
    return 0
  fi
  log "installing ${name} ${version}"
  local tmp
  tmp="$(mktemp -d)"
  download "${url}" "${sha}" "${tmp}/artifact"
  if [[ -n "${member}" ]]; then
    tar -xzf "${tmp}/artifact" -C "${tmp}" "${member}"
    install -m 0755 "${tmp}/${member}" "${BIN_DIR}/${name}"
  else
    install -m 0755 "${tmp}/artifact" "${BIN_DIR}/${name}"
  fi
  rm -rf "${tmp}" "${BIN_DIR}/.${name}-"*
  touch "${stamp}"
}

# Sets ARCH (the Go name used in the release URLs), MODE and the per-architecture sha256 variables.
detect_platform() {
  local machine mode_arg="${1:-}"
  if [[ "$(uname -s)" != "Linux" ]]; then
    echo "Run on Linux: WSL Ubuntu x86_64, a CI runner or the Raspberry Pi (aarch64)." >&2
    exit 1
  fi
  machine="$(uname -m)"
  case "${machine}" in
    x86_64)
      ARCH=amd64
      SOPS_SHA256="${SOPS_SHA256_AMD64}"
      AGE_SHA256="${AGE_SHA256_AMD64}"
      HELM_SHA256="${HELM_SHA256_AMD64}"
      KUBECTL_SHA256="${KUBECTL_SHA256_AMD64}"
      TOFU_SHA256="${TOFU_SHA256_AMD64}"
      K9S_SHA256="${K9S_SHA256_AMD64}"
      MODE="${mode_arg:-full}"
      ;;
    aarch64)
      ARCH=arm64
      SOPS_SHA256="${SOPS_SHA256_ARM64}"
      AGE_SHA256="${AGE_SHA256_ARM64}"
      HELM_SHA256="${HELM_SHA256_ARM64}"
      KUBECTL_SHA256="${KUBECTL_SHA256_ARM64}"
      TOFU_SHA256="${TOFU_SHA256_ARM64}"
      K9S_SHA256="${K9S_SHA256_ARM64}"
      MODE="${mode_arg:-runtime}"
      ;;
    *)
      echo "Unsupported architecture ${machine}: x86_64 and aarch64 only." >&2
      exit 1
      ;;
  esac
  case "${MODE}" in
    full | runtime) ;;
    *)
      echo "Usage: $0 [--full|--runtime]" >&2
      exit 1
      ;;
  esac
  if [[ "${MODE}" == "full" && "${ARCH}" != "amd64" ]]; then
    echo "The dev/test tools are only pinned for x86_64; use --runtime on ${machine}." >&2
    exit 1
  fi
}

main() {
  local mode_arg=""
  case "${1:-}" in
    --full) mode_arg=full ;;
    --runtime) mode_arg=runtime ;;
    "") ;;
    *)
      echo "Usage: $0 [--full|--runtime]" >&2
      exit 1
      ;;
  esac
  detect_platform "${mode_arg}"
  log "platform: ${ARCH}, mode: ${MODE}"

  mkdir -p "${BIN_DIR}"
  case ":${PATH}:" in
    *":${BIN_DIR}:"*) ;;
    *) echo "Add ${BIN_DIR} to the PATH (e.g. in ~/.bashrc)." >&2 ;;
  esac
  export PATH="${BIN_DIR}:${PATH}"
  # Own pipx: ignores pre-existing installations (e.g. /opt/pipx on the GitHub runners)
  export PIPX_HOME="${HOME}/.local/share/pipx"
  export PIPX_BIN_DIR="${BIN_DIR}"

  if [[ "${SETUP_SKIP_APT:-0}" != "1" ]]; then
    log "apt packages"
    sudo apt-get update -qq
    sudo apt-get install -y -qq curl git jq make pipx python3 python3-venv openssh-client >/dev/null
  fi

  log "Python tools (pipx)"
  pipx install --force "ansible-core==${ANSIBLE_CORE_VERSION}" >/dev/null
  pipx inject ansible-core "kubernetes==${KUBERNETES_PY_VERSION}" >/dev/null
  if [[ "${MODE}" == "full" ]]; then
    pipx install --force "ansible-lint==${ANSIBLE_LINT_VERSION}" >/dev/null
    pipx install --force "pre-commit==${PRE_COMMIT_VERSION}" >/dev/null
  else
    # The callback imports both the gRPC and the HTTP exporter in one block: without either, it is disabled.
    pipx inject ansible-core "opentelemetry-api==${OTEL_PY_VERSION}" "opentelemetry-sdk==${OTEL_PY_VERSION}" \
      "opentelemetry-exporter-otlp-proto-grpc==${OTEL_PY_VERSION}" \
      "opentelemetry-exporter-otlp-proto-http==${OTEL_PY_VERSION}" >/dev/null
  fi

  install_bin sops "${SOPS_VERSION}" \
    "https://github.com/getsops/sops/releases/download/${SOPS_VERSION}/sops-${SOPS_VERSION}.linux.${ARCH}" \
    "${SOPS_SHA256}"
  install_bin age "${AGE_VERSION}" \
    "https://github.com/FiloSottile/age/releases/download/${AGE_VERSION}/age-${AGE_VERSION}-linux-${ARCH}.tar.gz" \
    "${AGE_SHA256}" age/age
  install_bin age-keygen "${AGE_VERSION}" \
    "https://github.com/FiloSottile/age/releases/download/${AGE_VERSION}/age-${AGE_VERSION}-linux-${ARCH}.tar.gz" \
    "${AGE_SHA256}" age/age-keygen
  install_bin helm "${HELM_VERSION}" \
    "https://get.helm.sh/helm-${HELM_VERSION}-linux-${ARCH}.tar.gz" \
    "${HELM_SHA256}" "linux-${ARCH}/helm"
  install_bin kubectl "${KUBECTL_VERSION}" \
    "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${ARCH}/kubectl" \
    "${KUBECTL_SHA256}"
  install_bin tofu "${TOFU_VERSION}" \
    "https://github.com/opentofu/opentofu/releases/download/${TOFU_VERSION}/tofu_${TOFU_VERSION#v}_linux_${ARCH}.tar.gz" \
    "${TOFU_SHA256}" tofu
  install_bin k9s "${K9S_VERSION}" \
    "https://github.com/derailed/k9s/releases/download/${K9S_VERSION}/k9s_Linux_${ARCH}.tar.gz" \
    "${K9S_SHA256}" k9s

  if [[ "${MODE}" == "full" ]]; then
    install_bin kubeconform "${KUBECONFORM_VERSION}" \
      "https://github.com/yannh/kubeconform/releases/download/${KUBECONFORM_VERSION}/kubeconform-linux-amd64.tar.gz" \
      "${KUBECONFORM_SHA256}" kubeconform
    install_bin kube-linter "${KUBE_LINTER_VERSION}" \
      "https://github.com/stackrox/kube-linter/releases/download/${KUBE_LINTER_VERSION}/kube-linter-linux.tar.gz" \
      "${KUBE_LINTER_SHA256}" kube-linter
    install_bin kustomize "${KUSTOMIZE_VERSION}" \
      "https://github.com/kubernetes-sigs/kustomize/releases/download/kustomize%2F${KUSTOMIZE_VERSION}/kustomize_${KUSTOMIZE_VERSION}_linux_amd64.tar.gz" \
      "${KUSTOMIZE_SHA256}" kustomize
    install_bin sloth "${SLOTH_VERSION}" \
      "https://github.com/slok/sloth/releases/download/${SLOTH_VERSION}/sloth-linux-amd64" \
      "${SLOTH_SHA256}"
    install_bin promtool "${PROMTOOL_VERSION}" \
      "https://github.com/prometheus/prometheus/releases/download/${PROMTOOL_VERSION}/prometheus-${PROMTOOL_VERSION#v}.linux-amd64.tar.gz" \
      "${PROMTOOL_SHA256}" "prometheus-${PROMTOOL_VERSION#v}.linux-amd64/promtool"

    if ! helm plugin list 2>/dev/null | grep -q "^unittest[[:space:]]\+${HELM_UNITTEST_VERSION#v}"; then
      log "helm-unittest ${HELM_UNITTEST_VERSION}"
      helm plugin uninstall unittest >/dev/null 2>&1 || true
      # Helm 4 verifies plugin signatures by default; helm-unittest is installed from the pinned tag.
      helm plugin install https://github.com/helm-unittest/helm-unittest --version "${HELM_UNITTEST_VERSION}" --verify=false
    fi
  fi

  log "Ansible collections"
  # --offline: only the repositories in the file, never Galaxy. A dependency missing there fails here (docs/adr/043).
  ansible-galaxy collection install --offline -r "${REPO_ROOT}/ansible/requirements.yml" >/dev/null

  if [[ "${MODE}" == "full" ]]; then
    log "done. Next step: pre-commit install"
  else
    log "done (runtime tools only)."
  fi
}

main "$@"
