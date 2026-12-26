# 039 — What keeps writing to a disk has a size limit

- **Status:** accepted
- **Date:** 2026-12-26
- **Issue:** #299 (rule C19)
- **Enforced by:** `tests/architecture/test_limits.py`

## Context

On 2026-12-26 the disk of the laptop reached 93%. k3s starts to evict pods at 95%. Two things had grown without anybody noticing:

- **Tempo:** 13 GB in a volume declared with 3 GB. It had a retention of 7 days, but three corrupt blocks had stopped the cleanup a month before. The `local-path` storage does not enforce the size of a volume.
- **The logs of the laptop:** 4 GB of systemd journal, without a limit, and almost 1 GB more in the files where rsyslog repeats it. They were only rotated by time.

A limit in days is not a limit: it depends on how much is written, and on a cleanup that can stop.

## Decision

1. **Logs, telemetry and backups have a limit in size,** which holds even when a cleanup fails. The data of the owner (photos, files, databases) has none: an app that cannot save is worse than an alert about the disk.
2. **The journal of every host has one,** from the role `log_limits`: 500 MB on the laptop and on the cloud nodes, and 100 MB on the NAS, whose system is on a USB stick. In RAM the limit is 64 MB, which is what the NAS uses today. The Raspberry Pi keeps its 32 MB (`control_node_logging`).
3. **A service writes to the journal, not to a file of its own.** A file that has to exist is rotated by size: `log_limits` sets a global `maxsize` in logrotate, 50 MB or 10 MB on the NAS, which also reaches the files of the system packages.
4. **The volumes of the cluster come next,** in their own pull request, because it moves volumes. Until then the rule only covers what Ansible configures on the hosts.

## Rejected alternatives

- **No local journal on the laptop, since Loki has it:** the collector keeps its queue in memory, so what happens while the cluster is down would be lost. That is when the journal is needed.
- **Accepting a retention in days plus an alert:** simpler, but nothing stops the growth while nobody reads the alert.

## Consequences

- A busy day shortens the history of the local journal.
- logrotate runs once a day, so a log file can pass its limit until the next run.
- The drop-in files of journald are named `99-*`. The one of the Raspberry Pi was `10-*`, and Raspberry Pi OS overrode it: its journal was in RAM and lost on every reboot.
- The containers already had a limit: the kubelet rotates their logs at 10 MB, with 5 files, and the Docker of the `claude` user lives in a disk image of a fixed size ([026](026-claude-code-remote-control.md)).
- The test reads the Ansible files. It does not see a program that writes a log of its own because of how it was built.
