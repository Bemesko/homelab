# Documentation

What the homelab is and how to run it is in the [README](../README.md); where it is going is in [PRODUCT.md](../PRODUCT.md).

## Runbooks

How to do something, step by step.

**Base**

- [First setup](runbooks/first-setup.md)
- [Control node (Raspberry Pi)](runbooks/control-node.md)
- [Notebook network (wired first)](runbooks/notebook-network.md)
- [Wake-on-LAN (hosts back after a power cut)](runbooks/wake-on-lan.md)
- [Cloud worker nodes (free tiers)](runbooks/cloud-nodes.md)
- [Claude Code on the laptop (Remote Control)](runbooks/claude-code.md)
- [Branch rules (GitHub)](runbooks/github-rules.md)
- [Troubleshooting](runbooks/troubleshooting.md)

**Services**

- [Immich (photos from the NAS)](runbooks/immich.md)
- [Obsidian in the browser (vaults on the NAS)](runbooks/obsidian.md)
- [Syncthing on the NAS](runbooks/syncthing.md)
- [KeePassXC in the browser (the database on the NAS)](runbooks/keepass.md)
- [Nextcloud (files from the NAS)](runbooks/nextcloud.md)
- [Home Assistant (bridge for the Alexa shopping list)](runbooks/home-assistant.md)
- [Observability (OpenTelemetry + Grafana)](runbooks/observability.md)
- [Single sign-on (tsidp)](runbooks/single-sign-on.md)

**Data**

- [Postgres backups](runbooks/postgres-backups.md)
- [Restore a Postgres database from its backups](runbooks/restore-postgres.md)
- [NAS off-site backup (restic → Hetzner Storage Box)](runbooks/offsite-backup.md)
- [Move the data of a program to its fixed disk](runbooks/move-to-fixed-disk.md)

**Apps**

- [Apps from other repos](runbooks/external-apps.md)
- [App secrets (KSOPS)](runbooks/app-secrets.md)
- [Move an app with data to the catalog](runbooks/move-app-to-catalog.md)

## Decisions

Why things are the way they are: one record (ADR) per decision. **Start with the first one of each topic**: it is the closest to how things work today, and its header says what changed it or what it changed.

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
- [038](adr/038-second-way-in-and-nas.md) Ansible may change the way in, with a second one open, and the NAS outside openmediavault
- [010](adr/010-notebook-os-updates.md) Laptop OS updates under control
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
- [036](adr/036-critical-files-on-the-notebook.md) Critical files on the notebook, with hourly backups (proposed, not built)

**Household services**

- **[030](adr/030-nextcloud.md) Nextcloud: files from the NAS in a browser and apps**
- [006](adr/006-obsidian-nas-nfs.md) Obsidian in the browser with the NAS vault over NFS
- [022](adr/022-second-obsidian-instance.md) A second Obsidian instance for another person's vault
- [027](adr/027-obsidian-lan-access.md) Obsidian on the home network: DuckDNS certificate, with an IP fallback
- [009](adr/009-home-assistant.md) Home Assistant in the cluster, bridge for the Alexa shopping list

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

## Post mortems

What broke and what it taught.

- [2026-11-29: 3 out of 4 Postgres databases went for ~33 hours without a new daily backup](post-mortem/2026-11-29-postgres-backups.md)
