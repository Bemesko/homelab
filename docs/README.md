# Documentation

## Decisions

Why things are the way they are, one record (ADR) per decision. The first of each topic is the closest to how things work today.

<!-- generated:decisions -->
**Cluster and GitOps**

- **[001](adr/001-k3s-ansible-argocd.md) k3s + Ansible + ArgoCD on the laptop**
- [029](adr/029-cloud-worker-nodes-free-tier.md) Cloud worker node on the Oracle Cloud Always Free tier
- [032](adr/032-reloader.md) Reloader: restart on a changed Secret

**Secrets and sign-in**

- **[004](adr/004-ksops.md) App secrets with KSOPS in ArgoCD**
- [002](adr/002-sops-age-secrets.md) Secrets with SOPS + age, decrypted by Ansible
- [031](adr/031-sso-tsidp.md) SSO with tsidp: one list of people, the tailnet
- [034](adr/034-keepassxc-in-the-browser.md) KeePassXC in the browser, on the tailnet and the home network

**Control node, access and hosts**

- **[016](adr/016-control-node-raspberry-pi.md) Control node on a Raspberry Pi**
- [003](adr/003-remote-control-node.md) Remote control machine (WSL) over SSH through the tailnet
- [010](adr/010-notebook-os-updates.md) Laptop OS updates under control
- [038](adr/038-second-way-in-and-nas.md) Ansible may change the way in, with a second one open, and the NAS outside openmediavault
- [039](adr/039-size-limits-on-disk.md) What keeps writing to a disk has a size limit

**Network and power**

- **[017](adr/017-notebook-wired-network.md) Wired-first network for the cluster laptop**
- [012](adr/012-power-management.md) Power for the laptop servers (lid, battery, RTC)
- [018](adr/018-wake-on-lan-from-control-node.md) Wake-on-LAN from the control node after a power cut

**Storage and backups**

- **[014](adr/014-postgres-backups-barman-rustfs.md) Postgres backups with the CNPG Barman Cloud plugin and RustFS**
- [005](adr/005-immich-nas-nfs.md) Immich with the NAS photos over NFS
- [011](adr/011-syncthing-nas-ansible.md) NAS Syncthing managed by Ansible
- [019](adr/019-offsite-backup-hetzner-restic.md) NAS off-site backup: restic in the cluster to a Hetzner Storage Box
- [025](adr/025-storage-aware-readiness.md) Readiness that reflects the NAS storage
- [035](adr/035-scheduled-restore-drill.md) A weekly restore drill, scheduled on the control node
- [036](adr/036-critical-files-on-the-notebook.md) Critical files on the notebook, with hourly backups (proposed)

**Household services**

- **[030](adr/030-nextcloud.md) Nextcloud: files from the NAS in a browser and apps**
- [006](adr/006-obsidian-nas-nfs.md) Obsidian in the browser with the NAS vault over NFS
- [009](adr/009-home-assistant.md) Home Assistant in the cluster, bridge for the Alexa shopping list
- [022](adr/022-second-obsidian-instance.md) A second Obsidian instance for another person's vault
- [027](adr/027-obsidian-lan-access.md) Obsidian on the home network: DuckDNS certificate, with an IP fallback

**Observability**

- **[024](adr/024-slo-based-alerting.md) Alerting on SLOs**
- [008](adr/008-observability-otel-lgtm.md) Observability: OpenTelemetry Collector + a lean LGTM stack
- [013](adr/013-kubernetes-metrics-prometheus-semantics.md) Kubernetes metrics in the Prometheus format (and OpenCost)
- [023](adr/023-dead-mans-switch.md) Dead-man's switch evaluated off the laptop

**Apps from other repos**

- **[033](adr/033-app-platform-contract.md) The platform contract for apps from other repos**
- [007](adr/007-external-apps.md) Apps from other repos

**CI, versions and rules**

- **[015](adr/015-ci-flow-and-required-checks.md) CI flow: what gates a PR, what runs at night, what is required**
- [020](adr/020-github-rules-as-code.md) GitHub branch rules as code (OpenTofu)
- [021](adr/021-dependency-updates-renovate.md) Version updates with self-hosted Renovate
- [037](adr/037-architecture-tests.md) Rules are tests, not prose

**Claude Code**

- **[040](adr/040-claude-operates-the-homelab.md) The Claude session on the laptop investigates and adjusts the homelab**
- [026](adr/026-claude-code-remote-control.md) Claude Code in Remote Control mode on the laptop

**Documentation**

- **[028](adr/028-docs-on-portfolio-site.md) ADRs and post mortems published on the portfolio site**
<!-- /generated -->

## Runbooks

<!-- generated:runbooks -->
- [App secrets (KSOPS)](runbooks/app-secrets.md)
- [Claude Code on the laptop (Remote Control)](runbooks/claude-code.md)
- [Cloud worker nodes (free tiers)](runbooks/cloud-nodes.md)
- [Control node (Raspberry Pi)](runbooks/control-node.md)
- [Apps from other repos](runbooks/external-apps.md)
- [First setup](runbooks/first-setup.md)
- [Branch rules (GitHub)](runbooks/github-rules.md)
- [Home Assistant (bridge for the Alexa shopping list)](runbooks/home-assistant.md)
- [Immich (photos from the NAS)](runbooks/immich.md)
- [KeePassXC in the browser (the database on the NAS)](runbooks/keepass.md)
- [Move an app with data to the catalog](runbooks/move-app-to-catalog.md)
- [Move the data of a program to its fixed disk](runbooks/move-to-fixed-disk.md)
- [Nextcloud (files from the NAS)](runbooks/nextcloud.md)
- [Notebook network (wired first)](runbooks/notebook-network.md)
- [Observability (OpenTelemetry + Grafana)](runbooks/observability.md)
- [Obsidian in the browser (vaults on the NAS)](runbooks/obsidian.md)
- [NAS off-site backup (restic → Hetzner Storage Box)](runbooks/offsite-backup.md)
- [Postgres backups](runbooks/postgres-backups.md)
- [Restore a Postgres database from its backups](runbooks/restore-postgres.md)
- [Single sign-on (tsidp)](runbooks/single-sign-on.md)
- [Syncthing on the NAS](runbooks/syncthing.md)
- [Troubleshooting](runbooks/troubleshooting.md)
- [Wake-on-LAN (hosts back after a power cut)](runbooks/wake-on-lan.md)
<!-- /generated -->

## Post mortems

<!-- generated:post-mortems -->
- [3 out of 4 Postgres databases went for ~33 hours without a new daily backup](post-mortem/2026-11-29-postgres-backups.md)
<!-- /generated -->

## What Ansible does on each machine

<!-- generated:plays -->
**Bootstrap the k3s cluster** (`ansible/site.yaml`, on `k3s_server`)

| Role, in order | What it does | Runs when |
| --- | --- | --- |
| [`preflight`](../ansible/roles/preflight) | Checks before any change to the host | always |
| [`base`](../ansible/roles/base) | Packages, sysctl and helm on the host | always |
| [`log_limits`](../ansible/roles/log_limits) | Hard size limits of the systemd journal and of the log files ([ADR 039](adr/039-size-limits-on-disk.md)) | always |
| [`os_updates`](../ansible/roles/os_updates) | Unattended-upgrades in a fixed window, with low priority and no kernel | always |
| [`power`](../ansible/roles/power) | Laptop as a server ([ADR 012](adr/012-power-management.md)) — never suspends, and shuts down on low battery | always |
| [`host_network`](../ansible/roles/host_network) | Wired-first network on the cluster laptop, with a rollback ([ADR 017](adr/017-notebook-wired-network.md)) | `host_network_enabled` |
| [`tailscale_check`](../ansible/roles/tailscale_check) | Checks (read-only) that the host's Tailscale is up and exposes its name/IPs | `tailscale_enabled` |
| [`k3s`](../ansible/roles/k3s) | Installs and configures k3s (the server on the notebook, agents on the cloud nodes) | always |
| [`cluster_bootstrap`](../ansible/roles/cluster_bootstrap) | Initial secrets, ArgoCD and the root Application | always |
| [`otel_host_agent`](../ansible/roles/otel_host_agent) | OpenTelemetry Collector on the host (journald + host metrics) sending OTLP to the cluster gateway | `otel_host_agent_enabled` |
| [`fixed_disks`](../ansible/roles/fixed_disks) | Volumes of the cluster with a hard size limit, on the disk of the laptop ([ADR 039](adr/039-size-limits-on-disk.md)) | always |
| [`nas_storage`](../ansible/roles/nas_storage) | Checks the NAS NFS exports (without changing the NAS) and creates the app PVs | `nas_storage_enabled` |
| [`kubeconfig_export`](../ansible/roles/kubeconfig_export) | Copies the kubeconfig to the controller, pointing at the laptop's MagicDNS | `tailscale_enabled` |
| [`homelab_ops`](../ansible/roles/homelab_ops) | A fixed list of root operations for a user without root ([ADR 040](adr/040-claude-operates-the-homelab.md)) | `claude_code_enabled` |
| [`claude_code`](../ansible/roles/claude_code) | Claude Code in Remote Control mode, as a service of a dedicated user | `claude_code_enabled` |

**Join the cloud worker nodes to the cluster** (`ansible/site.yaml`, on `k3s_agent`)

| Role, in order | What it does | Runs when |
| --- | --- | --- |
| [`preflight`](../ansible/roles/preflight) | Checks before any change to the host | always |
| [`base`](../ansible/roles/base) | Packages, sysctl and helm on the host | always |
| [`log_limits`](../ansible/roles/log_limits) | Hard size limits of the systemd journal and of the log files ([ADR 039](adr/039-size-limits-on-disk.md)) | always |
| [`os_updates`](../ansible/roles/os_updates) | Unattended-upgrades in a fixed window, with low priority and no kernel | always |
| [`tailscale_check`](../ansible/roles/tailscale_check) | Checks (read-only) that the host's Tailscale is up and exposes its name/IPs | `tailscale_enabled` |
| [`k3s`](../ansible/roles/k3s) | Installs and configures k3s (the server on the notebook, agents on the cloud nodes) | always |
| [`otel_host_agent`](../ansible/roles/otel_host_agent) | OpenTelemetry Collector on the host (journald + host metrics) sending OTLP to the cluster gateway | `otel_host_agent_enabled` |

**NAS Syncthing, power, log limits and homelab-ops** (`ansible/site.yaml`, on `nas`)

| Role, in order | What it does | Runs when |
| --- | --- | --- |
| [`log_limits`](../ansible/roles/log_limits) | Hard size limits of the systemd journal and of the log files ([ADR 039](adr/039-size-limits-on-disk.md)) | always |
| [`power`](../ansible/roles/power) | Laptop as a server ([ADR 012](adr/012-power-management.md)) — never suspends, and shuts down on low battery | `nas_power_enabled` |
| [`nas_syncthing`](../ansible/roles/nas_syncthing) | Syncthing on the NAS (an exception to "Ansible does not change the NAS"; [ADR 011](adr/011-syncthing-nas-ansible.md)) | `nas_syncthing_enabled` |
| [`homelab_ops`](../ansible/roles/homelab_ops) | A fixed list of root operations for a user without root ([ADR 040](adr/040-claude-operates-the-homelab.md)) | `homelab_ops_public_key_file is file` |

**Configure the control node** (`ansible/control-node.yaml`, on `control_node`)

| Role, in order | What it does | Runs when |
| --- | --- | --- |
| [`control_node_base`](../ansible/roles/control_node_base) | Base system of the control node (Raspberry Pi OS trixie, updates, log2ram, no swap) | always |
| [`control_node_tailscale`](../ansible/roles/control_node_tailscale) | Tailscale on the control node (pinned arm64 binary, joins the tailnet with a tagged pre-auth key) | `tailscale_enabled` |
| [`control_node_ssh`](../ansible/roles/control_node_ssh) | Password login over SSH on the control node, only from the tailnet and the home network | always |
| [`control_node_keys`](../ansible/roles/control_node_keys) | The control node's own SSH key and age identity, and the host keys it trusts | always |
| [`control_node_toolchain`](../ansible/roles/control_node_toolchain) | The control node's checkout of this repo and its runtime tools (ansible, sops, age, helm, kubectl) | always |
| [`control_node_logging`](../ansible/roles/control_node_logging) | Local logs of the control node (persistent journal, Ansible log and its rotation) | always |
| [`control_node_restore_drill`](../ansible/roles/control_node_restore_drill) | Weekly restore drill of the database backups, from the control node ([ADR 035](adr/035-scheduled-restore-drill.md)) | always |
| [`homelab_ops`](../ansible/roles/homelab_ops) | A fixed list of root operations for a user without root ([ADR 040](adr/040-claude-operates-the-homelab.md)) | `homelab_ops_public_key_file is file` |
| [`wol_sender`](../ansible/roles/wol_sender) | Wake-on-LAN from the control node after a power cut (issue 23, [ADR 018](adr/018-wake-on-lan-from-control-node.md)) | `wol_sender_enabled` |
| [`otel_host_agent`](../ansible/roles/otel_host_agent) | OpenTelemetry Collector on the host (journald + host metrics) sending OTLP to the cluster gateway | `otel_host_agent_enabled` |

**Authorize the control node's SSH key on the managed hosts** (`ansible/control-node.yaml`, on `k3s_server:nas`)

| Role, in order | What it does | Runs when |
| --- | --- | --- |
| [`control_node_access`](../ansible/roles/control_node_access) | Adds the control node's public SSH keys to the connection user's key list (add only) | `groups['control_node'] \| default([]) \| length > 0` |
<!-- /generated -->
