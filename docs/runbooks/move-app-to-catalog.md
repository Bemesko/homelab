# Move an app with data to the catalog

For an app under `apps:` in `kubernetes/apps/values.yaml` with its own Postgres. The app is down for 30 to 60 minutes.
The reasons for this order are in `ansible/move-app.yaml`. This file goes away
when no app is under `apps:` ([#197](https://github.com/Bemesko/homelab/issues/197)).

> **The commands have not run on the real cluster.** `grocery-ops` moved with the same steps by hand.

1. On the branch of the pull request, make the secrets: `make app-secrets APP=<app>` says what is missing.
2. Freeze the repository: merge nothing else, and release no app. Avoid Sunday 07:30 UTC (restore drill) and 08:17 UTC (Renovate).
3. `make move-app APP=<app> PR=<number>`. It checks everything before it stops the app. If it fails, do not merge:
   `make move-app-undo APP=<app>` starts the app again.
4. Merge the pull request.
5. `make move-app-finish APP=<app>`. It can run again after a failure. If it says *not a complete copy* and the app deletes
   rows of that table by itself, add `SHRINKING=public.<table>`.

## Undo after the merge

What was written to the new database does not go back by itself: `pg_dump` it first if it matters.

1. `kubectl -n <app> annotate cluster.postgresql.cnpg.io <app>-db cnpg.io/hibernation=off --overwrite`
2. Revert the pull request. If the Application `<app>` is not back after five minutes:
   `kubectl -n argocd annotate application root argocd.argoproj.io/refresh=normal --overwrite`
3. Before a second attempt, delete the `Cluster` `<app>-postgres`, the `ScheduledBackup` `<app>-postgres-daily` and the folder
   `s3://cnpg/<app>/<app>-postgres/`.

## A week later

> **Not run yet.**

1. Check that a scheduled backup and `make restore-drill APP=<app>` of the new database have passed.
2. Delete the old database. **Its volume goes with it.**
   ```bash
   kubectl -n <app> delete cluster.postgresql.cnpg.io/<app>-db objectstore.barmancloud.cnpg.io/<app>-db-backup secret/<app>-db-s3
   ```
3. Take `restoreFrom` out of the catalog file, or a rebuild starts from the old backup. Try the rendered `Cluster` first with
   `kubectl apply --dry-run=server`: whether the operator accepts it is unknown.
4. Then delete the folder `s3://cnpg/<app>/<app>-db/`.
