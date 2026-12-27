# Control node (Raspberry Pi)

The playbooks run from a Raspberry Pi 3B (Debian 13, aarch64, wired, on the tailnet with `tag:control-node`). Why and what it costs: [ADR 016](../adr/016-control-node-raspberry-pi.md). Everything on it is Ansible (`ansible/control-node.yaml`):

| Role | What it sets up |
|---|---|
| `control_node_base` | system updates, `unattended-upgrades`, `log2ram`, no swap |
| `control_node_tailscale` | pinned arm64 Tailscale; joins the tailnet with `tailscale_auth_key` |
| `control_node_ssh` | SSH password login for the operator, only from the tailnet and the home network (keys work everywhere) |
| `control_node_keys` | the Pi's SSH key and age identity; trusts the laptop's and the NAS's SSH host keys over the tailnet |
| `control_node_toolchain` | a checkout of this repo, the runtime tools, a copy of `local.yaml` |
| `control_node_logging` | persistent journal (32 MB) and rotation of the Ansible log |
| `homelab_ops` | the short list of commands the Claude session of the laptop may run here ([ADR 040](../adr/040-claude-operates-the-homelab.md)) |
| `wol_sender` | Wake-on-LAN packets to the hosts after its own boot ([ADR 018](../adr/018-wake-on-lan-from-control-node.md)) |
| `control_node_restore_drill` | a weekly timer for the [restore drill](restore-postgres.md#scheduled-drill) of the database backups ([ADR 035](../adr/035-scheduled-restore-drill.md)) |
| `otel_host_agent` | collector that ships the Ansible runs to the cluster stack |

## Day to day

SSH into the Pi over the tailnet (`ssh <user>@<pi-magicdns-name>`; with the Pi user's password from the tailnet or the home network, or with a key) and run the usual targets from its checkout (`~/homelab`): `make plan`, `make apply`, `make idempotency`, `make kubeconfig`; on the Pi `~/.kube/config` is a link to `~/.kube/notebook.yaml`, so plain `kubectl`/`helm` reach the cluster. Edit secrets there too (`sops ansible/secrets/secrets.sops.yaml`). Every run is also written to the journal as `homelab-ansible` and traced; a run that ends with `failed=` or `unreachable=` above zero raises the `control-node-apply-failed` alert, and `control-node-silent` fires if the Pi stops reporting.

`make control-node` also refreshes the Pi's checkout (`git_revision`, `main`) and the tools. On the Pi it runs on the local machine; from another machine it connects over SSH.

## Rebuild runbook

Rebuilding the Pi needs only this repo and the password manager (`local.yaml`, the recovery key, 2FA codes). **This runbook has not been executed end to end yet** (ADR 016); fix it where reality differs.

1. Flash Raspberry Pi OS Lite 64-bit (Debian 13) with Raspberry Pi Imager: hostname, user, SSH by public key of the machine that will bootstrap it, ethernet connected.
2. On a machine that has this repo, `local.yaml` (from the password manager) and a private age key that is a recipient (the recovery key from the password manager works: `export SOPS_AGE_KEY_FILE=<file with the recovery key>`), run `make control-node`. It sets everything up and joins the tailnet. If `tailscale_auth_key` is used or expired, create a new tagged key (see [Tailscale](first-setup.md#4-tailscale-admin-console)) and store it with `sops ansible/secrets/secrets.sops.yaml`.
3. The new Pi has a **new** age identity and SSH key. Take the age public key printed by the play, replace the old Pi's in `.sops.yaml`, run `sops updatekeys <file>` on every `*.sops.yaml` (with the recovery key), then `make control-access` to authorize the new SSH key. Remove the old Pi's key from the hosts' `authorized_keys` by hand: Ansible never removes keys.
4. On the new Pi: `make plan`.
