# Observability (OpenTelemetry + Grafana)

Logs, metrics and traces from the cluster, the laptop and the NAS arrive over OTLP at the `otel-gateway` and go on to Prometheus, Loki and Tempo, all in the `observability` namespace. See [ADR 008](../adr/008-observability-otel-lgtm.md). Kubernetes metrics follow the Prometheus format (kube-state-metrics and cAdvisor, scraped by the `otel-agent`), which feeds OpenCost: see [ADR 013](../adr/013-kubernetes-metrics-prometheus-semantics.md).

- **Access:** `https://grafana.<your-tailnet>`. The admin user and password are in SOPS:
  ```bash
  sops -d --extract '["stringData"]["admin-password"]' kubernetes/workloads/observability/overlays/tailscale/grafana-admin.sops.yaml
  ```
- **Email alerts (Gmail):** create an [app password](https://myaccount.google.com/apppasswords) and fill in `GF_SMTP_USER`, `GF_SMTP_PASSWORD`, `GF_SMTP_FROM_ADDRESS` and `ALERT_EMAIL_TO`. Also set `GF_SMTP_ENABLED` to `"true"`:
  ```bash
  sops edit kubernetes/workloads/observability/overlays/tailscale/grafana-smtp.sops.yaml
  ```
  Push. Then, under *Alerting → Contact points → email*, use *Test* to confirm. The rules live in `kubernetes/workloads/observability/base/alerts/`.
- **Dead-man's switch ([ADR 023](../adr/023-dead-mans-switch.md)):** Grafana pings an external service every 5 minutes, and the service emails when the pings stop. To turn it on:
  1. In [Healthchecks.io](https://healthchecks.io), create a check with a period of 5 minutes and a grace time of 10 minutes, with your email as its notification. Copy its ping URL.
  2. On the control node, in a branch, put the URL in `HEARTBEAT_URL` and open a PR. Never leave the value empty (`grafana://noop` turns the switch off): Grafana would not start.
     ```bash
     sops edit kubernetes/workloads/observability/overlays/tailscale/grafana-heartbeat.sops.yaml
     ```
  3. After ArgoCD syncs the merge, Grafana restarts by itself (Reloader, [ADR 032](../adr/032-reloader.md)) and reads the new value. The check turns green within a few minutes.

  **When the email arrives**, the cluster can no longer warn you: check that the house has power and internet, then that the laptop answers on the LAN, then Grafana and Prometheus (`kubectl -n observability get pods`). The alert *Heartbeat (always firing)* is expected to be firing.
- **Laptop (journald and host metrics):** the `otel_host_agent` role installs `otelcol-contrib` as a service. Enable it in `local.yaml`, as a host var, with `otel_host_agent_enabled: true` and `otel_host_agent_endpoint: otel:4317`, and run `make apply`.
- **NAS (through the OMV UI, once):**
  1. Install omv-extras and the `openmediavault-compose` plugin. Under *Services → Compose → Settings*, point *Compose Files* and the *Docker storage* to folders on the SSD, **not** on the system USB stick.
  2. Under *Services → Compose → Files*, create the `otel-collector` stack by pasting the contents of [`hosts/nas/otel-collector/compose.yaml`](../../hosts/nas/otel-collector/compose.yaml) (the config is embedded) and click *Up*. If the NAS does not use the tailnet's MagicDNS, set `OTEL_GATEWAY=otel.<your-tailnet>:4317` in the stack's `.env`. For the capacity alerts (`base/alerts/nas.yaml`), also set `NAS_PRIMARY_MOUNT` (data disk) and `NAS_REPLICA_MOUNT` (backup replica disk) in the `.env`, with the mount path from *Storage → File Systems* (e.g. `/srv/dev-disk-by-uuid-...`). The same stack runs `smartctl-exporter` (disk SMART) and reads `/var/log/rsync.log` from the OMV Rsync jobs: the replica history stays 30 days in Loki (`service_name="nas-rsync"`) and shows up in the *Hosts → NAS - Replication and disks* dashboard. The alert "replica without a successful run in 26h" fires until the first job runs after the deploy.
  3. Under *Diagnostics → System Logs → Remote* (the name varies with the OMV version), send syslog to `127.0.0.1`, port `5140`, TCP.
  4. The NAS shows up in Grafana with `job="nas-host"` (metrics) and `service_name="nas-host"` (logs). After that, the OMV graphs (*System → Monitoring*) can be turned off: collectd/rrd would only write to the USB stick for nothing.
- **Costs (OpenCost):** `https://opencost.<your-tailnet>` shows the cost per namespace, pod and node, and the Grafana dashboard *Costs → OpenCost / Overview* uses the same metrics. The UI has no login: only devices on the tailnet can reach it. Prices come from OpenCost's `default.json` (GCP us-central1 reference, in USD): what matters is the proportion between apps, not the absolute amount.
- **SLOs and what sends email** ([ADR 024](../adr/024-slo-based-alerting.md)): email comes from the error budget of the journeys (photos, notes, files, Home Assistant, secrets, sign-in, own apps, data protection, observability) burning, plus a few hardware and "someone has to act" alerts; the other rules are `info`. The *Observability → SLOs* dashboard shows the budget left per journey and where the platform spends it.
  - Specs in `kubernetes/workloads/observability/base/slos/specs/`; after editing one run `scripts/generate-slos.sh` (the rules in `slos/rules/` are generated). `scripts/test-slos.sh` runs the promtool tests. A new journey needs no new alert rule.
  - The probes run on the control node: copy `otel_host_agent_http_probes` and `otel_host_agent_tcp_probes` from `inventory.example.yaml` to the Pi's `ansible/inventory/local.yaml`, then `make control-node`. Keep the probe names.
- **Community dashboards and alerts:** Grafana comes with ready-made folders: *Overview* (the wallboard below), *Hosts* (laptop and NAS), *Kubernetes* (namespaces and pods), *Costs* (OpenCost), *Apps* (ArgoCD, CloudNativePG and Immich), *Observability* (OTel collectors, Loki, Tempo and Prometheus), *Network* (CoreDNS) and *Logs*. They are versioned in `kubernetes/workloads/observability/base/dashboards/`, with version and sha256 in `dashboards.lock`; the community ones are adjusted to our metrics by jq patches. The alert rules (`base/alerts/`) derive from community rules, with `severity` `critical`, `warning` or `info`.
  ```bash
  scripts/vendor-dashboards.sh --check        # offline: what is versioned matches the lock
  scripts/vendor-dashboards.sh --update       # bump a dashboard version (edit the lock first)
  scripts/check-dashboard-metrics.py kubernetes/workloads/observability/base/dashboards --prometheus http://localhost:9090
  ```
  The last command (run it with `kubectl port-forward` to Prometheus) lists the metrics used by the dashboards that Prometheus does not have. Run it after every collector upgrade too: OTel names change between versions.
- **Retention:** metrics for 30 days (or 6 GB), logs for 14 days and traces for 7 days, all on the laptop disk. Loki (6 GB) and Tempo (5 GB) are on disks of a fixed size ([ADR 039](../adr/039-size-limits-on-disk.md)).
- **Instrumenting an app:** send OTLP to `otel-agent.observability.svc:4317` (gRPC) or `:4318` (HTTP).

## Wallboard (always-on screen)

*Overview → Homelab wallboard* is a single pane of glass for a 1920x1080 screen: overall status, journeys and error budgets, firing alerts, hosts, cluster, backups, and aggregated logs and traces. It lives in `kubernetes/workloads/observability/base/dashboards/Overview/wallboard.json`.

- **Open it:** on a device on the tailnet, with the browser in full screen, `https://grafana.<your-tailnet>/d/homelab-wallboard?kiosk&refresh=1m`. Anonymous access is off: log in once with a user that only has the Viewer role (create it in *Administration → Users*), not with the admin. Grafana ends sessions after a while, so expect to log in again from time to time.
- **Reading it:** colour appears only on problems. *Data missing* means the metrics, the SLOs or the alert states are not arriving, so do not trust the rest of the screen.
- **Alert states:** the status and the counts read `GRAFANA_ALERTS`, which Grafana writes to Prometheus (`unified_alerting.state_history` in `kubernetes/values/grafana.yaml`). The always-firing heartbeat rule doubles as the sign that this works.
- **Limit:** Grafana runs on the laptop, so the screen cannot report that the laptop is down. That is the dead-man's switch above.
