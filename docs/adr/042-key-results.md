# 042 — Key results measured in one dashboard, with the targets in the repository

- **Status:** accepted
- **Date:** 2026-12-28
- **Topic:** Observability
- **Issue:** #273
- **Relates to:** [008](008-observability-otel-lgtm.md) (the pipeline it uses), [013](013-kubernetes-metrics-prometheus-semantics.md) (the other metrics of the kubelet), [024](024-slo-based-alerting.md) (the availability), [035](035-scheduled-restore-drill.md) (the restores), [041](041-delivery-telemetry.md) (the numbers from GitHub)
- **Enforced by:** `scripts/generate-key-results.py`, `tests/key_results/test_key_results.py`

## Context

The objectives in [PRODUCT.md](../../PRODUCT.md) say that a key result starts from a measured baseline, and most had no number anywhere. The first one, stalls of the control plane, could not be measured: nothing read the metrics of k3s.

## Decision

- **One file has the key results**, `key-results.yaml`: the baselines, the targets, the numbers measured by hand and the queries of the others. A generator turns it into recording rules, so a number by hand and a measured one look the same to the dashboard.
- **What has no number says "not measured".** It never becomes a zero.
- **A stall is one or more consecutive minutes** in which 99 in 100 requests to the API do not finish within 2 seconds, or in which k3s does not answer the collector while the laptop is on. Kubernetes itself sets 1 second for a write, but its goal is for a day and this one is for a minute: in the first hours, 5 writes a little over 1 second were enough for a stall, and no error came with them. Watches and connections stay open on purpose and are left out.
- **The stalls of 30 days are counted again from the raw series**, as the SLOs do: during a stall Prometheus may not evaluate its rules.
- **The collector adds up the resources of the API** and keeps the verbs. The histogram has one series for each resource, verb and limit, and grows with every CRD.
- **The datastore is measured in kine**, not in the client of the API server (`etcd_request_duration_seconds`), which has 18 times more series and measures one step further from the disk.
- **Nobody writes down hours.** The homelab is a hobby. The upkeep is the number of days, in 30, in which an alert sent an email: how often it asks for attention.
- **A service is in use** when something that only a person does happened in the last 7 days. It counts photos, files, notes and Home Assistant, and keeps only the time of the last use, never who or what.
- **A data set is protected** when the off-site backup worked in the last two days and a restore of it passed in the last 90. Every folder of the NAS and every database counts by itself, so what was never restored shows.

## Rejected alternatives

- **Reading the targets from the issues of the objectives:** no pull request to change one, but a table in an issue would become a format that breaks in silence.
- **A text panel in the dashboard:** nothing can compare it with the number.
- **The hours of upkeep, by hand or guessed from the pull requests:** the first is one more chore, and the second is not hours.
- **Counting the passwords:** the file of KeePass also opens in other apps, so it would show as not used while it is.

## Consequences

- **The targets are public**, like the repository.
- **The restore of a database counts by itself**, from the line that the drill leaves in Loki. The restore of files has to be written in the file, and after 90 days it no longer counts.
- **Upkeep that no alert asks for is not measured**, such as an update done by hand.
- **Home Assistant has no log of who uses it**, so an automation writes a line when a person acts in it or changes a list through Alexa (`configuration.yaml`).
- **The use depends on the format of the logs.** An update of Nextcloud or Obsidian that changes them shows as a service that nobody uses. An open tab that connects again counts as use.
- **A restart of k3s can count as a stall**, an upgrade included: for who uses the API it is one.
- **Prometheus keeps 30 days**, so the history is in git and in the issues of the objectives, where the review copies the numbers.
