# 031 — SSO with tsidp: one list of people, the tailnet

- **Status:** proposed (issue #38). The provider is deployed, but no app uses it until the spike below passes; then this becomes *accepted*
- **Date:** 2026-12-02

## Context

Issue [Bemesko/homelab#38](https://github.com/Bemesko/homelab/issues/38). Each service has its own login: Grafana (local admin), ArgoCD (`admin`), Immich and Nextcloud (local users; the Nextcloud start hook creates them from SOPS passwords, [ADR 030](030-nextcloud.md)), Obsidian (basic auth, also reached from the home network, [ADR 027](027-obsidian-lan-access.md)), Home Assistant (local users, the phone app and a long-lived token for the shopping-list bridge, [ADR 009](009-home-assistant.md)). The internal apps (`grocery-ops`, `bernats-finances`) have no login. With two people and more apps coming, one credential per person per service does not scale. The goal is to create a person in one place and not to build an identity system of our own.

Constraints that shape the choice:

- Everything is reached through the tailnet (Tailscale Ingress). Nothing is exposed to the internet ([ADR 027](027-obsidian-lan-access.md)); the first delivery keeps it that way.
- One notebook with limited memory: Immich, Nextcloud and the observability stack already use most of it.
- The tailnet already lists the people who may reach the apps.

## Decision

- **tsidp** (`ghcr.io/tailscale/tsidp`, BSD-3-Clause) as the OIDC provider, running as a node of the tailnet called `idp` (`https://idp.<tailnet>.ts.net`). It identifies the person from the Tailscale identity of the device, so **the list of people is the tailnet's**: inviting someone to the tailnet is the only step to let them sign in. There is no second user database, and no Google or GitHub project to create.
- **Workload** `kubernetes/workloads/tsidp/base`: one replica (`Recreate`, there is a single node identity), a 100 Mi `local-path` PVC for the state directory, image pinned by tag and digest. There is **no Ingress**: tsidp needs the caller's tailnet IP, so it cannot sit behind the operator's proxy. It is **only `base`** (no `overlays/tailscale`): nothing differs between CI and the laptop, because the Application is rendered only with `tailscaleOperator.enabled` (CI has no tailnet).
- **Node credential:** a tagged (`tag:idp`) pre-authorized key, kept in `ansible/secrets` (`tsidp_auth_key`, optional) and turned into the Secret `tsidp/tsidp-auth` by `cluster_bootstrap`, like the operator's OAuth client. The playbook only creates a Kubernetes Secret; it changes nothing in Tailscale, SSH or the firewall. The namespace is on the AppProject deny list, so external apps cannot deploy next to the key.
- **Authorization model.** Signing in is open to every person of the tailnet; the default role is low (Grafana *Viewer*, ArgoCD `role:readonly`, an ordinary user in Immich and Nextcloud, created at the first login). Elevated roles come from a list of e-mails in SOPS, because e-mails are not versioned. This assumes the tailnet is the household; if people from outside join it, restrict who may sign in through the `users` field of the `tailscale.com/cap/tsidp` grant.
- **Emergency access.** Every app keeps its local admin account (Grafana, ArgoCD, Immich, Nextcloud with `?direct=1`). An outage of tsidp only blocks new SSO logins, never recovery. Restarting is deleting the pod.
- **Tailnet name out of the repo.** The issuer URL comes from a Secret created by Ansible with the name found at runtime, the same pattern as `grafana-public-url`.
- **Rollout order**, each step one PR:
  1. The provider (this ADR) and its spike, then Grafana and ArgoCD.
  2. Immich and Nextcloud.
  3. Obsidian, Home Assistant and the internal apps (below).
- **Out of scope: OpenMediaVault.** OMV only speaks LDAP, tsidp (like Dex) does not serve LDAP, and the NAS may be decommissioned. An LDAP server (for example LLDAP) plus manual OMV steps is not worth it for a server that may go away.

### Plan for the apps that have no OIDC

- **Obsidian.** One `oauth2-proxy` per vault in front of the **tailnet Ingress only**, restricted to the owner's e-mail, injecting the static header the image expects. The home-network route (`lan-proxy`) still goes straight to the Service with the basic auth, as in ADR 027: the SSO provider is not reachable without Tailscale, so that path stays as it is. This is a conscious exception: the LAN path is not covered by SSO.
- **Home Assistant.** A proxy in front would break the phone app and the long-lived token of the bridge, and `hostNetwork` (`:8123`) bypasses the Ingress anyway. It keeps its local login until the OIDC custom component (`hass-oidc-auth`) is evaluated in a spike of its own.
- **Internal apps.** A pattern for a new app to start with SSO: an `oauth2-proxy` in the app's own `deploy/` (from the `repotpl-k8s-app` template), because the homelab repo only holds the `apps:` entry and external apps follow `vX.Y.Z` tags. This needs changes in other repositories and is decided in its own step.

## Spike (before this ADR is *accepted*)

On the notebook, with the provider running. If one criterion fails, switch to the fallback below.

1. **Back channel.** A pod reaches `https://idp.<tailnet>.ts.net` (MagicDNS through CoreDNS and a route through the node). No pod resolves tailnet names today. If it does not work, use an operator egress Service (`tailscale.com/tailnet-fqdn`) plus a CoreDNS rewrite for the same name, so the certificate stays valid.
2. **Browser login** from a person's device returns an ID token with `email`.
3. **State.** It survives a pod restart and the node keeps the name `idp`.
4. **Registering clients.** The control node has `tag:control-node`, and tsidp rejects tagged nodes at `/authorize`, so dynamic registration probably does not work from it. The default is the admin UI from a person's device, then `sops` on the Pi (secrets are edited there only). A script is added only if registration works from a person's device.
5. **ArgoCD URL.** OIDC needs `configs.cm.url`, which holds the tailnet name and cannot reference a Secret. Check whether Ansible can pass it as a parameter of the root Application and whether self-heal keeps it.
6. **Memory.** Measure the real RAM of tsidp for the table below.

## Comparison

| Option | RAM | Users and groups | Fit |
|---|---|---|---|
| **tsidp** | measured in the spike (a small Go process) | the tailnet's | Chosen: no second list, nothing to administer, experimental |
| Dex + Google | about 30–50 MB (estimate) | none of its own; the Google connector filters by domain or Workspace group, **not by e-mail** | Fallback. With plain Gmail accounts any Google account could authenticate, so each app would need its own allow list |
| Pocket ID | small (estimate) | its own users and passkeys | A second user database, which the issue wanted to avoid |
| Authentik | about 1 GB with Postgres and worker (estimate) | full | Too heavy for the notebook |
| Keycloak | about 1 GB (estimate) | full | Too heavy for the notebook, more to operate |

The figures of the alternatives are published estimates, not measured here.

## Rejected alternatives

- **Dex with the Google connector.** Mature, but it cannot say who may sign in, so "a person in one place" would not hold. Kept as the fallback.
- **Authentik or Keycloak.** Full user management, MFA and passkeys, at about 1 GB of RAM and a database to back up, on a notebook that is already full.
- **Tailscale identity headers (`Tailscale-User-Login`) without an IdP.** It would work for apps that accept a trusted proxy header, but not for ArgoCD, Immich or Nextcloud, and it ties each app to the proxy.

## Consequences

- **tsidp is experimental.** Its README says it may break between releases and calls it a community project. Mitigations: the digest is pinned, Renovate does not automerge it, the local admins stay, an `info` alert (`sso-idp-down`) and a probe (`idp`) watch it. The grants schema, the claims (groups are not documented) and logout are not guaranteed, which is why roles come from e-mails.
- **Fallback.** If the spike fails, the provider becomes Dex with the Google connector and per-app authorization (an e-mail list in SOPS per app). Everything else in the plan (secrets, local admins, rollout order, proxies) is kept; the tsidp workload and the client registration are replaced.
- **Manual steps outside the repo:** the policy (the `tag:idp` tag, the key and the grant) and the registration of one client per app in the admin UI. They are written down in the README.
- **Recovery.** Clients and signing keys live in the state PVC, and there is no backup of PVCs (Barman covers only Postgres). Losing it means removing the old `idp` machine in the Tailscale console, letting the pod register again and registering the clients again. The procedure is in the README and replaces a backup.
- **No e2e of the login.** CI has no tailnet; it checks only the rendering, kubeconform and kube-linter. The login is checked on the laptop.
- **Not covered by SSO:** the home-network path of Obsidian, Home Assistant (for now), OMV and the NAS.
