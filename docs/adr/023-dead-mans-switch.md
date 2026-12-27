# 023 — Dead-man's switch evaluated off the laptop

- **Status:** accepted
- **Date:** 2026-11-28
- **Topic:** Observability
- **Extends:** [008](008-observability-otel-lgtm.md) (alerts gain a second contact point, outside the house)
- **Issue:** #101

## Context

Grafana and Prometheus run on the single node. When the laptop, its network or Grafana is down, no email goes out until it is back. Something outside has to notice the silence. Email is the only channel, and acting the same day is fine.

## Decision

1. **Grafana sends a heartbeat.** A rule that always fires (`overlays/tailscale/heartbeat.yaml`) goes to a webhook contact point through its own route, which repeats about every 5 minutes.
2. **An external service judges the silence** and sends the email: [Healthchecks.io](https://healthchecks.io), with a period of 5 minutes and a grace time of 10 minutes. Any service that takes an HTTP POST as "alive" would do.
3. **The rule queries Prometheus** and treats an error or no data as OK. If Prometheus stops answering, the alert resolves and the pings stop. Resolved notifications are off, so the resolution itself does not ping.
4. **The body is the word `heartbeat`.** Grafana's default webhook body carries its URL, which contains the tailnet name.
5. **The ping URL is a secret** (`grafana-heartbeat.sops.yaml`): anyone who has it can fake a healthy signal. It is committed as `grafana://noop`, which sends nothing, until the real URL replaces it.
6. **Only the laptop overlay has it.** CI never sends a heartbeat.

## Alternatives considered

- **A check on the Pi that sends email:** no third party, but the Pi shares the house's power (it has no UPS, [ADR 018](018-wake-on-lan-from-control-node.md)) and internet connection, so it is silent in the same outages. It also needs its own retry and recovery logic.
- **The Pi pings the external service:** it proves the laptop is reachable over the tailnet, but not that Grafana still evaluates and notifies. A dead Pi would look like a dead laptop.
- **A CronJob that pings:** it proves the cluster runs, not that alerting works.

## Consequences

- **A third party takes part.** It sees the home's public address and the ping times. If it is unavailable or closes the account, the switch is gone; the service is open source and can be hosted elsewhere, outside the house.
- **It does not prove email delivery from Grafana.** A broken Gmail app password still leaves the heartbeat healthy.
- **A tailnet-only failure does not stop the pings.** The cluster keeps running, and the alert on a silent control node covers that side.
- **A power cut shows up late** if the modem and the laptop battery hold: the pings stop when either gives out.
- **A restart or an upgrade of Grafana** pauses the pings. The grace time absorbs a short one.
- **One alert is always firing** in the Grafana UI.
- **A new URL needs a Grafana restart:** the value reaches Grafana as an environment variable. Reloader does it since [ADR 032](032-reloader.md).
- **CI cannot test it.** After a Grafana upgrade, the service is what notices a heartbeat that stopped working.
