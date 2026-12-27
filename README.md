# homelab

Bootstrap and configuration of a **single-node k3s** cluster on a personal laptop (Ubuntu 26.04).
Everything is applied **remotely**: Ansible runs on the **control node**, a Raspberry Pi ([ADR 016](docs/adr/016-control-node-raspberry-pi.md)), and connects to the laptop over SSH through the tailnet.

```
Pi (control)   ──ssh over Tailscale──▶  laptop (Ubuntu 26.04)
  ansible + sops/age                      k3s
                                           └─ ArgoCD (app-of-apps, GitOps from this repo)
                                               ├─ tailscale-operator  → Ingress on the tailnet
                                               ├─ argocd (self-managed) → https://argocd.<your-tailnet>
                                               ├─ tsidp                 → sign-in with Tailscale (https://idp.<your-tailnet>)
                                               ├─ observability         → https://grafana.<your-tailnet> (OpenTelemetry, Prometheus, Loki, Tempo)
                                               ├─ cloudnative-pg        → every Postgres, backed up to RustFS on the NAS
                                               ├─ immich                → https://fotos.<your-tailnet>
                                               │    └─ NFS (tailnet) ──▶ openmediavault NAS (photos ro, immich-data rw)
                                               ├─ home-assistant        → https://casa.<your-tailnet> (/config on the NAS, recorder on CNPG)
                                               ├─ nextcloud             → https://nextcloud.<your-tailnet> (files on the NAS)
                                               ├─ obsidian, natsidian, keepass → one browser app each (files on the NAS)
                                               ├─ lan-proxy             → the vaults, KeePass and Nextcloud on the home network
                                               └─ catalog (other repos from the org/Bemesko, one AppProject each)
                                                    └─ <owner>/<app> @ vX.Y.Z → deploy/base + the platform → https://<app>.<your-tailnet>
```

## Where to find things

| You want to | Go to |
|---|---|
| Set it up for the first time | [First setup](docs/runbooks/first-setup.md), then [Control node](docs/runbooks/control-node.md) |
| Run, use or fix a service | [the runbooks](docs/README.md#runbooks), one per service |
| Fix a known problem | [Troubleshooting](docs/runbooks/troubleshooting.md) |
| Restore a database | [Restore a Postgres database](docs/runbooks/restore-postgres.md) |
| Add an app | [Apps from other repos](docs/runbooks/external-apps.md) |
| Know why something is the way it is | [the decisions by topic](docs/README.md#decisions) (ADRs) |
| Know what comes next | [PRODUCT.md](PRODUCT.md) |

## Safety guarantees

- **No lockout.** A role changes Tailscale, SSH, the firewall or the network of a host only after `lan_guard` logs in to it over the home network, without the tailnet, and with a timer that undoes the change. An architecture test checks both ([ADR 038](docs/adr/038-second-way-in-and-nas.md)). Today only `host_network` does it ([ADR 017](docs/adr/017-notebook-wired-network.md)).
- **Nothing identifiable in the repo.** The real inventory lives in `ansible/inventory/local.yaml` (ignored by git and blocked by a hook). The tailnet name (`*.ts.net`) is discovered at runtime and blocked by gitleaks. Kubeconfigs live in `~/.kube/`.
- **Secrets with SOPS + age.** The control node holds its own age key, and a separate recovery key lives only in the password manager (see [ADR 016](docs/adr/016-control-node-raspberry-pi.md)). Ansible decrypts on the controller and creates the bootstrap Secrets with `no_log` (see [ADR 002](docs/adr/002-sops-age-secrets.md)). App secrets are committed encrypted next to the app, and ArgoCD decrypts them with KSOPS using the cluster's own age key (see [ADR 004](docs/adr/004-ksops.md)).
- **The laptops never suspend, and a power outage never takes anything down without warning.** The `power` role (cluster laptop and NAS; see [ADR 012](docs/adr/012-power-management.md)):
  - ignores the lid in `systemd-logind` and masks the sleep targets;
  - locks GNOME so it does not suspend on inactivity;
  - runs a guard that, without external power, warns (alert `host-on-battery`) and shuts down at 10% battery;
  - powering back on: both BIOSes ignore the RTC alarm, so the control node sends Wake-on-LAN packets after its own boot (see [Wake-on-LAN](docs/runbooks/wake-on-lan.md), ADR 018). If a host still stays off, open the Acer lid or press the NAS button by hand.
  - Charge limit: neither firmware supports one (the ADR records what was tried).
- **Ubuntu updates without surprises.** The `os_updates` role runs unattended-upgrades at 05:15 with idle CPU and I/O priority, and takes the kernel (`linux-*`) out of the automatic run: kernels only through `make kernel-upgrade`, which reboots and validates the cluster. See [ADR 010](docs/adr/010-notebook-os-updates.md).
- **Versions pinned with sha256** for k3s (installer), helm, kubectl, k9s, sops, age, Tailscale, the OpenTelemetry collector, kubeconform, kube-linter and kustomize (one sha256 per architecture, x86_64 and aarch64). The hello-world image is pinned by digest.
- **One source per version.** Chart versions live only in [kubernetes/apps/values.yaml](kubernetes/apps/values.yaml), which Ansible also reads during the bootstrap.

## Usage

| Command | What it does |
|---|---|
| `make plan` | Dry-run (`--check --diff`) against the laptop |
| `make apply` | Runs `lint`, then applies |
| `make idempotency` | Re-applies and fails if anything changes |
| `make kernel-upgrade` | Installs the new kernel, reboots the laptop and only removes the old one if the node, Applications, Postgres and AppArmor are OK ([ADR 010](docs/adr/010-notebook-os-updates.md)) |
| `make kubeconfig` | Writes `~/.kube/notebook.yaml` pointing at `https://<host>.<tailnet>:6443` |
| `make reset` | Removes k3s (asks for confirmation; does not touch Tailscale or SSH) |
| `make control-node` | Configures the control node (Pi) with Ansible; on the Pi itself it runs locally ([ADR 016](docs/adr/016-control-node-raspberry-pi.md)) |
| `make control-access` | Authorizes the Pi's SSH key on the laptop and the NAS (add only) |
| `make restore-drill`, `make restore`, `make restore-clean` | Rehearse, do and clean up a Postgres restore ([runbook](docs/runbooks/restore-postgres.md)) |
| `make move-app`, `make move-app-finish`, `make move-app-undo` | Move an app with data to the catalog ([runbook](docs/runbooks/move-app-to-catalog.md)) |
| `make tofu-plan`, `make tofu-apply`, `make backup-secret` | The off-site backup box ([steps](docs/runbooks/offsite-backup.md)) |
| `make oracle-plan`, `make oracle-apply` | The cloud worker node ([steps](docs/runbooks/cloud-nodes.md)) |
| `make github-plan`, `make github-apply` | The [branch rules](docs/runbooks/github-rules.md) on GitHub |
| `make test` | lint + helm unittest + render/kubeconform/kube-linter |
| `make test-changed` | Only the pre-commit hooks that match the files the branch changed vs `origin/main` (quick check before pushing) |

Normal flow: `make plan` → review the diff → `make apply`.

By default the targets ask for the sudo password (`--ask-become-pass`). If sudo on the laptop does not ask for a password (`NOPASSWD`), pass `ASK_BECOME_PASS=0`, for example `make apply ASK_BECOME_PASS=0`.

```bash
export KUBECONFIG=~/.kube/notebook.yaml
kubectl -n argocd get applications
kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d
```

After the bootstrap, everything inside the cluster is **GitOps**: change `kubernetes/` and push. ArgoCD syncs on its own.

## Checks

- **Before a commit:** the hooks of [`.pre-commit-config.yaml`](.pre-commit-config.yaml), which include the rules of this repository as tests ([ADR 037](docs/adr/037-architecture-tests.md)). `make test-changed` runs them on what the branch changed. Without a key, `scripts/ksops-stub.py` stands in for KSOPS.
- **On a pull request:** `lint`, `render`, `checksums`, and an e2e on a real k3s when the change can affect the cluster. `ci-ok` is the one required check ([ADR 015](docs/adr/015-ci-flow-and-required-checks.md), [branch rules](docs/runbooks/github-rules.md)). The full e2e also runs every night.
- **Version updates:** Renovate opens grouped pull requests, and most merge by themselves on a green `ci-ok`. The **Dependency Dashboard** issue lists what is pending; ticking a checkbox opens that update at once ([ADR 021](docs/adr/021-dependency-updates-renovate.md)).

## Layout

```
ansible/              playbooks (site, reset, control-node, kernel-upgrade, restore-postgres, move-app), roles, example/CI inventory, SOPS secrets
kubernetes/apps/      app-of-apps Helm chart (ArgoCD Applications, the ApplicationSets of the apps) + tests; catalog/ has one file per app (ADR 033)
kubernetes/platform/  charts the platform applies per app (Postgres with backup, Ingress, sign-in, telemetry) and for a restore
kubernetes/values/    values for the upstream charts
kubernetes/workloads/ workload manifests (kustomize)
kubernetes/bootstrap/ root Application (template rendered by Ansible)
hosts/nas/            files applied by hand on the NAS through the OMV UI (OTel collector)
infra/hetzner/        OpenTofu for the off-site backup Storage Box (state encrypted in git)
infra/oracle/         OpenTofu for the cloud worker node (Oracle Always Free, ADR 029); infra/cloud-init/ is its first-boot template
infra/github/         OpenTofu for the GitHub rulesets of the homelab repositories (state encrypted in git)
pipelines/            actions and scripts the app repositories use by reference
renovate/             Renovate preset shared with the app repositories
scripts/              control-node setup and checks used by pre-commit/CI (includes the KSOPS stub)
tests/ci-age.key      PUBLIC age test key for CI (only the hello-world demo)
tests/architecture/   the rules of the repository as tests (ADR 037)
docs/adr/             architecture decisions
docs/README.md        index of the runbooks and the decisions
docs/runbooks/        step by step procedures
docs/post-mortem/     incidents and what they taught
```
