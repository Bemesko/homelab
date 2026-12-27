# Immich (photos from the NAS)

Immich shows the NAS photos and videos **read-only** as an External Library. The data it generates (thumbnails, previews, transcodes and daily database dumps) lives in its own folder on the NAS. Postgres lives on the laptop disk. See [ADR 005](../adr/005-immich-nas-nfs.md).

## 1. NAS: NFS exports in OMV (once, through the openmediavault UI)

The playbook does not change what openmediavault owns, such as these exports; it only checks what you configure here. What it does change on the NAS is in [Syncthing on the NAS](syncthing.md).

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

## 2. Inventory (`ansible/inventory/local.yaml`)

Fill in the variables from `inventory.example.yaml`: `nas_storage_enabled: true`, `nas_storage_host` and `nas_storage_exports.{photos,data,obsidian,natsidian,keepass,nextcloud,home_assistant,backups}`, which are the `/export/...` paths (`photos` and `data` are the two above, `backups` holds the [database backups](postgres-backups.md), and the others are described in each app's section). Do this **before** the first `make apply` with Immich. PVCs are immutable, and with `nas_storage_enabled: false` they would be created on `local-path`.

Then run `make plan` and `make apply`. The `nas_storage` role checks the exports with `showmount` and test-mounts each one, including a write to `immich-data`. If something is wrong in OMV, it fails before creating the PVs.

## 3. First access

1. Open `https://fotos.<your-tailnet>` and create the admin user.
2. Under **Administration → External Libraries → Create**, add the import path `/mnt/nas/fotos` and click *Scan*.
   - If the photos export is the disk root, use one import path per subfolder (e.g. `/mnt/nas/fotos/<folder>`) instead of `/mnt/nas/fotos`. That keeps `immich-data`, which is on the same disk, out of the library; otherwise Immich would index the thumbnails it generates itself.
   - Use *Exclusion patterns* to skip what is not a photo, such as system backups (e.g. `**/*backup-windows*/**`, `**/lost+found/**`).
   - Libraries live in the database, not in `immich.configuration`, so they are managed through the UI.

Server settings come from `kubernetes/values/immich.yaml` (`immich.configuration`), and the settings in it are read-only in the UI. To change something (enable ML, the scan schedule), edit the file and push.

**Sign-in with Tailscale** ([ADR 031](../adr/031-sso-tsidp.md)). Immich reads one config file, so an init container joins the plain settings above to the `oauth` block of the SOPS Secret `immich-sso` (written by `scripts/sso-clients.sh`, which also holds the client secret) before the server starts. The login page gets a **Login with Tailscale** button next to the password form, which stays. A person who signs in for the first time gets an account, unless an Immich user with **the same e-mail as their Tailscale account** exists: then it is linked to it, with its photos and its role (the role is not changed by the sign-in). For the phone app, add `https://fotos.<your-tailnet>` as the server and use the same button; the app returns through `app.immich:///oauth-callback`, which is registered (not tried yet).
