# KeePassXC in the browser (the database on the NAS)

The `.kdbx` on the NAS opens in KeePassXC running in the cluster, from any browser, without installing KeePass on the device ([ADR 034](../adr/034-keepassxc-in-the-browser.md)). The file stays a normal `.kdbx`: the KeePassXC applications keep opening it.

| Where | Address |
|---|---|
| Tailnet (Tailscale sign-in) | `https://keepass.<your-tailnet>` |
| Home network | `https://keepass.<name>.duckdns.org` (user and password below) |
| Home network, DuckDNS or internet down | `https://<laptop LAN IP>:30003` (self-signed certificate) |

1. **NAS (OMV UI):** share the **folder** that holds the `.kdbx` (not only the file: KeePassXC saves through a temporary file) with an NFS share, **Read/Write**, for `<laptop Tailscale IP>/32` with `subtree_check,all_squash,anonuid=<uid>,anongid=<gid>`, like the Obsidian vaults. Put the path in `nas_storage_exports.keepass` of `local.yaml` and run `make apply`.
2. **Secrets (on the Pi):** the files in `kubernetes/workloads/keepass/overlays/tailscale/` are committed encrypted. Read the home network user and password with `sops -d kubernetes/workloads/keepass/overlays/tailscale/auth.sops.yaml`. Then, **on the pull request's branch and before merging it**, run `scripts/sso-clients.sh <your-tailnet>.ts.net --owner keepass=<e-mail>` and commit what it lists: until `keepass-sso` is filled in, the tailnet address stays closed (the proxy does not start); the home network address works.
3. **Probes (after the app is up):** the SLO `secrets` reads them ([ADR 024](../adr/024-slo-based-alerting.md)). In `ansible/inventory/local.yaml` add `keepass` (`/oauth2/auth`, 4xx) and `keepass-pod` (`https://<laptop-lan-ip>:30003/`, 4xx, `insecure_skip_verify: true`) like in `inventory.example.yaml`, and run `make control-node`.
4. **First access:** in KeePassXC use *Open Database* on `/data/keepass/<file>.kdbx`. In *Settings → Security* turn on the lock after inactivity and the clipboard clearing.

Edit the database in one place at a time: NFS does not carry change notifications, so the browser does not see a save made elsewhere until the file is reopened.
