# Move the data of a program to its fixed disk

Loki and Tempo keep their data in a disk of a fixed size ([ADR 039](../adr/039-size-limits-on-disk.md)). A StatefulSet
cannot change the storage of an existing claim, so the move is done once, by hand: stop the program, copy the data, and
let ArgoCD create it again on the new disk. Merging the change does nothing by itself: the cluster refuses it, and the
program goes on with the old volume.

The steps were rehearsed on 2026-12-26 with the version of k3s and the Loki and Tempo of this repository, and a few hundred
log lines and traces. The same day both moved for real on the laptop: Loki (517 MB) was stopped for 9 minutes, most of them
waiting for the sync that step 5 now asks for, and Tempo (334 MB) for 2.

The commands are for Loki. For Tempo, use `APP=tempo`.

Between the merge and the move, the cluster refuses **every** change to the StatefulSet, such as a new version or another
memory limit, and not only the storage.

## Before you start

- [ ] Run on the control node (the Pi), after `make kubeconfig`. Keep the same shell until the end.
- [ ] `make apply` has created the disk: `kubectl get pv fixed-loki` says `Available`.
- [ ] The data fits in the disk, with room to spare: compare it with `fixed_disks_volumes`.
- [ ] The laptop has room for a second copy of the data until the clean-up.
- [ ] Pick a quiet hour. New logs are not stored while Loki is stopped, a few minutes.

```bash
export KUBECONFIG=~/.kube/notebook.yaml
APP=loki; CLAIM=storage-$APP-0; DISK=/var/lib/homelab/disks/$APP
k() { kubectl -n observability "$@"; }
```

## Move

1. **Pause ArgoCD for the program**, then merge the pull request that changes its `storageClass`, if it is not merged yet.
   After the merge and until the move, ArgoCD shows the program as out of sync.

   ```bash
   kubectl -n argocd annotate application $APP argocd.argoproj.io/skip-reconcile=true
   ```

2. **Protect the old volume.** Without this, step 5 deletes the data with the claim. The last command has to print `Retain`
   and a directory: do not go on without both.

   ```bash
   OLD=$(k get pvc $CLAIM -o jsonpath='{.spec.volumeName}'); echo "$OLD"
   kubectl patch pv "$OLD" -p '{"spec":{"persistentVolumeReclaimPolicy":"Retain"}}'
   kubectl get pv "$OLD" -o jsonpath='{.spec.persistentVolumeReclaimPolicy} {.spec.hostPath.path}{.spec.local.path}{"\n"}'
   ```

3. **Stop the program.**

   ```bash
   k scale statefulset $APP --replicas=0
   k wait --for=delete pod/$APP-0 --timeout=180s
   ```

4. **Copy, on the laptop.** `SRC` is the directory that step 2 printed. The disk has to be mounted and empty.

   ```bash
   APP=loki; DISK=/var/lib/homelab/disks/$APP; SRC=<directory of step 2>
   mountpoint $DISK && sudo ls -A $DISK/data             # "is a mountpoint", and nothing else
   sudo cp -a "$SRC/." $DISK/data/ && sync
   sudo diff -r "$SRC" $DISK/data && echo same           # has to say "same"
   ```

5. **Replace the claim**, back on the Pi. ArgoCD creates the StatefulSet again, now on the new disk.

   ```bash
   k delete statefulset $APP
   k delete pvc $CLAIM
   kubectl -n argocd annotate application $APP argocd.argoproj.io/skip-reconcile-
   kubectl -n argocd annotate application $APP argocd.argoproj.io/refresh=normal
   ```

   If the pull request was merged before the pause, the automatic sync already failed and ArgoCD does not try that revision
   again. When `k get statefulset $APP` still finds nothing after a minute, ask for a sync:

   ```bash
   kubectl -n argocd patch application $APP --type merge -p '{"operation":{"initiatedBy":{"username":"move-to-fixed-disk"},"sync":{"syncOptions":["CreateNamespace=true"]}}}'
   ```

6. **Check.** The claim is `Bound` to `fixed-loki`, the pod is ready, and Grafana shows logs from before the move and new ones.

   ```bash
   k get pvc $CLAIM; k rollout status statefulset $APP --timeout=300s
   ```

## Go back

Works until the clean-up. What was written after the move stays on the new disk.

1. Pause ArgoCD again (step 1), and merge the revert of the pull request.
2. Stop the program (step 3), then `k delete statefulset $APP` and `k delete pvc $CLAIM`.
3. Offer the old volume to the claim again, and resume ArgoCD (the `annotate` commands of step 5, and the sync if needed):

   ```bash
   kubectl patch pv "$OLD" --type=json -p '[{"op":"remove","path":"/spec/claimRef/uid"},{"op":"remove","path":"/spec/claimRef/resourceVersion"}]'
   ```

To try the move again later, `fixed-loki` needs the same treatment (`/spec/claimRef/uid`), and its `data` directory has to be
emptied before the copy.

## Clean up

After a week without problems. **This deletes the old copy for good.** Check that it says `Released` first, and not `Bound`.

```bash
kubectl get pv "$OLD"
kubectl patch pv "$OLD" -p '{"spec":{"persistentVolumeReclaimPolicy":"Delete"}}'
```
