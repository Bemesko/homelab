# Restore a Postgres database from its backups

Every Postgres in the cluster is backed up to RustFS on the NAS ([ADR 014](../adr/014-postgres-backups-barman-rustfs.md)):
continuous WAL archiving, a daily base backup and a 14-day window. `ansible/restore-postgres.yaml` restores one of them
**next to the original**, into the namespace `<app>-restore`. It never replaces or stops the original.

`APP` is the namespace of the database (`grocery-ops`, `bernats-finances`, `immich`...). Where a namespace has more than
one database with backups, add `CLUSTER=<name>`.

## Before you start

- [ ] Run on the control node (the Pi), from an up-to-date checkout.
- [ ] `make kubeconfig` has been run at least once (the playbook uses `~/.kube/notebook.yaml`).
- [ ] Pick a quiet hour: a restore writes a whole database to the laptop disk, and heavy disk I/O stalls the control plane.
- [ ] The app is deployed, even if empty: its `Cluster`, `ObjectStore` and S3 Secret describe what to restore. After
      rebuilding the cluster, let ArgoCD sync the app first.

## Drill (rehearsal)

```bash
make restore-drill APP=grocery-ops
```

It writes a row in the live database, picks a target time, writes a second row, waits for that WAL to be archived, restores
to the target time and checks that only the first row came back. It also runs `pg_amcheck` and compares every table with
what it held just before the target: every table must come back identical, and the `grocery-ops` drill also fails when
there are no purchases (`compra`) to restore (`ansible/roles/postgres_restore/tasks/criteria.yaml`).

The rows live in a `restore_drill` schema of the app's database, dropped at the end. Run it while nobody is using the app:
a write in the few seconds between the fingerprint and the target time shows up as a difference.

It takes about 15 minutes on the laptop: up to 5 minutes waiting for the WAL to be archived, then the restore and the checks. When it passes, the scratch namespace is
deleted. When it fails, it is kept: look at it, then `make restore-clean APP=grocery-ops`.

The report is printed and saved in `~/restore-reports/`. Copy its numbers into [Results](#results).

## Scheduled drill

The control node runs the drill by itself, every Sunday at 07:30 UTC ([ADR 035](../adr/035-scheduled-restore-drill.md)).
`control_node_restore_drill_enabled` in `ansible/group_vars/control_node.yaml` turns it on; to turn it off, set it to
`false`, add `isPaused: true` to the rule in `kubernetes/workloads/observability/base/alerts/restore.yaml` and run
`make control-node`.

To install the timer (the first time, or on a rebuilt Pi), from `main` and at a quiet hour:

```bash
make control-node                                      # if it stops after reinstalling the tools, run it again
sudo systemctl start homelab-restore-drill.service     # what the timer runs; returns when the drill ends
```

The second command checks the unit works on the Pi, and its passed line keeps the alert quiet until the next Sunday.

On the Pi:

```bash
systemctl list-timers homelab-restore-drill.timer     # next run
systemctl status homelab-restore-drill.service        # last run
journalctl -u homelab-restore-drill.service -e        # its output (also in Loki, service_name="control-node")
```

When a run fails, its namespace is kept and every later run refuses to start: look at it, then
`make restore-clean APP=<app>`.

To drill another database, add its namespace to `control_node_restore_drill_apps` **and** a `restore-drill-missing-<app>`
rule to `alerts/restore.yaml`. A database that is written to all the time needs looser criteria first.

## Real restore

1. Choose the moment, in UTC, **before** the damage. Without `TARGET_TIME` you get everything that was archived.
   The oldest moment you can ask for:
   ```bash
   kubectl -n <app> get objectstore <cluster>-backup -o jsonpath='{.status.serverRecoveryWindow}'
   ```
2. Restore:
   ```bash
   make restore APP=grocery-ops TARGET_TIME=2026-12-21T10:00:00Z
   ```
3. Look at the data before doing anything with it:
   ```bash
   kubectl -n grocery-ops-restore exec -it grocery-ops-postgres-1 -c postgres -- psql -d app
   ```
4. Take what you need back. To recover a few rows or a table, `pg_dump` it from the restored database and load it into the
   live one. To replace the whole database, see below.
5. `make restore-clean APP=grocery-ops`.

The restored database archives nothing and takes no backups: it is a copy to read from, not a new production.
Kept for more than 26 hours, it counts as a database without a base backup: the `postgres-base-backup-missing` alert
fires and the `data-protection` SLO spends its budget (and sends email) until `make restore-clean`.

### When it fails

| Message | Meaning |
|---|---|
| `recovery ended before configured recovery target was reached` | Nothing was committed after `TARGET_TIME` (an idle app, or too recent). Use an earlier time, or none. |
| `TARGET_TIME is before the first recoverable point` | Older than the 14-day window. |
| `already has a restored database` | A previous restore is still there: `make restore-clean`. |

## Replace the production database

> **Not tested.** Everything above has run against a test cluster; this has not. Rehearse it before you need it.

Two things make a naive swap fail: ArgoCD recreates a deleted `Cluster` at once, from the spec in Git; and a new database
may not archive into a folder that already has WAL ("Expected empty archive"), so it needs a new `serverName`.

1. Restore next to the original first (above), check the data and note the `TARGET_TIME`.
2. Stop ArgoCD from putting things back: the root application first, then the app.
   ```bash
   kubectl -n argocd patch application root --type merge -p '{"spec":{"syncPolicy":{"automated":null}}}'
   kubectl -n argocd patch application <app> --type merge -p '{"spec":{"syncPolicy":{"automated":null}}}'
   ```
3. Stop the app (`kubectl -n <app> scale deployment <app> --replicas=0`) and delete the old `Cluster`. **Its volume goes
   with it.**
4. In Git, where the `Cluster` of the app is defined, replace `bootstrap.initdb` with `bootstrap.recovery` from the old
   `serverName`, and give the archiver plugin a new `serverName` (for example `<cluster>-2`). Release it and sync.
   ```yaml
   bootstrap:
     recovery:
       source: origin
       database: app
       owner: app
       recoveryTarget: {targetTime: "<TARGET_TIME>"}
   externalClusters:
     - name: origin
       plugin:
         name: barman-cloud.cloudnative-pg.io
         parameters: {barmanObjectName: <objectstore>, serverName: <old serverName>}
   plugins:
     - name: barman-cloud.cloudnative-pg.io
       isWALArchiver: true
       parameters: {barmanObjectName: <objectstore>, serverName: <new serverName>}
   ```
5. Turn automated sync back on (`make apply` restores the root application) and take a base backup.
6. The restore playbook reads the `serverName` from the plugin, so from now on it restores from the new folder.

## What can be lost, and how long it takes

- **RPO (data lost):** WAL is closed at least every 5 minutes while there are writes (`archive_timeout`) and then uploaded,
  so a lost laptop disk costs about the last 5 minutes. While archiving fails (NAS down) the loss grows without bound: see
  the alert `postgres-wal-archiving-failing`. The drill reports the delay of one commit, anywhere between a few seconds and
  the 5 minutes.
- **RTO (time to restore):** from creating the restored `Cluster` to Ready, as in the report. It grows with the size of the
  database and the WAL to replay. It does not include rebuilding the cluster (`make apply`) if the laptop itself is lost.

## Results

| Date | App | RTO | RPO observed | Result |
|---|---|---|---|---|
| 2026-12-24 | `grocery-ops` | 362 s | 305 s | passed: 17 tables identical, `pg_amcheck` clean |

## Scope

Run on the cluster with `grocery-ops`. A database with extensions (Immich) gets the same image and
`postgresql` settings copied over, but has not been restored with this playbook.
