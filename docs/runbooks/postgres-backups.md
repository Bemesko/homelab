# Postgres backups

Every Postgres (Immich, Home Assistant, Nextcloud and the external apps) is backed up by CloudNativePG through the Barman Cloud plugin to RustFS, whose data lives on the NAS (`cnpg-backups`, inside the replicated area). See [ADR 014](../adr/014-postgres-backups-barman-rustfs.md).

- **What is kept:**
  - WAL archived continuously (at most every 5 min while there are writes);
  - a base backup every day, at different times (UTC: nextcloud 01:40, immich 02:00, home-assistant 02:20, bernats-finances 03:00; the apps of the catalog get a slot from their name, between 02:00 and 04:59);
  - a 14-day window for restoring to any point in time.
- **Status:**
  - `kubectl -n <ns> get cluster <cluster> -o jsonpath='{.status.conditions[?(@.type=="ContinuousArchiving")].message}'`
  - `kubectl -n <ns> get backups`
  - The recovery window is in `kubectl -n <ns> get objectstore <cluster>-backup -o jsonpath='{.status}'`.
- **Alerts:** archiving failing for 15 min, a base backup older than 26 h and a database older than 26 h that never had one, in `base/alerts/backups.yaml` (UI only); the email comes from the `data-protection` SLO ([ADR 024](../adr/024-slo-based-alerting.md)).
- **Restore:** `make restore-drill APP=<namespace>` rehearses a point-in-time restore; `make restore APP=<namespace> [TARGET_TIME=...]` restores next to the original. See the [runbook](restore-postgres.md). Moving an app with data to the catalog is `make move-app` ([runbook](move-app-to-catalog.md)).
- **First test** (by hand, 2026-11-21): Immich identical (72 tables, 252,198 rows); Home Assistant PITR stopped exactly at the target.
- **Old Immich dumps:** Immich's own `pg_dump` (in `immich-data/backups`) is off. The files there are from before ADR 014 and can be removed by hand.
