# 036 — Critical files on the notebook, with hourly backups

- **Status:** proposed
- **Date:** 2026-12-25
- **Topic:** Storage and backups
- **Would update:** [006](006-obsidian-nas-nfs.md), [022](022-second-obsidian-instance.md) and [034](034-keepassxc-in-the-browser.md), where the vaults and the KeePass database are mounted from the NAS

## Context

The two Obsidian vaults and the KeePass database are used all day, also at work, and have to be available most of the time. They are small (`borbsidian` is about 530 MB) but live on the NAS, mounted over NFS. The NAS is the least reliable machine at home: it is sometimes off (Wake-on-LAN failed after it ran out of battery) or overloaded.

30-day success ratio of the journey SLOs ([024](024-slo-based-alerting.md)) on 2026-12-25:

| Journey | Success | Needs the NAS to serve |
|---|---|---|
| `notes` | 83.5% | yes |
| `secrets` | 85.8% | yes |
| `files` | 94.1% | yes |
| `bernats-finances`, `grocery-ops` | 99.1% | no |

Adding the NAS laptop to the cluster as a node would add load to the machine that already fails, and more nodes alone do not move a file off a single disk.

## Decision

- **The notebook holds the original** of both vaults and of the KeePass folder, on `local-path` volumes. The NAS is where their backups are stored, not something needed to use them.
- **Backups with restic, not file sync.** A sync copies deletions and corruption; restic keeps versions.
  - A CronJob in each of the namespaces `obsidian`, `natsidian` and `keepass` (a PVC cannot be mounted from another namespace), from one kustomize component.
  - Schedule `0 * * * *` for the vaults and the KeePass folder; daily for the app configuration volumes and for `tsidp`.
  - Repository on the NAS through RustFS ([014](014-postgres-backups-barman-rustfs.md)), one user per namespace.
  - Retention: 48 hourly, 14 daily, 8 weekly, 6 monthly. `prune` and `check` once a week.
- **Copies.** The repository has to sit inside the NAS area that the Rsync replica copies to the USB disk. The off-site restic job ([019](019-offsite-backup-hetzner-restic.md)) reads the whole SSD root, so it takes the repository along once it is enabled.
- **Syncthing moves into the cluster**, only to reach the other devices (the alternative that [006](006-obsidian-nas-nfs.md) left for later). It is not part of the backup.
- **The phone keeps a local copy of the `.kdbx`.** Today it opens the file over SMB; Syncthing will deliver it instead, so it also opens with the homelab down. An edit on the phone and one in the browser between two syncs produce a conflict file, to be merged in KeePassXC.
- **Not backed up this way:** Postgres (Barman already does it), Prometheus, Loki and Tempo.

## Rejected alternatives

- **The NAS laptop as a k3s node**, worker or control plane: see Context.
- **Three servers with etcd and replicated storage:** the way to reach about 99.9%, at a much higher cost to run. Revisit if this decision is not enough.
- **Syncthing as the backup:** no point-in-time restore.
- **Velero:** another controller to run; Git already recreates the manifests.

## Consequences

- **Losing the notebook's disk** costs what changed since the last good backup: up to 1 hour while the NAS is up, more while it is not. An alert has to fire when a backup is more than 3 hours old, and the `backup-freshness` SLO has to read these CronJobs too.
- **The volumes can be deleted.** `local-path` removes the data with the PVC, so these PVCs need `Prune=false,Delete=false` (the CI requires it, `tests/architecture/rendered_data.py`), and `make reset` destroys them. A restore must be rehearsed before the move, and added to the scheduled drill ([035](035-scheduled-restore-drill.md)).
- **Editing the files over SMB stops.** The NAS folders are no longer the originals: devices go through Syncthing or the browser.
- **The restic password must not live only in the KeePass database** that the repository protects. Keep a copy of it, and of the database, outside the homelab.
- **The notebook matters more.** Its disk and wired network become the main risk for these journeys.
- The `notes` and `secrets` SLOs drop the `nas-nfs` probe.
- Nextcloud stays on the NAS: this decision does not cover its files.

## Migration

1. Back up the current NFS volumes and restore one of them to a scratch volume.
2. Run Syncthing in the cluster, pair the devices and point the phone's KeePass app at its local copy instead of SMB.
3. For each app: stop it, copy the folder to a new `local-path` claim (a PVC is immutable, so it needs a new name), start it and check the files.
4. Remove the NAS from those Syncthing folders, then update the SLO specs.

**Rollback:** the NFS folders stay untouched until the new setup has run for two weeks. Going back means copying the newer files to them and restoring the old claim.

## Open questions

- Does any device besides the phone open the vaults or the `.kdbx` directly over SMB?
- Is the RustFS export under the SSD root that the off-site job reads?
