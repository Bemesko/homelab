# Single sign-on (tsidp)

One list of people for every app: the tailnet. [tsidp](https://github.com/tailscale/tsidp) is an OIDC server that runs as a node of the tailnet (`https://idp.<your-tailnet>`) and tells the apps who the person is from their Tailscale identity. Why it and not Dex, Keycloak or Authentik, and what is still unverified: [ADR 031](../adr/031-sso-tsidp.md). **Status: the provider is deployed; Grafana, ArgoCD, Nextcloud and Immich sign in with it, the tailnet address of both Obsidian vaults is behind it, and Home Assistant has a Tailscale button next to its local login** (the apps of the catalog, like grocery-ops, get theirs from the platform; bernats-finances follows, see the ADR).

## 1. Tailscale admin console (once)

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

## 2. A new person

Invite them to the tailnet. They sign in to each app with the "Tailscale" button and get the default role (viewer). Extra rights (admin in Grafana and ArgoCD) come from the `homelab-admins` group: add their e-mail to the owners' grant (step 1.4). Removing someone from the tailnet cuts them from everything.

## 3. If the SSO is down

Every app keeps its local admin account: Grafana (`admin`, Secret `grafana-admin`), ArgoCD (`admin`, `argocd-initial-admin-secret`), Immich (the password form) and Nextcloud (the local form on its login page). Restarting the provider is deleting its pod: `kubectl -n tsidp delete pod -l app.kubernetes.io/name=tsidp`.

## 4. Losing the state (`tsidp-state` PVC, `make reset`)

The node identity and the signing keys live in the PVC. There is no backup of PVCs (Barman only covers Postgres). Recovery: delete the old `idp` machine in the Tailscale console (otherwise the new one becomes `idp-1` and the issuer URL changes) and let the pod register again. The OIDC clients are loaded from the SOPS Secret `tsidp-clients` on every start, so there is nothing to register again.

## 5. Turn on the sign-in (Grafana, ArgoCD, Nextcloud, Immich and the Obsidian vaults)

1. `make apply` once, so the root Application learns the tailnet name (`tailnetDomain`).
2. On the Pi: `git pull`, then `scripts/sso-clients.sh <your-tailnet>.ts.net --owner borbsidian=<e-mail> --owner natsidian=<e-mail>` (the e-mail the owner of each vault signs in to Tailscale with; it is kept in SOPS, and the option is only needed the first time or to change the owner). **Do it on the pull request's branch, before merging it**: until the Secrets `obsidian-sso` are filled in, the tailnet address of the vaults is closed (the proxy does not start; the home network address keeps working). It generates the client ids and secrets, writes them to `grafana-sso.sops.yaml`, `argocd-sso.sops.yaml`, `nextcloud-sso.sops.yaml`, `immich-sso.sops.yaml` and the tsidp clients file, and never prints them. It also removes the old e-mail rule for Grafana administrators (the group decides now). Commit the files it lists and merge.
3. After ArgoCD syncs, nothing to restart by hand: [Reloader](../adr/032-reloader.md) restarts tsidp, Grafana, Nextcloud and Immich when their Secrets change (Nextcloud takes a few minutes; its start hook registers the sign-in). To check: `kubectl -n tsidp get pods -w`, or `kubectl -n reloader logs deploy/reloader-reloader`. ArgoCD reloads its own settings; if the button fails, `kubectl -n argocd rollout restart deploy/argocd-server`.
4. Open Grafana, ArgoCD, Nextcloud and Immich (by the tailnet address): each login page has a **Sign in with Tailscale** button next to the local form, which stays. Clients created by hand in the tsidp admin UI are replaced by this file on the next start (delete the test client).
5. `--rotate` generates new credentials; run it and commit: the apps restart again by themselves.
6. **Obsidian.** Opening `https://borbsidian.<your-tailnet>` goes straight to the Tailscale sign-in, and only the owner's e-mail gets through (anyone else sees *Forbidden*). The vault's own user and password are no longer typed: the proxy sends them. If the password in `auth.sops.yaml` changes, run the script again (without `--rotate`) so the proxy sends the new one. If the provider is down the proxy cannot start after a restart: use the home network address (basic auth), or restart it with `kubectl -n obsidian rollout restart deploy/obsidian-sso` once the provider is back. A new vault owner: `scripts/sso-clients.sh <your-tailnet>.ts.net --owner <vault>=<new e-mail>`.
7. **Before merging, update the probes** (the SLO `notes` reads them, [ADR 024](../adr/024-slo-based-alerting.md)). The old probe of a vault expected the basic auth's 401 on `/`, which now redirects to the sign-in and counts as a failure (this is what made the first attempt, PR #180, burn the SLO for 30 minutes and get reverted). In `ansible/inventory/local.yaml` follow `inventory.example.yaml`: `obsidian` and `natsidian` probe `/oauth2/auth` (4xx), and new `obsidian-pod` and `natsidian-pod` probe the NodePorts `30001`/`30002` by LAN IP (4xx, `insecure_skip_verify: true`). Run `make control-node` and check that `probe_failures_total{probe=~"obsidian|natsidian|obsidian-pod|natsidian-pod"}` stays flat **before** merging; the new probes are green with or without the proxy.

## 6. Nextcloud: from the first local users to the people who sign in

The first versions created the local users `bernardo` and `natalia`. Nextcloud links a login to an existing user only by the user id, so each person gets a **new account named after their `preferred_username`** (the part of the Tailscale e-mail before the `@`) and the files move over. Once, per person:

1. Sign in to `https://nextcloud.<your-tailnet>` with **Log in with Tailscale**. The account is created, in the group `homelab-users`.
2. Move the files and shares of the old account (the one in the Nextcloud client is a different login, so reconnect it afterwards with the new user):
   ```bash
   kubectl -n nextcloud exec deploy/nextcloud -c nextcloud -- runuser -u www-data -- \
     php occ files:transfer-ownership <old-user> <new-user> --transfer-incoming-shares=yes
   ```
   The files land in a folder *Transferred from ...* of the new account. Calendars and contacts are not moved: export them from the old account (Calendar and Contacts settings) and import them in the new one.
3. After checking, delete the old account: `... php occ user:delete <old-user>`. The start hook does not create it again.

## 7. Pods and tailnet names

Pods cannot resolve `*.ts.net` by default. `kubernetes/workloads/coredns-custom` makes CoreDNS forward that suffix to the Tailscale resolver (`100.100.100.100`). If an app cannot reach `https://idp.<your-tailnet>`, test from a pod: `kubectl run t --rm -i --restart=Never --image=curlimages/curl -- curl -sv https://idp.<your-tailnet>/.well-known/openid-configuration`.
