# 013 — Kubernetes metrics in the Prometheus format (and OpenCost)

- **Status:** accepted
- **Date:** 2026-11-17
- **Topic:** Observability
- **Updates:** [008](008-observability-otel-lgtm.md), in the decision to use only native OTel metrics for Kubernetes

## Context

We want OpenCost to know the cost of each namespace, pod and node. It queries Prometheus with the ecosystem's names: real CPU and memory usage from cAdvisor (`container_cpu_usage_seconds_total`, `container_memory_working_set_bytes`) and the object state from kube-state-metrics (`kube_*`). ADR 008 had left both out, to keep only the OTel metrics (`kubeletstats` and `k8s_cluster`).

That choice was already expensive:
- **Patches:** seven `jq` patches (21 translations or panel removals) to adapt community dashboards.
- **Own dashboards:** `cluster.json` was written by hand, because no community dashboard uses the `k8s_*` names.
- **Alerts:** the Kubernetes rules were rewritten for OTel names that still change between collector versions (`*_cpu_utilization_ratio` became `*_cpu_usage`).
- **Tooling:** everything that assumes the Prometheus format (OpenCost, mixin dashboards and alerts) does not work without translation.

## Decision

**The transport from 008 does not change; the semantics of the Kubernetes metrics do.** Everything still goes over OTLP (`otel-agent` → `otel-gateway` → Prometheus), and the backends still do not scrape. What the `otel-agent` now scrapes:
- **kube-state-metrics** (job `kube-state-metrics`): a subchart of the Prometheus chart, with the image by digest. Only the collectors that OpenCost, the dashboards and the alerts use, with `kube_pod_labels`/`kube_namespace_labels` allowed, because OpenCost aggregates cost by label.
- **cAdvisor** (job `kubernetes-nodes-cadvisor`): the node's own kubelet `/metrics/cadvisor`, with the ServiceAccount token (RBAC rule `nodes/metrics`) and a series allowlist.
- **OpenCost** (job `opencost`): with `honor_labels: true`, because its metrics carry their own `instance` and `namespace`.
- The three jobs carry `cluster=homelab`, like the agent's other jobs; it is the label the community dashboards filter on.

**`kubeletstats` (the agent's `kubeletMetrics` preset) and `k8s_cluster` (the gateway's `clusterMetrics` preset) go away.** Neither can coexist with cAdvisor: `kubeletstats` emits `container_memory_working_set_bytes` with `k8s_*` labels, under the same name as cAdvisor, and would duplicate the series. Hosts and the NAS keep `hostmetrics`, without node-exporter.

**OpenCost** (chart 2.5.34, app 1.121.4, images with the chart's own digests):
- **Placement:** namespace `opencost`, sync-wave 3, reading `prometheus-server.observability.svc`.
- **UI:** on the tailnet as `opencost`, no login (only whoever is already on the tailnet), and not exposed in CI.
- **Prices:** `customPricing` on. Without it the exporter only emits the PV cost and no `node_*_hourly_cost` (the log shows `No pricing found for key=default`); CI caught that on the first push. Until 2026-12-27 they were the OpenCost defaults (a cloud reference in USD); since then they are the real cost of the homelab in BRL, below. **Disk costs 0** (2026-12-27): OpenCost charges a volume's declared size, which reserves nothing on NFS, and the same NAS export mounted by several volumes is charged once per volume. That was about half of the total and hid the CPU and memory of the apps. Disk space is followed in the disk metrics, not in cost.
- **`emitKsmV1MetricsOnly`:** emits only the v1 metrics that kube-state-metrics 2 does not have. It only works with `emitKsmV1Metrics: false`; until 2026-12-27 that was `true`, so OpenCost exported its own `kube_*` too and sums counted them twice. The node, namespace and pod label series it still repeats are dropped in its scrape job.

**Migrating the consumers:**
- **Alerts:** the 8 in `kubernetes.yaml`, the restarts one and the `pipeline-dead` sentinel go back to the kubernetes-mixin expressions, keeping their `uid`s. The `info` alert `kube-state-metrics-missing` is added.
- **Dashboards:** `pods` (20944) and our own `cluster.json` go away, and dotdc's *Namespaces* (15758) and *Pods* (15760) come in, plus *OpenCost / Overview* (22208). The `cnpg` and `argocd` patches lose their `kube_*` translations, and the Immich dashboard now uses cAdvisor.
- **dotdc's *Global* dashboard (15757), left out:** its node panels depend on node-exporter, which we do not install. The `host` dashboard remains the node view.

## The price of CPU and RAM (2026-12-27)

The homelab costs about **R$ 75 a month**, and the one node of the cluster carries all of it, the NAS and the control node included:

| Part | R$ a month | Inputs |
|---|---|---|
| Depreciation | 50 | Replacement of each function: k3s server R$ 1500 and control node R$ 690 over 8 years, NAS R$ 400 and SSDs R$ 700 and R$ 500 over 5 years |
| Energy | 25 | R$ 0.92 per kWh; 14 W for the k3s laptop (11.8 W measured on battery plus the adapter), 20 W for the NAS and 3 W for the control node (both estimates) |
| Off-site backup | 0 | Not active yet |

With 4 CPUs, 18.906 GiB and one core worth 7.46 GiB (the proportion of the previous prices): RAM per GiB-hour = 75 / (730 × (18.906 + 7.46 × 4)) = 0.002108, and CPU per core-hour = 7.46 × that = 0.01572. A cloud node would be priced the same, although it is free.

## Consequences

- **History:** the old `k8s_*` series stay for up to 30 days, but no panel queries them. The new dashboards and alerts start without history.
- **Series:** cAdvisor and kube-state-metrics grow the Prometheus head (15.9k series before). Check `prometheus_tsdb_head_series` after the deploy and tighten the allowlist if it goes above ~40k.
- **Stable names:** `kube_*` and `container_*` are the ecosystem standard and no longer change with each collector version. The cost of dashboard patches drops.
- **PVCs:** `kubelet_volume_stats_*` is still missing (`local-path` does not report it), so the volume panels stay removed.
- **UI without login:** any device on the tailnet can see the costs. That is the same access level as Grafana, which has an admin login; consider an authenticating proxy if more people join the tailnet.
- **Resources:** OpenCost (exporter and UI) requests 30m of CPU and 160Mi of memory; kube-state-metrics, 10m and 64Mi.
