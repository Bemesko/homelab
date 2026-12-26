# Move an app with data to the catalog

For an app declared under `apps:` in `kubernetes/apps/values.yaml`, with its own Postgres `<app>-db`, that moves to
`kubernetes/apps/catalog/` ([ADR 033](../adr/033-app-platform-contract.md), "Moving the apps that exist"). The database
becomes `<app>-postgres`, restored from the backup of the old one. The app is stopped meanwhile: plan 30 to 60 minutes.

Three commands do it, with the merge between the first two (`ansible/move-app.yaml`, role `app_move`):

| Command | What it does | Stops by itself when |
|---|---|---|
| `make move-app APP=<app> PR=<number>` | backs up the old database, stops the app, proves the backup, takes the old Application away | something of "Before the day" is missing (nothing changed yet), or any table of the restored copy differs |
| *you merge the pull request* | | |
| `make move-app-finish APP=<app>` | turns root back on, waits for the new database, compares, backs it up, puts the old one to sleep | root does not see the merge yet, or the new database has fewer rows |
| `make move-app-undo APP=<app>` | starts the app again on the old database | the merge already happened |

> **Not run on the real cluster yet.** `grocery-ops` moved on 2026-12-26 with the same steps by hand (the app was down for
> less than 25 minutes; the restore took 143 s). The commands were tested on a scratch k3s with ArgoCD, CNPG and RustFS and a
> small app, without the tailnet, and so was [the undo after the merge](#undo-after-the-merge). [A week later](#a-week-later)
> has not been run.

Run them on the control node, from an up-to-date checkout.

## Why the order matters

- **`Prune=false` does not stop a cascade.** It only holds during a sync. Deleting an Application that carries the
  `resources-finalizer` deletes what it manages, and only `Delete=false` on the resource prevents that. The old database
  needs both.
- **The ApplicationSets read Git, not the root Application.** As soon as the pull request merges they create an
  Application called `<app>`. The old one, of the same name, has to be gone by then, without its resources.
- **The new Application cleans up after the old one.** It has the same name, so ArgoCD takes what the old one left as its
  own and prunes what is not in Git any more, the old `ScheduledBackup` for example. Anything you want to keep needs both
  options before the day.
- **Root comes back only when it sees the merge.** On the revision from before, it would create the old Application again.
- **Stop the app, do not make the database read-only.** An offline-first app such as grocery-ops keeps its queue on the
  phone while the server is down, but gives up on a change that fails five times. A read-only setting made with
  `ALTER DATABASE` would also travel to the new database inside the backup.

## Before the day

`make move-app` checks the points marked with (c) before it touches anything.

- [ ] (c) The app runs a release whose old `Cluster`, `ObjectStore` and S3 Secret carry
      `argocd.argoproj.io/sync-options: Prune=false,Delete=false`.
- [ ] The release with only `deploy/base` exists and its image is public.
- [ ] (c) The pull request of the move is ready, with `database: {restoreFrom: <app>-db}` in the catalog file.
- [ ] Its secrets are on the branch. The app's own ones come from the live Secret, never through a plain-text file:
      ```bash
      export APP=<app>
      dir=kubernetes/workloads/apps/$APP; mkdir -p $dir
      kubectl -n $APP get secret $APP-alexa -o json |
        jq '{apiVersion, kind, metadata: {name: .metadata.name}, type, stringData: (.data | map_values(@base64d))}' |
        sops encrypt --filename-override $dir/alexa.sops.yaml --input-type json --output-type yaml /dev/stdin >$dir/alexa.sops.yaml
      scripts/app-secrets.sh $APP --commit
      git push
      ```
      The backup key stays the one RustFS already has for `cnpg-<app>`, so the old database keeps its access.
- [ ] (c) `ci-ok` is green and the branch is up to date with `main`. **Merge nothing else until this one is in**: each merge asks for
      a new e2e run, about 15 minutes, with the app down if it is in the middle of the window. Tell whoever else works on
      the repository, Claude sessions included, and release no app: that opens a pull request that merges by itself.
- [ ] It is not Sunday around 07:30 UTC (the scheduled restore drill), nor 08:17 UTC (the daily run of Renovate).

## The day

1. `make move-app APP=<app> PR=<number>`. The app is down from here on. When it ends with "Now: merge", go on.
   When it fails, **do not merge**: it says why, and `make move-app-undo APP=<app>` starts the app again.
2. Merge the pull request.
3. `make move-app-finish APP=<app>`. The ApplicationSets notice the merge within about three minutes, and the app waits for
   the restore: until then its pod may show `CreateContainerConfigError`. It can be run again after a failure.
   - *Root is still on (...), from before the merge*: run it again in a minute.
   - *Not a complete copy*: the old database is still awake and untouched. Only if the app deletes rows of that table by
     itself (sessions, a queue), run it again with `SHRINKING=public.<table>`.
4. Look at it yourself:
   - [ ] `https://<app>.<your-tailnet>` signs in and shows the data, in the new version; what phones queued arrived.
   - [ ] The last message has no WARNING about the address (`<app>-1`).
5. The probes run on the control node, outside the cluster, so ArgoCD does not update them. Remove the probe `<app>` from
   `otel_host_agent_http_probes` in `ansible/inventory/local.yaml` (the catalog provides it now, and the playbook refuses the
   same name twice), `git pull` on `main` and run `make control-node`.

## Undo after the merge

What was written to the new database does **not** go back by itself. Copy it first (`pg_dump`) if it matters. Then, with
`export APP=<app>`:

1. Wake the old database: `kubectl -n $APP annotate cluster.postgresql.cnpg.io $APP-db cnpg.io/hibernation=off --overwrite`.
2. Revert the pull request. The ApplicationSets delete their Applications (both databases stay), and root creates the old
   one again, which starts the app on the old database and puts its backups back. If `kubectl -n argocd get application $APP`
   finds nothing after five minutes, root missed the deletion:
   `kubectl -n argocd annotate application root argocd.argoproj.io/refresh=normal --overwrite`.
3. When the data in the new database is of no use any more, delete what is left of it:
   `kubectl -n $APP delete cluster.postgresql.cnpg.io/$APP-postgres scheduledbackup.postgresql.cnpg.io/$APP-postgres-daily`,
   and its folder `s3://cnpg/<app>/<app>-postgres/`. A second attempt needs both gone: a new database does not archive into a
   folder that already has WAL.

## A week later

With `export APP=<app>`:

- [ ] The scheduled backup and a restore drill of the new database have passed.
- [ ] Delete the old objects: `kubectl -n $APP delete cluster.postgresql.cnpg.io/$APP-db objectstore.barmancloud.cnpg.io/$APP-db-backup secret/$APP-db-s3`.
      **The volume goes with the `Cluster`.**
- [ ] Take `restoreFrom` out of the catalog file. It is only read when the `Cluster` is created, but a rebuild would start
      from the old backup. Try the rendered `Cluster` with `kubectl apply --dry-run=server` first: whether the operator
      accepts the change of `bootstrap` has not been tested.
- [ ] Only then delete the folder `s3://cnpg/<app>/<app>-db/`.
