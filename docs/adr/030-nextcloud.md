# 030 — Nextcloud: files from the NAS in a browser and apps

- **Status:** accepted
- **Date:** 2026-11-30

## Context

Issue [Bemesko/homelab#106](https://github.com/Bemesko/homelab/issues/106) asks for a Google Drive-like way to reach the files on the NAS, without connecting to the SMB share. Two people use it (Bernardo and Natalia), from the tailnet and from the home network. Immich ([ADR 005](005-immich-nas-nfs.md)) already owns the photos.

## Decision

- **The official Helm chart** (`nextcloud/helm`, version in `kubernetes/apps/values.yaml` like the other charts, values in `kubernetes/values/nextcloud.yaml`), the same way as Immich ([ADR 005](005-immich-nas-nfs.md)). It provides the Deployment, the Service, the cron sidecar and the probes. Its optional Redis, PostgreSQL and MariaDB subcharts stay off (they use `bitnamilegacy/*` images): the database is a CNPG cluster ([ADR 014](014-postgres-backups-barman-rustfs.md)) wired through `externalDatabase.existingSecret`, and the cache is a small Valkey Deployment. The Nextcloud image is pinned by digest in the values, and Renovate moves it apart from the chart, as with Immich ([ADR 021](021-dependency-updates-renovate.md)).
- **What stays in kustomize** (`workloads/nextcloud`, extra sources of the same Application): Valkey, the start hook as a ConfigMap (a real shell file, checked by shellcheck, mounted through `extraVolumes`), the Tailscale Ingress, the SOPS credentials and the PVCs. The chart's own `/var/www/html` PVC stays on `local-path`.
- **Cron sidecar + Valkey.** Background jobs run through `cron.php` every 5 minutes, so nothing waits for someone to open the page. Valkey (no persistence) holds the cache and the file locks.
- **Two kinds of files on the NAS:**

  | Data | Where | Why |
  |---|---|---|
  | The users' own files (`data/`) | NAS, new `rw` export `nextcloud` (PV `nextcloud-data`), a shared folder at the SSD root next to `data-with-backup`, in its `data` folder | Nextcloud owns this tree and indexes it; it should not be edited through SMB, nor sit inside the share people browse |
  | The SSD root | NAS, the existing `photos` export, **read-only** (PV `nextcloud-ssd`), mounted as an External Storage | Browse and download what already lives on the NAS, with no copy and no change to its layout |
  | Code, `config.php`, installed apps (`/var/www/html`) | laptop disk (`local-path`, the chart's PVC) | PHP on NFS is slow; the image and the database rebuild it |
  | Postgres | laptop disk (`local-path`), backups to RustFS | a database on NFS corrupts easily |

  The External Storage is read-only on purpose: Nextcloud keeps its own file index and would not see changes made through SMB or Syncthing until the next scan, and a write through two paths could race. Its previews and sharing are off, so browsing does not make Nextcloud thumbnail the whole collection.
- **Configuration as code in a start hook** (`before-starting.sh`, run by the image's entrypoint on every start). It enables the apps (Files external storage, Calendar, Contacts, Tasks, Deck), sets the cron mode, creates the group `homelab-users`, registers the sign-in with Tailscale when its client is set ([ADR 031](031-sso-tsidp.md)), and creates the External Storage mount, visible to that group. It no longer creates people: the first sign-in does, and the installer's `admin` stays as the local account (the first versions created `bernardo` and `natalia` from SOPS passwords). Every step is idempotent, and the e2e runs the hook a second time and compares the result.
- **Access:** a Tailscale Ingress (`https://nextcloud.<tailnet>`) and a route in `workloads/lan-proxy` ([ADR 027](027-obsidian-lan-access.md)) at `nextcloud.<name>.duckdns.org`, covered by the existing wildcard certificate. There is **no IP fallback**: unlike the Obsidian image, this one has no HTTPS of its own, and the apps need HTTPS.
- **Secrets:** admin and user passwords, and the trusted domains, are one SOPS Secret in the `tailscale` overlay; the CI key is not used outside `hello-world`, so CI gets throwaway credentials from `workloads/nextcloud/ci`. `scripts/nextcloud-secrets.sh`, run on the Pi, sets the domains and the RustFS key of the database backups.
- **Scope of this delivery:** Files, Calendar, Contacts, Tasks and Deck. Not included: Office suites (heavy for the laptop), Photos and Memories (Immich is the photo indexer), full-text search and face recognition.
- **Photos from the phone** keep going through the Immich app. Nextcloud does not configure an automatic upload.
- **Upgrades:** Nextcloud cannot skip a major version and migrates its database on upgrade, so Renovate does not automerge majors; minors and patches do, with the e2e green.

## Rejected alternatives

- **Plain kustomize manifests for everything.** It was the first draft (the PR's first commits). It worked, but it meant owning a Deployment the chart already maintains. The chart wins on upkeep; the cost is that the start hook and the credentials sit beside it as extra sources.
- **Everything as Nextcloud primary storage, or only External Storage.** The first would force a migration of what is already on the NAS; the second would leave nowhere for the phone, the calendar and the users' own files. Both are used, each for what it does well.
- **A writable External Storage over the SSD root.** Convenient, but it hides the index problem above and puts the whole NAS one click from a mistake. It can be added later with its own export.
- **Redis from the Bitnami chart or the `redis` image.** Valkey is the same protocol without the licence change.

## Consequences

- **Changes made outside Nextcloud** (SMB, Syncthing) show up in the read-only mount when a folder is opened (`filesystem_check_changes`), not instantly, and are not searchable by content.
- **The first start needs the internet** to install the apps from the Nextcloud app store. Later starts do not, because the apps live in the `nextcloud-html` volume; a failing hook keeps the pod from becoming Ready.
- **A `make reset`** loses `/var/www/html` and the database. The image recreates the code, the database comes back through the Barman backup, and the files stay on the NAS. People come back as they sign in again; the files stay on the NAS.
- **Uid 33.** The `nextcloud` export must be writable by uid/gid 33 (`www-data`), and the SSD root must be readable by it. The chart mounts the data PVC with `subPath: data`, so the files live in `<export>/data` and the kubelet creates that folder.
- **Off-site backup readability (not validated yet).** The restic job reads the SSD root through the `photos` export, squashed to 1000:100 ([ADR 019](019-offsite-backup-hetzner-restic.md)). Files written by uid 33 with mode `0640`/`0750` are not readable by that user: restic would exit with code 3 and fire `backup-offsite-failed`. The first migrated folder is the test. If it fails, either make the files other-readable or export `nextcloud` with the same `all_squash,anonuid=1000,anongid=100` as the others (the server then maps the pod's uid 33 to 1000; this changes only the NFS share, not the PV).
- **The trusted domains are set by the start hook**, not by the chart: the chart only lets us pass them as plain values, and the tailnet name must not be versioned. The installer only sees `localhost`.
- **The CI has an empty SSD root.** The `nextcloud-ssd` PVC is an empty local volume in CI, so the e2e checks that the read-only External Storage gets created, but not the NFS path.
- **The apps from the app store** are not pinned by digest: their versions follow the Nextcloud release, and their updates go through the app store, outside Renovate.
- **No e2e of the NAS path.** CI uses `local-path`, so the NFS mounts are covered only on the laptop (`nas_storage` assert and test mount).
- **HTTP in the pod network.** The probes and the LAN proxy talk plain HTTP to the chart's Service; only the Tailscale and DuckDNS edges terminate TLS.

## Update 2026-12-05: the export moved out of `data-with-backup`

The `nextcloud` export was first created inside `data-with-backup`, to get the NAS replica for free. Before any file was migrated ([issue #157](https://github.com/Bemesko/homelab/issues/157)) it moved to its own shared folder at the SSD root, because:

- `data-with-backup` is a share people browse and organise (PARA); the raw Nextcloud tree (`data/<user>/files`, `__groupfolders`, versions, trash) does not belong there, and writing to it from outside breaks the index;
- the two trees need different ownership (uid 33 here, 1000:100 for the rest), which is clearer as separate exports;
- its backup can have its own schedule.

The cost is a second OMV Rsync job for the replica (the first only copies `data-with-backup`). The off-site backup is unchanged: it reads the whole SSD root. The PV path is immutable, so the move meant deleting the `nextcloud-data` PVC and PV (reclaim policy `Retain`, so the data stays) and running `make apply` again.
