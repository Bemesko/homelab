# 026 — Claude Code in Remote Control mode on the laptop

- **Status:** accepted; **not yet run on the real laptop** (the CI e2e exercises the role, see "What is verified")
- **Date:** 2026-11-28
- **Issue:** #98 (guardrails: #48)
- **Relates to:** [007](007-external-apps.md) (app repositories), [010](010-notebook-os-updates.md) (idle I/O class), [015](015-ci-flow-and-required-checks.md), [016](016-control-node-raspberry-pi.md) (playbooks run from the Pi), [020](020-github-rules-as-code.md) (branch rules), [021](021-dependency-updates-renovate.md) (pins)

## Context

The owner wants to develop the apps and work on the homelab from a phone or any browser, without a development machine switched on. The cluster laptop is always on, so Claude Code runs there in Remote Control mode (`claude remote-control`), as a service, and shows up on claude.ai as an environment named `homelab` with room for 3 sessions. App repositories such as `Bemesko/grocery-ops` run `npm`, Postgres and Playwright through `docker`, so the user needs a Docker.

## Decision

The Ansible role `claude_code` (off by default: `claude_code_enabled`; first play of `site.yaml`, tag `claude`, after the cluster exists):

- **A dedicated `claude` user on the host.** No password, no extra groups (not `sudo`, `docker`, `adm`, `lxd`), no sudo rule, denied to cron and `at` (their jobs run outside the user slice). The role refuses to run if the user is the connection user, by name or UID.
- **Rootless Docker**, static build (`docker` + `docker-rootless-extras`, buildx and compose plugins) under `/opt/docker/<version>/`, run as a *user* unit. Never `docker.io` nor a system dockerd: its packet filtering rules would change on a k3s node. The rootless daemon filters in its own network namespace. rootlesskit needs a user namespace: Ubuntu restricts it (`kernel.apparmor_restrict_unprivileged_userns=1`) and ships a `rootlesskit` profile only for `/usr/bin`, so the role loads its own `claude-code-rootlesskit` profile for `/opt/docker/*/rootlesskit`. Published ports bind to `127.0.0.1` by default (`daemon.json`: `ip`), so a `-p 5432:5432` does not appear on the LAN; a Makefile that needs another address must ask for it (`-p 0.0.0.0:...`).
- **Home on a sparse 20 GiB image** mounted on `/home/claude` (`home-claude.mount`). Docker's layers and caches fill that file, not the root filesystem, which stays under the kubelet's image garbage collection threshold (85%). A weekly timer runs `docker system prune --all --filter until=168h` (volumes stay).
- **Resource limits on the user slice** (`user-<uid>.slice.d`): `MemoryHigh=5G`, `MemoryMax=6G`, `MemorySwapMax=2G`, `CPUWeight=50`. The services run with `IOSchedulingClass=idle` (as in [010](010-notebook-os-updates.md)). The drop-in is applied before the user manager (linger) starts, so nothing runs outside it.
- **Network filter on the same slice, default deny**: `IPAddressDeny=any` plus `IPAddressAllow` for the loopback (the API at `127.0.0.1:6443`), the **public internet** and what the inventory lists in `claude_code_allowed_addresses` (typically the tailnet ranges, where the apps are). Carved out of every allowed range, always: the pod and service networks (`10.42.0.0/16`, `10.43.0.0/16`), `fe80::/10` and `claude_code_denied_addresses` (the control node and the NAS, tailnet and LAN addresses; mandatory while `tailscale_enabled`), so allowing the whole tailnet never opens them (as long as the list has both the IPv4 and the IPv6 tailnet addresses of each, and their LAN addresses: an address left out is reachable). A network nobody listed (a new LAN host, a new tailnet node) fails closed. The public internet is *not* a list of hosts: systemd filters by address, and GitHub, Anthropic, npm and the Docker registries sit behind CDN addresses that change, so it is allowed as "every address that is not private, CGNAT, link-local, multicast or reserved" (a filter plugin of the role computes it, and the carve-outs, as CIDRs). The filter is a cgroup BPF program on the slice: it covers sessions, services and the containers (their traffic leaves through processes of the rootless daemon, in the same cgroup tree). It only affects processes in that slice, never the operator's SSH. The host's resolver must be on the loopback (Ubuntu's `systemd-resolved` stub is); a resolver on another address has to be listed. It is an **exception to the rule** that no task changes the host's network: it only *denies* destinations to one user's processes and cannot cut off the connection user's access (the role asserts the two users differ). Hence AGENTS.md lists it as an exception, and the words the `no-lockout` hook looks for are kept out of the role (the one line that installs the `iptables` package, which Docker needs inside its own namespace, carries `# lockout-safe`: it adds no rule).
- **Shared folder** `/srv/claude-shared`: the only place both users write, through access and default ACLs for exactly the two users (mode `0770`, owner root). `~claude/shared` links to it and `safe.directory` is set for `claude` only. **The operator must never execute anything from there** (scripts, `make`, git hooks, `npm`, a `.envrc`): the other user can plant anything in it. Claude Code gets it as an additional directory.
- **Binaries** root-owned in `/opt/claude-code/<version>/` with a `current` link, from `downloads.claude.ai`, sha256 from the release manifest. Old versions stay. **Auto-update is off** (`DISABLE_UPDATES=1`, `DISABLE_AUTOUPDATER=1`); the version is pinned in `group_vars/all/main.yaml` and only moves through a reviewed Renovate pull request (npm dist-tag `stable`, weekly, `automerge: false`). A new version restarts the service and drops the active sessions.
- **Two user units** in `/etc/systemd/user` (`ConditionUser=claude`), enabled system-wide: `docker.service` and `claude-remote-control.service` (`remote-control --name homelab --spawn same-dir --capacity 3 --permission-mode auto`, `Restart=always`, `RestartSec=30`, `StartLimitIntervalSec=0`). The second only starts when `~/.claude/.credentials.json` exists, so the first run needs the manual login below. `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` must never be set: it disables Remote Control.
- **Cluster access** (`claude-access` namespace, ServiceAccount `claude`, long-lived token in `~claude/.kube/config`, mode `0600`, pointing at `https://127.0.0.1:6443`): the built-in `view` role (no Secrets) plus nodes, PVs, storage classes, CRDs, metrics and the ArgoCD, CloudNativePG, cert-manager and Tailscale custom resources; **delete pods** (a restart: patching Deployments would allow far more, so `kubectl rollout restart` does not work); **patch Applications** in `argocd`. No Secrets, no `exec`, no `nodes/proxy`, no create. A `ValidatingAdmissionPolicy` (created before the permissions) limits what that ServiceAccount may change in an Application: only the annotation `argocd.argoproj.io/refresh`, or an `operation` whose `sync` is empty or has only `prune` (plus `initiatedBy`). `spec`, `status`, labels, finalizers, owner references, other annotations and any `source`, `revision` or `syncOptions` stay as they were, so a sync always deploys what Git says.

### Accepted risk

The rules for `main` ([020](020-github-rules-as-code.md)) require a pull request and a green `ci-ok`, and **no approval**. Claude Code uses the owner's own GitHub token (decided, risk accepted), so it can open and **merge** a pull request; ArgoCD then applies what it merged, and the next `make apply` runs the Ansible code as root. **The kubectl and network limits above protect against accidents; they are not a security barrier.** Anyone who controls the session can reach the cluster, and the host as root, through a merged change. Mitigations:

- fine-grained tokens (one per owner, `Bemesko` and `bernats-homelab`) with only **Contents**, **Pull requests** and **Issues**; never Workflows, Administration or any other permission, so it cannot edit `.github/workflows/` nor the rulesets;
- read the diff since the last apply before every `make apply` (`git log -p origin/main` on the Pi);
- the whole set is switched off with the commands below, and the tokens revoked.

Not verified: whether such a token can still use the admin bypass over a red CI. `infra/github` is not changed by this decision; if the bypass is open to the token, the fix is a rule there, in its own pull request.

### What is verified

The CI e2e (`scripts/e2e-assert.sh`, before the `lite` exit) runs the role on the runner and checks, with the real `claude` user: no sudo, no privileged group, no access to `k3s.yaml` nor to the connection user's home; `kubectl auth can-i` (Secrets, `exec` and Deployment patch denied, pod delete allowed); with `--dry-run=server` a refresh and a plain sync pass and a `spec` change or an `operation.sync.source` is rejected; `docker run` works; the pod IP, the ClusterIP and an unlisted private address are unreachable from the user slice, while the public internet and the loopback API are open (tested with `systemd-run --slice=user-<uid>.slice`, since `sudo -u` escapes the filter) and from a container; and the second run reports `changed=0`.

Not verified (nobody ran them): grocery-ops' `make db`, `integracao` and `e2e-app` under rootless Docker (`host.docker.internal`, `--network host`: with rootlesskit, host networking is the daemon's namespace, not the laptop's, and the host's loopback is not reachable from containers by design); whether `auto` permission mode is available to a service (otherwise Claude Code falls back to asking, and nobody answers: check the first session); IPv6 global addresses of the control node and the NAS (the list is static: add them to `claude_code_denied_addresses` if they have any); NodePorts and host ports of the cluster, which the filter does not name; the real behaviour of the CEL rule with a long-running ArgoCD sync (CI uses `--dry-run=server`).

## Manual steps (after `make apply`)

1. On the Pi: add `claude_code_enabled` and `claude_code_denied_addresses` to `local.yaml` (placeholders in `inventory.example.yaml`), `make plan`, `make apply`. The services are installed and Docker is up; Claude Code waits for the login.
2. On the laptop: `sudo machinectl shell claude@`, `cd ~/workspace`, `claude auth login`.
3. Run `claude remote-control` once there (accept the workspace trust and the enable prompts), stop it with Ctrl+C, then `systemctl --user start claude-remote-control`.
4. One fine-grained token per owner (see above): configure `gh` and git for both, clone the repositories into `~/workspace`; in the homelab clone run `SETUP_SKIP_APT=1 ./scripts/setup-control-node.sh --full`.
5. When the service shows up on claude.ai, close any `claude remote-control` started by hand.

## Turning it off

`sudo systemctl --user -M claude@ disable --now claude-remote-control`, and revoke the GitHub tokens. Setting `claude_code_enabled: false` does **not** uninstall anything nor keep the service stopped: the role just stops running. To remove everything: also disable `docker.service`, delete the `claude` user, `home-claude.mount` and the image, `/opt/claude-code`, `/opt/docker`, the slice drop-in, and `kubectl delete ns claude-access` plus the `claude-*` ClusterRoles, bindings and the admission policy.

## Rejected alternatives

- **Claude with sudo, or in the `docker` group:** root on the host; the whole point is not to.
- **The system Docker or Podman socket:** `docker.io` changes the packet filtering of a k3s node, and the `docker` group is root.
- **kubectl with `patch` on Deployments for restarts:** it allows changing images and commands. Deleting pods restarts the workloads and nothing else.
- **A deny list (block the control node and the NAS, allow the rest):** a host nobody remembered to list stays open. Replaced by default deny with carve-outs.
- **Allow-list of hostnames for the internet:** the filter works on addresses, not names, and the CDN addresses behind GitHub or the registries change.
- **A network filter in the host firewall:** forbidden for this repository (lock-out risk). The cgroup filter is scoped to one slice.
- **A GitHub App for Claude:** the owner chose their own token for simplicity; the mitigation is a narrow token.
