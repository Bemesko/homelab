#!/usr/bin/env bash
# e2e (CI) assertions against the runner's local k3s.
# Usage: scripts/e2e-assert.sh [lite|full]   (default: full)
#   lite: what the host bootstrap owns (node, ArgoCD, root app, KSOPS). Runs on PRs that touch the bootstrap.
#   full: also every Application Healthy and the apps/observability pipeline. Runs nightly (docs/adr/015).
# Per-app health is not a merge gate: ArgoCD already follows `main`, and an unhealthy app shows up as an alert.
set -euo pipefail

profile="${1:-full}"
case "${profile}" in
  lite | full) ;;
  *)
    echo "Usage: $0 [lite|full]" >&2
    exit 2
    ;;
esac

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
# The volume waits for the claim of Loki, which only exists in the full profile.
if [[ "${profile}" == "full" ]]; then
  kubectl -n observability wait persistentvolumeclaim/storage-loki-0 --for=create --timeout=600s
  kubectl -n observability wait persistentvolumeclaim/storage-loki-0 --for=jsonpath='{.spec.volumeName}'=fixed-loki --timeout=300s
  kubectl wait persistentvolume/fixed-loki --for=jsonpath='{.status.phase}'=Bound --timeout=60s
else
  kubectl wait persistentvolume/fixed-loki --for=jsonpath='{.status.phase}'=Available --timeout=60s
fi

apps=(root argocd hello-world)
if [[ "${profile}" == "full" ]]; then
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

echo "==> Claude Code: sudo only for homelab-ops, no privileged groups, no access to k3s.yaml nor to the operator's home"
must_fail "the claude user can run any command with sudo" claude_as sudo -n true
must_fail "the claude user can run homelab-ops as another user" claude_as sudo -n -u "$(id -un)" /usr/local/sbin/homelab-ops --help
if id -nG claude | tr ' ' '\n' | grep -Exq 'docker|adm|lxd|sudo|root'; then
  echo "ERROR: claude is in a privileged group: $(id -nG claude)" >&2
  exit 1
fi
[[ "$(id -u claude)" != "$(id -u)" ]] || {
  echo "ERROR: claude has the UID of the connection user" >&2
  exit 1
}
must_fail "the claude user reads k3s.yaml" claude_as cat /etc/rancher/k3s/k3s.yaml
must_fail "the claude user lists the home of the connection user" claude_as ls "${HOME}"
[[ "$(sudo stat -c %a /home/claude/.kube/config)" == "600" ]] || {
  echo "ERROR: the claude kubeconfig is not 0600" >&2
  exit 1
}

echo "==> Claude Code: reads the journal of the system, also from the running user manager (docs/adr/040)"
[[ -n "$(claude_as journalctl --unit=k3s --lines=1 --output=cat --quiet)" ]] || {
  echo "ERROR: the claude user cannot read the journal of k3s" >&2
  exit 1
}
claude_manager="$(systemctl show "user@${claude_uid}.service" --property=MainPID --value)"
grep '^Groups:' "/proc/${claude_manager}/status" | grep -qw "$(getent group systemd-journal | cut -d: -f3)" || {
  echo "ERROR: the user manager of claude runs without the systemd-journal group" >&2
  exit 1
}

echo "==> Claude Code: homelab-ops does the fixed operations as root, and refuses the rest (docs/adr/040)"
# From the user slice, where the sessions run.
ops() { in_claude_slice sudo -n homelab-ops notebook "$@"; }
# The output goes to a variable first: `grep -q` closes a pipe at the first match, which kills the command that still writes.
# `du` also fails when a file of the running cluster goes away under it, so only the output counts.
ops_output="$(ops disk-usage k3s || true)"
grep -q '/var/lib/rancher/k3s/agent' <<<"${ops_output}" || {
  echo "ERROR: homelab-ops did not measure a directory only root can read" >&2
  exit 1
}
ops_output="$(ops images)"
grep -q argocd <<<"${ops_output}" || {
  echo "ERROR: homelab-ops did not list the images of containerd" >&2
  exit 1
}
ops clean-apt
ops trim
sudo systemd-run --quiet --unit=e2e-restart sleep infinity
restart_pid="$(systemctl show e2e-restart --property=MainPID --value)"
ops restart e2e-restart
[[ "$(systemctl show e2e-restart --property=MainPID --value)" != "${restart_pid}" ]] || {
  echo "ERROR: homelab-ops did not restart the service" >&2
  exit 1
}
sudo systemctl stop e2e-restart
must_fail "the claude user can read the key of homelab-ops" claude_as test -r /etc/homelab-ops-ssh/id_ed25519
# Nothing takes the call here: the answer of ssh proves that it left, and which key it used is in the unit tests.
ops_output="$(in_claude_slice sudo -n homelab-ops pi journal 2>&1 || true)"
grep -qE "Permission denied|Host key verification failed|Connection refused" <<<"${ops_output}" || {
  echo "ERROR: homelab-ops did not send the call to the other host: ${ops_output}" >&2
  exit 1
}
must_fail "homelab-ops restarts a service outside the list" ops restart ssh
must_fail "homelab-ops takes a path" ops disk-usage /root
must_fail "homelab-ops runs an unknown action" ops shell
for path in /usr/local/sbin/homelab-ops /etc/homelab-ops.json /etc/sudoers.d/homelab-ops; do
  must_fail "the claude user can write ${path}" claude_as test -w "${path}"
done
ops_output="$(sudo journalctl --identifier=homelab-ops --output=cat --quiet)"
grep -qF "refused claude: ['notebook', 'restart', 'ssh']" <<<"${ops_output}" || {
  echo "ERROR: the refused call is not in the journal" >&2
  exit 1
}

echo "==> Claude Code: cluster permissions"
can_i() { claude_kubectl auth can-i "$@" 2>&1 | tail -n 1; }
# A subresource goes in --subresource: "nodes/proxy" would mean the node named proxy.
for denied in "get secrets -A" "create pods --subresource=exec -n hello-world" "get nodes --subresource=proxy" "patch deployments -n hello-world" \
  "create pods -n hello-world" "delete deployments -n hello-world" "patch applications.argoproj.io -n argocd --subresource=status" \
  "get pods --subresource=proxy -A" "get services/grafana:80 --subresource=proxy -n observability" \
  "get services/loki:9095 --subresource=proxy -n observability" "create services/loki:3100 --subresource=proxy -n observability" \
  "get services/loki:3100 --subresource=proxy -n argocd" "patch pods -n hello-world" "update pods -n hello-world"; do
  # shellcheck disable=SC2086 # the words are the arguments of can-i
  answer="$(can_i ${denied} || true)"
  [[ "${answer}" == "no" ]] || {
    echo "ERROR: the claude user can: ${denied} (answer: '${answer}')" >&2
    echo "--- what the claude user can do:" >&2
    claude_kubectl auth can-i --list 2>&1 | grep -v 'level=warning' >&2 || true
    echo "--- bindings that name the user or a group it belongs to:" >&2
    kubectl get clusterrolebindings,rolebindings -A -o wide 2>&1 |
      grep -E 'claude|system:authenticated|system:serviceaccounts|NAME' >&2 || true
    exit 1
  }
done
for allowed in "get pods -A" "get nodes" "get applications.argoproj.io -n argocd" "delete pods -n hello-world" \
  "patch applications.argoproj.io -n argocd" "get services/prometheus-server:80 --subresource=proxy -n observability" \
  "get services/loki:3100 --subresource=proxy -n observability" "get services/tempo:3200 --subresource=proxy -n observability" \
  "patch pods --subresource=resize -n hello-world"; do
  # shellcheck disable=SC2086
  answer="$(can_i ${allowed} || true)"
  [[ "${answer}" == "yes" ]] || {
    echo "ERROR: the claude user cannot: ${allowed} (answer: '${answer}')" >&2
    exit 1
  }
done

echo "==> Claude Code: changes the memory of a running pod, and nothing else in it (docs/adr/040)"
hello_pod="$(kubectl -n hello-world get pod -o jsonpath='{.items[0].metadata.name}')"
hello_field() { kubectl -n hello-world get pod "${hello_pod}" -o jsonpath="$1"; }
hello_image="$(hello_field '{.spec.containers[0].image}')"
claude_kubectl -n hello-world patch pod "${hello_pod}" --subresource resize --patch \
  '{"spec":{"containers":[{"name":"whoami","image":"example.invalid/other","resources":{"limits":{"memory":"96Mi"}}}]}}' >/dev/null
for _ in $(seq 1 30); do
  [[ "$(hello_field '{.status.containerStatuses[0].resources.limits.memory}')" == "96Mi" ]] && break
  sleep 2
done
if [[ "$(hello_field '{.status.containerStatuses[0].resources.limits.memory} {.status.containerStatuses[0].restartCount}')" != "96Mi 0" ]]; then
  echo "ERROR: the running pod did not get the new memory limit without a restart" >&2
  kubectl -n hello-world get pod "${hello_pod}" -o yaml >&2
  exit 1
fi
[[ "$(hello_field '{.spec.containers[0].image}')" == "${hello_image}" ]] || {
  echo "ERROR: a resize changed the image of the pod" >&2
  exit 1
}

echo "==> Claude Code: the managed settings ask before a merge, and the user cannot change them (docs/adr/040)"
claude_as jq -e '.permissions.ask | index("Bash(gh pr merge *)")' /etc/claude-code/managed-settings.json >/dev/null
must_fail "the claude user can write the managed settings" claude_as test -w /etc/claude-code/managed-settings.json
must_fail "the claude user can replace the managed settings" claude_as test -w /etc/claude-code

echo "==> Claude Code: the admission policy lets through only a refresh, a plain sync or a pause (dry-run on the server)"
patch_app() { claude_kubectl -n argocd patch application root --dry-run=server --type merge -p "$1"; }
claude_kubectl -n argocd annotate application root argocd.argoproj.io/refresh=normal --overwrite --dry-run=server >/dev/null
patch_app '{"operation":{"sync":{}}}' >/dev/null
patch_app '{"operation":{"sync":{"prune":true},"initiatedBy":{"username":"claude"}}}' >/dev/null
must_fail "a spec change was admitted" patch_app '{"spec":{"project":"claude-test"}}'
must_fail "a sync with its own source was admitted" patch_app '{"operation":{"sync":{"source":{"targetRevision":"HEAD"}}}}'
must_fail "a sync with a revision was admitted" patch_app '{"operation":{"sync":{"revision":"HEAD"}}}'
must_fail "a sync with options was admitted" patch_app '{"operation":{"sync":{"syncOptions":["Replace=true"]}}}'
must_fail "another annotation was admitted" patch_app '{"metadata":{"annotations":{"claude":"x"}}}'
must_fail "a finalizer was admitted" patch_app '{"metadata":{"finalizers":["x"]}}'
must_fail "a label was admitted" patch_app '{"metadata":{"labels":{"claude":"x"}}}'
skip=argocd.argoproj.io/skip-reconcile
annotate_app() { claude_kubectl -n argocd annotate application "$@" --overwrite --dry-run=server; }
annotate_app hello-world "${skip}=true" homelab/pause-reason="testing the pause" >/dev/null
must_fail "a pause without a reason was admitted" annotate_app hello-world "${skip}=true"
must_fail "a pause with a reason of a few letters was admitted" annotate_app hello-world "${skip}=true" homelab/pause-reason=x
must_fail "a reason without a pause was admitted" annotate_app hello-world homelab/pause-reason="testing the pause"
must_fail "a pause of root was admitted" annotate_app root "${skip}=true" homelab/pause-reason="testing the pause"
kubectl -n argocd annotate application hello-world "${skip}=true" >/dev/null
must_fail "the claude user ended the pause of someone else" annotate_app hello-world "${skip}-"
must_fail "the claude user took over the pause of someone else" annotate_app hello-world homelab/pause-reason="testing the pause"
kubectl -n argocd annotate application hello-world "${skip}-" >/dev/null

echo "==> Claude Code: the user services (rootless Docker up, Remote Control waiting for the login)"
user_systemctl() { sudo env "XDG_RUNTIME_DIR=/run/user/${claude_uid}" systemctl --user --machine=claude@.host "$@"; }
[[ "$(user_systemctl is-active docker.service)" == "active" ]] || {
  echo "ERROR: the rootless Docker is not running" >&2
  exit 1
}
user_systemctl is-enabled claude-remote-control.service >/dev/null
# No credentials in CI: the unit is condition-skipped (not failed, not running).
[[ "$(user_systemctl is-active claude-remote-control.service || true)" == "inactive" ]] || {
  echo "ERROR: claude-remote-control should be inactive without credentials" >&2
  exit 1
}
/opt/claude-code/current/claude --version >/dev/null
# The managed instructions of the sessions: Ansible owns the file, and it stays lean (bullets only).
claude_md="$(sudo cat /home/claude/.claude/CLAUDE.md)"
if [[ -z "${claude_md}" ]] || grep -qvE '^(- |<!-- .* -->$)' <<<"${claude_md}" || ! grep -q 'Managed by Ansible' <<<"${claude_md}"; then
  echo "ERROR: ~claude/.claude/CLAUDE.md is missing, has lines that are not bullets, or lacks the Ansible notice" >&2
  exit 1
fi

echo "==> Claude Code: Remote Control's journal keeps the events and the errors, not the status redraws"
# The unit must not discard stdout (the events and runtime errors are written there, not only to stderr)
# and must not log every redraw (about 6 lines a second). Run its real ExecStart with a fake binary.
rc_unit=/etc/systemd/user/claude-remote-control.service
if ! grep -qx 'StandardOutput=journal' "${rc_unit}" || ! grep -qx 'StandardError=journal' "${rc_unit}"; then
  echo "ERROR: claude-remote-control must log stdout and stderr to the journal" >&2
  exit 1
fi
rc_exec="$(sed -n 's/^ExecStart=//p' "${rc_unit}")"
rc_real=/opt/claude-code/current/claude
[[ "${rc_exec}" == "/bin/bash -c '"*"'" && "${rc_exec}" == *"${rc_real} remote-control "* ]] || {
  echo "ERROR: unexpected ExecStart of claude-remote-control: ${rc_exec}" >&2
  exit 1
}
# Without the session created at start claude does not keep its environment across restarts (ADR 026): the flag
# must not come back by accident.
if [[ "${rc_exec}" == *"--no-create-session-in-dir"* ]]; then
  echo "ERROR: claude-remote-control must not pass --no-create-session-in-dir" >&2
  exit 1
fi
rc_tmp="$(mktemp -d)"
cat >"${rc_tmp}/claude" <<'FAKE'
#!/bin/bash
for _ in 1 2 3 4 5; do printf '\033[2K* Connecting\n'; done
printf '\033[3A\033[J\033[2m[12:00:01]\033[22m Error: network down\n* Ready\n    Capacity: 0/3\n'
printf '\033[3A\033[J\033[2m[12:00:02]\033[22m Session failed: x\n* Ready\n'
echo "startup error on stderr" >&2
exit 3
FAKE
chmod +x "${rc_tmp}/claude"
rc_script="${rc_exec#/bin/bash -c \'}"
rc_script="${rc_script%\'}"
rc_script="${rc_script//${rc_real}/${rc_tmp}/claude}"
rc_status=0
/bin/bash -c "${rc_script}" >"${rc_tmp}/out" 2>"${rc_tmp}/err" || rc_status=$?
[[ "${rc_status}" == 3 ]] || {
  echo "ERROR: the exit status of Remote Control is lost through the log filter (got ${rc_status}, want 3)" >&2
  exit 1
}
if [[ "$(wc -l <"${rc_tmp}/out")" != 2 ]] || ! grep -q 'Error: network down' "${rc_tmp}/out" || ! grep -q 'Session failed: x' "${rc_tmp}/out"; then
  echo "ERROR: the log filter must keep exactly the timestamped events and drop the redraws; got:" >&2
  cat -v "${rc_tmp}/out" >&2
  exit 1
fi
grep -qx 'startup error on stderr' "${rc_tmp}/err" || {
  echo "ERROR: stderr of Remote Control must reach the journal untouched" >&2
  exit 1
}
echo "==> Claude Code: stopping Remote Control is clean (the log filter outlives claude; nothing is left)"
# systemd signals the whole control group. A fake claude that traps SIGTERM and keeps writing to stdout for a
# moment (as the real one does while it unregisters its environment) must finish without a write error, exit
# through its trap, leave its last line in the journal, and no process may survive. The unit is the installed
# one, with only the binary replaced.
cat >"${rc_tmp}/claude-stop" <<'FAKE'
#!/bin/bash
dir="$(dirname "$0")"
trap 'echo "[12:00:09] stop requested"; for i in 1 2 3 4 5; do sleep 0.3; echo "[12:00:1${i}] cleaning ${i}" || touch "${dir}/write-failed"; done; touch "${dir}/clean-exit"; echo "[12:00:20] final line"; exit 143' TERM
trap 'touch "${dir}/epipe"' PIPE
touch "${dir}/started"
while true; do printf '\033[2K* redraw\n'; sleep 0.2; done
FAKE
chmod 0755 "${rc_tmp}/claude-stop"
chmod 0777 "${rc_tmp}"
rc_stop_unit=/etc/systemd/user/e2e-rc-stop.service
sed -e '/^ConditionPathExists=/d' -e '/^Wants=/d' -e '/^After=/d' -e "s#${rc_real}#${rc_tmp}/claude-stop#" "${rc_unit}" | sudo tee "${rc_stop_unit}" >/dev/null
user_systemctl daemon-reload
user_systemctl start e2e-rc-stop.service
for _ in $(seq 1 30); do
  [[ -e "${rc_tmp}/started" ]] && break
  sleep 0.5
done
[[ -e "${rc_tmp}/started" ]] || {
  echo "ERROR: the fake Remote Control did not start under systemd" >&2
  user_systemctl status e2e-rc-stop.service --no-pager >&2 || true
  exit 1
}
user_systemctl stop e2e-rc-stop.service
rc_problem=""
[[ -e "${rc_tmp}/clean-exit" ]] || rc_problem="claude did not finish through its trap"
{ [[ -e "${rc_tmp}/epipe" ]] || [[ -e "${rc_tmp}/write-failed" ]]; } && rc_problem="claude wrote to a closed pipe while stopping"
[[ "$(user_systemctl is-failed e2e-rc-stop.service || true)" != "failed" ]] || rc_problem="the unit ended up failed after a stop"
pgrep -f "${rc_tmp}/claude-stop" >/dev/null && rc_problem="a process survived the stop"
rc_journal=""
for _ in $(seq 1 20); do
  # By user id: on the runner the user unit's name is not recorded in the entries (--user-unit finds none).
  rc_journal="$(sudo journalctl "_UID=${claude_uid}" --no-pager -o cat 2>/dev/null || true)"
  grep -q 'final line' <<<"${rc_journal}" && break
  sleep 0.5
done
grep -q 'final line' <<<"${rc_journal}" || rc_problem="the last line of claude is not in the journal"
grep -qF '* redraw' <<<"${rc_journal}" && rc_problem="the redraws reached the journal"
if [[ -n "${rc_problem}" ]]; then
  echo "ERROR: ${rc_problem}" >&2
  echo "${rc_journal}" >&2
  exit 1
fi
sudo rm -f "${rc_stop_unit}"
user_systemctl daemon-reload
rm -rf "${rc_tmp}"

echo "==> Claude Code: the kernel holds the CPU, memory and disk limits of the user slice (docs/adr/026)"
claude_cgroup="/sys/fs/cgroup$(systemctl show "user-${claude_uid}.slice" --property=ControlGroup --value)"
for limit in cpu.max memory.max memory.high; do
  read -r value _ <"${claude_cgroup}/${limit}"
  [[ "${value}" =~ ^[0-9]+$ ]] || {
    echo "ERROR: ${limit} of the claude slice is not limited: '${value}'" >&2
    exit 1
  }
done
# <major>:<minor> rbps=N wbps=N riops=N wiops=N, or an empty file when systemd did not find the disk.
grep -Eq 'rbps=[0-9]+ wbps=[0-9]+ riops=[0-9]+ wiops=[0-9]+' "${claude_cgroup}/io.max" || {
  echo "ERROR: the disk of the claude slice is not limited: '$(cat "${claude_cgroup}/io.max")'" >&2
  exit 1
}
oom_score="$(in_claude_slice /opt/docker/current/docker run --rm busybox:stable cat /proc/self/oom_score_adj)"
[[ "${oom_score}" == "1000" ]] || {
  echo "ERROR: a container of claude is not the first to die without memory: oom_score_adj is '${oom_score}'" >&2
  exit 1
}

echo "==> Claude Code: docker run works as the claude user (rootless)"
in_claude_slice /opt/docker/current/docker run --rm busybox:stable true
in_claude_slice /opt/docker/current/docker compose version >/dev/null
in_claude_slice /opt/docker/current/docker buildx version >/dev/null

echo "==> Claude Code: pod IP and ClusterIP are unreachable from the user slice (and from a container in it)"
pod_ip="$(kubectl -n hello-world get pods -o jsonpath='{.items[0].status.podIP}')"
cluster_ip="$(kubectl -n hello-world get service hello-world -o jsonpath='{.spec.clusterIP}')"
[[ -n "${pod_ip}" && -n "${cluster_ip}" ]] || {
  echo "ERROR: no hello-world pod IP or ClusterIP" >&2
  exit 1
}
# Control: from outside the slice (the operator, as in the real access) both answer.
curl -fsS --max-time 10 "http://${pod_ip}:8080/" >/dev/null
curl -fsS --max-time 10 "http://${cluster_ip}:80/" >/dev/null
must_fail "the pod IP is reachable from the user slice" in_claude_slice curl -fsS --max-time 10 "http://${pod_ip}:8080/"
must_fail "the ClusterIP is reachable from the user slice" in_claude_slice curl -fsS --max-time 10 "http://${cluster_ip}:80/"
echo "==> Claude Code: container networking under the default-deny filter (docs/adr/026)"
dock() { in_claude_slice /opt/docker/current/docker "$@"; }
dock rm -f e2e-srv e2e-pub >/dev/null 2>&1 || true
dock network rm e2e-net >/dev/null 2>&1 || true
dock network create e2e-net >/dev/null
# net_check <description> <command...>: retries for a few seconds (a container's server takes a moment), shows
# the last output when it never works, and lets the remaining checks run: the failures are counted at the end.
net_failures=0
net_check() {
  local what="$1" out="" _
  shift
  for _ in $(seq 1 10); do
    if out="$("$@" 2>&1)"; then
      echo "OK: ${what}"
      return 0
    fi
    sleep 2
  done
  echo "FAILED: ${what}" >&2
  echo "${out}" >&2
  net_failures=$((net_failures + 1))
}
# (a) a container resolves a public name and fetches an https URL, on the default bridge and on a user-defined network
fetch_https='apk add -q --no-cache curl >/dev/null && curl -fsS --max-time 20 -o /dev/null https://github.com'
net_check "https fetch from a container on the default bridge" dock run --rm alpine:3 sh -c "${fetch_https}"
net_check "https fetch from a container on a user-defined network" dock run --rm --network e2e-net alpine:3 sh -c "${fetch_https}"
# (b) two containers of a user-defined network talk over TCP by name (compose style)
dock run -d --name e2e-srv --network e2e-net busybox:stable httpd -f -p 8080 -h / >/dev/null
# Control: the server answers inside its own container (loopback), so a failure below is the network path.
net_check "the server of the first container answers on its own loopback" \
  dock exec e2e-srv wget -q -T 5 -O /dev/null http://127.0.0.1:8080/etc/hostname
dock network inspect e2e-net --format 'user-defined network: {{range .IPAM.Config}}{{.Subnet}}{{end}}'
net_check "container to container by name on a user-defined network" \
  dock run --rm --network e2e-net busybox:stable wget -q -T 5 -O /dev/null http://e2e-srv:8080/etc/hostname
# (c) a published port answers on 127.0.0.1
dock run -d --name e2e-pub -p 18080:8080 busybox:stable httpd -f -p 8080 -h / >/dev/null
net_check "the published server answers on its own loopback" \
  dock exec e2e-pub wget -q -T 5 -O /dev/null http://127.0.0.1:8080/etc/hostname
net_check "a published port answers on 127.0.0.1" in_claude_slice curl -fsS --max-time 5 -o /dev/null http://127.0.0.1:18080/etc/hostname
# (d) what grocery-ops' Makefiles rely on. Reported, not required: rootless networking may not support it by design.
if dock run --rm --add-host host.docker.internal:host-gateway busybox:stable \
  wget -q -T 10 -O /dev/null http://host.docker.internal:18080/etc/hostname >/dev/null 2>&1; then
  echo "RESULT: host.docker.internal (host-gateway) reaches a published port"
else
  echo "RESULT: host.docker.internal (host-gateway) does NOT reach a published port"
fi
if dock run --rm --network host busybox:stable wget -q -T 10 -O /dev/null http://127.0.0.1:18080/etc/hostname >/dev/null 2>&1; then
  echo "RESULT: --network host reaches a published port on 127.0.0.1"
else
  echo "RESULT: --network host does NOT reach a published port on 127.0.0.1"
fi
# DNS: the containers use the servers of daemon.json, not the host's upstream resolver (a private LAN address
# that the filter denies), and they resolve names with a musl and a glibc image, on the default bridge, on a
# user-defined network and during a build.
configured_dns="$(sudo jq -r '(.dns // [])[]' /home/claude/.config/docker/daemon.json)"
host_upstream="$(sed -nE 's/^nameserver[[:space:]]+([^[:space:]]+).*/\1/p' /run/systemd/resolve/resolv.conf 2>/dev/null || true)"
if [[ -z "${configured_dns}" ]]; then
  echo "FAILED: daemon.json has no dns servers: the containers get the host's upstream resolver" >&2
  net_failures=$((net_failures + 1))
fi
for network in bridge e2e-net; do
  resolv="$(dock run --rm --network "${network}" busybox:stable cat /etc/resolv.conf)"
  for server in ${configured_dns}; do
    if grep -qwF "${server}" <<<"${resolv}"; then
      echo "OK: ${network}: the container uses the configured DNS server ${server}"
    else
      echo "FAILED: ${network}: the configured DNS server ${server} is not in the container's resolv.conf:" >&2
      echo "${resolv}" >&2
      net_failures=$((net_failures + 1))
    fi
  done
  for upstream in ${host_upstream}; do
    if ! grep -qxF "${upstream}" <<<"${configured_dns}" && grep -qwF "${upstream}" <<<"${resolv}"; then
      echo "FAILED: ${network}: the container uses the host's upstream resolver ${upstream}" >&2
      net_failures=$((net_failures + 1))
    fi
  done
  net_check "${network}: a musl image resolves a public name" dock run --rm --network "${network}" alpine:3 nslookup github.com
  net_check "${network}: a glibc image resolves a public name" \
    dock run --rm --network "${network}" debian:stable-slim getent hosts github.com
done
build_dir="$(mktemp -d)"
chmod 0755 "${build_dir}"
printf 'FROM debian:stable-slim\nRUN getent hosts github.com\n' >"${build_dir}/Dockerfile"
chmod 0644 "${build_dir}/Dockerfile"
net_check "a name resolves during docker build" dock build --no-cache -t e2e-dns "${build_dir}"

# Published ports listen on loopback only: on the default bridge, on a created network and in a compose
# project (a user-defined network too). No 0.0.0.0, no [::]: such a listener answers on the tailnet address and,
# through the filter's public IPv6 range, from the internet.
compose_dir="$(mktemp -d)"
chmod 0755 "${compose_dir}"
cat >"${compose_dir}/compose.yaml" <<'YAML'
services:
  web:
    image: busybox:stable
    command: httpd -f -p 8080 -h /
    ports:
      - "18083:8080"
YAML
chmod 0644 "${compose_dir}/compose.yaml"
dock run -d --name e2e-port-default -p 18081:8080 busybox:stable httpd -f -p 8080 -h / >/dev/null
dock run -d --name e2e-port-net --network e2e-net -p 18082:8080 busybox:stable httpd -f -p 8080 -h / >/dev/null
dock compose -f "${compose_dir}/compose.yaml" -p e2eports up -d >/dev/null 2>&1 ||
  dock compose -f "${compose_dir}/compose.yaml" -p e2eports up -d
sleep 3
for entry in "18081 default bridge" "18082 created network" "18083 compose project"; do
  port="${entry%% *}"
  what="${entry#* }"
  listeners="$(ss -Hltn "sport = :${port}" | awk '{print $4}')"
  if [[ -z "${listeners}" ]]; then
    echo "FAILED: nothing listens on the port published on the ${what} (${port})" >&2
    net_failures=$((net_failures + 1))
  elif grep -vE '^(127\.0\.0\.1|\[::1\]):' <<<"${listeners}" >/dev/null; then
    echo "FAILED: the port published on the ${what} listens beyond the loopback:" >&2
    echo "${listeners}" >&2
    net_failures=$((net_failures + 1))
  else
    echo "OK: the port published on the ${what} listens on the loopback only ($(tr '\n' ' ' <<<"${listeners}"))"
  fi
done
net_check "the port published on a created network answers on 127.0.0.1" \
  in_claude_slice curl -fsS --max-time 5 -o /dev/null http://127.0.0.1:18082/etc/hostname
dock compose -f "${compose_dir}/compose.yaml" -p e2eports down >/dev/null 2>&1 || true
dock rm -f e2e-port-default e2e-port-net >/dev/null 2>&1 || true

dock rm -f e2e-srv e2e-pub >/dev/null 2>&1 || true
dock network rm e2e-net >/dev/null 2>&1 || true
[[ "${net_failures}" -eq 0 ]] || {
  echo "ERROR: ${net_failures} container networking check(s) failed" >&2
  exit 1
}

# Default deny: an address nobody listed is unreachable too. The runner's own private address is one (the
# slice may only reach loopback, the public internet and what the inventory lists; CI lists nothing).
host_ip="$(ip -4 route get 1.1.1.1 | sed -nE 's/.* src ([0-9.]+).*/\1/p')"
[[ -n "${host_ip}" ]] || {
  echo "ERROR: no host address found" >&2
  exit 1
}
curl -ksS --max-time 10 -o /dev/null "https://${host_ip}:6443/healthz"
must_fail "an unlisted private address (${host_ip}) is reachable from the user slice" \
  in_claude_slice curl -ksS --max-time 10 -o /dev/null "https://${host_ip}:6443/healthz"
# ... while the public internet (DNS through the loopback stub included) is open.
in_claude_slice curl -fsS --max-time 20 -o /dev/null https://github.com
# The private range of the user's own containers (172.29.0.0/16) is the only one allowed besides the inventory's;
# its neighbour (172.30.0.0/16) stays denied. Two real listeners on the runner's loopback device make both
# answers meaningful: the operator reaches both, the user slice only the first.
sudo ip addr add 172.29.0.1/32 dev lo
sudo ip addr add 172.30.0.1/32 dev lo
python3 -m http.server 8099 --bind 172.29.0.1 --directory /tmp >/dev/null 2>&1 &
python3 -m http.server 8099 --bind 172.30.0.1 --directory /tmp >/dev/null 2>&1 &
http_pids="$(jobs -p | tr '\n' ' ')"
sleep 2
curl -fsS --max-time 5 -o /dev/null http://172.29.0.1:8099/
curl -fsS --max-time 5 -o /dev/null http://172.30.0.1:8099/
in_claude_slice curl -fsS --max-time 5 -o /dev/null http://172.29.0.1:8099/
must_fail "a private range next to the containers' range is reachable from the user slice" \
  in_claude_slice curl -fsS --max-time 5 -o /dev/null http://172.30.0.1:8099/
# shellcheck disable=SC2086 # a list of PIDs
kill ${http_pids} 2>/dev/null || true
sudo ip addr del 172.29.0.1/32 dev lo
sudo ip addr del 172.30.0.1/32 dev lo
# The API server on the loopback is what the kubeconfig uses: it stays reachable.
in_claude_slice curl -ksS --max-time 10 -o /dev/null https://127.0.0.1:6443/healthz
must_fail "the pod IP is reachable from a container of the claude user" \
  in_claude_slice /opt/docker/current/docker run --rm busybox:stable wget -q -T 10 -O /dev/null "http://${pod_ip}:8080/"

if [[ "${profile}" == "lite" ]]; then
  echo "OK: e2e (lite) passed."
  exit 0
fi

echo "==> Immich Postgres (CNPG) ready with the extensions"
kubectl -n immich wait cluster.postgresql.cnpg.io/immich-database --for=condition=Ready --timeout=600s
kubectl -n immich wait database.postgresql.cnpg.io/immich-database --for=jsonpath='{.status.applied}'=true --timeout=300s

echo "==> Immich answers /api/server/ping"
kubectl -n immich rollout status deployment/immich-server --timeout=600s
ping="$(kubectl get --raw /api/v1/namespaces/immich/services/immich-server:http/proxy/api/server/ping)"
grep -q '"res":"pong"' <<<"${ping}" || {
  echo "ERROR: unexpected response from Immich: ${ping}" >&2
  exit 1
}
# The config file is the one the init container joined (docs/adr/031): the plain settings are in it (the SSO Secret
# does not exist in CI, so no `oauth` block), and the server reads it.
immich_config="$(kubectl -n immich exec deployment/immich-server -- cat /merged/immich-config.yaml)"
grep -q 'machineLearning' <<<"${immich_config}" || {
  echo "ERROR: the Immich config file does not have the plain settings:" >&2
  echo "${immich_config}" >&2
  exit 1
}
kubectl -n immich exec deployment/immich-server -- printenv IMMICH_CONFIG_FILE | grep -qx '/merged/immich-config.yaml' || {
  echo "ERROR: IMMICH_CONFIG_FILE does not point at the merged file" >&2
  exit 1
}

echo "==> Obsidian (Selkies) serves the web page, both instances (docs/adr/022)"
for ns in obsidian natsidian; do
  kubectl -n "${ns}" rollout status deployment/obsidian --timeout=600s
  page="$(kubectl get --raw "/api/v1/namespaces/${ns}/services/obsidian:http/proxy/")"
  grep -qi '<html' <<<"${page}" || {
    echo "ERROR: unexpected response from Obsidian in ${ns}:" >&2
    head -c 500 <<<"${page}" >&2
    exit 1
  }
  # The home network fallback relies on the HTTPS port of the image (docs/adr/027).
  page="$(kubectl -n "${ns}" exec deployment/obsidian -c obsidian -- curl -fsSk https://127.0.0.1:3001/)"
  grep -qi '<html' <<<"${page}" || {
    echo "ERROR: unexpected HTTPS response from Obsidian in ${ns}:" >&2
    head -c 500 <<<"${page}" >&2
    exit 1
  }
done

echo "==> KeePassXC (Selkies) serves the web page on HTTP and on the HTTPS port of the home network (docs/adr/034)"
kubectl -n keepass rollout status deployment/keepass --timeout=600s
page="$(kubectl get --raw "/api/v1/namespaces/keepass/services/keepass:http/proxy/")"
grep -qi '<html' <<<"${page}" || {
  echo "ERROR: unexpected response from KeePassXC:" >&2
  head -c 500 <<<"${page}" >&2
  exit 1
}
page="$(kubectl -n keepass exec deployment/keepass -c keepass -- curl -fsSk https://127.0.0.1:3001/)"
grep -qi '<html' <<<"${page}" || {
  echo "ERROR: unexpected HTTPS response from KeePassXC:" >&2
  head -c 500 <<<"${page}" >&2
  exit 1
}

echo "==> lan-proxy routes the vault and KeePass host names on port 443 of the node (docs/adr/027)"
kubectl -n lan-proxy rollout status deployment/lan-proxy --timeout=300s
node_ip="$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')"
for vault in borbsidian natsidian keepass; do
  host="${vault}.lan.test"
  # -k: base has no certificate resolver, so Traefik answers with its self-signed certificate.
  page="$(curl -fsSk --retry 12 --retry-delay 5 --retry-all-errors --max-time 20 \
    --connect-to "${host}:443:${node_ip}:443" "https://${host}/")"
  grep -qi '<html' <<<"${page}" || {
    echo "ERROR: unexpected response from lan-proxy for ${host}:" >&2
    head -c 500 <<<"${page}" >&2
    exit 1
  }
done

echo "==> Home Assistant Postgres (CNPG) ready"
kubectl -n home-assistant wait cluster.postgresql.cnpg.io/home-assistant-database --for=condition=Ready --timeout=600s

echo "==> Home Assistant serves /manifest.json"
kubectl -n home-assistant rollout status deployment/home-assistant --timeout=900s
# From inside the pod: the API proxy adds X-Forwarded-For, and HA answers 400 to
# untrusted proxies (trust is configured through the UI, see ADR 009).
manifest="$(kubectl -n home-assistant exec deployment/home-assistant -c home-assistant -- \
  python3 -c 'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8123/manifest.json").read().decode())')"
grep -q "Home Assistant" <<<"${manifest}" || {
  echo "ERROR: unexpected response from Home Assistant:" >&2
  head -c 500 <<<"${manifest}" >&2
  exit 1
}

echo "==> Nextcloud Postgres (CNPG) ready"
kubectl -n nextcloud wait cluster.postgresql.cnpg.io/nextcloud-database --for=condition=Ready --timeout=600s

echo "==> Nextcloud is installed and its apps, users and background jobs are configured (docs/adr/030)"
kubectl -n nextcloud rollout status deployment/nextcloud --timeout=900s
nc_exec() { kubectl -n nextcloud exec deployment/nextcloud -c nextcloud -- "$@"; }
nc_occ() { nc_exec runuser -u www-data -- php /var/www/html/occ "$@"; }
# status.php answers 200 only once installed; from inside the pod, with the trusted host `localhost`.
status="$(nc_exec curl -fsS http://localhost/status.php)"
grep -q '"installed":true' <<<"${status}" || {
  echo "ERROR: Nextcloud is not installed:" >&2
  echo "${status}" >&2
  exit 1
}
nc_apps="$(nc_occ app:list --output=json)"
for app in files_external calendar contacts tasks deck user_oidc; do
  python3 -c 'import json, sys; sys.exit(0 if sys.argv[1] in json.load(sys.stdin)["enabled"] else 1)' "${app}" <<<"${nc_apps}" || {
    echo "ERROR: Nextcloud app ${app} is not enabled" >&2
    exit 1
  }
done
users="$(nc_occ user:list --output=json)"
# Only the installer's admin: the people are created by their first sign-in with Tailscale (docs/adr/031).
grep -q '"admin"' <<<"${users}" || {
  echo "ERROR: Nextcloud user admin is missing:" >&2
  echo "${users}" >&2
  exit 1
}
# The SSD root of the NAS is an empty local volume in CI; the hook must still create the read-only External Storage.
nc_occ files_external:list --output=json | python3 -c '
import json, sys
mounts = json.load(sys.stdin)
ok = any(
    m.get("configuration", {}).get("datadir") == "/mnt/nas-ssd"
    and str(m.get("options", {}).get("readonly")).lower() == "true"
    for m in mounts
)
sys.exit(0 if ok else 1)' || {
  echo "ERROR: the read-only External Storage /mnt/nas-ssd was not created" >&2
  nc_occ files_external:list --output=json >&2
  exit 1
}
mode="$(nc_occ config:app:get core backgroundjobs_mode)"
[[ "${mode}" == "cron" ]] || {
  echo "ERROR: Nextcloud background jobs mode is '${mode}', expected cron" >&2
  exit 1
}
# The installer revokes CONNECT from PUBLIC; the hook grants it back to the CNPG metrics exporter.
can_connect="$(kubectl -n nextcloud exec nextcloud-database-1 -c postgres -- \
  psql -tAc "select has_database_privilege('cnpg_metrics_exporter', 'app', 'CONNECT')")"
[[ "${can_connect}" == "t" ]] || {
  echo "ERROR: the metrics exporter cannot connect to the Nextcloud database" >&2
  exit 1
}
# The hook runs on every start: a second run must succeed and change nothing (same users, same mounts).
before="$(
  nc_occ user:list --output=json
  nc_occ files_external:list --output=json
)"
nc_exec /docker-entrypoint-hooks.d/before-starting/before-starting.sh
after="$(
  nc_occ user:list --output=json
  nc_occ files_external:list --output=json
)"
[[ "${before}" == "${after}" ]] || {
  echo "ERROR: the Nextcloud start hook is not idempotent" >&2
  diff <(echo "${before}") <(echo "${after}") >&2 || true
  exit 1
}

echo "==> Nextcloud registers the sign-in with Tailscale once the client is set (docs/adr/031)"
# Throwaway values: the provider is only stored here; its discovery URI is read when someone signs in, and CI has no tailnet.
nc_exec env NC_OIDC_CLIENT_ID=e2e-client NC_OIDC_CLIENT_SECRET=e2e-secret \
  NC_OIDC_DISCOVERY_URI=https://idp.e2e.test/.well-known/openid-configuration \
  /docker-entrypoint-hooks.d/before-starting/before-starting.sh
# Read whole before the search: `| grep -q` stops at the first match, and with pipefail the writer it cuts off is a failure.
providers="$(nc_occ user_oidc:provider)"
grep -q Tailscale <<<"${providers}" || {
  echo "ERROR: the start hook did not register the Tailscale provider in user_oidc:" >&2
  echo "${providers}" >&2
  exit 1
}
nc_occ user_oidc:provider:delete Tailscale --force

echo "==> lan-proxy routes the Nextcloud host name (docs/adr/027, docs/adr/030)"
nc_status="$(curl -fsSk --retry 12 --retry-delay 5 --retry-all-errors --max-time 20 \
  --connect-to "nextcloud.lan.test:443:${node_ip}:443" "https://nextcloud.lan.test/status.php")"
grep -q '"installed":true' <<<"${nc_status}" || {
  echo "ERROR: unexpected response from lan-proxy for nextcloud.lan.test:" >&2
  echo "${nc_status}" >&2
  exit 1
}

if [[ "${offsite_backup}" == "true" ]]; then
  echo "==> Backup: the restic script runs end to end (local repository in CI)"
  kubectl -n backup delete job e2e-backup --ignore-not-found
  kubectl -n backup create job e2e-backup --from=cronjob/restic-backup
  kubectl -n backup wait job/e2e-backup --for=condition=Complete --timeout=600s
  backup_log="$(kubectl -n backup logs job/e2e-backup)"
  grep -q '"message_type":"summary"' <<<"${backup_log}" || {
    echo "ERROR: restic did not log the backup summary:" >&2
    echo "${backup_log}" >&2
    exit 1
  }
else
  echo "==> Backup: skipped (offsiteBackup.enabled is false in kubernetes/apps/values.yaml)"
fi

echo "==> External app (repotpl-k8s-app) in its own AppProject answers /healthz"
project="$(kubectl -n argocd get application/app-template -o jsonpath='{.spec.project}')"
if [[ "${project}" != "app-template" ]]; then
  echo "ERROR: app-template is in project '${project}', expected app-template" >&2
  exit 1
fi
kubectl -n app-template rollout status deployment/app-template --timeout=300s
health="$(kubectl get --raw /api/v1/namespaces/app-template/services/app-template:http/proxy/healthz)"
if [[ "${health}" != "ok" ]]; then
  echo "ERROR: unexpected response from the external app: '${health}'" >&2
  exit 1
fi

# The smoke app is an app of the catalog (smokeApp in kubernetes/apps/values.yaml, docs/adr/033): the platform chart gave
# it a Postgres cluster, and the template v1 reads the Secret `<app>-postgres-app` (DATABASE_URL). So this checks both
# halves: the platform (cluster and Secret) and the app (/readyz follows the database, and the notes API answers
# through the API server's proxy). The backup is off in CI (no RustFS).
echo "==> Platform of the smoke app: Postgres cluster ready, Secret <app>-postgres-app with a uri"
kubectl -n app-template wait cluster.postgresql.cnpg.io/app-template-postgres --for=condition=Ready --timeout=600s
uri="$(kubectl -n app-template get secret app-template-postgres-app -o jsonpath='{.data.uri}' | base64 -d)"
if [[ "${uri}" != postgresql://* ]]; then
  echo "ERROR: the Secret app-template-postgres-app has no postgresql:// uri" >&2
  exit 1
fi
if [[ -n "$(kubectl -n app-template get scheduledbackup.postgresql.cnpg.io -o name)" ]]; then
  echo "ERROR: the smoke app has a ScheduledBackup although there is no RustFS in CI (backupEnabled is false)" >&2
  exit 1
fi

# The app reads the database: /readyz is 200 once the migrations and the connection are done (retried, the migrations
# run in the background at boot), and the notes API answers an empty list on a fresh database.
echo "==> Smoke app reads its database: /readyz is 200 and GET /api/notes is []"
ready_ok=false
for _ in $(seq 1 30); do
  if kubectl get --raw /api/v1/namespaces/app-template/services/app-template:http/proxy/readyz >/dev/null 2>&1; then
    ready_ok=true
    break
  fi
  sleep 5
done
if [[ "${ready_ok}" != true ]]; then
  echo "ERROR: /readyz of the smoke app did not answer 200 in time" >&2
  exit 1
fi
notes="$(kubectl get --raw /api/v1/namespaces/app-template/services/app-template:http/proxy/api/notes)"
if [[ "${notes}" != "[]" ]]; then
  echo "ERROR: GET /api/notes answered '${notes}', expected []" >&2
  exit 1
fi

echo "==> Observability: Grafana answers /api/health"
kubectl -n observability rollout status deployment/grafana --timeout=600s
grafana="$(kubectl get --raw /api/v1/namespaces/observability/services/grafana:80/proxy/api/health)"
grep -q '"database": *"ok"' <<<"${grafana}" || {
  echo "ERROR: unexpected response from Grafana: ${grafana}" >&2
  exit 1
}

# retry <description> <command...>: the pipeline (agent -> gateway -> backend) takes a few minutes.
retry() {
  local what="$1" _
  shift
  for _ in $(seq 1 30); do
    if "$@"; then return 0; fi
    sleep 10
  done
  echo "ERROR: ${what} did not show up within 5 min" >&2
  return 1
}

# prom_has <query>: Prometheus returns at least one series (a query without special characters).
prom_has() {
  kubectl get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=$1" |
    grep -q '"result":\[{'
}
echo "==> Observability: Kubernetes metrics (ADR 013) reached Prometheus over OTLP"
retry "kube_pod_info (kube-state-metrics) no Prometheus" prom_has 'count(kube_pod_info)'
retry "container_cpu_usage_seconds_total (cAdvisor) no Prometheus" prom_has 'count(container_cpu_usage_seconds_total)'
echo "==> OpenCost: the exporter starts and computes the node cost"
kubectl -n opencost rollout status deployment/opencost --timeout=600s
retry "node_total_hourly_cost (OpenCost) no Prometheus" prom_has 'count(node_total_hourly_cost)'

# sum(): without it the query returns one series per stream and Loki rejects it (400) past
# 500 series, which a busy ArgoCD reaches in 10 min.
loki_has_argocd_logs() {
  kubectl get --raw '/api/v1/namespaces/observability/services/loki:3100/proxy/loki/api/v1/query?query=sum(count_over_time(%7Bk8s_namespace_name%3D%22argocd%22%7D%5B10m%5D))' |
    grep -q '"result":\[{'
}
echo "==> Observability: ArgoCD pod logs reached Loki over OTLP"
retry "logs do namespace argocd no Loki" loki_has_argocd_logs

echo "==> Observability: synthetic trace (telemetrygen -> otel-agent -> gateway -> Tempo)"
kubectl -n observability delete job e2e-telemetrygen --ignore-not-found
kubectl -n observability create job e2e-telemetrygen \
  --image=ghcr.io/open-telemetry/opentelemetry-collector-contrib/telemetrygen:v0.163.0@sha256:569b79a39f8313db839a727e8eac161c66b8a6c2e633f2da4ad352ce7b383c23 \
  -- /telemetrygen traces --otlp-endpoint=otel-agent.observability.svc:4317 --otlp-insecure --traces=5 --service=e2e-telemetrygen
kubectl -n observability wait job/e2e-telemetrygen --for=condition=Complete --timeout=300s
tempo_has_trace() {
  kubectl get --raw '/api/v1/namespaces/observability/services/tempo:3200/proxy/api/search?tags=service.name%3De2e-telemetrygen' |
    grep -q '"traceID"'
}
retry "trace do e2e-telemetrygen no Tempo" tempo_has_trace

echo "==> Claude Code: queries metrics, logs and traces through the API server, and nothing else (docs/adr/040)"
telemetry=/api/v1/namespaces/observability/services
# claude_finds <path> <text>: the answer the claude user gets contains the text.
claude_finds() {
  local answer
  answer="$(claude_kubectl get --raw "${telemetry}/$1" || true)"
  if ! grep -qF "$2" <<<"${answer}"; then
    echo "ERROR: the claude user did not get '$2' from $1: ${answer:0:300}" >&2
    exit 1
  fi
}
claude_finds 'prometheus-server:80/proxy/api/v1/query?query=count(kube_pod_info)' '"result":[{'
claude_finds 'loki:3100/proxy/loki/api/v1/query_range?query=%7Bk8s_namespace_name%3D%22argocd%22%7D&since=1h&limit=1' '"result":[{'
claude_finds 'tempo:3200/proxy/api/search?tags=service.name%3De2e-telemetrygen' '"traceID"'
must_fail "the claude user reaches Grafana through the API server" claude_kubectl get --raw "${telemetry}/grafana:80/proxy/api/health"

echo "==> Claude Code: a pause reaches Prometheus, for the alert of a forgotten one (docs/adr/040)"
claude_kubectl -n argocd annotate application hello-world "${skip}=true" homelab/pause-reason="testing the pause" >/dev/null
retry "homelab_argocd_app_paused of hello-world" prom_has 'homelab_argocd_app_paused%7Bname%3D%22hello-world%22%7D==1'
claude_kubectl -n argocd annotate application hello-world "${skip}-" homelab/pause-reason- >/dev/null
retry "homelab_argocd_app_paused back to 0" prom_has 'homelab_argocd_app_paused%7Bname%3D%22hello-world%22%7D==0'

echo "==> Observability: the Grafana sidecar loaded every dashboard and alert rule"
# The expected files come from the repo itself (community + own dashboards, and the
# rules in alerts/). The sidecar writes each ConfigMap into the Grafana volume.
expected_dashboards="$(find kubernetes/workloads/observability/base/dashboards -mindepth 2 -name '*.json' -not -path '*/patches/*' | wc -l)"
expected_alert_files="$(find kubernetes/workloads/observability/base/alerts -name '*.yaml' | wc -l)"
sidecar_loaded_everything() {
  local dashboards alerts
  dashboards="$(kubectl -n observability exec deploy/grafana -c grafana-sc-dashboard -- find /tmp/dashboards -name '*.json' | wc -l)"
  alerts="$(kubectl -n observability exec deploy/grafana -c grafana-sc-alerts -- ls /etc/grafana/provisioning/alerting | grep -c 'yaml')"
  [[ "${dashboards}" -ge "${expected_dashboards}" && "${alerts}" -ge "${expected_alert_files}" ]]
}
retry "${expected_dashboards} dashboards e ${expected_alert_files} arquivos de alerta no sidecar" sidecar_loaded_everything

echo "==> Reloader restarts a Deployment when the Secret it names changes (docs/adr/032)"
# The release namespace is always watched, so a throwaway Deployment there proves the whole path: the scoped Role, the
# annotation that names the Secret, and the pod-template annotation of the `annotations` strategy.
kubectl -n reloader rollout status deploy/reloader-reloader --timeout=300s
kubectl -n reloader create secret generic e2e-reload --from-literal=value=one
kubectl -n reloader create deployment e2e-reload \
  --image=busybox:1.37.0@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec -- sleep 3600
kubectl -n reloader annotate deployment/e2e-reload secret.reloader.stakater.com/reload=e2e-reload
kubectl -n reloader set env deployment/e2e-reload --from=secret/e2e-reload
kubectl -n reloader rollout status deploy/e2e-reload --timeout=300s
kubectl -n reloader create secret generic e2e-reload --from-literal=value=two --dry-run=client -o yaml | kubectl apply -f -
reloader_restarted() {
  [[ -n "$(kubectl -n reloader get deploy/e2e-reload -o jsonpath='{.spec.template.metadata.annotations.reloader\.stakater\.com/last-reloaded-from}')" ]]
}
retry "Reloader restarting the Deployment of a changed Secret" reloader_restarted
kubectl -n reloader delete deployment/e2e-reload secret/e2e-reload

echo "==> The AppProject of an app refuses the namespace of the platform (docs/adr/007)"
kubectl apply -f - <<'EOF'
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: e2e-outside
  namespace: argocd
spec:
  project: app-template
  source:
    repoURL: https://github.com/bernats-homelab/repotpl-k8s-app
    targetRevision: HEAD
    path: deploy/base
  destination:
    server: https://kubernetes.default.svc
    namespace: observability
EOF
outside_refused() {
  kubectl -n argocd get application/e2e-outside -o jsonpath='{.status.conditions[*].type}' | grep -q InvalidSpecError
}
retry "the refusal of an Application outside its namespace" outside_refused
kubectl -n argocd delete application/e2e-outside

# Last, because it takes the smoke app away: the Application still needs its AppProject to delete its resources.
echo "==> An app that leaves takes its Application and its AppProject, and leaves its database"
kubectl -n argocd patch application/root --type=merge \
  -p '{"spec":{"source":{"helm":{"valuesObject":{"smokeApp":{"enabled":false}}}}}}'
smoke_app_gone() {
  [[ -z "$(kubectl -n argocd get application/app-template appproject/app-template --ignore-not-found -o name)" ]]
}
retry "the removal of the smoke app and its AppProject" smoke_app_gone
if kubectl -n app-template get deployment/app-template >/dev/null 2>&1; then
  echo "ERROR: the Deployment of the removed app is still there" >&2
  exit 1
fi
kubectl -n app-template get cluster.postgresql.cnpg.io/app-template-postgres

echo "OK: e2e passed."
