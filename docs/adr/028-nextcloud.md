# 028 — Nextcloud: files from the NAS in a browser and apps

- **Status:** accepted
- **Date:** 2026-11-30

## Context

Issue [Bemesko/homelab#106](https://github.com/Bemesko/homelab/issues/106) asks for a Google Drive-like way to reach the files on the NAS, without connecting to the SMB share. Two people use it (Bernardo and Natalia), from the tailnet and from the home network. Immich ([ADR 005](005-immich-nas-nfs.md)) already owns the photos.

## Decision

- **Plain manifests (kustomize), not the Helm chart.** This is a judgment call, not a constraint: the official chart (`nextcloud/helm` 9.4.x, same Nextcloud 35.0.3) could do most of it, with an external database through `existingSecret`, hooks, a cron sidecar, `extraVolumes` and `extraEnv`. Its Redis, PostgreSQL and MariaDB subcharts are optional and off by default, but they use `bitnamilegacy/*` images, so they are not an option either way. What tipped it: the start hook is a real shell file (checked by shellcheck) instead of a string in the values, the CI/laptop split of credentials and NAS volumes is a kustomize overlay as in Home Assistant, and the CNPG cluster and Valkey would be separate manifests next to the chart anyway. Immich does use a chart, so both styles already exist in the repo. The app follows the Home Assistant layout ([ADR 009](009-home-assistant.md)): the Deployment, a CNPG database ([ADR 014](014-postgres-backups-barman-rustfs.md)) and the PVCs in separate Applications, and every image pinned by digest for Renovate ([ADR 021](021-dependency-updates-renovate.md)).
- **Apache image + a `cron` container.** Both run the same image. Background jobs run through `cron.php` every 5 minutes, so nothing waits for someone to open the page. Valkey (no persistence) holds the cache and the file locks.
- **Two kinds of files on the NAS:**

  | Data | Where | Why |
  |---|---|---|
  | The users' own files (`data/`) | NAS, new `rw` export `nextcloud` (PV `nextcloud-data`) | Nextcloud owns this tree and indexes it; it should not be edited through SMB |
  | The SSD root | NAS, the existing `photos` export, **read-only** (PV `nextcloud-ssd`), mounted as an External Storage | Browse and download what already lives on the NAS, with no copy and no change to its layout |
  | Code, `config.php`, installed apps (`/var/www/html`) | laptop disk (`local-path`) | PHP on NFS is slow; the image and the database rebuild it |
  | Postgres | laptop disk (`local-path`), backups to RustFS | a database on NFS corrupts easily |

  The External Storage is read-only on purpose: Nextcloud keeps its own file index and would not see changes made through SMB or Syncthing until the next scan, and a write through two paths could race. Its previews and sharing are off, so browsing does not make Nextcloud thumbnail the whole collection.
- **Configuration as code in a start hook** (`before-starting.sh`, run by the image's entrypoint on every start). It enables the apps (Files external storage, Calendar, Contacts, Tasks, Deck), sets the cron mode, creates the group `familia` and the users `bernardo` and `natalia` **only when missing** (a password changed in the UI is never overwritten), and creates the External Storage mount. Every step is idempotent, and the e2e runs the hook a second time and compares the result.
- **Access:** a Tailscale Ingress (`https://nextcloud.<tailnet>`) and a route in `workloads/lan-proxy` ([ADR 027](027-obsidian-lan-access.md)) at `nextcloud.<name>.duckdns.org`, covered by the existing wildcard certificate. There is **no IP fallback**: unlike the Obsidian image, this one has no HTTPS of its own, and the apps need HTTPS.
- **Secrets:** admin and user passwords, and the trusted domains, are one SOPS Secret in the `tailscale` overlay; the CI key is not used outside `hello-world`, so CI gets throwaway credentials from `workloads/nextcloud/ci`. `scripts/nextcloud-secrets.sh`, run on the Pi, sets the domains and the RustFS key of the database backups.
- **Scope of this delivery:** Files, Calendar, Contacts, Tasks and Deck. Not included: Office suites (heavy for the laptop), Photos and Memories (Immich is the photo indexer), full-text search and face recognition.
- **Photos from the phone** keep going through the Immich app. Nextcloud does not configure an automatic upload.
- **Upgrades:** Nextcloud cannot skip a major version and migrates its database on upgrade, so Renovate does not automerge majors; minors and patches do, with the e2e green.

## Rejected alternatives

- **The official Helm chart.** A reasonable alternative, as explained above; not chosen for the hook, the overlays and the extra manifests it would still need. Switching later means a `charts.nextcloud` entry in `kubernetes/apps/values.yaml` and the same PVs, database and Secret names.
- **Everything as Nextcloud primary storage, or only External Storage.** The first would force a migration of what is already on the NAS; the second would leave nowhere for the phone, the calendar and the users' own files. Both are used, each for what it does well.
- **A writable External Storage over the SSD root.** Convenient, but it hides the index problem above and puts the whole NAS one click from a mistake. It can be added later with its own export.
- **Redis from the Bitnami chart or the `redis` image.** Valkey is the same protocol without the licence change.

## Consequences

- **Changes made outside Nextcloud** (SMB, Syncthing) show up in the read-only mount when a folder is opened (`filesystem_check_changes`), not instantly, and are not searchable by content.
- **The first start needs the internet** to install the apps from the Nextcloud app store. Later starts do not, because the apps live in the `nextcloud-html` volume; a failing hook keeps the pod from becoming Ready.
- **A `make reset`** loses `/var/www/html` and the database. The image recreates the code, the database comes back through the Barman backup, and the files stay on the NAS. The start hook recreates the users only if the database is empty.
- **Uid 33.** The `nextcloud` export must be writable by uid/gid 33 (`www-data`), and the SSD root must be readable by it.
- **The apps from the app store** are not pinned by digest: their versions follow the Nextcloud release, and their updates go through the app store, outside Renovate.
- **No e2e of the NAS path.** CI uses `local-path` and has no SSD root, so the External Storage mount is covered only on the laptop (`nas_storage` assert and test mount).
- **HTTP in the pod network.** The probes and the LAN proxy talk plain HTTP to the Service; only the Tailscale and DuckDNS edges terminate TLS.
