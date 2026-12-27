# 040 — The Claude session on the laptop investigates and adjusts the homelab

- **Status:** accepted; delivered in steps, see "Steps"
- **Date:** 2026-12-26
- **Topic:** Claude Code (start here)
- **Issue:** #321 (answers part of #166)
- **Enforced by:** `scripts/e2e-assert.sh`, `scripts/e2e-assert-claude.sh`, `scripts/e2e-assert-apps.sh`, `tests/homelab_ops/test_homelab_ops.py`, `tests/homelab_health/test_homelab_health.py`
- **Updates:** [026](026-claude-code-remote-control.md) (what the `claude` user can see and do)

## Context

The session on the laptop ([026](026-claude-code-remote-control.md)) could read Kubernetes objects and delete pods, and little else. When a disk filled up, the work was done by a session on the Raspberry Pi, which runs as the owner, with the admin kubeconfig, SSH with sudo and the age key. The owner wants the daily work done from the laptop, without that power.

## Decision

**More capability, without the secrets.** The age key and the Secrets of the cluster stay out of reach, even when that stops the session from solving a problem. The session on the Pi stays as the reserve, for emergencies and for what needs the secrets.

| | What | What holds it |
|---|---|---|
| **Alone** | Look at everything that is not a secret; restart pods and a fixed list of services; clean caches, old logs and unused images; change the CPU and memory of a pod; pause ArgoCD for one app, with a reason | Kubernetes RBAC and admission, and a fixed list of commands |
| **After asking** | Reboot a machine, restart k3s, merge a pull request | `ask` rules of Claude Code: a guard, see "Accepted risks" |
| **Never** | Read Secrets, `exec`, create pods, edit workloads, delete data, `make plan`, `make apply`, a root shell | The permission or the command does not exist |

For what it cannot do, the session investigates and hands over the exact command.

### Telemetry

The session queries Prometheus, Loki and Tempo through the proxy of the Kubernetes API server, with the credential it already has. A Role in `observability` allows `get` on `services/proxy` for `prometheus-server:80`, `loki:3100` and `tempo:3200` only. There is no new token, and the network filter stays closed: the traffic goes to the API on the loopback.

A Grafana service account (#169) would reach the same data, with a token to create, deliver and rotate. The dashboards and the alert rules are in this repository, and the state of the alerts is in Prometheus (`GRAFANA_ALERTS`).

### Journal

The user is in the group `systemd-journal`, which reads the journal and nothing else. `adm` is not used: it also reads the files in `/var/log`.

### CPU and memory

`patch` on `pods/resize` changes a running pod without a restart. The API server drops every other change in the request, so it cannot reach a Secret, unlike a patch of the workload. ArgoCD does not compare pods, so no pause is needed. The change is lost when the pod is recreated; a pull request makes it permanent.

### Pause of an app

`argocd.argoproj.io/skip-reconcile=true` stops ArgoCD for one Application. The admission policy accepts it from the session only together with `homelab/pause-reason`, never on `root`, and refuses to touch a pause without a reason, which someone else made. kube-state-metrics exports `homelab_argocd_app_paused`, and the alert `argocd-app-paused` fires after 24 hours, whoever paused. It has severity `info`: it shows in Grafana and sends no email ([024](024-slo-based-alerting.md)).

### Work as root: `homelab-ops`

`sudo homelab-ops notebook <action> [argument]` is the only thing sudo runs for the user. It is one Python script, owned by root, with a fixed list of actions: size of directories and volumes, images, cleaning (unused images, journal, apt cache, old snap revisions), `fstrim`, restart of a listed service, and reboot.

- **What the caller sends is looked up in a list.** It never becomes a command, an option or a path. The lists are in `/etc/homelab-ops.json`, from the role `homelab_ops`.
- **It prints sizes and names of directories,** never the content of a file.
- **The list of services leaves out the way in to the host:** Tailscale, SSH and the network.
- **Each call is in the journal** (`journalctl -t homelab-ops`), which Loki keeps.

The first argument is the machine, by a name that is not the real one.

### The other machines

`sudo homelab-ops pi <action>` and `sudo homelab-ops nas <action>` run the same script on the Raspberry Pi and on the NAS, over SSH:

- **Only root on the laptop reads the SSH key.** The connection starts outside the slice of the user, so the network filter still closes both to the session.
- **There, the key runs `homelab-ops` and nothing else:** no shell, no terminal, no tunnel. That host checks the call again, with its own lists.
- **It enters as `homelab-ops`,** a user that owns no file and cannot add a key. The role fails if that user can read the age key or the kubeconfig (Pi), or the configuration of openmediavault or the key of Syncthing (NAS).
- **On the Pi:** disk, services and journal; clean the journal and the apt cache; restart the telemetry collector; reboot, after asking.
- **On the NAS:** disk, health of the disks, services and journal; restart Syncthing; reboot, after asking. No action deletes anything.

`make apply` creates the key on the laptop and saves its public half on the controller. The same run installs it on the NAS, in the group `_ssh`, which openmediavault already lets in: its SSH settings stay as they are. `make control-node` then installs it on the Pi, and skips this part while that file does not exist.

### Questions to the owner

`/etc/claude-code/managed-settings.json` belongs to root and has the `ask` rules, which Claude Code applies even in the `auto` mode: merge, restart of k3s and reboot.

### Daily check

Most alert rules have severity `info` and notify nobody. `scripts/homelab-health.py` compares a window with the 7 days before it: alerts, restarts, Applications, memory, CPU and disks. It only reads, and it replaces the names of the hosts, because the output can end in a public pull request.

- **Every morning,** a scheduled task on claude.ai starts a session on the laptop with a small model. It runs the script and follows the skill `homelab-triage`, both from `origin/main`, so a pull request changes what is worth a message. The script does the queries and the arithmetic, so the model reads a few lines. The schedule lives in the owner's account, not in this repository.
- **After a merge,** `scripts/homelab-health.py --pr <number>` does the same from the moment of the merge.
- **It changes nothing on its own.** Nobody is watching that session, and it reads text that others write.

### Steps

Each one is a pull request, and extends this record:

1. **Done:** telemetry, the journal and the new instructions of the session.
2. **Done:** in the cluster, CPU and memory, the pause with its alert, and the `ask` rules for merges.
3. **Done:** `homelab-ops` on the laptop.
4. **Done:** the same script on the Raspberry Pi.
5. **Done:** the same on the NAS.
6. The cloud nodes, only if it is missed.

## Accepted risks

1. **The limit on the secrets holds against accidents, not against a hostile session.** It uses the owner's GitHub token, which can merge to `main`, and ArgoCD applies what is merged: a manifest can read a Secret. A separate GitHub account without write access would close this path. The owner chose to keep the token.
2. **The session reads text that others write** (logs, web pages, issues), and it can carry instructions. The direct damage is mostly something offline, since no command deletes data. Together with risk 1, it could lead to a bad merge.
3. **Logs can contain secrets.** The session already read the logs of the pods. Now it also reads their history and the journal of the hosts.
4. **An error in `homelab-ops` is an error as root.** Hence the short list, with a test for each action.
5. **The claude.ai login is the owner's.** The session may be able to message the owner's other sessions. Not verified.
6. **A GET is not always a read.** Loki answers `GET /flush` and `GET /ingester/shutdown`: the second one stops Loki until its pod restarts, which the session can already cause by deleting the pod. Deleting logs needs a POST, which is denied.

An `ask` rule matches the text of a command, so the same program called in another way escapes it. That is why deleting data is not behind a question: there is no command for it.

## Rejected alternatives

- **Commands listed one by one in sudoers:** a pattern for the arguments matches more than it seems, and options such as `du --files0-from` read files.
- **The same power as the session on the Pi:** it includes every secret.
- **`nodes/proxy`, or `services/proxy` without names:** the first reaches the kubelet, which can run commands in any pod; the second reaches every app, behind its login.
- **Opening the pod and service networks to the user:** the filter works by address, so it would open every port of every pod.

## Consequences

- The first apply restarts the user manager of `claude`, because a running one keeps its old groups. This drops the active sessions once.
- A new port or name of one of the three Services needs a change in `claude_code_telemetry_services`. The full e2e queries the three as the `claude` user.
