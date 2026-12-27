# 039 — What keeps writing to a disk has a size limit

- **Status:** accepted
- **Date:** 2026-12-26
- **Topic:** Control node, access and hosts
- **Issue:** #299 (rule C19)
- **Enforced by:** `tests/architecture/test_limits.py`, `tests/architecture/rendered_limits.py`

## Context

On 2026-12-26 the disk of the laptop reached 93%. k3s starts to evict pods at 95%. Two things had grown without anybody noticing:

- **Tempo:** 13 GB in a volume declared with 3 GB. It had a retention of 7 days, but three corrupt blocks had stopped the cleanup a month before. The `local-path` storage does not enforce the size of a volume.
- **The logs of the laptop:** 4 GB of systemd journal, without a limit, and almost 1 GB more in the files where rsyslog repeats it. They were only rotated by time.

A limit in days is not a limit: it depends on how much is written, and on a cleanup that can stop.

## Decision

1. **Logs, telemetry and backups have a limit in size,** which holds even when a cleanup fails. The data of the owner (photos, files, databases) has none: an app that cannot save is worse than an alert about the disk.
2. **The journal of every host has one,** from the role `log_limits`: 500 MB on the laptop and on the cloud nodes, and 100 MB on the NAS, whose system is on a USB stick. In RAM the limit is 64 MB, which is what the NAS uses today. The Raspberry Pi keeps its 32 MB (`control_node_logging`).
3. **A service writes to the journal, not to a file of its own.** A file that has to exist is rotated by size: `log_limits` sets a global `maxsize` in logrotate, 50 MB or 10 MB on the NAS, which also reaches the files of the system packages.
4. **The Postgres backups have a quota of 50 GB,** which RustFS enforces on the bucket ([014](014-postgres-backups-barman-rustfs.md)). They took 2.2 GB on 2026-12-26. An alert at 70% leaves time to act.
5. **Loki and Tempo get a filesystem of a fixed size,** from the role `fixed_disks`: a file on the laptop, mounted as a disk and offered to the cluster as a volume that only their claim can use. Loki has 6 GB and Tempo 5 GB. The volumes are created first and each program moves later, [by hand](../runbooks/move-to-fixed-disk.md) and in its own pull request. Prometheus needs none: it deletes its old data by size (`retentionSize`). Every other volume on the laptop is data of the owner, listed one by one in the test.

## Rejected alternatives

- **No local journal on the laptop, since Loki has it:** the collector keeps its queue in memory, so what happens while the cluster is down would be lost. That is when the journal is needed.
- **Accepting a retention in days plus an alert:** simpler, but nothing stops the growth while nobody reads the alert.

- **Only a retention for the backups:** they could never stop because of a limit, but a bug that keeps everything would fill the disk of the NAS, with the photos in it.
- **The quota of ext4 on `local-path`:** it needs other mount options on the root disk, and k3s owns the configuration of `local-path`.

## Consequences

- At the quota the backups stop and Postgres keeps its WAL on the laptop, the disk this decision protects. That is why the quota is 20 times today's size.
- A program with a full disk loses new data, without an error: in a rehearsal Loki and Tempo kept running and kept answering "ok", and part of the new traces was gone. An alert at 85% (`host-fixed-disk-filling`) comes first.
- The size of a fixed disk does not change by editing the role: the image has to be resized by hand.
- A busy day shortens the history of the local journal.
- logrotate runs once a day, so a log file can pass its limit until the next run.
- The drop-in files of journald are named `99-*`. The one of the Raspberry Pi was `10-*`, and Raspberry Pi OS overrode it: its journal was in RAM and lost on every reboot.
- The containers already had a limit: the kubelet rotates their logs at 10 MB, with 5 files, and the Docker of the `claude` user lives in a disk image of a fixed size ([026](026-claude-code-remote-control.md)).
- The test reads the Ansible files. It does not see a program that writes a log of its own because of how it was built.
