# homelab

Bootstrap and configuration of a **single-node k3s** cluster on a personal laptop (Ubuntu 26.04).
Everything is applied **remotely**: Ansible runs on the **control node**, a Raspberry Pi ([ADR 016](docs/adr/016-control-node-raspberry-pi.md)), and connects to the laptop over SSH through the tailnet.

```
Pi (control)   ──ssh over Tailscale──▶  laptop (Ubuntu 26.04)
  ansible + sops/age                      k3s
                                           └─ ArgoCD (app-of-apps, GitOps from this repo)
                                               ├─ tailscale-operator  → Ingress on the tailnet
                                               ├─ argocd (self-managed) → https://argocd.<your-tailnet>
                                               ├─ tsidp                 → sign-in with Tailscale (https://idp.<your-tailnet>)
                                               ├─ observability         → https://grafana.<your-tailnet> (OpenTelemetry, Prometheus, Loki, Tempo)
                                               ├─ cloudnative-pg        → every Postgres, backed up to RustFS on the NAS
                                               ├─ immich                → https://fotos.<your-tailnet>
                                               │    └─ NFS (tailnet) ──▶ openmediavault NAS (photos ro, immich-data rw)
                                               ├─ home-assistant        → https://casa.<your-tailnet> (/config on the NAS, recorder on CNPG)
                                               ├─ nextcloud             → https://nextcloud.<your-tailnet> (files on the NAS)
                                               ├─ obsidian, natsidian, keepass → one browser app each (files on the NAS)
                                               ├─ lan-proxy             → the vaults, KeePass and Nextcloud on the home network
                                               └─ catalog (other repos from the org/Bemesko, one AppProject each)
                                                    └─ <owner>/<app> @ vX.Y.Z → deploy/base + the platform → https://<app>.<your-tailnet>
```

## Safety guarantees

- **No lockout.** A role changes Tailscale, SSH, the firewall or the network of a host only after `lan_guard` logs in to it over the home network, without the tailnet, and with a timer that undoes the change. An architecture test checks both ([ADR 038](docs/adr/038-second-way-in-and-nas.md)). Today only `host_network` does it ([ADR 017](docs/adr/017-notebook-wired-network.md)).
- **Nothing identifiable in the repo.** The real inventory lives in `ansible/inventory/local.yaml` (ignored by git and blocked by a hook). The tailnet name (`*.ts.net`) is discovered at runtime and blocked by gitleaks. Kubeconfigs live in `~/.kube/`.
- **Secrets with SOPS + age.** The control node holds its own age key, and a separate recovery key lives only in the password manager (see [ADR 016](docs/adr/016-control-node-raspberry-pi.md)). Ansible decrypts on the controller and creates the bootstrap Secrets with `no_log` (see [ADR 002](docs/adr/002-sops-age-secrets.md)). App secrets are committed encrypted next to the app, and ArgoCD decrypts them with KSOPS using the cluster's own age key (see [ADR 004](docs/adr/004-ksops.md)).
- **The laptops never suspend, and a power outage never takes anything down without warning.** The `power` role (cluster laptop and NAS; see [ADR 012](docs/adr/012-power-management.md)):
  - ignores the lid in `systemd-logind` and masks the sleep targets;
  - locks GNOME so it does not suspend on inactivity;
  - runs a guard that, without external power, warns (alert `host-on-battery`) and shuts down at 10% battery;
  - powering back on: both BIOSes ignore the RTC alarm, so the control node sends Wake-on-LAN packets after its own boot (see [Wake-on-LAN](#wake-on-lan-hosts-back-after-a-power-cut-issue-23), ADR 018). If a host still stays off, open the Acer lid or press the NAS button by hand.
  - Charge limit: neither firmware supports one (the ADR records what was tried).
- **Ubuntu updates without surprises.** The `os_updates` role runs unattended-upgrades at 05:15 with idle CPU and I/O priority, and takes the kernel (`linux-*`) out of the automatic run: kernels only through `make kernel-upgrade`, which reboots and validates the cluster. See [ADR 010](docs/adr/010-notebook-os-updates.md).
- **Versions pinned with sha256** for k3s (installer), helm, kubectl, k9s, sops, age, Tailscale, the OpenTelemetry collector, kubeconform, kube-linter and kustomize (one sha256 per architecture, x86_64 and aarch64). The hello-world image is pinned by digest.
- **One source per version.** Chart versions live only in [kubernetes/apps/values.yaml](kubernetes/apps/values.yaml), which Ansible also reads during the bootstrap.

## Prerequisites (once)

### 1. Tools

On the control node, `make control-node` installs the runtime tools for you (see [Control node](#control-node-raspberry-pi)). On a development machine (Linux x86_64, for example WSL):

```bash
make deps                 # tools with pinned version/sha256 in ~/.local/bin + Ansible collections
pre-commit install
```

`make deps` installs everything on x86_64 and only the runtime tools (no pre-commit, ansible-lint or kubeconform) on aarch64. The repo can live under `/mnt/c/...`. The `Makefile` exports `ANSIBLE_CONFIG`, because under `/mnt/c` Ansible ignores the `ansible.cfg` of a world-writable directory. Commit **from WSL** so the hooks run; if one slips through, the CI `lint` job runs the same hooks.

### 2. SSH access to the laptop

The control node's own SSH key is authorized by Ansible (`make control-access`, add only; see [Control node](#control-node-raspberry-pi)). For a first machine that has no key on the hosts yet, `ssh-copy-id` still works:

```bash
ssh-copy-id <user>@<magicdns-hostname>
cp ansible/inventory/inventory.example.yaml ansible/inventory/local.yaml   # and fill it in
```

### 3. age keys

Each machine that edits secrets has its own age identity, and one **recovery** key exists only in the password manager. The control node creates its identity itself (`make control-node` prints its public key). Create the recovery key once:

```bash
age-keygen   # public key (age1...) → .sops.yaml, `recovery`; private key (AGE-SECRET-KEY-1...) → password manager only
```

Never commit or paste the private part. Every public key goes in `.sops.yaml`, followed by `sops updatekeys <file>` on each `*.sops.yaml`. Without a private key that is a recipient, the secrets cannot be decrypted.

### 4. Tailscale (admin console)

1. In the policy, under `tagOwners`, add:
   ```json
   "tag:k8s-operator": ["autogroup:admin"],
   "tag:k8s": ["tag:k8s-operator"]
   ```
2. Under Trust credentials, create an **OAuth client** with the *Devices Core* and *Auth Keys* (write) scopes and the `tag:k8s-operator` tag.
3. Under DNS, keep **MagicDNS** and **HTTPS Certificates** enabled.
4. For the control node, add `"tag:control-node": ["autogroup:admin"]` under `tagOwners`, then create a **tagged, pre-authorized auth key** (Settings → Keys) with that tag. It goes in `ansible/secrets/secrets.sops.yaml` as `tailscale_auth_key`; it is only used while the Pi is not logged in.

### 5. Secrets

```bash
cp ansible/secrets/secrets.example.yaml ansible/secrets/secrets.sops.yaml
sops ansible/secrets/secrets.sops.yaml   # fill in the OAuth client id/secret and the control node's tailscale_auth_key
```

If the file already exists in plain text, encrypt it with `sops --encrypt --in-place ...`. The `sops-encrypted` hook blocks committing a decrypted file.

Also fill in `sops_age_cluster_key` with the cluster's age private key, which KSOPS uses. Generate it with `age-keygen` and put the matching public key in `.sops.yaml`, in the `kubernetes/` rule.

## Control node (Raspberry Pi)

The playbooks run from a Raspberry Pi 3B (Debian 13, aarch64, wired, on the tailnet with `tag:control-node`). Why and what it costs: [ADR 016](docs/adr/016-control-node-raspberry-pi.md). Everything on it is Ansible (`ansible/control-node.yaml`):

| Role | What it sets up |
|---|---|
| `control_node_base` | system updates, `unattended-upgrades`, `log2ram`, no swap |
| `control_node_tailscale` | pinned arm64 Tailscale; joins the tailnet with `tailscale_auth_key` |
| `control_node_ssh` | SSH password login for the operator, only from the tailnet and the home network (keys work everywhere) |
| `control_node_keys` | the Pi's SSH key and age identity; trusts the laptop's and the NAS's SSH host keys over the tailnet |
| `control_node_toolchain` | a checkout of this repo, the runtime tools, a copy of `local.yaml` |
| `control_node_logging` | persistent journal (32 MB) and rotation of the Ansible log |
| `homelab_ops` | the short list of commands the Claude session of the laptop may run here ([ADR 040](docs/adr/040-claude-operates-the-homelab.md)) |
| `wol_sender` | Wake-on-LAN packets to the hosts after its own boot ([ADR 018](docs/adr/018-wake-on-lan-from-control-node.md)) |
| `control_node_restore_drill` | a weekly timer for the [restore drill](docs/runbooks/restore-postgres.md#scheduled-drill) of the database backups ([ADR 035](docs/adr/035-scheduled-restore-drill.md)) |
| `otel_host_agent` | collector that ships the Ansible runs to the cluster stack |

### Day to day

SSH into the Pi over the tailnet (`ssh <user>@<pi-magicdns-name>`; with the Pi user's password from the tailnet or the home network, or with a key) and run the usual targets from its checkout (`~/homelab`): `make plan`, `make apply`, `make idempotency`, `make kubeconfig`; on the Pi `~/.kube/config` is a link to `~/.kube/notebook.yaml`, so plain `kubectl`/`helm` reach the cluster. Edit secrets there too (`sops ansible/secrets/secrets.sops.yaml`). Every run is also written to the journal as `homelab-ansible` and traced; a run that ends with `failed=` or `unreachable=` above zero raises the `control-node-apply-failed` alert, and `control-node-silent` fires if the Pi stops reporting.

`make control-node` also refreshes the Pi's checkout (`git_revision`, `main`) and the tools. On the Pi it runs on the local machine; from another machine it connects over SSH.

### Rebuild runbook

Rebuilding the Pi needs only this repo and the password manager (`local.yaml`, the recovery key, 2FA codes). **This runbook has not been executed end to end yet** (ADR 016); fix it where reality differs.

1. Flash Raspberry Pi OS Lite 64-bit (Debian 13) with Raspberry Pi Imager: hostname, user, SSH by public key of the machine that will bootstrap it, ethernet connected.
2. On a machine that has this repo, `local.yaml` (from the password manager) and a private age key that is a recipient (the recovery key from the password manager works: `export SOPS_AGE_KEY_FILE=<file with the recovery key>`), run `make control-node`. It sets everything up and joins the tailnet. If `tailscale_auth_key` is used or expired, create a new tagged key (see [Tailscale](#4-tailscale-admin-console)) and store it with `sops ansible/secrets/secrets.sops.yaml`.
3. The new Pi has a **new** age identity and SSH key. Take the age public key printed by the play, replace the old Pi's in `.sops.yaml`, run `sops updatekeys <file>` on every `*.sops.yaml` (with the recovery key), then `make control-access` to authorize the new SSH key. Remove the old Pi's key from the hosts' `authorized_keys` by hand: Ansible never removes keys.
4. On the new Pi: `make plan`.

## Notebook network (wired first, issue #24)

The cluster laptop uses its Ethernet port when the cable is connected, and Wi-Fi stays as the standby. The `host_network` role does this on the Ansible side ([ADR 017](docs/adr/017-notebook-wired-network.md)):

- **DHCP on the wired port,** through `/etc/netplan/60-homelab-ethernet.yaml`. The change is validated, applied and then checked: the default route, a ping to the router through the cable, and Tailscale. A failed check restores the previous profile at once. A transient timer does the same if Ansible loses its connection.
- **Wi-Fi power saving off,** in `/etc/NetworkManager/conf.d/homelab-wifi-powersave.conf`.
- **k3s node IP is the laptop's tailnet address,** so it does not change when the default route moves. The k3s unit starts after the Tailscale daemon.

Enable it in `ansible/inventory/local.yaml`, under the `notebook` host, with `host_network_enabled: true`. Then, with someone at home, run it from `main` (`make` applies the checked-out branch to the real hosts):

```bash
make plan    # review: netplan, NetworkManager, k3s config and the k3s unit drop-in
make apply   # k3s restarts once
```

**Failover test** (repeat it after changing the cable, the router or the role):

1. The default route goes through the cable: `ip -4 route show default` lists `dev enp2s0f1` first. `NetworkManager --print-config | grep -i powersave` shows `2`. `kubectl get node -o wide` shows the tailnet address as INTERNAL-IP.
2. With the cable connected, turn the Wi-Fi radio off: `sudo nmcli radio wifi off` (without `sudo` it answers "Not authorized"). From another device on the tailnet, check `ssh` to the laptop and `kubectl get nodes`. If the SSH session drops, the tailnet should still work through the cable; reconnect and check.
3. Turn the radio back on: `sudo nmcli radio wifi on`.

**To undo by hand** (disabling the role does not remove these files):

```bash
sudo rm /etc/netplan/60-homelab-ethernet.yaml /etc/NetworkManager/conf.d/homelab-wifi-powersave.conf
sudo netplan apply
sudo nmcli general reload conf
```

## Wake-on-LAN (hosts back after a power cut, issue #23)

After a power cut, the control node (the Pi) boots when the power returns. Its boot sends a Wake-on-LAN magic packet to each host that does not answer a ping, every minute, for 15 minutes. Why and the risks: [ADR 018](docs/adr/018-wake-on-lan-from-control-node.md).

**Hardware (once, with someone at home):**

1. **Addresses:** the control node pings each host's LAN address, so it must not change. Open the router's DHCP server page, note its range, and pick two free addresses **outside** it.
   - **Laptop:** in `local.yaml`, under `notebook`, set `host_network_static_address: "<ip>/24"` and `host_network_static_gateway: <router-ip>`, with the same `<ip>` in `wol_sender_address`. The `host_network` role applies it, with the rollback.
   - **NAS:** in the OMV UI, *Network* → *Interfaces* → edit the wired interface → IPv4 method **Static IP**, with the address, the netmask and the router as gateway. Ansible does not touch the NAS network. Do it with someone at home: a typo costs the NAS its LAN.
2. **NAS (ThinkPad T400):** BIOS (F1 at boot) → *Config* → *Network* → **Wake On LAN** (`AC Only` is enough). Then in the OMV UI: *Network* → *Interfaces* → edit the wired interface → tick **Wake on LAN**. Check on the NAS: `ethtool <interface> | grep Wake-on` shows `g`.
3. **Laptop (Acer A515-51G):** BIOS (F2) → *Main* → **Wake on LAN** = *Enabled* (keep *Lid Open Resume*). The Linux side is set by Ansible (`host_network`, `wakeonlan: true`); check it with `sudo ethtool enp2s0f1 | grep Wake-on` (it shows `g`). The cable must be connected: Wi-Fi does not wake from power off.
4. Note each wired MAC (`ip -br link`) and LAN address (`ip -br addr`).
5. **Control node power:** the Pi's boot is the signal that the power is back, so it must lose power with the house. Plug it into its own wall adapter (5 V, 2.5 A), **not** into a UPS and not into the USB port of a modem that has one. The modem's USB port also leaves it undervoltage (`vcgencmd get_throttled` should show `0x0`).

**Inventory** (`ansible/inventory/local.yaml`, not versioned):

- under the `notebook` and `nas` hosts: `wol_sender_mac: <mac>` and `wol_sender_address: <lan-ip>`;
- under the `control` host: `wol_sender_enabled: true`.

Then run `make control-node` on the Pi from `main` (`make` applies the checked-out branch). It enables the boot unit `homelab-wol.service`; it never starts it, so a playbook run sends nothing. Check with `journalctl -t homelab-wol` on the Pi.

**Tests** (all passed on 2026-11-23, see [ADR 018](docs/adr/018-wake-on-lan-from-control-node.md); repeat them after changing a host, its BIOS or the network):

1. Cold start, one host at a time: switch it off **through the operating system** (`sudo systemctl poweroff`; never from the BIOS setup or by holding the power button, which leaves the network card unarmed), then on the Pi run `/usr/local/sbin/homelab-wol` (the same script as at boot). The NAS came back within 2 to 6 minutes, and the laptop's node was `Ready` in about 3, with all pods ready about 9 minutes after its boot.
2. Full power cut: switch both hosts off through the operating system (the laptop first, because it mounts the NAS over NFS), remove the NAS battery so it is a real no-power case, shut the Pi down cleanly, cut the mains for about 3 minutes and bring it back. The Pi boots, `homelab-wol` starts, and both hosts return with nobody touching them (`journalctl -t homelab-wol` on the Pi shows the packets). Put the NAS battery back afterwards. This does not cover an abrupt power loss: a NAS that loses power while running does not wake, so keep its battery connected.

## Claude Code on the laptop (Remote Control)

Claude Code runs on the cluster laptop in Remote Control mode, as a service of a dedicated `claude` user (sudo for one command only, rootless Docker, limited cluster access), so the apps and this repo can be worked on from the claude.ai app. Design, limits and the **accepted risk** (the owner's token can merge to `main`, so the limits are guards against accidents, not a security barrier): [ADR 026](docs/adr/026-claude-code-remote-control.md). Off by default.

1. On the Pi, in `ansible/inventory/local.yaml` (laptop host): `claude_code_enabled: true` and `claude_code_denied_addresses` (the control node and the NAS, tailnet and LAN addresses) and `claude_code_allowed_addresses` (typically the tailnet ranges): the `claude` user reaches the public internet, the loopback and what you list, nothing else (see `inventory.example.yaml`). When you allow the whole tailnet ranges, `claude_code_denied_addresses` must list **both the IPv4 and the IPv6 tailnet addresses** of the control node and the NAS (and their LAN addresses): one left out is reachable. Then `make plan` and `make apply`. `systemd-container` is installed at the version of the `systemd` that is already on the laptop, so the first apply does not upgrade `systemd`; if that exact version has left the archive, the role falls back to the current one, which upgrades `systemd`, `udev`, `systemd-resolved` and `libpam-systemd` (it says so in the run): read the package list in `make plan`.
2. On the laptop: `sudo machinectl shell claude@`, `cd ~/workspace`, `claude auth login`.
3. Run `claude remote-control` once (accept the workspace trust and the enable prompts), stop it with Ctrl+C, then `systemctl --user start claude-remote-control`.
4. One fine-grained GitHub token per owner (`Bemesko` and `bernats-homelab`) with only Contents, Pull requests and Issues. Configure `gh` and git, clone the repositories into `~/workspace`; in the homelab clone run `SETUP_SKIP_APT=1 ./scripts/setup-control-node.sh --full`.
5. When the `homelab` environment shows on claude.ai, close any `claude remote-control` you started by hand.

Containers resolve names through `claude_code_docker_dns` (MagicDNS and Cloudflare with the tailnet, Cloudflare only without it: public lookups from containers go to Cloudflare); `100.100.100.100` needs the tailnet range in `claude_code_allowed_addresses`. Published ports (`-p`) listen on loopback only, on every network Docker creates; Docker networks that existed before this setting must be recreated, and an explicit `-p 0.0.0.0:...` still exposes the port. Any process of the `claude` user that listens on all interfaces is reachable from the allowed ranges and from public IPv6.

The sessions can query metrics, logs and traces and read the journal of the laptop; what they may do on their own, and what still needs the owner, is in [ADR 040](docs/adr/040-claude-operates-the-homelab.md).

Never execute anything from `/srv/claude-shared` (the folder the two users share): the other user can put anything there. Read the diff since the last apply before every `make apply`.

**Status and errors:** `sudo systemctl --user -M claude@ status claude-remote-control` for the unit, and `sudo journalctl _SYSTEMD_USER_UNIT=claude-remote-control.service -e` for the log. The log holds only the timestamped events and errors (the status screen redraws, which come in bursts of about 6 lines a second, are filtered out: [ADR 026](docs/adr/026-claude-code-remote-control.md#the-journal-of-remote-control)), so a silent log is normal when idle. If the unit is active but the `homelab` environment does not show up on claude.ai, stop the service and run `claude remote-control` by hand to see the screen.

**Turning it off:** `sudo systemctl --user -M claude@ disable --now claude-remote-control` and revoke the tokens. `claude_code_enabled: false` neither uninstalls nor stops anything; the full removal is in the ADR.

## Cloud worker nodes (free tiers, issue #44)

Free-tier VMs join the cluster as k3s **agents** ([ADR 029](docs/adr/029-cloud-worker-nodes-free-tier.md)): an Oracle Always Free Ampere A1 (arm64, 2 OCPU / 12 GB). The control plane stays on the notebook. Nothing is created until you run the steps below.

0. **Oracle account:** create a *Free Tier* account and **do not upgrade it to Pay As You Go**: a free-only tenancy cannot create paid resources, so it cannot be billed (the card is only for verification). Oracle has no hard spending cap on upgraded accounts, only budget alerts ([ADR 029](docs/adr/029-cloud-worker-nodes-free-tier.md#billing-and-spending-limits-oracle)). Choose the home region carefully: it cannot be changed, and Always Free resources only exist there.
1. **Tailscale admin console** (policy): add `"tag:homelab-cloud": ["autogroup:admin"]` under `tagOwners`, and an ACL that lets that tag reach only the notebook (tcp 6443 and 10250, udp 8472) and the otel gateway, and the control node reach the tag (ssh). Create a **one-use, pre-authorized key with the shortest expiry the console offers**, tagged `tag:homelab-cloud`, for each VM.
2. **Secrets, on the Pi:**
   - `sops ansible/secrets/secrets.sops.yaml`: set `k3s_agent_token` (`openssl rand -hex 32`).
   - Oracle: `sops infra/oracle/secrets.sops.yaml` with `TF_VAR_tenancy_ocid`, `TF_VAR_user_ocid`, `TF_VAR_api_key_fingerprint`, `TF_VAR_api_private_key`, `TF_VAR_region` (the **home** region), `TF_VAR_tailscale_auth_key`, `TF_VAR_ssh_public_keys` (JSON list with the control node's public key) and `TF_VAR_state_passphrase`.
3. **Create the VM:** `make oracle-plan`, then `make oracle-apply` (on "Out of host capacity" retry later or change `availability_domain_index`). The VM shows up in `tailscale status` with the tag within a couple of minutes.
4. **Join the cluster:** add the VM to the `k3s_agent` group of `ansible/inventory/local.yaml` (see `inventory.example.yaml`: MagicDNS name, `cloud_provider`), then `make plan` and `make apply`. The first apply restarts k3s on the notebook once (the new `agent-token`).
5. **Check:** `kubectl get nodes -o wide` shows the node Ready with the taint and the `node.homelab/*` labels; a test pod with the toleration below resolves DNS and reaches a Service on the notebook; a second `make apply` gives `changed=0`.

Run something on the cloud nodes (stateless, no NAS, no `local-path`):

```yaml
spec:
  nodeSelector:
    node.homelab/location: cloud
    kubernetes.io/arch: arm64   # drop it for multi-arch images
  tolerations:
    - {key: node.homelab/location, operator: Equal, value: cloud, effect: NoSchedule}
```

**Remove a node:** `kubectl drain <node> --ignore-daemonsets --delete-emptydir-data`, `kubectl delete node <node>`, `make reset` (it also asks about the agents), take the host out of `local.yaml`, remove `prevent_destroy` in `infra/<provider>/main.tf` and `tofu destroy`.

## Immich (photos from the NAS)

Immich shows the NAS photos and videos **read-only** as an External Library. The data it generates (thumbnails, previews, transcodes and daily database dumps) lives in its own folder on the NAS. Postgres lives on the laptop disk. See [ADR 005](docs/adr/005-immich-nas-nfs.md).

### 1. NAS: NFS exports in OMV (once, through the openmediavault UI)

The playbook does not change what openmediavault owns, such as these exports; it only checks what you configure here. What it does change on the NAS is in [Syncthing on the NAS](#syncthing-on-the-nas).

1. **Services → NFS → Settings**: tick *Enabled*, click *Save* and apply the changes (yellow banner).
2. **Storage → Shared Folders**: create the `immich-data` folder on the disk with free space (Immich writes about 12 to 70 GB there). The photos folder must already exist. If the photos are spread across the disk, it can be the shared folder for the disk root; in that case, see the import paths in step 3.
3. Find the UID/GID of the files' owner, for the squash. For example, under **Users → Users** check the UID of your user (usually `1000`); the OMV `users` group is GID `100`.
4. **Services → NFS → Shares → Create**, twice:

   | Shared folder | Client | Permission | Extra options |
   |---|---|---|---|
   | (photos folder) | `<laptop Tailscale IP>/32` | Read-only | `subtree_check,all_squash,anonuid=<uid>,anongid=<gid>` |
   | `immich-data` | `<laptop Tailscale IP>/32` | Read/Write | `subtree_check,all_squash,anonuid=<uid>,anongid=<gid>` |

   To find the laptop's Tailscale IP, run `tailscale ip -4` on it. `all_squash` makes Immich (which runs as root in the container) write as your user.
5. Apply the changes. The exports show up as `/export/<folder>`.

### 2. Inventory (`ansible/inventory/local.yaml`)

Fill in the variables from `inventory.example.yaml`: `nas_storage_enabled: true`, `nas_storage_host` and `nas_storage_exports.{photos,data,obsidian,natsidian,keepass,nextcloud,home_assistant,backups}`, which are the `/export/...` paths (`photos` and `data` are the two above, `backups` holds the [database backups](#database-backup-and-restore), and the others are described in each app's section). Do this **before** the first `make apply` with Immich. PVCs are immutable, and with `nas_storage_enabled: false` they would be created on `local-path`.

Then run `make plan` and `make apply`. The `nas_storage` role checks the exports with `showmount` and test-mounts each one, including a write to `immich-data`. If something is wrong in OMV, it fails before creating the PVs.

### 3. First access

1. Open `https://fotos.<your-tailnet>` and create the admin user.
2. Under **Administration → External Libraries → Create**, add the import path `/mnt/nas/fotos` and click *Scan*.
   - If the photos export is the disk root, use one import path per subfolder (e.g. `/mnt/nas/fotos/<folder>`) instead of `/mnt/nas/fotos`. That keeps `immich-data`, which is on the same disk, out of the library; otherwise Immich would index the thumbnails it generates itself.
   - Use *Exclusion patterns* to skip what is not a photo, such as system backups (e.g. `**/*backup-windows*/**`, `**/lost+found/**`).
   - Libraries live in the database, not in `immich.configuration`, so they are managed through the UI.

Server settings come from `kubernetes/values/immich.yaml` (`immich.configuration`), and the settings in it are read-only in the UI. To change something (enable ML, the scan schedule), edit the file and push.

**Sign-in with Tailscale** ([ADR 031](docs/adr/031-sso-tsidp.md)). Immich reads one config file, so an init container joins the plain settings above to the `oauth` block of the SOPS Secret `immich-sso` (written by `scripts/sso-clients.sh`, which also holds the client secret) before the server starts. The login page gets a **Login with Tailscale** button next to the password form, which stays. A person who signs in for the first time gets an account, unless an Immich user with **the same e-mail as their Tailscale account** exists: then it is linked to it, with its photos and its role (the role is not changed by the sign-in). For the phone app, add `https://fotos.<your-tailnet>` as the server and use the same button; the app returns through `app.immich:///oauth-callback`, which is registered (not tried yet).

### Database backup and restore

Every Postgres (Immich, Home Assistant, Nextcloud and the external apps) is backed up by CloudNativePG through the Barman Cloud plugin to RustFS, whose data lives on the NAS (`cnpg-backups`, inside the replicated area). See [ADR 014](docs/adr/014-postgres-backups-barman-rustfs.md).

- **What is kept:**
  - WAL archived continuously (at most every 5 min while there are writes);
  - a base backup every day, at different times (UTC: nextcloud 01:40, immich 02:00, home-assistant 02:20, bernats-finances 03:00; the apps of the catalog get a slot from their name, between 02:00 and 04:59);
  - a 14-day window for restoring to any point in time.
- **Status:**
  - `kubectl -n <ns> get cluster <cluster> -o jsonpath='{.status.conditions[?(@.type=="ContinuousArchiving")].message}'`
  - `kubectl -n <ns> get backups`
  - The recovery window is in `kubectl -n <ns> get objectstore <cluster>-backup -o jsonpath='{.status}'`.
- **Alerts:** archiving failing for 15 min, a base backup older than 26 h and a database older than 26 h that never had one, in `base/alerts/backups.yaml` (UI only); the email comes from the `data-protection` SLO ([ADR 024](docs/adr/024-slo-based-alerting.md)).
- **Restore:** `make restore-drill APP=<namespace>` rehearses a point-in-time restore; `make restore APP=<namespace> [TARGET_TIME=...]` restores next to the original. See the [runbook](docs/runbooks/restore-postgres.md). Moving an app with data to the catalog is `make move-app` ([runbook](docs/runbooks/move-app-to-catalog.md)).
- **First test** (by hand, 2026-11-21): Immich identical (72 tables, 252,198 rows); Home Assistant PITR stopped exactly at the target.
- **Old Immich dumps:** Immich's own `pg_dump` (in `immich-data/backups`) is off. The files there are from before ADR 014 and can be removed by hand.

## Obsidian in the browser (vaults on the NAS)

The Obsidian desktop app runs in the cluster ([linuxserver/obsidian](https://docs.linuxserver.io/images/docker-obsidian/)), one instance per vault. Each vault lives on the NAS, mounted over NFS, and the app state (`/config`) lives on the laptop disk. Each instance has its own user and password. Through the tailnet each one sits behind its own sign-in with Tailscale, open only to the vault's owner ([Single sign-on](#single-sign-on-tsidp-issue-38), step 5); [on the home network](#on-the-home-network-without-tailscale) it is still the user and password.

| Vault | Address | Vault path in Obsidian | NAS export key | Decision |
|---|---|---|---|---|
| `borbsidian` | `https://borbsidian.<your-tailnet>` | `/vaults/borbsidian` | `obsidian` | [ADR 006](docs/adr/006-obsidian-nas-nfs.md) |
| `natsidian` | `https://natsidian.<your-tailnet>` | `/vaults/natsidian` | `natsidian` | [ADR 022](docs/adr/022-second-obsidian-instance.md) |

A pod is only ready while its vault answers over NFS ([ADR 025](docs/adr/025-storage-aware-readiness.md)): a page answering `502` with the pod `Running` but not ready means the NAS or the export is the problem, not Obsidian.

The steps below set up `borbsidian`; the second vault is in its own subsection after them.

1. **NAS (OMV UI):** create the vault's shared folder (it can point to an existing folder) and an NFS share, **Read/Write**, for `<laptop Tailscale IP>/32` with `subtree_check,all_squash,anonuid=<uid>,anongid=<gid>`, like `immich-data`. Put the path in `nas_storage_exports.obsidian` and run `make apply`.
2. **Password:** the user and password are in `kubernetes/workloads/obsidian/overlays/tailscale/auth.sops.yaml`:
   ```bash
   sops -d kubernetes/workloads/obsidian/overlays/tailscale/auth.sops.yaml
   ```
   To change the password, run `sops edit` on the same file and push.
3. **First access:** in Obsidian, use *Open folder as vault* on `/vaults/borbsidian`. The choice is saved in `/config`.

### Second vault (`natsidian`)

Same stack as `borbsidian`, with its own namespace, user and password ([ADR 022](docs/adr/022-second-obsidian-instance.md)).

1. **NAS (OMV UI):** create the vault's shared folder **inside `data-with-backup`**, so the NAS replica (the OMV Rsync job, ADR 019) and the off-site backup include it. Then create an NFS share, **Read/Write**, for the same `<laptop Tailscale IP>/32` with the same options as above. Put its path in `nas_storage_exports.natsidian` and run `make plan` and `make apply`. PVCs are immutable, so the share and the export must exist before the first sync.
2. **One-time copy:** copy the vault from the other computer into the shared folder, including the hidden `.obsidian` folder, with the files owned by the squash user (`1000:100`). After the copy, edit the vault only in the browser instance, and keep the original as a backup without editing it.
3. **Password:** the user (`CUSTOM_USER`) and password (`PASSWORD`) are in `kubernetes/workloads/natsidian/overlays/tailscale/auth.sops.yaml`:
   ```bash
   sops -d kubernetes/workloads/natsidian/overlays/tailscale/auth.sops.yaml
   ```
   To change the password, run `sops edit` on the same file and push.
4. **First access:** at `https://natsidian.<your-tailnet>`, use *Open folder as vault* on `/vaults/natsidian`.

**Editing in several places.** Over NFS, the cluster's Obsidian is not notified of changes made from other devices (Syncthing, SMB), because inotify does not cross NFS. Edit in one place at a time. When you come back to the browser Obsidian, run *Reload app without saving* (command palette) before editing, so you do not overwrite the newer version.

### On the home network, without Tailscale

Computers at home reach both vaults with the same user and password ([ADR 027](docs/adr/027-obsidian-lan-access.md)):

| Vault | Address | When DuckDNS or the internet is down |
|---|---|---|
| `borbsidian` | `https://borbsidian.<name>.duckdns.org` | `https://<laptop LAN IP>:30001` |
| `natsidian` | `https://natsidian.<name>.duckdns.org` | `https://<laptop LAN IP>:30002` |

The first address has a Let's Encrypt certificate, obtained by the `lan-proxy` app. The address by IP uses the container's self-signed certificate: accept the browser warning once per vault and computer. Plain HTTP does not work.

1. **DuckDNS:** on [duckdns.org](https://www.duckdns.org), create a subdomain and set its IP, by hand, to the laptop's fixed LAN address (the field filled in automatically is the public address). Copy the account token.
2. **Secret:** on the Pi, run `sops kubernetes/workloads/lan-proxy/overlays/tailscale/duckdns.sops.yaml` with the content below, then commit and push:
   ```yaml
   apiVersion: v1
   kind: Secret
   metadata:
     name: lan-proxy-duckdns
   type: Opaque
   stringData:
     DUCKDNS_TOKEN: <token>
     LAN_DOMAIN: <name>.duckdns.org
     ACME_EMAIL: <e-mail sent to Let's Encrypt>
   ```
3. **Check:** `kubectl -n lan-proxy logs deploy/lan-proxy` shows no ACME error, and `curl -sI https://borbsidian.<name>.duckdns.org/` from a computer at home answers `401` without `-k`. If the issuance failed because DuckDNS did not answer, run `kubectl -n lan-proxy rollout restart deployment/lan-proxy`; do not repeat it in a row (Let's Encrypt rate limits).

If a name does not resolve at home but `dig @1.1.1.1` answers, the router is blocking public names that point to private addresses (DNS rebind protection): allow `duckdns.org` there.

### Syncthing on the NAS

The vault reaches the phone through the NAS's Syncthing. OMV does not manage it through its UI, so Ansible does ([ADR 011](docs/adr/011-syncthing-nas-ansible.md)). Ansible also sets the power management of the NAS (`nas_power_enabled`, [ADR 012](docs/adr/012-power-management.md)), the size limit of its logs ([ADR 039](docs/adr/039-size-limits-on-disk.md)) and `homelab-ops` ([ADR 040](docs/adr/040-claude-operates-the-homelab.md)). It never writes what OMV owns ([ADR 038](docs/adr/038-second-way-in-and-nas.md)).

- **Inventory:** fill in the `nas` group from `inventory.example.yaml`. It takes `ansible_user: root`, `nas_syncthing_home` (a directory on the data disk, off the system USB stick), `nas_syncthing_devices` and `nas_syncthing_folders`.
  - `nas_syncthing_devices` is the **complete** list: a device that is not in it is removed.
  - A folder outside `nas_syncthing_folders` is not deleted; it only produces a warning.
- **SSH:** the control node's key must be in the NAS's `/root/.ssh/authorized_keys` (`make control-access` adds it), and the NAS host key in the control node's `known_hosts` (the `control_node_keys` role scans it). `host_key_checking` stays on.
- **Apply:** `make plan` and `make apply`. The second play (`hosts: nas`) installs the `.deb` pinned in `group_vars/all` and enables `syncthing@<user>` at boot. Then it applies options, devices and folders through the REST API. Any change made through the GUI to those items reverts to the inventory on the next apply.
- **Pair a new device:** add its ID to `nas_syncthing_devices` (and to the folder's `devices`), run `make apply` and accept on the other side.
- **GUI:** listens only on `127.0.0.1:8384`. To open it in the browser:
  ```bash
  ssh -L 8384:127.0.0.1:8384 root@<nas>
  ```
  Then open `http://localhost:8384`.

## KeePassXC in the browser (the database on the NAS)

The `.kdbx` on the NAS opens in KeePassXC running in the cluster, from any browser, without installing KeePass on the device ([ADR 034](docs/adr/034-keepassxc-in-the-browser.md)). The file stays a normal `.kdbx`: the KeePassXC applications keep opening it.

| Where | Address |
|---|---|
| Tailnet (Tailscale sign-in) | `https://keepass.<your-tailnet>` |
| Home network | `https://keepass.<name>.duckdns.org` (user and password below) |
| Home network, DuckDNS or internet down | `https://<laptop LAN IP>:30003` (self-signed certificate) |

1. **NAS (OMV UI):** share the **folder** that holds the `.kdbx` (not only the file: KeePassXC saves through a temporary file) with an NFS share, **Read/Write**, for `<laptop Tailscale IP>/32` with `subtree_check,all_squash,anonuid=<uid>,anongid=<gid>`, like the Obsidian vaults. Put the path in `nas_storage_exports.keepass` of `local.yaml` and run `make apply`.
2. **Secrets (on the Pi):** the files in `kubernetes/workloads/keepass/overlays/tailscale/` are committed encrypted. Read the home network user and password with `sops -d kubernetes/workloads/keepass/overlays/tailscale/auth.sops.yaml`. Then, **on the pull request's branch and before merging it**, run `scripts/sso-clients.sh <your-tailnet>.ts.net --owner keepass=<e-mail>` and commit what it lists: until `keepass-sso` is filled in, the tailnet address stays closed (the proxy does not start); the home network address works.
3. **Probes (after the app is up):** the SLO `secrets` reads them ([ADR 024](docs/adr/024-slo-based-alerting.md)). In `ansible/inventory/local.yaml` add `keepass` (`/oauth2/auth`, 4xx) and `keepass-pod` (`https://<laptop-lan-ip>:30003/`, 4xx, `insecure_skip_verify: true`) like in `inventory.example.yaml`, and run `make control-node`.
4. **First access:** in KeePassXC use *Open Database* on `/data/keepass/<file>.kdbx`. In *Settings → Security* turn on the lock after inactivity and the clipboard clearing.

Edit the database in one place at a time: NFS does not carry change notifications, so the browser does not see a save made elsewhere until the file is reopened.

## Nextcloud (files from the NAS)

Nextcloud gives Bernardo and Natalia a Google Drive-like interface (web, desktop and phone apps, WebDAV) over the NAS, plus Calendar, Contacts, Tasks and Deck. The users' own files live in a dedicated export; the SSD root of the NAS appears as a **read-only** External Storage. Photos stay in Immich. See [ADR 030](docs/adr/030-nextcloud.md).

### 1. NAS: the `nextcloud` export (once, in the OMV UI)

Create a shared folder **inside `data-with-backup`** (so the NAS replica and the off-site backup include it) and an NFS share, **Read/Write**, for the laptop's Tailscale IP `/32`, with the same options as the other exports. The folder must be writable by uid/gid **33** (`www-data`): either make it the owner, or add `all_squash,anonuid=33,anongid=33` to the share's extra options. The SSD root (the `photos` export) must be readable by uid 33. Nextcloud keeps the users' files in a `data` folder inside it, created on the first start. PVCs are immutable, so the export must exist before the first sync.

### 2. Inventory (`ansible/inventory/local.yaml`)

Add `nas_storage_exports.nextcloud` (the `/export/...` path), then `make plan` and `make apply`. The availability probe runs on the control node, not on the laptop: once Nextcloud answers, add the `nextcloud` entry of `otel_host_agent_http_probes` (see `inventory.example.yaml`, host `control`) to the Pi's `local.yaml` and run `make control-node` there. It feeds the `files` SLO.

### 3. Secrets (once, on the Pi)

The passwords were generated and encrypted with the PR. Set the domains Nextcloud accepts and the RustFS key of its database backups:

```bash
scripts/nextcloud-secrets.sh nextcloud.<your-tailnet> nextcloud.<name>.duckdns.org
git add -p && git commit
```

Read the password of `admin` (the local account; the people sign in with Tailscale, see *Single sign-on*) with:

```bash
sops -d kubernetes/workloads/nextcloud/overlays/tailscale/credentials.sops.yaml
```

The first password only seeds `admin` on the first start; change it in the UI afterwards.

### 4. Use it

- **Web:** `https://nextcloud.<your-tailnet>`, or `https://nextcloud.<name>.duckdns.org` on the home network (the DuckDNS wildcard already resolves it).
- **Desktop app:** the Nextcloud client, with *Virtual files* so nothing is downloaded until opened. Server address: one of the two URLs above.
- **Phone:** the Nextcloud app for files. For Calendar and Contacts on Android, DAVx5 against the same URL; on iOS, the CalDAV/CardDAV account with `https://<server>/remote.php/dav`. Photos keep going through the Immich app.
- **WebDAV mount:** `https://<server>/remote.php/dav/files/<user>/`, with an app password (Settings > Security).
- **The SSD root** is the folder *NAS SSD*, visible to the group `homelab-users` (everyone who signs in with Tailscale) and read-only.

## Home Assistant (bridge for the Alexa shopping list)

Home Assistant runs in the cluster and opens at `https://casa.<your-tailnet>`. Its `configuration.yaml` comes from Git ([kubernetes/workloads/home-assistant/base/configuration.yaml](kubernetes/workloads/home-assistant/base/configuration.yaml)); the rest of `/config` lives on the NAS and the history in Postgres (CNPG). On the laptop it uses `hostNetwork` (LAN discovery; it also answers on `<laptop IP>:8123`) and the host's Bluetooth over D-Bus. See [ADR 009](docs/adr/009-home-assistant.md).

1. **NAS (OMV UI):** create the `home-assistant` shared folder and an NFS share, **Read/Write**, for `<laptop Tailscale IP>/32` with the same options as `immich-data`. Put the path in `nas_storage_exports.home_assistant` and run `make plan` and `make apply`.
2. **First access (directly, without the proxy):** open `http://<laptop IP>:8123` (LAN or the laptop's Tailscale IP; it works because of `hostNetwork`) and create the owner user. Through `https://casa.<your-tailnet>` HA answers 400 until the next step.
3. **Trust the Tailscale proxy:** since 2026.8 the HTTP config is UI-only (the `http:` block in YAML is ignored). Under *Settings → System → Network → HTTP server*, turn on *Trust X-Forwarded-For*, put `10.42.0.0/16` in *Trusted proxies* and save. HA restarts and asks for confirmation: **confirm within 5 minutes, still through the direct access**, or it rolls back to the previous config. After that, `https://casa.<your-tailnet>` works.
4. **Alexa:** enable authenticator-app 2FA on the Amazon account (SMS does not work) and add the **Alexa Devices** integration under *Settings → Devices & services*. The shopping list becomes a `todo` entity. Then, under *Alexa Devices → ⋮ → System options*, **turn off "Enable polling for changes"**: with polling on, Amazon returns 429 (Too Many Requests) every few cycles and every entity goes `unavailable`. The lists stay in sync both ways, because they arrive by push.
5. **grocery-ops:** create a `grocery-ops` user in HA, generate a *long-lived access token* in its profile and store it with `sops kubernetes/workloads/apps/grocery-ops/alexa.sops.yaml`. The app calls `http://home-assistant.home-assistant.svc:8123` (contract in ADR 009).

6. **Sign in with Tailscale (optional, docs/adr/031):** after `scripts/sso-clients.sh` has run on the Pi, the login page has a *Tailscale* button (new users, administrator only for the `homelab-admins` group, at the first login). On the phone app it shows a 6-digit code and an address to open on another device. The local login stays as the emergency access and for the `grocery-ops` user.

## NAS off-site backup (restic → Hetzner Storage Box)

Every day at 04:00 the `restic-backup` CronJob (namespace `backup`) sends the root of the NAS SSD to a Hetzner Storage Box BX11. It reads over read-only NFS, sends over SFTP with restic encryption and keeps 7 daily, 4 weekly and 6 monthly snapshots. The Storage Box also takes 7 daily snapshots of its own. OpenTofu creates the box (`infra/hetzner/`), with the state encrypted in git. See [ADR 019](docs/adr/019-offsite-backup-hetzner-restic.md).

**It is off by default.** The scaffolding (OpenTofu in `infra/hetzner/`, the `backup` workload, the alerts) is in the repo, but `offsiteBackup.enabled` is `false` in `kubernetes/apps/values.yaml`, so ArgoCD does not create the `backup` Application and nothing is billed until you create the box. Run the steps below from the control node (the Pi), where the age key lives.

The restic SSH key (`infra/hetzner/restic_ed25519.pub` + SOPS Secret) and the repository password are already in the repo. To go live:

1. **Store the restic password in the password manager.** Without it the backup cannot be recovered:
   ```bash
   sops -d kubernetes/workloads/backup/overlays/nas/restic.sops.yaml | grep RESTIC_PASSWORD
   ```
2. **Hetzner token:** create a *Read & Write* token in the Hetzner Console project and save it as `HCLOUD_TOKEN`:
   ```bash
   sops edit infra/hetzner/secrets.sops.yaml
   ```
3. **Create the box** (this starts billing; `apply` asks for confirmation):
   ```bash
   make tofu-plan
   ```
   ```bash
   make tofu-apply
   ```
   Commit `infra/hetzner/terraform.tfstate`. It comes out encrypted; check with `grep -c '"password"' infra/hetzner/terraform.tfstate`, which must print 0.
4. **Fill in the repository and known_hosts** in the restic Secret, then commit:
   ```bash
   make backup-secret
   ```
5. **NAS PV:** `make plan` and `make apply` create the `backup-source` PV. It is the same export as the photos, with no change on OMV.
6. **Activate**, in one PR: set `offsiteBackup.enabled: true` in `kubernetes/apps/values.yaml` and remove the two `isPaused: true` lines from `kubernetes/workloads/observability/base/alerts/backup.yaml`. After the merge ArgoCD creates the `backup` Application.
7. **First run:** after ArgoCD syncs, start the initial upload without waiting for 04:00:
   ```bash
   kubectl -n backup create job --from=cronjob/restic-backup restic-initial
   ```
   It takes days. Each run is cut at 22h and the next day's run picks up where it stopped; until then the `backup-offsite-stale` alert stays firing.

**Restore** (from the control node, with `restic` installed):
```bash
sops -d kubernetes/workloads/backup/overlays/nas/restic.sops.yaml > /tmp/restic.yaml
```
From `/tmp/restic.yaml`, write `id_ed25519` (mode 600), `known_hosts` and the password to files and run `restic -r <RESTIC_REPOSITORY> -o sftp.args="-i <key> -o UserKnownHostsFile=<known_hosts>" snapshots`. Then use `restore latest --target <dir>` (with `--include` for one folder) or `mount`. Delete the files in `/tmp` when done. If the repository was deleted or corrupted, first restore a Storage Box snapshot in the Hetzner console.

## Observability (OpenTelemetry + Grafana)

Logs, metrics and traces from the cluster, the laptop and the NAS arrive over OTLP at the `otel-gateway` and go on to Prometheus, Loki and Tempo, all in the `observability` namespace. See [ADR 008](docs/adr/008-observability-otel-lgtm.md). Kubernetes metrics follow the Prometheus format (kube-state-metrics and cAdvisor, scraped by the `otel-agent`), which feeds OpenCost: see [ADR 013](docs/adr/013-kubernetes-metrics-prometheus-semantics.md).

- **Access:** `https://grafana.<your-tailnet>`. The admin user and password are in SOPS:
  ```bash
  sops -d --extract '["stringData"]["admin-password"]' kubernetes/workloads/observability/overlays/tailscale/grafana-admin.sops.yaml
  ```
- **Email alerts (Gmail):** create an [app password](https://myaccount.google.com/apppasswords) and fill in `GF_SMTP_USER`, `GF_SMTP_PASSWORD`, `GF_SMTP_FROM_ADDRESS` and `ALERT_EMAIL_TO`. Also set `GF_SMTP_ENABLED` to `"true"`:
  ```bash
  sops edit kubernetes/workloads/observability/overlays/tailscale/grafana-smtp.sops.yaml
  ```
  Push. Then, under *Alerting → Contact points → email*, use *Test* to confirm. The rules live in `kubernetes/workloads/observability/base/alerts/`.
- **Dead-man's switch ([ADR 023](docs/adr/023-dead-mans-switch.md)):** Grafana pings an external service every 5 minutes, and the service emails when the pings stop. To turn it on:
  1. In [Healthchecks.io](https://healthchecks.io), create a check with a period of 5 minutes and a grace time of 10 minutes, with your email as its notification. Copy its ping URL.
  2. On the control node, in a branch, put the URL in `HEARTBEAT_URL` and open a PR. Never leave the value empty (`grafana://noop` turns the switch off): Grafana would not start.
     ```bash
     sops edit kubernetes/workloads/observability/overlays/tailscale/grafana-heartbeat.sops.yaml
     ```
  3. After ArgoCD syncs the merge, Grafana restarts by itself (Reloader, [ADR 032](docs/adr/032-reloader.md)) and reads the new value. The check turns green within a few minutes.

  **When the email arrives**, the cluster can no longer warn you: check that the house has power and internet, then that the laptop answers on the LAN, then Grafana and Prometheus (`kubectl -n observability get pods`). The alert *Heartbeat (always firing)* is expected to be firing.
- **Laptop (journald and host metrics):** the `otel_host_agent` role installs `otelcol-contrib` as a service. Enable it in `local.yaml`, as a host var, with `otel_host_agent_enabled: true` and `otel_host_agent_endpoint: otel:4317`, and run `make apply`.
- **NAS (through the OMV UI, once):**
  1. Install omv-extras and the `openmediavault-compose` plugin. Under *Services → Compose → Settings*, point *Compose Files* and the *Docker storage* to folders on the SSD, **not** on the system USB stick.
  2. Under *Services → Compose → Files*, create the `otel-collector` stack by pasting the contents of [`hosts/nas/otel-collector/compose.yaml`](hosts/nas/otel-collector/compose.yaml) (the config is embedded) and click *Up*. If the NAS does not use the tailnet's MagicDNS, set `OTEL_GATEWAY=otel.<your-tailnet>:4317` in the stack's `.env`. For the capacity alerts (`base/alerts/nas.yaml`), also set `NAS_PRIMARY_MOUNT` (data disk) and `NAS_REPLICA_MOUNT` (backup replica disk) in the `.env`, with the mount path from *Storage → File Systems* (e.g. `/srv/dev-disk-by-uuid-...`). The same stack runs `smartctl-exporter` (disk SMART) and reads `/var/log/rsync.log` from the OMV Rsync jobs: the replica history stays 30 days in Loki (`service_name="nas-rsync"`) and shows up in the *Hosts → NAS - Replication and disks* dashboard. The alert "replica without a successful run in 26h" fires until the first job runs after the deploy.
  3. Under *Diagnostics → System Logs → Remote* (the name varies with the OMV version), send syslog to `127.0.0.1`, port `5140`, TCP.
  4. The NAS shows up in Grafana with `job="nas-host"` (metrics) and `service_name="nas-host"` (logs). After that, the OMV graphs (*System → Monitoring*) can be turned off: collectd/rrd would only write to the USB stick for nothing.
- **Costs (OpenCost):** `https://opencost.<your-tailnet>` shows the cost per namespace, pod and node, and the Grafana dashboard *Costs → OpenCost / Overview* uses the same metrics. The UI has no login: only devices on the tailnet can reach it. Prices come from OpenCost's `default.json` (GCP us-central1 reference, in USD): what matters is the proportion between apps, not the absolute amount.
- **SLOs and what sends email** ([ADR 024](docs/adr/024-slo-based-alerting.md)): email comes from the error budget of the journeys (photos, notes, files, Home Assistant, secrets, sign-in, own apps, data protection, observability) burning, plus a few hardware and "someone has to act" alerts; the other rules are `info`. The *Observability → SLOs* dashboard shows the budget left per journey and where the platform spends it.
  - Specs in `kubernetes/workloads/observability/base/slos/specs/`; after editing one run `scripts/generate-slos.sh` (the rules in `slos/rules/` are generated). `scripts/test-slos.sh` runs the promtool tests. A new journey needs no new alert rule.
  - The probes run on the control node: copy `otel_host_agent_http_probes` and `otel_host_agent_tcp_probes` from `inventory.example.yaml` to the Pi's `ansible/inventory/local.yaml`, then `make control-node`. Keep the probe names.
- **Community dashboards and alerts:** Grafana comes with ready-made folders: *Overview* (the wallboard below), *Hosts* (laptop and NAS), *Kubernetes* (namespaces and pods), *Costs* (OpenCost), *Apps* (ArgoCD, CloudNativePG and Immich), *Observability* (OTel collectors, Loki, Tempo and Prometheus), *Network* (CoreDNS) and *Logs*. They are versioned in `kubernetes/workloads/observability/base/dashboards/`, with version and sha256 in `dashboards.lock`; the community ones are adjusted to our metrics by jq patches. The alert rules (`base/alerts/`) derive from community rules, with `severity` `critical`, `warning` or `info`.
  ```bash
  scripts/vendor-dashboards.sh --check        # offline: what is versioned matches the lock
  scripts/vendor-dashboards.sh --update       # bump a dashboard version (edit the lock first)
  scripts/check-dashboard-metrics.py kubernetes/workloads/observability/base/dashboards --prometheus http://localhost:9090
  ```
  The last command (run it with `kubectl port-forward` to Prometheus) lists the metrics used by the dashboards that Prometheus does not have. Run it after every collector upgrade too: OTel names change between versions.
- **Retention:** metrics for 30 days (or 6 GB), logs for 14 days and traces for 7 days, all on the laptop disk. Loki (6 GB) and Tempo (5 GB) are on disks of a fixed size ([ADR 039](docs/adr/039-size-limits-on-disk.md)).
- **Instrumenting an app:** send OTLP to `otel-agent.observability.svc:4317` (gRPC) or `:4318` (HTTP).

### Wallboard (always-on screen)

*Overview → Homelab wallboard* is a single pane of glass for a 1920x1080 screen: overall status, journeys and error budgets, firing alerts, hosts, cluster, backups, and aggregated logs and traces. It lives in `kubernetes/workloads/observability/base/dashboards/Overview/wallboard.json`.

- **Open it:** on a device on the tailnet, with the browser in full screen, `https://grafana.<your-tailnet>/d/homelab-wallboard?kiosk&refresh=1m`. Anonymous access is off: log in once with a user that only has the Viewer role (create it in *Administration → Users*), not with the admin. Grafana ends sessions after a while, so expect to log in again from time to time.
- **Reading it:** colour appears only on problems. *Data missing* means the metrics, the SLOs or the alert states are not arriving, so do not trust the rest of the screen.
- **Alert states:** the status and the counts read `GRAFANA_ALERTS`, which Grafana writes to Prometheus (`unified_alerting.state_history` in `kubernetes/values/grafana.yaml`). The always-firing heartbeat rule doubles as the sign that this works.
- **Limit:** Grafana runs on the laptop, so the screen cannot report that the laptop is down. That is the dead-man's switch above.

## Single sign-on (tsidp, issue #38)

One list of people for every app: the tailnet. [tsidp](https://github.com/tailscale/tsidp) is an OIDC server that runs as a node of the tailnet (`https://idp.<your-tailnet>`) and tells the apps who the person is from their Tailscale identity. Why it and not Dex, Keycloak or Authentik, and what is still unverified: [ADR 031](docs/adr/031-sso-tsidp.md). **Status: the provider is deployed; Grafana, ArgoCD, Nextcloud and Immich sign in with it, the tailnet address of both Obsidian vaults is behind it, and Home Assistant has a Tailscale button next to its local login** (the apps of the catalog, like grocery-ops, get theirs from the platform; bernats-finances follows, see the ADR).

### 1. Tailscale admin console (once)

1. Under `tagOwners`, add `"tag:idp": ["autogroup:admin"]`.
2. Create a **tagged (`tag:idp`), pre-authorized, reusable auth key** (Settings → Keys). It goes in `ansible/secrets/secrets.sops.yaml` as `tsidp_auth_key` (edit it on the Pi); `make apply` creates the Secret `tsidp/tsidp-auth`. Without the key the tsidp pod simply waits.
3. In the policy, add a grant that opens the admin UI to the owner only (the UI and the client registration are denied by default). The shape comes from the tsidp README and the schema may change: check it there before pasting.
   ```json
   "grants": [{
     "src": ["autogroup:admin"],
     "dst": ["tag:idp"],
     "app": {"tailscale.com/cap/tsidp": [{"allow_admin_ui": true, "allow_dcr": true}]}
   }]
   ```
   Every tailnet device that signs in to an app also needs network access to `tag:idp` on port 443: add it to your policy.
4. **Who is an administrator.** The apps read a `groups` claim that the policy adds to the ID token with `extraClaims` (tested: both claims reach the token). Two more grants, one for everybody and one for the owners; the groups are only names the apps agree on, not Tailscale groups:
   ```json
   {
     "src": ["autogroup:member"],
     "dst": ["tag:idp"],
     "app": {"tailscale.com/cap/tsidp": [{
       "users": ["*"], "resources": ["*"],
       "extraClaims": {"groups": ["homelab-users"], "email_verified": true}
     }]}
   },
   {
     "src": ["you@example.com"],
     "dst": ["tag:idp"],
     "app": {"tailscale.com/cap/tsidp": [{
       "users": ["*"], "resources": ["*"],
       "extraClaims": {"groups": ["homelab-admins"]}
     }]}
   }
   ```
   A person in both grants gets both groups. `homelab-admins` is Admin in Grafana and `role:admin` in ArgoCD; everybody else is a Viewer / `role:readonly`. Add another owner by adding their e-mail to the `src` of the second grant (this is in the console, not in the repository, until [#164](https://github.com/Bemesko/homelab/issues/164)).

### 2. A new person

Invite them to the tailnet. They sign in to each app with the "Tailscale" button and get the default role (viewer). Extra rights (admin in Grafana and ArgoCD) come from the `homelab-admins` group: add their e-mail to the owners' grant (step 1.4). Removing someone from the tailnet cuts them from everything.

### 3. If the SSO is down

Every app keeps its local admin account: Grafana (`admin`, Secret `grafana-admin`), ArgoCD (`admin`, `argocd-initial-admin-secret`), Immich (the password form) and Nextcloud (the local form on its login page). Restarting the provider is deleting its pod: `kubectl -n tsidp delete pod -l app.kubernetes.io/name=tsidp`.

### 4. Losing the state (`tsidp-state` PVC, `make reset`)

The node identity and the signing keys live in the PVC. There is no backup of PVCs (Barman only covers Postgres). Recovery: delete the old `idp` machine in the Tailscale console (otherwise the new one becomes `idp-1` and the issuer URL changes) and let the pod register again. The OIDC clients are loaded from the SOPS Secret `tsidp-clients` on every start, so there is nothing to register again.

### 5. Turn on the sign-in (Grafana, ArgoCD, Nextcloud, Immich and the Obsidian vaults)

1. `make apply` once, so the root Application learns the tailnet name (`tailnetDomain`).
2. On the Pi: `git pull`, then `scripts/sso-clients.sh <your-tailnet>.ts.net --owner borbsidian=<e-mail> --owner natsidian=<e-mail>` (the e-mail the owner of each vault signs in to Tailscale with; it is kept in SOPS, and the option is only needed the first time or to change the owner). **Do it on the pull request's branch, before merging it**: until the Secrets `obsidian-sso` are filled in, the tailnet address of the vaults is closed (the proxy does not start; the home network address keeps working). It generates the client ids and secrets, writes them to `grafana-sso.sops.yaml`, `argocd-sso.sops.yaml`, `nextcloud-sso.sops.yaml`, `immich-sso.sops.yaml` and the tsidp clients file, and never prints them. It also removes the old e-mail rule for Grafana administrators (the group decides now). Commit the files it lists and merge.
3. After ArgoCD syncs, nothing to restart by hand: [Reloader](docs/adr/032-reloader.md) restarts tsidp, Grafana, Nextcloud and Immich when their Secrets change (Nextcloud takes a few minutes; its start hook registers the sign-in). To check: `kubectl -n tsidp get pods -w`, or `kubectl -n reloader logs deploy/reloader-reloader`. ArgoCD reloads its own settings; if the button fails, `kubectl -n argocd rollout restart deploy/argocd-server`.
4. Open Grafana, ArgoCD, Nextcloud and Immich (by the tailnet address): each login page has a **Sign in with Tailscale** button next to the local form, which stays. Clients created by hand in the tsidp admin UI are replaced by this file on the next start (delete the test client).
5. `--rotate` generates new credentials; run it and commit: the apps restart again by themselves.
6. **Obsidian.** Opening `https://borbsidian.<your-tailnet>` goes straight to the Tailscale sign-in, and only the owner's e-mail gets through (anyone else sees *Forbidden*). The vault's own user and password are no longer typed: the proxy sends them. If the password in `auth.sops.yaml` changes, run the script again (without `--rotate`) so the proxy sends the new one. If the provider is down the proxy cannot start after a restart: use the home network address (basic auth), or restart it with `kubectl -n obsidian rollout restart deploy/obsidian-sso` once the provider is back. A new vault owner: `scripts/sso-clients.sh <your-tailnet>.ts.net --owner <vault>=<new e-mail>`.
7. **Before merging, update the probes** (the SLO `notes` reads them, [ADR 024](docs/adr/024-slo-based-alerting.md)). The old probe of a vault expected the basic auth's 401 on `/`, which now redirects to the sign-in and counts as a failure (this is what made the first attempt, PR #180, burn the SLO for 30 minutes and get reverted). In `ansible/inventory/local.yaml` follow `inventory.example.yaml`: `obsidian` and `natsidian` probe `/oauth2/auth` (4xx), and new `obsidian-pod` and `natsidian-pod` probe the NodePorts `30001`/`30002` by LAN IP (4xx, `insecure_skip_verify: true`). Run `make control-node` and check that `probe_failures_total{probe=~"obsidian|natsidian|obsidian-pod|natsidian-pod"}` stays flat **before** merging; the new probes are green with or without the proxy.

### 6. Nextcloud: from the first local users to the people who sign in

The first versions created the local users `bernardo` and `natalia`. Nextcloud links a login to an existing user only by the user id, so each person gets a **new account named after their `preferred_username`** (the part of the Tailscale e-mail before the `@`) and the files move over. Once, per person:

1. Sign in to `https://nextcloud.<your-tailnet>` with **Log in with Tailscale**. The account is created, in the group `homelab-users`.
2. Move the files and shares of the old account (the one in the Nextcloud client is a different login, so reconnect it afterwards with the new user):
   ```bash
   kubectl -n nextcloud exec deploy/nextcloud -c nextcloud -- runuser -u www-data -- \
     php occ files:transfer-ownership <old-user> <new-user> --transfer-incoming-shares=yes
   ```
   The files land in a folder *Transferred from ...* of the new account. Calendars and contacts are not moved: export them from the old account (Calendar and Contacts settings) and import them in the new one.
3. After checking, delete the old account: `... php occ user:delete <old-user>`. The start hook does not create it again.

### 7. Pods and tailnet names

Pods cannot resolve `*.ts.net` by default. `kubernetes/workloads/coredns-custom` makes CoreDNS forward that suffix to the Tailscale resolver (`100.100.100.100`). If an app cannot reach `https://idp.<your-tailnet>`, test from a pod: `kubectl run t --rm -i --restart=Never --image=curlimages/curl -- curl -sv https://idp.<your-tailnet>/.well-known/openid-configuration`.

## App secrets (KSOPS)

1. Create the Secret in plain text next to the app, for example `kubernetes/workloads/<app>/base/<name>.sops.yaml`, and encrypt it **in place**:
   ```bash
   sops encrypt --in-place kubernetes/workloads/<app>/base/<name>.sops.yaml
   ```
   `.sops.yaml` picks the recipients by path (the Pi, the recovery key and the cluster) and encrypts only `data`/`stringData`.
2. Declare a KSOPS generator in the kustomization. The template is [secret-generator.yaml](kubernetes/workloads/hello-world/base/secret-generator.yaml):
   ```yaml
   generators:
     - secret-generator.yaml
   ```
3. Commit and push. ArgoCD decrypts while rendering and applies the Secret.

To edit it later, use `sops kubernetes/workloads/<app>/base/<name>.sops.yaml`. In pre-commit and CI, which have no key, `scripts/ksops-stub.py` stands in for KSOPS: it generates the Secret with placeholder values only to validate the structure.

The `tests/ci-age.key` key is **public** and only exists so the hello-world demo runs in the e2e. The `sops-encrypted` hook blocks any other file encrypted to it.

## Apps from other repos

Own apps live in separate repos, generated from the template [bernats-homelab/repotpl-k8s-app](https://github.com/bernats-homelab/repotpl-k8s-app). The app repo holds the code, the `Dockerfile` and kustomize in `deploy/base`; this repo holds everything that belongs to the environment. The contract between the two is [ADR 033](docs/adr/033-app-platform-contract.md): an app is **one file**, `kubernetes/apps/catalog/<name>.yaml`, pinned to a tag like the chart versions ([ADR 007](docs/adr/007-external-apps.md)).

### What the app gives and what the platform gives

| The app repo (`deploy/base`, no namespace) | This repo, from its catalog file |
|---|---|
| A Deployment and a Service `<name>` with the port `http` (80 to 8080) | The namespace and the Application of the app, in an AppProject of its own |
| `/healthz` (liveness) and `/readyz` (readiness, 200 or 503, no body) | The Postgres cluster `<name>-postgres` (CloudNativePG) **with a backup that cannot be turned off**, and its S3 user in RustFS |
| `DATABASE_URL` from the Secret `<name>-postgres-app`, key `uri` | The tailnet Ingress and the sign-in proxy (on unless the file says `sso: false` with a reason) |
| Optional `envFrom` of the ConfigMap `<name>-otel` | The OpenTelemetry settings, the probe on `/readyz`, and an availability SLO |
| The image `app-image` as a placeholder (the digest comes from the catalog) | The image digest, and the new versions (a pull request opened by the release of the app) |

The file, with the checks in [the chart schema](kubernetes/platform/app/values.schema.json) (the catalog file is the `app` value of the platform chart):

```yaml
repoURL: https://github.com/<owner>/<repo>   # bernats-homelab/* or Bemesko/*, public
targetRevision: v0.1.0                        # always a vX.Y.Z tag
imageDigest: sha256:...                       # the digest of the image built from that tag
database: {}                                  # present = Postgres + backup; optional: size, backupSchedule, restoreFrom
secrets: [<secret>]                           # optional, in one line: the app's own secrets, Secret <name>-<secret>
sso: true                                     # default; false needs `ssoReason`
host: <name>                                  # optional, the name on the tailnet
```

### Adding an app

The app repo calls the shared pipelines (`lib-app-ci` on every push, `lib-app-release` on a tag, [pipelines/README.md](pipelines/README.md)); a repository made from the template already does. Then:

1. In the app repo, push the tag `vX.Y.Z` on `main`. The release builds the image and tells this repository the tag and the digest, and `catalog-update.yaml` opens the onboarding pull request: the file `kubernetes/apps/catalog/<name>.yaml` and the SLO of the app (generated from it). Without the dispatch App in the app repo, run *Actions → catalog-update* here with the repository, the tag and the digest.
2. Edit the file on that branch if the defaults are not right (host, size of the database, `sso: false` with its reason).
3. **On the Pi, on that branch**: `scripts/app-secrets.sh <name>`. It makes the sign-in client and the backup keys (the same key in the app's Secret and in RustFS), writes `kubernetes/workloads/apps/<name>/` and prints nothing secret; re-running keeps what exists, `--rotate` makes new ones. Commit what it lists (or pass `--commit`) and push.
4. Merge the pull request. ArgoCD creates `<name>` and `<name>-platform`; Reloader restarts the proxy once its Secret syncs, and the control node picks up the probes at the next `make control-node` (it reads the same catalog).

A new version: the release job of the app starts `catalog-update.yaml` here with the tag and the digest, and it opens the pull request that changes `targetRevision` and `imageDigest` together, which merges by itself once `ci-ok` is green. Renovate does not touch the catalog, because it could not read a private image. Taking a file out of the catalog never deletes the database: the `<name>-platform` Application stays, and the cluster is deleted by hand.

Repos from the personal `Bemesko` account must be **public**, and so must their GHCR package: the GitHub App credential only covers the org. The e2e walks the whole path with the template itself as a catalog app (`smokeApp`, Ansible `external_apps_smoke_enabled=true`), without a file in the catalog.

### Apps still under `apps:` (until [ADR 033](docs/adr/033-app-platform-contract.md) phase 4)

`bernats-finances` still carries its own Postgres, backup and Ingress in its repo, and is declared in [kubernetes/apps/values.yaml](kubernetes/apps/values.yaml):

```yaml
apps:
  <name>:
    repoURL: https://github.com/<owner>/<repo>
    targetRevision: v0.1.0
```

The Application syncs `deploy/overlays/tailscale`, which ends up at `https://<name>.<your-tailnet>`. A new version is a Renovate pull request (the release asks for it), and `values.schema.json` only accepts `bernats-homelab/*` or `Bemesko/*` repos and `vX.Y.Z` tags. Do not add new apps here: an app is in the catalog or under `apps:`, never both (the chart fails).

Each of these Applications has an AppProject of its own ([ADR 007](docs/adr/007-external-apps.md)): it accepts only the repo of the app, and only its namespace. The names of the platform ([`reserved-names.yaml`](kubernetes/apps/reserved-names.yaml)) are refused.

### Private repos and images (once)

1. **GitHub App** (org → *Settings → Developer settings → GitHub Apps → New*):
   - *Repository permissions → Contents: Read-only*, no webhook;
   - install it on the org with *All repositories*. The credential covers every repo with the `https://github.com/bernats-homelab` prefix;
   - generate a *private key*.
2. **Classic PAT** with only `read:packages` (GHCR does not accept a GitHub App or a fine-grained token for pulls).
3. Fill in with `sops ansible/secrets/secrets.sops.yaml`:
   - `argocd_github_app_id`, `argocd_github_app_installation_id` and `argocd_github_app_private_key` (the whole PEM);
   - `ghcr_pull_username` and `ghcr_pull_token`.

   Then run `make plan` → `make apply`. Ansible creates the `argocd/repo-creds-bernats-homelab` Secret and `/etc/rancher/k3s/registries.yaml`; creating `registries.yaml` restarts k3s once.

Both are optional: without them, apps from public repos with public images already work.

## Usage

| Command | What it does |
|---|---|
| `make plan` | Dry-run (`--check --diff`) against the laptop |
| `make apply` | Runs `lint`, then applies |
| `make idempotency` | Re-applies and fails if anything changes |
| `make kernel-upgrade` | Installs the new kernel, reboots the laptop and only removes the old one if the node, Applications, Postgres and AppArmor are OK ([ADR 010](docs/adr/010-notebook-os-updates.md)) |
| `make kubeconfig` | Writes `~/.kube/notebook.yaml` pointing at `https://<host>.<tailnet>:6443` |
| `make reset` | Removes k3s (asks for confirmation; does not touch Tailscale or SSH) |
| `make control-node` | Configures the control node (Pi) with Ansible; on the Pi itself it runs locally ([ADR 016](docs/adr/016-control-node-raspberry-pi.md)) |
| `make control-access` | Authorizes the Pi's SSH key on the laptop and the NAS (add only) |
| `make restore-drill`, `make restore`, `make restore-clean` | Rehearse, do and clean up a Postgres restore ([runbook](docs/runbooks/restore-postgres.md)) |
| `make move-app`, `make move-app-finish`, `make move-app-undo` | Move an app with data to the catalog ([runbook](docs/runbooks/move-app-to-catalog.md)) |
| `make tofu-plan`, `make tofu-apply`, `make backup-secret` | The off-site backup box ([steps](#nas-off-site-backup-restic--hetzner-storage-box)) |
| `make oracle-plan`, `make oracle-apply` | The cloud worker node ([steps](#cloud-worker-nodes-free-tiers-issue-44)) |
| `make github-plan`, `make github-apply` | The [branch rules](#branch-rules-github) on GitHub |
| `make test` | lint + helm unittest + render/kubeconform/kube-linter |
| `make test-changed` | Only the pre-commit hooks that match the files the branch changed vs `origin/main` (quick check before pushing) |

Normal flow: `make plan` → review the diff → `make apply`.

By default the targets ask for the sudo password (`--ask-become-pass`). If sudo on the laptop does not ask for a password (`NOPASSWD`), pass `ASK_BECOME_PASS=0`, for example `make apply ASK_BECOME_PASS=0`.

```bash
export KUBECONFIG=~/.kube/notebook.yaml
kubectl -n argocd get applications
kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d
```

After the bootstrap, everything inside the cluster is **GitOps**: change `kubernetes/` and push. ArgoCD syncs on its own.

## Safety nets

### Pre-commit (WSL and CI)

| Hook | Ensures |
|---|---|
| `trailing-whitespace`, `end-of-file-fixer`, `mixed-line-ending`, `check-yaml`, `check-json`, `check-merge-conflict`, `detect-private-key` | Basic hygiene and LF |
| `gitleaks` (+ our rules in `.gitleaks.toml`), on every versioned file | No secrets, tailnet name, MAC or home network address, email or DuckDNS name in the repo |
| `sops-encrypted` | Every `*.sops.yaml` is encrypted (only `apiVersion`/`kind`/`metadata`/`type` may stay in plain text, via `unencrypted_regex`); the CI's public test key is not used outside the demo |
| `no-local-inventory`, `no-kubeconfig` | Hostname/user and kubeconfigs are not committed |
| `yamllint --strict`, `ansible-lint` (profile `production`) | YAML/Ansible quality, FQCN, `changed_when`, permissions |
| `shellcheck`, `shfmt` | Scripts |
| `architecture-tests` | The rules of the repository ([`tests/architecture/`](tests/architecture/), [ADR 037](docs/adr/037-architecture-tests.md)) |
| `actionlint`, `renovate-config-validator` | CI workflows and the Renovate configuration |
| `vendor-dashboards-check`, `alert-rules-check`, `slo-rules-check`, `slo-rules-test` | Dashboards match their lock, alert rules are well formed, the generated SLO rules are up to date and pass their tests |
| `catalog-update-test`, `homelab-ops-test`, `homelab-health-test` | Unit tests of the scripts |
| `tofu-validate` | OpenTofu format and validity |
| `helm-lint` (with `values.schema.json`), `helm-unittest` | app-of-apps chart |
| `validate-manifests` | `kubeconform -strict` (k8s 1.37 + Application CRD) and `kube-linter` |

`validate-manifests` downloads the schemas on the first run and caches them in `.cache/kubeconform`.

### CI ([.github/workflows/ci.yaml](.github/workflows/ci.yaml))

Design, measurements and the reasoning: [ADR 015](docs/adr/015-ci-flow-and-required-checks.md). The control machine tools are installed once and cached (`.github/actions/setup-tools`).

- **lint**: runs pre-commit on every file.
- **render**: runs `helm unittest` and renders the upstream charts with our values, validating everything with kubeconform.
- **checksums**: recomputes the sha256 of every version the PR changes ([ADR 021](docs/adr/021-dependency-updates-renovate.md)).
- **pipelines**: runs the shared pipelines against a fixture app, only when they or the k3s version change ([pipelines/README.md](pipelines/README.md)).
- **e2e** ([e2e.yaml](.github/workflows/e2e.yaml)): runs on a PR only when the change can affect the cluster (see `scripts/ci-changes.sh`). A change to what ArgoCD deploys (`kubernetes/values`, `kubernetes/workloads`, `kubernetes/apps/values.yaml`, except a new version of one of our own apps) runs the `full` profile, two parallel jobs (`host`, which is the `lite` profile, and `apps`, described below); a change that can only affect the host bootstrap (Ansible, `kubernetes/bootstrap`, the e2e scripts, the CI definition) runs the `lite` profile, which on the `ubuntu-26.04` runner:
  1. generates an ephemeral age key with dummy secrets;
  2. runs the full `site.yaml` with `tailscale_enabled=false`, syncing the PR's own SHA; the `root` Application renders only `argocd` and `hello-world` (`apps_minimal`, chart value `minimal`);
  3. runs the playbook again and requires **changed=0**;
  4. checks the node, that `argocd`, `root` and hello-world are Synced/Healthy, and that the demo Secret was decrypted by KSOPS;
  5. runs `reset.yaml`.
- **e2e-full** ([e2e-full.yaml](.github/workflows/e2e-full.yaml)): the `full` profile. Its `apps` job bootstraps a second cluster with everything on and checks every Application, that Postgres (CNPG + VectorChord) is ready, that Immich answers `/api/server/ping`, that the external smoke app (the `repotpl-k8s-app` template, in its own AppProject) answers `/healthz`, and that the Kubernetes metrics and the OpenCost node cost reach Prometheus (in CI, Immich uses `local-path` instead of the NAS). It runs nightly, on demand and on a PR labeled `e2e-full`, and only there the `apps` job also requires changed=0 and runs the reset with every Application installed, and the `host` job runs check mode on the configured host; those runs are a canary, not a merge gate.
- **ci-ok**: the aggregate of the jobs above (a skipped job counts as passed).

Before pushing, `make test-changed` runs the hooks only on what the branch changed.

### Branch rules (GitHub)

`main` takes only pull requests with `ci-ok` green (a skipped e2e counts as passed). The rules are code in `infra/github/` (OpenTofu, state encrypted in git; [ADR 020](docs/adr/020-github-rules-as-code.md)), never clicked in the UI. A public repository with the topic `homelab-managed` is in scope: `homelab` gets the **strict** profile (PR, `ci-ok`, no force push, no deletion; the admin can merge a PR over a red check, never push), the others the **app** profile (no force push, no deletion), so their `release.yaml` can still push to `main`. Auto-merge is on in every repository in scope: `gh pr merge --auto <PR>` merges it when `ci-ok` turns green.

```bash
gh repo edit <owner>/<repo> --add-topic homelab-managed   # new repository: put it in scope
sops edit infra/github/secrets.sops.yaml                  # TF_VAR_github_token_personal, TF_VAR_github_token_org, TF_VAR_state_passphrase
make github-plan                                          # read-only
make github-apply                                         # asks for confirmation
```

Run it on the control node, where the age key lives. After the first apply the new `terraform.tfstate` is committed through a PR. A repository created from `repotpl-k8s-app` does not inherit the topic: add it and apply again.

### Version updates (Renovate)

Renovate runs from [renovate.yaml](.github/workflows/renovate.yaml) and opens grouped pull requests, weekly for third-party versions and right after a release for our own apps; most merge by themselves once `ci-ok` is green. Pipeline pieces the app repositories share live in [pipelines/](pipelines/README.md). The repository's **Dependency Dashboard** issue lists what is pending, and ticking one of its checkboxes starts a run that opens that update outside the schedule. Rules, exceptions and the one-time GitHub Apps setup: [ADR 021](docs/adr/021-dependency-updates-renovate.md).

## Troubleshooting

- **Firewall enabled on the laptop.** The preflight warns but changes nothing. If pods cannot reach the API, open the k3s ranges manually (`10.42.0.0/16` pods, `10.43.0.0/16` services).
- **ArgoCD does not open at `https://argocd.<tailnet>`.** Check the Tailscale policy and tags and run `kubectl -n tailscale logs deploy/operator`.
- **Postgres hangs on startup, "too many clients" or a pod stuck in `Terminating`** (Ubuntu 26.04, kernel 7.0.0-42+). `dmesg` shows `apparmor="DENIED" operation="signal" ... peer="cri-containerd.apparmor.d//&unconfined"`. The `base` role installs a fixed AppArmor profile for the containers (workaround for [containerd#14485](https://github.com/containerd/containerd/issues/14485)). Run `make apply`; the profile is replaced in the kernel and also applies to running containers.
- **Rootless Docker does not start for `claude`.** `sudo systemctl --user -M claude@ status docker` and `journalctl _UID=$(id -u claude)`; on Ubuntu look for `apparmor="DENIED"` mentioning rootlesskit (the profile is `claude-code-rootlesskit`). The role installs the `iptables` package: Docker runs it inside its own network namespace, so it changes no rule on the host.
- **Ansible ignores `ansible.cfg`.** Use the `make` targets, or export `ANSIBLE_CONFIG=$PWD/ansible/ansible.cfg`.

## Layout

```
ansible/              playbooks (site, reset, control-node, kernel-upgrade, restore-postgres, move-app), roles, example/CI inventory, SOPS secrets
kubernetes/apps/      app-of-apps Helm chart (ArgoCD Applications, the ApplicationSets of the apps) + tests; catalog/ has one file per app (ADR 033)
kubernetes/platform/  charts the platform applies per app (Postgres with backup, Ingress, sign-in, telemetry) and for a restore
kubernetes/values/    values for the upstream charts
kubernetes/workloads/ workload manifests (kustomize)
kubernetes/bootstrap/ root Application (template rendered by Ansible)
hosts/nas/            files applied by hand on the NAS through the OMV UI (OTel collector)
infra/hetzner/        OpenTofu for the off-site backup Storage Box (state encrypted in git)
infra/oracle/         OpenTofu for the cloud worker node (Oracle Always Free, ADR 029); infra/cloud-init/ is its first-boot template
infra/github/         OpenTofu for the GitHub rulesets of the homelab repositories (state encrypted in git)
pipelines/            actions and scripts the app repositories use by reference
renovate/             Renovate preset shared with the app repositories
scripts/              control-node setup and checks used by pre-commit/CI (includes the KSOPS stub)
tests/ci-age.key      PUBLIC age test key for CI (only the hello-world demo)
tests/architecture/   the rules of the repository as tests (ADR 037)
docs/adr/             architecture decisions
docs/runbooks/        step by step procedures
docs/post-mortem/     incidents and what they taught
```
