# 035 — A weekly restore drill, scheduled on the control node

- **Status:** accepted. Turned on after the first drill run by hand passed (2026-12-24)
- **Date:** 2026-12-22
- **Topic:** Storage and backups
- **Issue:** #257
- **Updates:** [016](016-control-node-raspberry-pi.md) (something now runs on the Pi without a person), [014](014-postgres-backups-barman-rustfs.md) (its backups are now restored, not only taken)

## Context

A backup that was never restored is a hope. `make restore-drill` rehearses a point-in-time restore next to the original and reports how much data would be lost and how long it took ([runbook](../runbooks/restore-postgres.md)). The first run on the cluster passed on 2026-12-24 with `grocery-ops`: 17 tables identical, 362 s to restore, 305 s of delay in the archive. Run only by hand, it stops being run, and a change that breaks the restore (a chart or operator update, a new extension, the S3 store) shows up on the day the backup is needed.

[ADR 016](016-control-node-raspberry-pi.md) says the Pi runs no scheduled plan and no automatic apply.

## Decision

- **A systemd timer on the Pi** (`control_node_restore_drill`) runs `make restore-drill` weekly, Sunday 07:30 UTC: after the nightly base backups, the laptop's upgrades and the NAS replica. The databases of `control_node_restore_drill_apps` are drilled one at a time; today only `grocery-ops`.
- **This is the one exception to "nothing runs by itself" on the Pi.** `plan` and `apply` stay manual. The drill changes no host; in the cluster it writes marker rows to a `restore_drill` schema of the live database and creates a `<app>-restore` namespace, both removed when it passes.
- **Two alerts.** A run that fails raises `control-node-apply-failed`, as any playbook run does (the unit logs as `homelab-ansible`). `restore-drill-missing-<app>` fires when no drill passed in 8 days, which also covers a timer that stopped, a run cut short and a Pi that was off.
- **A failed drill is not cleaned up.** The restored database stays for inspection, so the next runs refuse to start (and alert) until `make restore-clean`.

### Alternatives

- **A CronJob in the cluster.** It would be applied by ArgoCD like everything else, but needs an image with the restore logic and a ServiceAccount that can create databases, read their Secrets and run commands in database pods: a standing permission in the cluster, to avoid one timer on a machine that already holds the admin kubeconfig.
- **Argo Workflows.** A new controller to run and update for one weekly job.

## Consequences

- The drill uses the admin kubeconfig of the Pi unattended.
- It runs whatever the Pi's checkout holds: `make control-node` moves it to `main`.
- It writes to the live database. A write by the app in the few seconds before the target time can fail the comparison, so a busy database needs looser criteria before it joins the list.
- Each run puts a second copy of the database on the laptop disk while it lasts, and heavy disk I/O stalls the control plane: the list should stay short.
