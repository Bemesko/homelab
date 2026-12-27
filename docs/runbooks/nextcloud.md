# Nextcloud (files from the NAS)

Nextcloud gives Bernardo and Natalia a Google Drive-like interface (web, desktop and phone apps, WebDAV) over the NAS, plus Calendar, Contacts, Tasks and Deck. The users' own files live in a dedicated export; the SSD root of the NAS appears as a **read-only** External Storage. Photos stay in Immich. See [ADR 030](../adr/030-nextcloud.md).

## 1. NAS: the `nextcloud` export (once, in the OMV UI)

Create a shared folder **inside `data-with-backup`** (so the NAS replica and the off-site backup include it) and an NFS share, **Read/Write**, for the laptop's Tailscale IP `/32`, with the same options as the other exports. The folder must be writable by uid/gid **33** (`www-data`): either make it the owner, or add `all_squash,anonuid=33,anongid=33` to the share's extra options. The SSD root (the `photos` export) must be readable by uid 33. Nextcloud keeps the users' files in a `data` folder inside it, created on the first start. PVCs are immutable, so the export must exist before the first sync.

## 2. Inventory (`ansible/inventory/local.yaml`)

Add `nas_storage_exports.nextcloud` (the `/export/...` path), then `make plan` and `make apply`. The availability probe runs on the control node, not on the laptop: once Nextcloud answers, add the `nextcloud` entry of `otel_host_agent_http_probes` (see `inventory.example.yaml`, host `control`) to the Pi's `local.yaml` and run `make control-node` there. It feeds the `files` SLO.

## 3. Secrets (once, on the Pi)

The passwords were generated and encrypted with the PR. Set the domains Nextcloud accepts and the RustFS key of its database backups:

```bash
scripts/nextcloud-secrets.sh nextcloud.<your-tailnet> nextcloud.<name>.duckdns.org
git add -p && git commit
```

Read the password of `admin` (the local account; the people sign in with Tailscale, see [Single sign-on](single-sign-on.md)) with:

```bash
sops -d kubernetes/workloads/nextcloud/overlays/tailscale/credentials.sops.yaml
```

The first password only seeds `admin` on the first start; change it in the UI afterwards.

## 4. Use it

- **Web:** `https://nextcloud.<your-tailnet>`, or `https://nextcloud.<name>.duckdns.org` on the home network (the DuckDNS wildcard already resolves it).
- **Desktop app:** the Nextcloud client, with *Virtual files* so nothing is downloaded until opened. Server address: one of the two URLs above.
- **Phone:** the Nextcloud app for files. For Calendar and Contacts on Android, DAVx5 against the same URL; on iOS, the CalDAV/CardDAV account with `https://<server>/remote.php/dav`. Photos keep going through the Immich app.
- **WebDAV mount:** `https://<server>/remote.php/dav/files/<user>/`, with an app password (Settings > Security).
- **The SSD root** is the folder *NAS SSD*, visible to the group `homelab-users` (everyone who signs in with Tailscale) and read-only.
