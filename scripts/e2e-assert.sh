#!/usr/bin/env bash
# e2e (CI) assertions against the runner's local k3s.
# Usage: scripts/e2e-assert.sh [lite|apps]   (default: apps)
#   lite: what the host bootstrap owns (node, ArgoCD, root app, KSOPS, the claude user: e2e-assert-claude.sh).
#   apps: every Application Healthy and the apps/observability pipeline (e2e-assert-apps.sh).
# The two run in parallel jobs, each on its own cluster (.github/workflows/e2e.yaml, docs/adr/015).
# Per-app health is not a merge gate: ArgoCD already follows `main`, and an unhealthy app shows up as an alert.
set -euo pipefail

profile="${1:-apps}"
case "${profile}" in
  lite | apps) ;;
  *)
    echo "Usage: $0 [lite|apps]" >&2
    exit 2
    ;;
esac

here="$(dirname "${BASH_SOURCE[0]}")"

kubectl() { sudo /usr/local/bin/k3s kubectl "$@"; }

echo "==> profile: ${profile}"
echo "==> node Ready"
kubectl wait --for=condition=Ready node --all --timeout=300s

echo "==> containerd merges our drop-in into the configuration of k3s"
containerd_config="$(sudo /var/lib/rancher/k3s/data/current/bin/containerd \
  --config /var/lib/rancher/k3s/agent/etc/containerd/config.toml config dump)"
for setting in "discard_unpacked_layers = true" "config_path = '/var/lib/rancher/k3s/agent/etc/containerd/certs.d'"; do
  grep -qF "${setting}" <<<"${containerd_config}" || {
    echo "ERROR: the containerd configuration lacks: ${setting}" >&2
    exit 1
  }
done

echo "==> The fixed disk of Loki is mounted with its size and offered to the cluster (docs/adr/039)"
disk_mib="$(df --block-size=1M --output=size /var/lib/homelab/disks/loki | tail -1 | tr -d ' ')"
if ! mountpoint -q /var/lib/homelab/disks/loki || ((disk_mib < 5500 || disk_mib > 6144)); then
  echo "ERROR: /var/lib/homelab/disks/loki is not a filesystem of about 6 GiB (${disk_mib} MiB)" >&2
  exit 1
fi
# The volume waits for the claim of Loki, which only exists in the apps profile.
if [[ "${profile}" == "apps" ]]; then
  kubectl -n observability wait persistentvolumeclaim/storage-loki-0 --for=create --timeout=600s
  kubectl -n observability wait persistentvolumeclaim/storage-loki-0 --for=jsonpath='{.spec.volumeName}'=fixed-loki --timeout=300s
  kubectl wait persistentvolume/fixed-loki --for=jsonpath='{.status.phase}'=Bound --timeout=60s
else
  kubectl wait persistentvolume/fixed-loki --for=jsonpath='{.status.phase}'=Available --timeout=60s
fi

apps=(root argocd hello-world)
if [[ "${profile}" == "apps" ]]; then
  # The off-site backup is opt-in (offsiteBackup.enabled in kubernetes/apps/values.yaml, ADR 019): the
  # CI renders the chart with that same file, so the Application only exists once it is activated.
  offsite_backup=false
  if grep -A1 '^offsiteBackup:' kubernetes/apps/values.yaml | grep -q 'enabled: true'; then
    offsite_backup=true
  fi
  apps=(root argocd hello-world cloudnative-pg cert-manager barman-cloud-plugin immich-database immich obsidian natsidian keepass lan-proxy home-assistant-database home-assistant nextcloud-database nextcloud app-template app-template-platform prometheus loki tempo observability otel-gateway otel-agent grafana opencost reloader)
  if [[ "${offsite_backup}" == "true" ]]; then
    apps+=(backup)
  fi
fi
for app in "${apps[@]}"; do
  echo "==> Application ${app} Synced + Healthy"
  kubectl -n argocd wait "application/${app}" --for=create --timeout=300s
  kubectl -n argocd wait "application/${app}" --for=jsonpath='{.status.sync.status}'=Synced --timeout=600s
  kubectl -n argocd wait "application/${app}" --for=jsonpath='{.status.health.status}'=Healthy --timeout=600s
done

echo "==> Tailscale Operator absent in CI"
if kubectl -n argocd get application/tailscale-operator >/dev/null 2>&1; then
  echo "ERROR: tailscale-operator should not exist with tailscaleOperator.enabled=false" >&2
  exit 1
fi

echo "==> hello-world answers through its Service"
kubectl -n hello-world rollout status deployment/hello-world --timeout=300s
body="$(kubectl get --raw /api/v1/namespaces/hello-world/services/hello-world:http/proxy/)"
grep -q '^Hostname: hello-world-' <<<"${body}" || {
  echo "ERROR: unexpected response from hello-world:" >&2
  echo "${body}" >&2
  exit 1
}
echo "==> KSOPS: demo Secret decrypted by ArgoCD"
message="$(kubectl -n hello-world get secret hello-world-demo -o jsonpath='{.data.message}' | base64 -d)"
if [[ "${message}" != "hello from KSOPS" ]]; then
  echo "ERROR: unexpected hello-world-demo.message: '${message}'" >&2
  exit 1
fi

# --- Claude Code (docs/adr/026): the role runs in the CI inventory ---------------------------------
# claude_as <command...>: runs as the claude user from a directory it can read. NOT through the user
# slice: `sudo -u` escapes the network filter, so the filter is tested with systemd-run below.
claude_as() { (cd / && sudo -u claude "$@"); }
claude_kubectl() { claude_as /usr/local/bin/k3s kubectl --kubeconfig /home/claude/.kube/config "$@"; }
claude_uid="$(id -u claude)"
# in_claude_slice <command...>: runs as claude in the user slice, where the limits and the IP deny list live.
in_claude_slice() {
  sudo systemd-run --quiet --pipe --wait --collect --uid=claude --slice="user-${claude_uid}.slice" \
    --setenv=DOCKER_HOST="unix:///run/user/${claude_uid}/docker.sock" "$@"
}
# must_fail <description> <command...>
must_fail() {
  local what="$1"
  shift
  if "$@" >/dev/null 2>&1; then
    echo "ERROR: ${what}" >&2
    exit 1
  fi
}
# The annotation that pauses an Application (docs/adr/040), used by both profiles.
skip=argocd.argoproj.io/skip-reconcile

# retry <description> <command...>: the pipeline (agent -> gateway -> backend) takes a few minutes.
retry() {
  local what="$1" _
  shift
  for _ in $(seq 1 100); do
    if "$@"; then return 0; fi
    sleep 3
  done
  echo "ERROR: ${what} did not show up within 5 min" >&2
  return 1
}

if [[ "${profile}" == "lite" ]]; then
  # shellcheck source=scripts/e2e-assert-claude.sh
  source "${here}/e2e-assert-claude.sh"
else
  # shellcheck source=scripts/e2e-assert-apps.sh
  source "${here}/e2e-assert-apps.sh"
fi

echo "OK: e2e (${profile}) passed."
