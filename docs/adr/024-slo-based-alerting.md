# 024 — Alerting on SLOs

- **Status:** accepted
- **Date:** 2026-11-28
- **Amends:** [008](008-observability-otel-lgtm.md) (Prometheus now evaluates recording rules)

## Context

About 60 alert rules watched causes (disk, CPU, restarts, replica mismatch, collector queues). One incident on the single node fired many of them, and most needed no immediate action. Nothing said whether the services themselves worked, or where resilience work would pay off.

## Decision

### Symptoms page, causes explain

- **Journey SLOs send email.** A journey is something with a user and an expectation, not a component.
- **Platform SLOs are a report.** The laptop, the NAS and the network show up in the *SLOs* dashboard and never alert: on a single node they would repeat what the journeys already say. They rank where the error budget goes.
- **Cause alerts are `info`** (UI only). Email stays for: the watchdogs of the SLOs (`pipeline-dead`, `control-node-silent`), hardware and capacity that warn before any budget is spent (SMART, SSD wear, disks full or filling), the observability stack breaking in ways no SLO measures (`loki-panic`, `prometheus-tsdb-failing`), and what needs a person and no SLO sees (battery, Wake-on-LAN, NAS Rsync, replica disk missing, off-site backup failed, Ansible run failed).

### Catalog (30-day window)

| Journey (`sloth_service` / `sloth_slo`) | A failure is | Objective |
|---|---|---|
| `photos` / `availability` | Immich or the NAS NFS port not answering | 99% |
| `notes` / `availability` | either Obsidian instance (`borbsidian`, `natsidian`: the tailnet sign-in proxy or the pod) or the NAS NFS port not answering | 99% |
| `grocery-ops`, `bernats-finances` / `availability` | the app not answering | 99% |
| `observability` / `grafana-availability` | Grafana not answering | 99% |
| `observability` / `metrics-freshness` | a minute without cluster state metrics | 99% |
| `data-protection` / `backup-freshness` | a minute with a CNPG base backup older than 26h, failing WAL archiving, or the restic CronJob without a success in 26h | 99.5% |

Platform (`laptop-lan`, `laptop-tailnet`, `nas-nfs`): 99% as a placeholder, to be revisited after a few weeks of data.

### Burn-rate alerts

| Alert | Condition | Severity |
|---|---|---|
| `slo-fast-burn` | 14.4x over 1h and 5m, or 6x over 6h and 30m | critical |
| `slo-slow-burn` | 1x over 3d and 6h | warning |

Two Grafana rules (`base/alerts/slo.yaml`) cover every journey. Email is enough: acting the same day is fine, so there is no push channel.

### Sloth as a generator

`scripts/generate-slos.sh` turns `base/slos/specs/*.yaml` into recording rules, versioned next to them; Prometheus mounts them from a ConfigMap. Sloth's alerts are off (no Alertmanager). Pyrra needs more pods or the prometheus-operator, Grafana SLO exists only in Grafana Cloud, and writing the multi-window rules by hand repeats what Sloth does.

### Probes on the control node

No app exposes request metrics (the Tailscale Ingress emits none), so availability comes from synthetic probes in the Pi's collector (`http_check` and `tcp_check`), over the same tailnet path a person uses. They also see the whole laptop down. Targets live in the private inventory.

The probes are **counters** (`probe_checks_total`, `probe_failures_total`). While the cluster is unreachable nothing arrives, and Prometheus would reject samples that old; a counter carries the failures to the first sample after the recovery. For the same reason Sloth's optimized long windows are off: they average the 5m recording rule, which has no samples for the time Prometheus was down.

## Consequences

- **A laptop outage is charged after the fact.** Grafana runs on the laptop, so nothing alerts during it (as before). Once back, the long windows see the failures; the short ones do not, so there is no alarm about something already over. The outage itself is reported by the dead-man's switch of [ADR 023](023-dead-mans-switch.md).
- **If the Pi is down, the probe SLOs have no data** and their alerts stay quiet; `control-node-silent` covers it.
- **A power cut that also restarts the Pi loses its counters**, so that outage is not charged.
- **A probe only proves what its URL touches, and changes with what its URL answers.** The Obsidian vaults sit behind an SSO proxy ([ADR 031](031-sso-tsidp.md)): `/oauth2/auth` (401) proves the Ingress and the proxy, and the `obsidian-pod`/`natsidian-pod` probes reach the pod through the NodePort of the home network path. Changing what a probed URL answers (a proxy, a login, a redirect) needs its probe updated first.
- NAS-backed journeys add the NFS port, and the Obsidian pods are only ready while their vault answers ([ADR 025](025-storage-aware-readiness.md)). Immich (`/api/server/config`) and our own apps (`/api/categorias`) are probed on public read-only routes that query the database, because `ping` and `/healthz` answer without it (rightly so for Kubernetes probes). A release that renames a route makes its probe fail, and a failure that only affects writes goes unseen.
- **Logs have no SLO.** Only a Loki panic sends email (some email alerts read from Loki); its other problems show in the UI.
- **The control node must be updated** (`make control-node`) with the probe lists in `local.yaml`; until then the probe SLOs are empty.
