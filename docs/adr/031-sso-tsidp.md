# 031 — SSO with tsidp: one list of people, the tailnet

- **Status:** accepted (issue #38). The provider is deployed, the spike below passed, `groups` through `extraClaims` works and Grafana, ArgoCD and Nextcloud sign in. Immich sign-in works, and the tailnet address of both Obsidian vaults is behind `oauth2-proxy`; Home Assistant and the internal apps are still plans
- **Date:** 2026-12-02

## Context

Issue [Bemesko/homelab#38](https://github.com/Bemesko/homelab/issues/38). Each service has its own login: Grafana (local admin), ArgoCD (`admin`), Immich and Nextcloud (local users; the Nextcloud start hook created them from SOPS passwords, [ADR 030](030-nextcloud.md)), Obsidian (basic auth, also reached from the home network, [ADR 027](027-obsidian-lan-access.md)), Home Assistant (local users, the phone app and a long-lived token for the shopping-list bridge, [ADR 009](009-home-assistant.md)). The internal apps (`grocery-ops`, `bernats-finances`) have no login. With two people and more apps coming, one credential per person per service does not scale. The goal is to create a person in one place and not to build an identity system of our own.

Constraints that shape the choice:

- Everything is reached through the tailnet (Tailscale Ingress). Nothing is exposed to the internet ([ADR 027](027-obsidian-lan-access.md)); the first delivery keeps it that way.
- One notebook with limited memory: Immich, Nextcloud and the observability stack already use most of it.
- The tailnet already lists the people who may reach the apps.

## Decision

- **tsidp** (`ghcr.io/tailscale/tsidp`, BSD-3-Clause) as the OIDC provider, running as a node of the tailnet called `idp` (`https://idp.<tailnet>.ts.net`). It identifies the person from the Tailscale identity of the device, so **the list of people is the tailnet's**: inviting someone to the tailnet is the only step to let them sign in. There is no second user database, and no Google or GitHub project to create.
- **Workload** `kubernetes/workloads/tsidp/base`: one replica (`Recreate`, there is a single node identity, 24 Mi requested), a 100 Mi `local-path` PVC for the state directory, image pinned by tag and digest. There is **no Ingress**: tsidp needs the caller's tailnet IP, so it cannot sit behind the operator's proxy. It is **only `base`** (no `overlays/tailscale`): nothing differs between CI and the laptop, because the Application is rendered only with `tailscaleOperator.enabled` (CI has no tailnet).
- **Node credential:** a tagged (`tag:idp`) pre-authorized key, kept in `ansible/secrets` (`tsidp_auth_key`, optional) and turned into the Secret `tsidp/tsidp-auth` by `cluster_bootstrap`, like the operator's OAuth client. The playbook only creates a Kubernetes Secret; it changes nothing in Tailscale, SSH or the firewall. The namespace is on the AppProject deny list, so external apps cannot deploy next to the key.
- **Authorization model.** Signing in is open to every person of the tailnet; the default role is low (Grafana *Viewer*, ArgoCD `role:readonly`, an ordinary user in Immich and Nextcloud, created at the first login). Elevated roles come from a `groups` claim that the tailnet policy adds with `extraClaims` in the `tailscale.com/cap/tsidp` grant, so there is one list for all apps, kept next to the tailnet's. tsidp does not emit `groups` itself, and `extraClaims` may not overwrite the claims it supports (`email`, `sub`, `tailnet`, ...), which leaves `groups` and `email_verified` free. Tried on the laptop: the ID token carries `groups: [homelab-users, homelab-admins]` for an owner and `email_verified: true`, and grants that match the same person are added together. The groups are only names the apps agree on (`homelab-admins` is an administrator), kept in the policy, so there is no e-mail list in SOPS or in a ConfigMap. This assumes the tailnet is the household; if people from outside join it, restrict who may sign in through the `users` field of the grant. The policy itself is still edited by hand in the console; [#164](https://github.com/Bemesko/homelab/issues/164) moves it to code.
- **One Tailscale account per person.** tsidp identifies the person by the account that owns the device, not by who is holding it. A device signed in with someone else's account signs in to the apps as that person, administrators included. The apps link existing users by **e-mail**, never by `sub` (`userid:<n>`), so a later move to Dex does not duplicate users.
- **What the token carries.** The ID token has `email`, `preferred_username` (the part of the e-mail before the `@`) and `picture`; the display `name` is only in `/userinfo`, which Grafana reads. There is no `email_verified`, no `groups` and no `end_session_endpoint`: logging out of an app ends its own session, not the one in tsidp.
- **Pods resolve tailnet names through CoreDNS.** Pods could not resolve `idp.<tailnet>.ts.net`, because the node's `resolv.conf` does not list the Tailscale resolver. `workloads/coredns-custom` (a ConfigMap that k3s' CoreDNS imports) forwards the whole `ts.net` suffix to `100.100.100.100`, which keeps the tailnet name out of the repo. Pod traffic to the tailnet leaves through the node. It is rendered only with the tailnet.
- **OIDC clients as code.** tsidp keeps its clients in `oidc-funnel-clients.json` in the state directory, with the secret in plain text, and reads it on start. An init container copies the file from the optional Secret `tsidp-clients` (SOPS) over the one in the volume on every start. The `client_id` and `client_secret` are generated by us and put in the same SOPS files that the apps read, so there is no copy and paste, and losing the PVC no longer means registering clients again. Clients created in the UI do not survive a restart once the Secret exists. The file is an internal format of an experimental project: the code already migrated it once.
- **Emergency access.** Every app keeps its local admin account (Grafana, ArgoCD, Immich, Nextcloud with `?direct=1`). An outage of tsidp only blocks new SSO logins, never recovery. Restarting is deleting the pod.
- **Tailnet name out of the repo.** Ansible puts the MagicDNS suffix (`tailnetDomain`, taken from the host's own name) in the **root Application** it applies to the cluster, which is not in Git; the Application templates use it to build the provider URLs (`https://idp.<tailnet>`), and it is empty in CI, where no SSO is configured. Client ids and secrets are generated by `scripts/sso-clients.sh` on the Pi and live only in SOPS.
- **Rollout order**, each step one PR:
  1. The provider (this ADR) and its spike, then Grafana (`grafana.ini` `auth.generic_oauth`; administrators from the `groups` claim in `role_attribute_path`), then ArgoCD (`configs.cm.oidc.config` with PKCE, `role:readonly` by default and `homelab-admins` as `role:admin`; the client id and secret in the Secret `argocd-sso`, which an Application of its own deploys, because the chart owns the ConfigMaps and two Applications writing the same object would fight).
  2. Nextcloud, then Immich. **Immich:** the `oauth` block of its config file, from a SOPS Secret joined to the plain settings by an init container (see the section below). **Nextcloud:** the `user_oidc` app, registered by the start hook from the Secret `nextcloud-sso`; the login page keeps the local form and adds a *Log in with Tailscale* button (no redirect, so the local `admin` needs no `?direct=1`). See the next section for the user id.
  3. Obsidian (below, implemented), then Home Assistant and the internal apps (still plans).
- **Out of scope: OpenMediaVault.** OMV only speaks LDAP, tsidp (like Dex) does not serve LDAP, and the NAS may be decommissioned. An LDAP server (for example LLDAP) plus manual OMV steps is not worth it for a server that may go away.

### Nextcloud: user ids and groups

- **Nextcloud links a login to an existing user only by the id, never by e-mail.** The id is the claim in `mapping-uid`; by default it is a hash of the provider and `sub`. The first hook created `bernardo` and `natalia`, which no claim of the token equals, so the people get **new accounts whose id is `preferred_username`** (`unique-uid=0`, `mapping-uid=preferred_username`: the part of the e-mail before the `@`, readable in the UI and on the disk). Their files move with `occ files:transfer-ownership` (README), the old accounts are deleted, and the hook stops creating them. The alternative that keeps the old ids, a fixed claim per person in the tailnet policy, was rejected: every new person would need a grant before the first login.
- **Risk of that choice.** Two people with the same part before the `@` (`a@gmail.com` and `a@example.org`) would be the same user. It does not happen in a household tailnet; if people from outside join, restrict who may sign in with the `users` field of the grant (as for the roles) or move to the `email` claim as id.
- **Groups.** `group-provisioning` creates and joins `homelab-users` and `homelab-admins` from the `groups` claim at each login, and nothing else (a whitelist). The External Storage of the NAS is restricted to `homelab-users` (it was `familia`). The administrators of Nextcloud are not mapped from `homelab-admins`: `admin`, the local account, is the one.
- **Local servers.** tsidp has a `100.x` address, which Nextcloud treats as local and refuses to call, so the hook sets `allow_local_remote_servers` when the provider is configured. That also lets this Nextcloud call other private addresses (federation, external storage URLs); the household is the only user, but it is a loosening and is written down here. If sign-in fails with *Host violates local access rules*, that setting is the one to look at.
- **Only the tailnet name.** The client has one redirect URI, `https://nextcloud.<tailnet>/apps/user_oidc/code`: the home-network address keeps the local login, as in Obsidian.

### Immich: one config file

- **The file locks the UI.** Immich reads one file (`IMMICH_CONFIG_FILE`) and, when it is set, makes every setting read-only in the UI. The plain settings already live in Git (`immich.configuration`, a ConfigMap) and the client secret cannot, so an init container joins the ConfigMap file and the `oauth` block of the Secret `immich-sso` into one file in an `emptyDir`, and `IMMICH_CONFIG_FILE` points at it. The two parts have no key in common, so joining them is a concatenation. Without the Secret the file is the plain one.
- **Linking.** Immich looks for the user by OAuth id and then **by e-mail**, and links the account to the first login without asking for `email_verified` (read in its source). The people therefore keep their photos: the e-mail of the Tailscale account must be the one of the Immich user. A new person is created (`autoRegister`), as a normal user: the `immich_role` claim is not sent, so the sign-in never changes a role, and the first administrator stays as it was. The password login stays on as the way in when the provider is down.
- **Mobile.** The app returns to `app.immich:///oauth-callback`, registered in the client with the web addresses; not tried yet.

### Plan for the apps that have no OIDC

- **Obsidian (implemented).** One `oauth2-proxy` per vault (`kubernetes/workloads/obsidian/sso-proxy`, shared by both overlays) in front of the **tailnet Ingress only**. The Ingress points at the Service `obsidian-sso`; the home-network route (`lan-proxy`) and the NodePort still go straight to the Service `obsidian` with the basic auth, as in ADR 027: the SSO provider is not reachable without Tailscale, so that path stays as it is. This is a conscious exception: the LAN path is not covered by SSO.
  - **Who gets in.** A client per vault (`https://<vault>.<tailnet>/oauth2/callback`) and `--authenticated-emails-file`: the only e-mail in the file is the vault's owner, kept in the SOPS Secret `obsidian-sso` (an e-mail is not versioned). Being in the tailnet is not enough, because a vault is one person's notes; the `homelab-*` groups are not used here. The ID token's `email_verified` is `true` for everybody in the tailnet (the grant adds it).
  - **The image's own login.** The image still asks for basic auth (`CUSTOM_USER` / `PASSWORD`), which the home network path needs. The proxy sends `Authorization: Basic ...` to the upstream for the person who signed in (`injectRequestHeaders`, in an alpha configuration file, from an environment variable), built by `scripts/sso-clients.sh` from `auth.sops.yaml`. The browser never gets it. WebSockets (Selkies) go through the proxy as they are.
  - **One alpha file, in the Secret.** `--alpha-config` removes the flags for the provider, the scope, PKCE, the bind address and the `--pass-*` headers (the proxy exits with `unknown flag: --provider`), so all of them live in the alpha file, which `scripts/sso-clients.sh` writes into the Secret as `ALPHA_CONFIG`: it holds the client id and the tailnet name, which cannot be in a ConfigMap in Git. Only the flags that still exist (cookie, redirect URL, e-mail file, reverse proxy) stay in the Deployment. The pod does not start until the script has been run again on the Pi.
  - **Fails closed.** The Secret ships with `unset` values and the pod does not start with them, so the tailnet address stays closed until the script has run; likewise an owner left `unset` lets nobody in. The image comes from `quay.io/oauth2-proxy/oauth2-proxy`, by digest, and Renovate updates it like the other manifests. Reloader restarts the proxy when the Secret changes.
  - **Cost.** One more small pod per vault (about 10 MiB). If the provider is down when the proxy restarts, the proxy fails its discovery and the tailnet address stays closed until the provider is back; the home network address keeps working.
  - **Probes.** The `notes` SLO ([ADR 024](024-slo-based-alerting.md)) counted a 4xx on `/` as "up" (the image's 401). Behind the proxy `/` redirects to the sign-in, so the first rollout (PR #180) failed the probe for 30 minutes and was reverted. The tailnet probes (`obsidian`, `natsidian`) now hit `/oauth2/auth` (401 without a session, no redirect), which proves the Ingress and the proxy; the `obsidian-pod` and `natsidian-pod` probes hit the NodePorts of the home network path (`:30001`, `:30002`, self-signed certificate, 401 = up), so a pod that is down or not ready still burns the SLO. Probe changes go out (`make control-node`) before the proxy does.
- **Home Assistant.** A proxy in front would break the phone app and the long-lived token of the bridge, and `hostNetwork` (`:8123`) bypasses the Ingress anyway. It keeps its local login until the OIDC custom component (`hass-oidc-auth`) is evaluated in a spike of its own.
- **Internal apps.** A pattern for a new app to start with SSO: an `oauth2-proxy` in the app's own `deploy/` (from the `repotpl-k8s-app` template), because the homelab repo only holds the `apps:` entry and external apps follow `vX.Y.Z` tags. This needs changes in other repositories and is decided in its own step.

## Spike (on the laptop, 2026-12-02)

| # | Check | Result |
|---|---|---|
| 1 | A pod reaches `https://idp.<tailnet>.ts.net` | Failed on DNS at first; passes with the CoreDNS override above (token exchange from a pod worked) |
| 2 | Browser login returns an ID token with `email` | Passed |
| 3 | The state survives a restart and the node keeps the name `idp` | Passed (the test client was still there, the node stayed `idp`) |
| 4 | Registering clients | The control node has `tag:control-node` and tsidp answers `tagged node doesn't have a user identity`, so it cannot register or sign in from there. The admin UI works from a person's device. Clients as code (above) makes the registration moot |
| 5 | ArgoCD URL | Solved by `tailnetDomain` in the root Application (above): `configs.cm.url` and the issuer are built in the Application template |
| 6 | Memory | About 10 MiB and 3 m CPU at rest |
| 7 | `groups` and `email_verified` through `extraClaims` | Passed: both reach the ID token, and the groups of two matching grants are added together |
| 8 | Grafana signs in, with the client loaded from the SOPS Secret | Passed |

Still to try: ArgoCD signing in (its role from the group), and `argocd login --sso` (its second redirect URI is registered but untested).

## Comparison

| Option | RAM | Users and groups | Fit |
|---|---|---|---|
| **tsidp** | about 10 MiB measured (a small Go process) | the tailnet's | Chosen: no second list, nothing to administer, experimental |
| Dex + Google | about 30–50 MB (estimate) | none of its own; the Google connector filters by domain or Workspace group, **not by e-mail** | Fallback. With plain Gmail accounts any Google account could authenticate, so each app would need its own allow list |
| Pocket ID | small (estimate) | its own users and passkeys | A second user database, which the issue wanted to avoid |
| Authentik | about 1 GB with Postgres and worker (estimate) | full | Too heavy for the notebook |
| Keycloak | about 1 GB (estimate) | full | Too heavy for the notebook, more to operate |

The figures of the alternatives are published estimates, not measured here; the one of tsidp was measured on the laptop.

## Rejected alternatives

- **Dex with the Google connector.** Mature, but it cannot say who may sign in, so "a person in one place" would not hold. Kept as the fallback.
- **Authentik or Keycloak.** Full user management, MFA and passkeys, at about 1 GB of RAM and a database to back up, on a notebook that is already full.
- **Tailscale identity headers (`Tailscale-User-Login`) without an IdP.** It would work for apps that accept a trusted proxy header, but not for ArgoCD, Immich or Nextcloud, and it ties each app to the proxy.

## Consequences

- **tsidp is experimental.** Its README says it may break between releases and calls it a community project. Mitigations: the digest is pinned, Renovate does not automerge it, the local admins stay, an `info` alert (`sso-idp-down`) and a probe (`idp`) watch it. The grants schema, the claims and the client file are not guaranteed, and there is no single logout.
- **Fallback.** If tsidp stops being viable, the provider becomes Dex with the Google connector and per-app authorization (an e-mail list in SOPS per app, since Dex has no groups of ours). Everything else in the plan (secrets, local admins, rollout order, proxies) is kept; the tsidp workload and the client registration are replaced.
- **Manual steps outside the repo:** the policy (the `tag:idp` tag, the key and the grant), until [#164](https://github.com/Bemesko/homelab/issues/164). They are written down in the README.
- **Recovery.** The node identity and the signing keys live in the state PVC, and there is no backup of PVCs (Barman covers only Postgres). Losing it means removing the old `idp` machine in the Tailscale console and letting the pod register again; the clients come back from the SOPS Secret. The apps' sessions are the only thing lost. The procedure is in the README and replaces a backup.
- **No e2e of the login.** CI has no tailnet; it checks only the rendering, kubeconform and kube-linter. The login is checked on the laptop.
- **Not covered by SSO:** the home-network path of Nextcloud and Obsidian, Home Assistant (for now), OMV and the NAS.
