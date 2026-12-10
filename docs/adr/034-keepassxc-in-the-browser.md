# 034 — KeePassXC in the browser, on the tailnet and the home network

- **Status:** accepted
- **Date:** 2026-12-10

## Context

The KeePass database (`.kdbx`) already lives on the NAS. It should be readable from any device with only a browser, on the tailnet and on the home network, without installing KeePass on that device. The file must stay a plain `.kdbx`, so the KeePassXC applications can keep opening it.

The Obsidian vaults already solved the same problem: a linuxserver desktop app served by Selkies, a folder mounted from the NAS over NFS ([ADR 006](006-obsidian-nas-nfs.md), [ADR 022](022-second-obsidian-instance.md)), a tailnet Ingress behind the Tailscale sign-in ([ADR 031](031-sso-tsidp.md)) and a home network path with a DuckDNS certificate ([ADR 027](027-obsidian-lan-access.md)).

## Decision

- **The same stack, with `linuxserver/keepassxc`.** It is the real KeePassXC desktop application in a Selkies page, so the format, key files and KDBX4 stay compatible. The tag and digest are pinned in `kubernetes/workloads/keepass/base/deployment.yaml` and Renovate updates them like the Obsidian image.
- **The folder, not the file, is mounted.** The NAS export holds the folder with the `.kdbx` (`nas_storage_exports.keepass`, PV `keepass-db`, mounted at `/data/keepass`). KeePassXC writes a temporary file and renames it on save, which needs the folder. The application state (settings, last opened file) lives in `/config` on the laptop disk.
- **Same exposure as the vaults.** `https://keepass.<tailnet>` goes through its own oauth2-proxy and only the owner's e-mail gets in (`scripts/sso-clients.sh --owner keepass=<e-mail>`). On the home network, `https://keepass.<name>.duckdns.org` (route in `lan-proxy`) and the NodePort `30003` by IP use the image's basic auth.
- **Own namespace, Secrets and SLO.** The app is `kubernetes/workloads/keepass/` and the Application `keepass`. Its probes (`keepass`, `keepass-pod`) have their own journey SLO, `secrets` ([ADR 024](024-slo-based-alerting.md)), so a password manager outage is not mixed into the `notes` budget. The pod is ready only while the folder answers ([ADR 025](025-storage-aware-readiness.md)).
- **The NAS export is made by hand** in the OMV UI, like every other export; the repository never changes the NAS.

### Alternatives

- **KeeWeb.** A static page that opens the `.kdbx` in the browser, but the last release is from 2021, the maintainers are looking for a successor and its `kdbxweb` library has known unfixed vulnerabilities.
- **Vaultwarden or another server-side manager.** It would replace the `.kdbx`, which breaks the requirement that KeePassXC keeps working.
- **Syncthing to each device.** It needs an application installed on every device, which is what this decision avoids. It stays possible later, next to this.

## Consequences

- **Edit in one place at a time.** NFS does not carry inotify events, so the browser instance does not see a save made by the desktop application until the file is reopened ([ADR 006](006-obsidian-nas-nfs.md)). Two applications saving the same database can overwrite each other: KeePassXC's "reload database" option and the merge command help, but they are not a lock.
- **The database is still encrypted by its master password** (and key file, if any). That is the last line of defence, because the home network path has the same weakness as the vaults: ports 443 and 30003 are open on every interface of the laptop, protected only by basic auth with no limit on attempts, and the container has a terminal ([ADR 027](027-obsidian-lan-access.md)). A key file kept only on the devices that need it, or a long master password, makes that acceptable.
- **Session hygiene is set in the application.** In KeePassXC (*Settings → Security*) turn on the lock after a period of inactivity and the clipboard clearing. They are saved in `/config`.
- **A journey of its own.** The `secrets` SLO (`specs/secrets.yaml`, 99%) reads the probes `keepass`, `keepass-pod` and `nas-nfs`, and the Obsidian `notes` SLO is untouched. Add the probes to `local.yaml` only after the app is up, or the budget burns.
- **One more place to repeat.** Like the second Obsidian instance, the app is a copy of the pattern (workload, Application template, names in the schema, the AppProject and Reloader, a `lan-proxy` route, a probe). A third app of this kind should make that a template.
