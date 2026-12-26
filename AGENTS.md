# Language and Toolchain

- Ansible (ansible-core 2.21, collections pinned in `ansible/requirements.yml`) for the host bootstrap
- Single-node k3s; ArgoCD (app-of-apps in Helm) for everything inside the cluster; kustomize for workloads
- SOPS + age for secrets; the private key lives only on the control node (the Raspberry Pi), plus a recovery key in KeePass
- Control-machine tools with version + sha256 pinned in `scripts/setup-control-node.sh`, one sha256 per architecture (x86_64 and aarch64); `--runtime` (the Pi's default) skips the dev/test tools

# Repository Layout

- `ansible/`: `site.yaml` (preflight → base → power → tailscale_check → k3s → cluster_bootstrap → otel_host_agent → nas_storage → kubeconfig → claude_code (off by default); then a `hosts: k3s_agent` play for the cloud worker nodes (ADR 029), then a `hosts: nas` play with `power` and `nas_syncthing`), `reset.yaml`, and `control-node.yaml` (the Raspberry Pi control node, `make control-node`: `control_node_base`, `control_node_tailscale`, `control_node_ssh`, `control_node_keys`, `control_node_toolchain`, `control_node_logging`, `control_node_restore_drill` (weekly restore drill, ADR 035) and `otel_host_agent` (arm64, own `service.name`; vars in `group_vars/control_node.yaml`) on the Pi, then `control_node_access` on the laptop and NAS via `make control-access`; arm64 Debian)
- `kubernetes/apps/`: app-of-apps chart; `values.yaml` is the SINGLE SOURCE of chart versions (Ansible reads it too)
- `kubernetes/apps/catalog/<app>.yaml`: one file per app of the platform contract (ADR 033); `kubernetes/platform/app/`: the chart that turns it into Postgres + backup, Ingress, sign-in and telemetry settings; `kubernetes/workloads/apps/<app>/`: its SOPS secrets (made by `scripts/app-secrets.sh`)
- `ansible/restore-postgres.yaml` (role `postgres_restore`, `make restore` / `restore-drill` / `restore-clean`) restores a CNPG database into `<app>-restore` with the chart `kubernetes/platform/restore/`; it runs on the controller and never gives the restored database a WAL archiver. Steps in `docs/runbooks/restore-postgres.md`
- `kubernetes/workloads/<app>/{base,overlays/tailscale}`: `base` is what CI uses (no Tailscale)
- Apps from other repos in the org or the personal `Bemesko` account, public only (template `bernats-homelab/repotpl-k8s-app`): one file `kubernetes/apps/catalog/<app>.yaml` (platform contract v1, ADR 033: the platform gives Postgres with a mandatory backup, Ingress, sign-in, probe and SLO; the app repo only has `deploy/base` with the placeholder image `app-image`). `grocery-ops` and `bernats-finances` stay under `apps:` in `kubernetes/apps/values.yaml` until ADR 033 phase 4 (the chart refuses any other name). Their secrets: `scripts/app-secrets.sh <app>` on the Pi
- `infra/`: OpenTofu run from the control node, state encrypted and committed (`hetzner`, `github`, and `oracle` for the cloud worker node, ADR 029; `cloud-init/` is their shared first-boot template)
- `pipelines/`: pipeline pieces the app repositories use by reference (composite actions; reusable workflows must be `.github/workflows/lib-*.yaml`). Never copy them into an app repo
- `docs/adr/NNN-*.md`: architecture decisions and `docs/post-mortem/YYYY-MM-DD-slug.md`: post mortems. Both are published on the portfolio site (ADR 028)

# Constraints

- **When an architecture test fails, fix the change, not the test.** NEVER add an exception, raise a limit, or loosen, skip or delete a rule in `tests/architecture/` unless the owner approved that specific exception in the conversation. If the rule looks wrong or cannot be met, stop and ask, with the reason. A green CI is never the reason
- The laptop is reached over SSH through the tailnet: NEVER create tasks that change Tailscale, SSH, the firewall or the host network (hook `no-lockout`). The only exceptions are issue #24's `host_network` role (ADR 017: it only ADDS a DHCP profile to the wired port and a Wi-Fi power-save setting, and arms a rollback) and issue #32's: the `control_node_access` role only ADDS the control node's public keys to `authorized_keys`, never removes any and never touches the SSH server config (only that line carries `# lockout-safe`); the `control_node_tailscale` role, which only runs on the Pi; and the `control_node_ssh` role, which only runs on the Pi and allows SSH password login only from the tailnet and the home network (both excluded from the hook in `.pre-commit-config.yaml`). One more, not for the host's network: the `claude_code` role (ADR 026) sets a default-deny `IPAddressDeny=any` plus `IPAddressAllow` on the `claude` user's slice only (loopback, the public internet and the inventory's allowed ranges, minus pods, services, link-local and the control node and NAS); it only denies destinations to that user's processes, never touches the connection user, and the role asserts that the two users differ. Keep the words the hook looks for out of that role (the `iptables` package line carries `# lockout-safe`: it adds no rule)
- Cloud worker nodes (ADR 029) are k3s agents. They carry the `node.homelab/location=cloud` taint, so a workload lands there only by toleration, and nothing there may need the NAS, the LAN or `local-path`. Their first boot (Tailscale, the Ansible user, the iptables rule on Oracle) is cloud-init, never Ansible; the playbook still never changes Tailscale, SSH or the firewall. Keep every size inside the free tier (the OpenTofu validations enforce it)
- Never version the hostname or the user (gitleaks and hooks catch other personal data); the real inventory is `ansible/inventory/local.yaml` (gitignored)
- Every new version comes with a sha256 (binaries) or digest (images). A pinned download carries a `# renovate: datasource=... depName=...` comment above its version; after editing a version by hand run `scripts/update-checksums.sh <depName>` (the CI checks it; ADR 021)
- Variables registered/defined in roles carry the role prefix (ansible-lint `production`)
- Every `command`/`shell` has `changed_when`/`creates`; the e2e requires changed=0 on the second run
- Chart version changes: only in `kubernetes/apps/values.yaml`
- An image pinned in `kubernetes/values/` needs a `# renovate: image=<repository>` comment right above its `tag:` (digest with the `sha256:` prefix), or Renovate never updates it (ADR 021)
- Version updates come from self-hosted Renovate (`renovate.json`, shared preset `renovate/default.json`, ADR 021) and automerge on a green `ci-ok`: a new kind of version pin needs a Renovate manager, and a pin that CI cannot test needs an `automerge: false` rule. A new version of our own apps (`apps.<name>.targetRevision`, or the `targetRevision` and `imageDigest` of a catalog file, which `catalog-update.yaml` opens from the app's release, ADR 033) is automerged without an e2e.
- SLOs and probes of a catalog app are derived from its file (`scripts/generate-slos.sh`, `otel_host_agent_catalog_probes`): never write a spec or a probe by hand for one
- Grafana dashboards: only through `scripts/vendor-dashboards.sh` (version + sha256 in `dashboards.lock`, tweaks in `patches/*.jq`); never paste dashboard JSON by hand (our own dashboards live in `dashboards/<folder>/`, outside the lock). Alert rules: `base/alerts/*.yaml`, with `severity` critical, warning or info
- External apps always by `vX.Y.Z` tag (never a branch) and in the `homelab-apps` AppProject; the GitHub App and GHCR credentials only in `ansible/secrets/` (optional)
- SLOs (ADR 024): edit only `observability/base/slos/specs/`, then `scripts/generate-slos.sh`. Email comes from the burn-rate rules in `alerts/slo.yaml`: a new cause alert is `info` unless no SLO can see the problem and someone has to act
- App secrets: `*.sops.yaml` next to the app + a KSOPS generator; encrypt at the final path (`.sops.yaml` picks the recipients)
- Edit secrets on the Pi; no other machine holds an age key (issue #32)
- The NAS (openmediavault) is configured through its own UI: NEVER create tasks that change the NAS, with two exceptions: Syncthing through the `nas_syncthing` role (ADR 011) and power management through the `power` role (ADR 012). The `nas_storage` role only checks the exports and creates the PVs; the hostname, paths and Syncthing IDs live in `local.yaml`
- GitHub branch rules (rulesets) only through `infra/github/` (OpenTofu, `make github-plan`/`github-apply`, ADR 020); never in the UI or with `gh api`. `main` takes PRs with `ci-ok` green only: work on a branch, never push to `main`. The token and the state passphrase live only in `infra/github/secrets.sops.yaml`
- `claude_code` (ADR 026): the `claude` user has NO sudo, no `docker` group and no Secrets access in the cluster; Docker is rootless and static; "restart" is deleting pods; the admission policy exists before the permissions. The kubectl and network limits are guards against accidents, not a security barrier (the owner's token can merge to `main`): never widen them to make a test pass
- Immich/Postgres images by digest; the Immich version lives in `kubernetes/values/immich.yaml` (the chart does not follow the releases)
- Everything in the repo is written in English (docs, comments, task names, alerts, log messages)

# Tests

- `tests/architecture/`: the rules of this repository as tests (ADR 037). A new rule is a test there, or a native mechanism, never only a sentence in a document
- `make test`: pre-commit + helm unittest + render/kubeconform/kube-linter
- `make test-changed`: pre-commit only on what the branch changed vs `origin/main`
- CI `e2e`: k3s + ArgoCD on the runner, only when the change can affect the cluster (`scripts/ci-changes.sh` picks the profile); `e2e-full` runs nightly, on demand or with the label `e2e-full` (ADR 015)
- Against the laptop: `make plan` (check/diff) before `make apply`
