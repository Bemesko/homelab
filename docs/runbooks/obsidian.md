# Obsidian in the browser (vaults on the NAS)

The Obsidian desktop app runs in the cluster ([linuxserver/obsidian](https://docs.linuxserver.io/images/docker-obsidian/)), one instance per vault. Each vault lives on the NAS, mounted over NFS, and the app state (`/config`) lives on the laptop disk. Each instance has its own user and password. Through the tailnet each one sits behind its own sign-in with Tailscale, open only to the vault's owner ([Single sign-on](single-sign-on.md), step 5); [on the home network](#on-the-home-network-without-tailscale) it is still the user and password.

| Vault | Address | Vault path in Obsidian | NAS export key | Decision |
|---|---|---|---|---|
| `borbsidian` | `https://borbsidian.<your-tailnet>` | `/vaults/borbsidian` | `obsidian` | [ADR 006](../adr/006-obsidian-nas-nfs.md) |
| `natsidian` | `https://natsidian.<your-tailnet>` | `/vaults/natsidian` | `natsidian` | [ADR 022](../adr/022-second-obsidian-instance.md) |

A pod is only ready while its vault answers over NFS ([ADR 025](../adr/025-storage-aware-readiness.md)): a page answering `502` with the pod `Running` but not ready means the NAS or the export is the problem, not Obsidian.

The steps below set up `borbsidian`; the second vault is in its own subsection after them.

1. **NAS (OMV UI):** create the vault's shared folder (it can point to an existing folder) and an NFS share, **Read/Write**, for `<laptop Tailscale IP>/32` with `subtree_check,all_squash,anonuid=<uid>,anongid=<gid>`, like `immich-data`. Put the path in `nas_storage_exports.obsidian` and run `make apply`.
2. **Password:** the user and password are in `kubernetes/workloads/obsidian/overlays/tailscale/auth.sops.yaml`:
   ```bash
   sops -d kubernetes/workloads/obsidian/overlays/tailscale/auth.sops.yaml
   ```
   To change the password, run `sops edit` on the same file and push.
3. **First access:** in Obsidian, use *Open folder as vault* on `/vaults/borbsidian`. The choice is saved in `/config`.

## Second vault (`natsidian`)

Same stack as `borbsidian`, with its own namespace, user and password ([ADR 022](../adr/022-second-obsidian-instance.md)).

1. **NAS (OMV UI):** create the vault's shared folder **inside `data-with-backup`**, so the NAS replica (the OMV Rsync job, ADR 019) and the off-site backup include it. Then create an NFS share, **Read/Write**, for the same `<laptop Tailscale IP>/32` with the same options as above. Put its path in `nas_storage_exports.natsidian` and run `make plan` and `make apply`. PVCs are immutable, so the share and the export must exist before the first sync.
2. **One-time copy:** copy the vault from the other computer into the shared folder, including the hidden `.obsidian` folder, with the files owned by the squash user (`1000:100`). After the copy, edit the vault only in the browser instance, and keep the original as a backup without editing it.
3. **Password:** the user (`CUSTOM_USER`) and password (`PASSWORD`) are in `kubernetes/workloads/natsidian/overlays/tailscale/auth.sops.yaml`:
   ```bash
   sops -d kubernetes/workloads/natsidian/overlays/tailscale/auth.sops.yaml
   ```
   To change the password, run `sops edit` on the same file and push.
4. **First access:** at `https://natsidian.<your-tailnet>`, use *Open folder as vault* on `/vaults/natsidian`.

**Editing in several places.** Over NFS, the cluster's Obsidian is not notified of changes made from other devices (Syncthing, SMB), because inotify does not cross NFS. Edit in one place at a time. When you come back to the browser Obsidian, run *Reload app without saving* (command palette) before editing, so you do not overwrite the newer version.

## On the home network, without Tailscale

Computers at home reach both vaults with the same user and password ([ADR 027](../adr/027-obsidian-lan-access.md)):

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
