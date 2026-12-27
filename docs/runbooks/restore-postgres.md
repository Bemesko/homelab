# Restore a Postgres database

`make restore` recovers a database **next to the original**, in the namespace `<app>-restore`. It never touches the original.
Run it on the control node. The app has to be deployed, even if empty: after a rebuild of the cluster, let ArgoCD sync first.

1. Choose a moment, in UTC, **before** the damage. Without `TARGET_TIME` you get everything that was archived.
   ```bash
   kubectl -n <app> get objectstore <cluster>-backup -o jsonpath='{.status.serverRecoveryWindow}'   # the oldest one
   make restore APP=<app> TARGET_TIME=2026-12-21T10:00:00Z
   ```
2. Look at the data, and take back what you need with `pg_dump`.
   ```bash
   kubectl -n <app>-restore exec -it <cluster>-1 -c postgres -- psql -d app
   ```
3. `make restore-clean APP=<app>`. After 26 hours the copy counts as a database without a backup, and raises alerts.

`recovery ended before configured recovery target was reached` means that nothing was written after `TARGET_TIME`: use an
earlier time, or none.

## Replace the production database

> **Not tested.** Everything above has run against a test cluster; this has not. Rehearse it before you need it.

ArgoCD recreates a deleted `Cluster` at once, from Git. And a new database does not archive into a folder that already has
WAL, so it needs a new `serverName`.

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
5. `make apply` turns the automated sync back on. Take a base backup.
