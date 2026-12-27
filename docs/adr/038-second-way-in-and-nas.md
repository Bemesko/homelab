# 038 — Ansible may change the way in, with a second one open, and the NAS outside openmediavault

- **Status:** accepted
- **Date:** 2026-12-26
- **Topic:** Control node, access and hosts
- **Updates:** [003](003-remote-control-node.md), [016](016-control-node-raspberry-pi.md) and [017](017-notebook-wired-network.md) (the `no-lockout` hook), [011](011-syncthing-nas-ansible.md) and [012](012-power-management.md) (what Ansible may change on the NAS); [026](026-claude-code-remote-control.md) (the `no-lockout` hook)
- **Issue:** #299 (rules C1, C2 and C4)
- **Enforced by:** `tests/architecture/test_access.py`

## Context

The `no-lockout` hook refused any task that touched Tailscale, SSH, the firewall or the network, because the hosts were only reached through the tailnet. Since [016](016-control-node-raspberry-pi.md) the playbooks run from the Raspberry Pi, in the same home network as the laptop and the NAS: a second way in, which nothing used. The hook also only read YAML, not templates or scripts, and any line could escape it with a `# lockout-safe` comment.

On the NAS, Ansible was limited to two roles. The reason was openmediavault, which rewrites its files from its own database, but most of the system is not in that database.

## Decision

1. **A role may change the way in to a host if it first proves the second one and then arms a rollback.**
   - The role `lan_guard` logs in to the host at its home network address, from the machine that runs Ansible, and fails before any change if it cannot. It takes the address from the host, checks that the route does not go through the tailnet, and compares the host key with the one `known_hosts` has for the tailnet name.
   - The rollback is a `systemd-run --on-active` timer on the host, as in [017](017-notebook-wired-network.md): it works even if Ansible loses both paths.
2. **`host_network` includes `lan_guard`** when the wired profile is going to change.
3. **The exceptions are a closed list**, in `tests/architecture/exceptions.yaml`: two roles that only configure the Pi, and three lines that read, install a package or add a key. The `# lockout-safe` comment is gone.
4. **On the NAS, Ansible may change anything except what openmediavault owns:** exports, Samba, mounts, network, host name, SSH server, mail, monitoring and web server. The list shrinks as #295 moves items out of it.

## Rejected alternatives

- **No rule at all:** a mistake could need a keyboard and a monitor at the machine.
- **Only Tailscale and SSH free, without a rollback:** a mistake in the firewall or the network cuts both paths at once.
- **An address in the inventory for each host:** one more value to keep right, and the host already knows it.

## Consequences

- A change to the way in only works from the home network. From outside, `lan_guard` stops it.
- The cloud nodes have no home network, so no role can change their access: it stays in cloud-init ([029](029-cloud-worker-nodes-free-tier.md)).
- The test sees that the check and the timer are there, in that order. That the timer restores the right thing is left to the review.
- The test finds the changes by their words. A module or a tool that is not in its list passes.
