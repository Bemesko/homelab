---
date: 2026-11-29
author: Bernardo
status: published
---

# 3 out of 4 Postgres databases went for ~33 hours without a new daily backup

## Impact

<!-- What broke, for how long, did it have any user impact? -->

3 out of 4 Postgres backups broke during the November 29/30th daily cycle, leaving the most recent Postgres Backup at ~33 hours old and decreasing our Backup Freshness SLI from 97,9% to 96,6%.

## Incident Timeline

<!-- Relevant events in rough order, write this one out first -->

1. **29/11 before 23:00** - I was finishing some adjustments in the homelab and interacting with Claude Code sessions hosted on it
1. **29/11 23:00** - CNPG Scheduled Backups for the 4 Postgres databases (Immich, Home Assistant, Grocery Ops and Bernats Finances) trigger at the same time, creating Barman (CNPG's Backup Engine) jobs
1. **29/11 23:01** - NAS monitoring records a (1 minute) load average of 11,3 processes waiting for CPU time simultaneously.
1. **29/11 23:01** - RustFS (the S3 compatible bridge to the NAS data that allows Barman to work) gets timeouts for operations with the NAS storage after 30 seconds and starts giving out 503 errors
1. **29/11 23:01** - RustFS's pod is killed by its liveness probe because of the 503 errors
1. **29/11 a bit later** - Home Assistant's database backup finishes without any issues since it is a very small database
1. **29/11 a bit later** - The backups for the other 3 databases fail since RustFS is no longer available, so Barman cannot send data over to the NAS
1. **30/11 01:08** - Alert `SLO error budget burning fast Homelab (critical data-protection backup-freshness)` starts firing. Burn rate at 23x
1. **30/11 01:17** - Alert `SLO error budget burning slowly Homelab (warning data-protection backup-freshness)` starts firing. Burn rate at 10.5x
1. **30/11 05:18** - Alert `SLO error budget burning fast Homelab (critical data-protection backup-freshness)` starts firing. Burn rate at 200x
1. **30/11 06:55** - I check the email notifications that the Backup Freshness SLOs are burning and send Claude to investigate
1. **30/11 07:50** - I run the commands from Attachment 3 to manually trigger the backups from the other databases
1. **30/11 07:52** - Burn rate starts going down. Backups were successful.
2. **30/11 08:28** - Alert `SLO error budget burning fast Homelab (critical data-protection backup-freshness)` is resolved

## Root Cause Analysis

1. **Why did 3 out of 4 Postgres databases went for ~33 hours without a new daily backup?** - Because the backups scheduled to run on November 29/30th failed.
2. **Why did the backups scheduled to run on November 29/30th fail?** - Because Barman, the CNPG engine responsible for backing up the databases, got its communications to RustFS interrupted while some backups were still running.
3. **Why were communications with RustFS interrupted?** Because RustFS's liveness probe failed and killed the RustFS pod.
4. **Why did RustFS's liveness probe fail?** Because RustFS started answering 503 errors to it after its file system operations with the NAS started timing out (after 30 seconds)
5. **Why were file system operations in the NAS timing out?** Most likely because I was still actively using the homelab environment when the backups were triggered and this created a heavy load for all applications.

## Relevant Learnings

- Backups happen at 23:00 in my time, but they are scheduled as 02:00 UTC. I was under the impression that they happened at 02:00 my time since the idea was to schedule them for times that the homelab would most likely not be used.
- Backups shouldn't happen all at once
- The k3s node disk is still a bottleneck, even for NAS-heavy operations. It's very old and I should prioritize replacing it.

## Follow Up Actions

- Bemesko/homelab#122
- Bemesko/homelab#141
- Bemesko/homelab#142
- Bemesko/grocery-ops#88
- bernats-homelab/repotpl-k8s-app#5
- bernats-homelab/bernats-finances-v4#30

## Comments from Claude

> Everything here comes from the investigation context I was given and from the documents, and none of it was verified against the cluster or the NAS, so read it as hypotheses.
>
> The chain explains the backups failing through RustFS being killed, but it never asks what would have happened without the kill. A 30 s NFS stall makes uploads slow; killing the process mid-write aborts every in-flight upload from all four clusters at once. If so, the liveness probe turned a transient degradation into a hard failure, for every client at the same time. A liveness probe is supposed to detect a dead process, and here it detected a slow dependency. If the pod had stayed up, the backups might have finished late instead of failing. This is also why the relaxed probe in PR #122 may matter more than the schedule change: it addresses the step that converted slowness into failure, while the stagger only lowers the odds of the slowness.
>
> The four backups looked like four independent jobs, but they shared one RustFS pod and one NFS export, so one stall was a correlated failure for all of them. The simultaneity may also not have been a decision anyone made. Each app repo inherited the same default schedule from the template, and nobody owned the schedule across clusters (this is my reading of how the template works; only you know whether it was deliberate). That is why the fix needs changes in four repositories, and why the incident belongs to a class of failures where each component is configured sensibly on its own and the interaction is nobody's job.
>
> The manual run is a natural experiment. The commands in Attachment 3 create the three Backup objects back to back without waiting for each one, so the three backups most likely ran concurrently at 07:50, through the same RustFS with the same probe settings, and they succeeded. If that holds, concurrency alone did not break RustFS that morning, and the difference to the failed night is something else: other load at 23:00, backup size, or the NAS state. It weakens "four backups at once" as a sufficient cause and makes it important to compare previous nights (backup durations, NAS load at 23:00). It also says the fault was transient and not a persistent problem in RustFS or the NAS. The start and end times of the three Backups would confirm whether they really overlapped.
>
> The assumption that backups ran at 02:00 local time was a hidden one: it lived in your head ("hours the homelab would not be used") and in a cron written in UTC, and nothing connected the two. This kind of assumption tends to fail silently, because the system works until the unstated condition stops being true (here, you being at the keyboard at 23:00). The same pattern may exist elsewhere in the homelab, such as other jobs whose schedule assumes a time of day, so it may be worth asking where else a schedule or a threshold encodes an assumption that is not written down.
>
> Finally, a caveat about the fix. PR #122 moved only home-assistant, and `jobs: 1` is set only on immich and home-assistant. Until the three follow-up issues land, immich, grocery-ops and bernats-finances still start at 02:00 UTC, and the latter two still use the default barman parallelism. So the first night after the merge will be only partly mitigated, and a successful night would not distinguish "fixed" from "lucky", especially given that the root cause is still a hypothesis. A single clean run is weak evidence; a few consecutive ones, after the follow-ups are merged, are much better.
## Attachments

Burn rate graph of the Backup Freshness SLO between the incident and immediate fix:
<img width="1228" height="451" alt="image" src="https://github.com/user-attachments/assets/c9c4f560-fe0b-4458-a10a-7109691269c6" />

The 3 alert emails I got from the incident:
<img width="1327" height="157" alt="image" src="https://github.com/user-attachments/assets/8a8286f2-8287-4fbc-a443-c7e5da8c098d" />
The commands I ran to manually create the backups:

```bash
for c in immich/immich-database grocery-ops/grocery-ops-db bernats-finances/bernats-finances-db; do
  ns=${c%%/*}; cl=${c##*/}
  kubectl -n $ns create -f - <<EOF
apiVersion: postgresql.cnpg.io/v1
kind: Backup
metadata: {generateName: ${cl}-manual-}
spec: {cluster: {name: $cl}, method: plugin, pluginConfiguration: {name: barman-cloud.cloudnative-pg.io}}
EOF
done
```

4. User jorney availability map from the homelab. You can clearly see the yellow strip when the cluster was under heavy load and services failed at around 23:00, and the big red horizontal line on the Backups journey from 1:00 (after 26 hours since the last backup) to 08:00 (when I manually triggered the remaining backups):
<img width="638" height="287" alt="image" src="https://github.com/user-attachments/assets/8f9a957b-35da-4502-918e-fdaaa55fa694" />
