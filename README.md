# homelab

A home server on an old laptop: photos, files, notes, passwords and a few apps of our own, on a single-node k3s cluster. A Raspberry Pi configures the machines with Ansible, and ArgoCD installs from this repository everything that runs in the cluster. Nothing is open to the internet: people reach it through Tailscale. The reasons are in [the decisions](docs/README.md), and what comes next is in [PRODUCT.md](PRODUCT.md).

## Architecture

<!-- generated:architecture -->
```mermaid
flowchart LR
  git["This repository"]
  people(["Devices on the tailnet"])
  home(["Devices at home"])
  k3s_agent["Cloud workers<br>optional"]
  control_node["Control node<br>Raspberry Pi"]
  subgraph k3s_server["Laptop: k3s server"]
    stored["<b>Files on the NAS</b><br>home-assistant<br>immich<br>keepass<br>natsidian<br>nextcloud<br>obsidian"]
    apps["<b>Apps with only a database</b><br>bernats-finances<br>grocery-ops<br>notes-demo"]
    tools["<b>Other pages</b><br>argocd<br>grafana<br>hello-world<br>opencost"]
    platform["<b>Platform</b><br>barman-cloud-plugin<br>cert-manager<br>cloudnative-pg<br>coredns-custom<br>lan-proxy<br>loki<br>observability<br>otel-agent<br>otel-gateway<br>prometheus<br>reloader<br>rustfs<br>tailscale-operator<br>tempo<br>tsidp"]
    postgres[("Postgres")]
  end
  nas[("NAS<br>openmediavault")]
  control_node -- Ansible --> k3s_server
  control_node -- Ansible --> k3s_agent
  control_node -- Ansible --> nas
  git -- ArgoCD --> k3s_server
  people --> stored
  people --> apps
  people --> tools
  home -- lan-proxy --> stored
  stored --> postgres
  apps --> postgres
  stored -- NFS --> nas
  postgres -- backups --> nas
```
<!-- /generated -->

## Services

<!-- generated:services -->
| Service | What it is | Name on the tailnet | Data on the NAS and in Postgres |
| --- | --- | --- | --- |
| argocd | Installs and keeps in sync everything in the cluster | `argocd` | — |
| bernats-finances | App from [bernats-homelab/bernats-finances-v4](https://github.com/bernats-homelab/bernats-finances-v4) | `bernats-finances` | Postgres |
| grafana | Dashboards, logs, traces and alerts | `grafana` | — |
| grocery-ops | App from [Bemesko/grocery-ops](https://github.com/Bemesko/grocery-ops) | `grocery-ops` | Postgres |
| hello-world | Test page: proves that the GitOps path and the secrets work | `hello` | — |
| home-assistant | Home automation, and the bridge to the Alexa shopping list | `casa` | NAS: `home_assistant`; Postgres |
| immich | Photos and videos | `fotos` | NAS: `photos` (read-only), `data`; Postgres |
| keepass | Password database, in the browser | `keepass`, also at home | NAS: `keepass` |
| natsidian | Notes (Obsidian), the second vault | `natsidian`, also at home | NAS: `natsidian` |
| nextcloud | Files, calendar and contacts | `nextcloud`, also at home | NAS: `nextcloud`, `photos` (read-only); Postgres |
| notes-demo | App from [Bemesko/notes-demo](https://github.com/Bemesko/notes-demo) | `notes-demo` | Postgres |
| obsidian | Notes (Obsidian), the first vault | `borbsidian`, also at home | NAS: `obsidian` |
| opencost | Cost of each app and namespace | `opencost` | — |
<!-- /generated -->

The versions are in [`kubernetes/apps/values.yaml`](kubernetes/apps/values.yaml).

## Commands

<!-- generated:commands -->
| Command | What it does |
| --- | --- |
| `make help` | List the targets |
| `make deps` | Install the control machine tools (pinned versions; runtime tools only on aarch64) |
| `make docs` | Write again the parts of the documentation that come from the code |
| `make lint` | All pre-commit hooks on all files |
| `make test-changed` | pre-commit only on the files this branch changed (quick check before pushing) |
| `make test-unit` | helm lint + helm unittest of the app-of-apps, platform and restore charts |
| `make test-render` | Render the repo manifests and upstream charts, validate them (kubeconform/kube-linter, architecture rules) and check chart images |
| `make test` | Everything that runs without a cluster |
| `make plan` | Dry run (--check --diff) against the laptop |
| `make apply` | Apply to the laptop (runs lint first when pre-commit is installed) |
| `make idempotency` | Re-apply and fail if anything changes |
| `make kernel-upgrade` | Upgrade the kernel of the laptop and the cloud nodes, reboot what waits for it and validate the cluster ([ADR 010](docs/adr/010-notebook-os-updates.md)) |
| `make restore` | Restore APP's database into &lt;APP>-restore and keep it (TARGET_TIME=... for a point in time) |
| `make restore-drill` | Rehearse a point-in-time restore of APP: verify, report RPO/RTO, clean up (writes marker rows) |
| `make restore-clean` | Delete the database restored from APP |
| `make move-app` | Stop APP, prove its backup and let go of it, ready to merge pull request PR (moves it to the catalog) |
| `make move-app-finish` | After the merge: check APP's data in the new database, back it up, put the old one to sleep |
| `make move-app-undo` | Instead of the merge: start APP again on the old database |
| `make sso` | Make the clients of the sign-in for every app (ARGS="--owner &lt;vault>=&lt;e-mail>" the first time, --rotate for new ones) |
| `make app-secrets` | Make the secrets of APP, from its catalog file (ARGS=--commit commits them) |
| `make nextcloud-secrets` | Set the names Nextcloud answers for and the key of its backups (LAN_DOMAIN=&lt;name>.duckdns.org) |
| `make network-check` | Check that the laptop uses the cable and that the node has its tailnet address (read-only) |
| `make cloud-remove` | Take the cloud node NODE out of the cluster and remove its agent (asks for confirmation) |
| `make kubeconfig` | Update ~/.kube/notebook.yaml |
| `make control-access` | Authorize the control node's SSH keys on the hosts (add only; issue #32) |
| `make control-node` | Configure the control node (Raspberry Pi; base, Tailscale, keys, toolchain; issue #32) |
| `make reset` | Remove k3s from the laptop (asks for confirmation) |
| `make tofu-plan` | OpenTofu: show what changes on the Hetzner Storage Box |
| `make tofu-apply` | OpenTofu: apply to the Storage Box (bills the Hetzner account; asks for confirmation) |
| `make backup-secret` | Fill in the restic repository and known_hosts from the OpenTofu state |
| `make github-plan` | OpenTofu: show what changes in the GitHub rulesets (read-only) |
| `make github-apply` | OpenTofu: apply the GitHub rulesets (changes who can push to main; asks for confirmation) |
| `make oracle-plan` | OpenTofu: show what changes on the Oracle Cloud node (read-only) |
| `make oracle-apply` | OpenTofu: create/update the Oracle Cloud node (Always Free; asks for confirmation) |
<!-- /generated -->

## Checks

<!-- generated:checks -->
A pull request needs `ci-ok`, which waits for `changes`, `lint`, `render`, `checksums`, `fixes-release`, `e2e`, `pipelines`. The job `lint` runs the hooks of pre-commit:

| Hook | What it checks |
| --- | --- |
| `gitleaks` | gitleaks on every versioned file (secrets and personal data) |
| `no-local-inventory` | real inventory (hostname/user) must not be committed |
| `no-kubeconfig` | kubeconfig must not be committed |
| `sops-encrypted` | *.sops.yaml files are encrypted |
| `ansible-lint` | ansible-lint (profile production) |
| `vendor-dashboards-check` | Grafana dashboards match the lock (sha256, uids, size) |
| `alert-rules-check` | Grafana alert rules (unique uid, severity, datasource) |
| `slo-rules-check` | SLO recording rules match the specs (Sloth) |
| `slo-rules-test` | SLO recording rules (promtool check + unit tests) |
| `key-results-check` | recording rules of the key results match key-results.yaml ([ADR 042](docs/adr/042-key-results.md)) |
| `key-results-test` | recording rules of the key results (what is a stall, what is protected, [ADR 042](docs/adr/042-key-results.md)) |
| `catalog-update-test` | catalog-update.sh (new app, bump, refusals) |
| `homelab-ops-test` | homelab-ops (what runs as root for the claude user, [ADR 040](docs/adr/040-claude-operates-the-homelab.md)) |
| `pending-updates-test` | homelab-pending-updates (since when a kernel or a reboot waits, [ADR 010](docs/adr/010-notebook-os-updates.md)) |
| `homelab-health-test` | homelab-health.py (what the laptop session reads every day, [ADR 040](docs/adr/040-claude-operates-the-homelab.md)) |
| `claude-session-cleanup-test` | cleanup of the waiting Claude Code sessions ([ADR 026](docs/adr/026-claude-code-remote-control.md)) |
| `delivery-test` | telemetry of the releases (what counts as a release and as a failure, [ADR 041](docs/adr/041-delivery-telemetry.md)) |
| `ansible-journal-test` | a failed run in the journal of the control node is one the alert finds |
| `log-levels-test` | levels and filters of the logs in the otel-gateway, in the real collector |
| `generated-docs` | documentation that comes from the code is up to date (make docs) |
| `generated-docs-test` | generate-docs.py (what it refuses) |
| `architecture-tests` | architecture tests (rules of the repository, [ADR 037](docs/adr/037-architecture-tests.md)) |
| `tofu-validate` | tofu fmt + validate (infra/) |
| `helm-lint` | helm lint --strict (charts app-of-apps, platform and restore) |
| `helm-unittest` | helm unittest (charts app-of-apps, platform and restore) |
| `validate-manifests` | kubeconform + kube-linter on the repo manifests |

Hooks from other projects: `trailing-whitespace`, `end-of-file-fixer`, `mixed-line-ending`, `check-merge-conflict`, `check-executables-have-shebangs`, `check-yaml`, `check-json`, `detect-private-key`, `yamllint`, `shellcheck`, `shfmt`, `actionlint`, `renovate-config-validator`.
<!-- /generated -->

## Layout

<!-- generated:layout -->
| Directory | What is in it |
| --- | --- |
| [`.claude`](.claude) | skills of the Claude session on the laptop |
| [`.github`](.github) | workflows and their local actions |
| [`ansible`](ansible) | playbooks and roles that configure the machines |
| [`docs/adr`](docs/adr) | the decisions and their reasons |
| [`docs/post-mortem`](docs/post-mortem) | incidents and what they taught |
| [`docs/runbooks`](docs/runbooks) | what to do when the tools are down, and moves not finished yet |
| [`hosts`](hosts) | files applied by hand on the NAS |
| [`infra/cloud-init`](infra/cloud-init) | first boot of the cloud workers |
| [`infra/github`](infra/github) | branch rules (OpenTofu) |
| [`infra/hetzner`](infra/hetzner) | off-site backup box (OpenTofu) |
| [`infra/oracle`](infra/oracle) | cloud worker (OpenTofu) |
| [`infra/tailscale`](infra/tailscale) | what the policy of the tailnet needs, applied by hand |
| [`kubernetes/apps`](kubernetes/apps) | what ArgoCD installs (app-of-apps chart), with the chart versions and the app catalog |
| [`kubernetes/bootstrap`](kubernetes/bootstrap) | the first ArgoCD Application |
| [`kubernetes/platform`](kubernetes/platform) | what an app from another repo gets: database, address, sign-in, telemetry |
| [`kubernetes/values`](kubernetes/values) | settings of the upstream charts |
| [`kubernetes/workloads`](kubernetes/workloads) | our own manifests (kustomize) |
| [`pipelines`](pipelines) | CI pieces that the app repositories use by reference |
| [`renovate`](renovate) | update rules shared with the app repositories |
| [`scripts`](scripts) | generators, checks and secret tools |
| [`tests`](tests) | the rules of the repository as tests, and unit tests of the scripts |
<!-- /generated -->
