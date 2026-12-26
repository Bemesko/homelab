# Move an app with data to the catalog

For an app declared under `apps:` in `kubernetes/apps/values.yaml`, with its own Postgres `<app>-db`, that moves to
`kubernetes/apps/catalog/` ([ADR 033](../adr/033-app-platform-contract.md), "Moving the apps that exist"). The database
becomes `<app>-postgres`, restored from the backup of the old one. The app is stopped meanwhile: plan 30 to 60 minutes.

> **Run once,** for `grocery-ops` on 2026-12-26: the app was down for less than 25 minutes, the rehearsal of the restore
> took 143 s, and every table matched. [Undo](#undo) and [A week later](#a-week-later) have not been run yet.

Run everything on the control node, from an up-to-date checkout. In a new terminal, set these again:

```bash
export APP=grocery-ops
db() { kubectl -n $APP exec "$1" -c postgres -- psql -U postgres -d app -X -At -c "$2"; }
```

## Why the order matters

- **`Prune=false` does not stop a cascade.** It only holds during a sync. Deleting an Application that carries the
  `resources-finalizer` deletes what it manages, and only `Delete=false` on the resource prevents that. The old database
  needs both.
- **The ApplicationSets read Git, not the root Application.** As soon as the pull request merges they create an
  Application called `<app>`. The old one, of the same name, has to be gone by then, without its resources.
- **The new Application probably cleans up after the old one.** It has the same name, so ArgoCD takes what the old one left
  as its own and prunes what is not in Git any more: after the move of grocery-ops the old `ScheduledBackup`, the only
  leftover without the options, was gone. Anything you want to keep needs both options before the day.
- **Stop the app, do not make the database read-only.** An offline-first app such as grocery-ops keeps its queue on the
  phone while the server is down, but gives up on a change that fails five times. A read-only setting made with
  `ALTER DATABASE` would also travel to the new database inside the backup.

## Before the day

- [ ] The app runs a release whose old `Cluster`, `ObjectStore` and S3 Secret carry both options. Check the live objects:
      ```bash
      kubectl -n $APP get cluster.postgresql.cnpg.io/$APP-db objectstore.barmancloud.cnpg.io/$APP-db-backup secret/$APP-db-s3 \
        -o custom-columns='KIND:.kind,NAME:.metadata.name,OPTIONS:.metadata.annotations.argocd\.argoproj\.io/sync-options'
      ```
      Every line must show `Prune=false,Delete=false`.
- [ ] The release with only `deploy/base` exists and its image is public.
- [ ] The pull request of the move is ready, with `database: {restoreFrom: <app>-db}` in the catalog file.
- [ ] Its secrets are on the branch. The app's own ones come from the live Secret, never through a plain-text file:
      ```bash
      dir=kubernetes/workloads/apps/$APP; mkdir -p $dir
      kubectl -n $APP get secret $APP-alexa -o json |
        jq '{apiVersion, kind, metadata: {name: .metadata.name}, type, stringData: (.data | map_values(@base64d))}' |
        sops encrypt --filename-override $dir/alexa.sops.yaml --input-type json --output-type yaml /dev/stdin >$dir/alexa.sops.yaml
      scripts/app-secrets.sh $APP --commit
      git push
      ```
      The backup key stays the one RustFS already has for `cnpg-<app>`, so the old database keeps its access.
- [ ] `ci-ok` is green and the branch is up to date with `main`. **Merge nothing else until step 6**: each merge asks for
      a new e2e run, about 15 minutes, with the app down if it is in the middle of the window. Tell whoever else works on
      the repository, Claude sessions included, and release no app: that opens a pull request that merges by itself.
- [ ] It is not Sunday around 07:30 UTC (the scheduled restore drill), nor 08:17 UTC (the daily run of Renovate).

## 1. Take a fresh base backup

It shortens the WAL to replay. The app still runs.

```bash
kubectl create -f - <<YAML
apiVersion: postgresql.cnpg.io/v1
kind: Backup
metadata: {name: $APP-db-before-move, namespace: $APP}
spec:
  method: plugin
  pluginConfiguration: {name: barman-cloud.cloudnative-pg.io}
  cluster: {name: $APP-db}
YAML
kubectl -n $APP wait backup.postgresql.cnpg.io/$APP-db-before-move --for=jsonpath='{.status.phase}'=completed --timeout=15m
```

## 2. Stop the app

ArgoCD would start it again, so it stops first: the root Application, then the app.

```bash
for a in root $APP; do
  kubectl -n argocd patch application $a --type merge -p '{"spec":{"syncPolicy":{"automated":null}}}'
done
kubectl -n $APP scale deployment $APP --replicas=0
kubectl -n $APP wait pod -l app.kubernetes.io/name=$APP --for=delete --timeout=2m
kubectl -n $APP get deployment,pods     # the app at 0/0; only the pods of the database and the sign-in proxy
```

`no matching resources found` in the wait is fine: the pod was already gone.

## 3. Close the WAL and check it was archived

```bash
OLD=$(kubectl -n $APP get cluster.postgresql.cnpg.io/$APP-db -o jsonpath='{.status.currentPrimary}')
db $OLD "create table public.move_marker as select now() as at"
WAL=$(db $OLD "select pg_walfile_name(pg_switch_wal())"); echo "$WAL"
db $OLD "select last_archived_wal, last_failed_wal, last_failed_time from pg_stat_archiver"
```

Repeat the last line until `last_archived_wal` is `$WAL` or later. The marker makes sure there is something in the
segment to close; it is dropped at the end. A `last_failed_wal` older than `last_archived_wal` is an old failure that was
retried: Postgres archives in order.

## 4. Prove the backup is complete

```bash
make restore APP=$APP
```

With the app stopped, the restored database and the live one must be **identical**: every table in the report has the
same rows and the same hash, and `move_marker` is there. **Read the column "Same content" yourself:** `Result: passed`
only says that the restored database is sound, a table that differs does not fail this command.

- **Any difference: stop here.** Go to [Undo](#undo), "before the merge". Nothing was changed.
- Identical: `make restore-clean APP=$APP`.

## 5. Take the old Application away, without its resources

```bash
kubectl -n argocd patch application $APP --type merge -p '{"metadata":{"finalizers":null}}'
kubectl -n argocd get application $APP -o jsonpath='{.metadata.finalizers}{"\n"}'     # must be empty
kubectl -n argocd delete application $APP
kubectl -n $APP get cluster.postgresql.cnpg.io,objectstore.barmancloud.cnpg.io,pvc     # all still there
```

The old sign-in proxy holds no data and its Deployment has another shape, so it goes with everything in it. **Check the
name: this one does delete what it manages.**

```bash
kubectl -n argocd delete application $APP-sso
kubectl -n argocd get applications | grep $APP     # nothing
kubectl -n $APP get all,secret                     # nothing called $APP-sso: the platform creates the same names
```

## 6. Merge

Merge the pull request. The ApplicationSets notice within about three minutes:

```bash
kubectl -n argocd get applications -w | grep --line-buffered $APP      # $APP and $APP-platform appear
```

Turn the root Application back on **only when it already sees the merge**. On the revision from before, it would create the
old Application again:

```bash
kubectl -n argocd annotate application root argocd.argoproj.io/refresh=hard --overwrite; sleep 20
kubectl -n argocd get application root -o jsonpath='{.status.sync.revision}{"\n"}'
git ls-remote origin refs/heads/main      # the same commit? then:
kubectl -n argocd patch application root --type merge \
  -p '{"spec":{"syncPolicy":{"automated":{"prune":true,"selfHeal":true}}}}'
```

The app waits for the Secret of its database, which exists once the restore ends. Until then its pod may show
`CreateContainerConfigError`. `NotFound` in the first command means that the `Cluster` was not created yet: repeat it.

```bash
kubectl -n $APP wait cluster.postgresql.cnpg.io/$APP-postgres --for=condition=Ready --timeout=30m
kubectl -n $APP rollout status deployment/$APP --timeout=10m
```

If the recovery pod fails, read its log before anything else: `kubectl -n $APP logs -l cnpg.io/cluster=$APP-postgres --all-containers --tail=100`.

## 7. Check

- [ ] `db $APP-postgres-1 "select * from move_marker"` returns the marker of step 3, and `select count(*)` on the main tables
      gives the same in `$APP-db-1` and `$APP-postgres-1`. The old database is still awake for this. What the app syncs by
      itself may already be ahead in the new one.
- [ ] `https://<app>.<your-tailnet>` signs in and shows the data; `/readyz` answers 200 without the sign-in.
- [ ] The address has no suffix. If the tailnet shows `<app>-1`, delete the old device in the Tailscale console and then
      the Ingress (`kubectl -n $APP delete ingress $APP`; ArgoCD makes it again).
- [ ] The version in the app is the new one, and what phones queued meanwhile arrived.
- [ ] grocery-ops: the Alexa list syncs (Ajustes).
- [ ] `kubectl -n $APP get cluster.postgresql.cnpg.io/$APP-postgres -o jsonpath='{.status.conditions[?(@.type=="ContinuousArchiving")].status}'`
      is `True`.

## 8. Back up the new database and put the old one to sleep

The first command as in step 1, with `$APP-postgres` in place of `$APP-db` in both names. Wait for it to complete.

Two databases with backups in one namespace make the scheduled restore drill refuse to choose, so the old one leaves the
backups and stops. Its volume stays.

```bash
kubectl -n $APP patch cluster.postgresql.cnpg.io $APP-db --type json -p '[{"op":"remove","path":"/spec/plugins"}]'
kubectl -n $APP annotate cluster.postgresql.cnpg.io $APP-db cnpg.io/hibernation=on --overwrite
db $APP-postgres-1 "drop table move_marker"
kubectl -n $APP get cluster.postgresql.cnpg.io,scheduledbackup.postgresql.cnpg.io,pods,pvc
```

No pod `$APP-db-1` any more, but its volume is there, and `$APP-postgres-daily` is the only `ScheduledBackup`. If the one of
the old database is still listed, delete it: it would fail every night.

Last, the monitoring. The probes run on the control node, outside the cluster, so ArgoCD does not update them. `git switch
main`, `git pull`, remove the probe `<app>` from `otel_host_agent_http_probes` in `ansible/inventory/local.yaml` (the catalog
provides it now, and the playbook refuses the same name twice) and run `make control-node`.

## Undo

**Before the merge:** clean the scratch restore if there is one, then give the Applications their sync back. The app
starts again on the old database.

```bash
for a in root $APP; do
  kubectl -n argocd patch application $a --type merge \
    -p '{"spec":{"syncPolicy":{"automated":{"prune":true,"selfHeal":true}}}}'
done
db $OLD "drop table if exists move_marker"
```

If the old Application is already deleted, the first iteration is enough: root creates it again.

**After the merge:** what was written to the new database does **not** go back by itself. Copy it first (`pg_dump`) if it
matters. Then:

1. Wake the old database: `kubectl -n $APP annotate cluster.postgresql.cnpg.io $APP-db cnpg.io/hibernation=off --overwrite`.
2. Revert the pull request. Root creates the old Application again, which puts the backup plugin back.
3. Before a second attempt, delete the `Cluster` `<app>-postgres` and its folder `s3://cnpg/<app>/<app>-postgres/`: a new
   database does not archive into a folder that already has WAL.

## A week later

- [ ] The scheduled backup and a restore drill of the new database have passed.
- [ ] Delete the old objects: `kubectl -n $APP delete cluster.postgresql.cnpg.io/$APP-db objectstore.barmancloud.cnpg.io/$APP-db-backup secret/$APP-db-s3`.
      **The volume goes with the `Cluster`.**
- [ ] Take `restoreFrom` out of the catalog file. It is only read when the `Cluster` is created, but a rebuild would start
      from the old backup. Try the rendered `Cluster` with `kubectl apply --dry-run=server` first: whether the operator
      accepts the change of `bootstrap` has not been tested.
- [ ] Only then delete the folder `s3://cnpg/<app>/<app>-db/`.
