# Apps from other repos

Own apps live in separate repos, generated from the template [bernats-homelab/repotpl-k8s-app](https://github.com/bernats-homelab/repotpl-k8s-app). The app repo holds the code, the `Dockerfile` and kustomize in `deploy/base`; this repo holds everything that belongs to the environment. The contract between the two is [ADR 033](../adr/033-app-platform-contract.md): an app is **one file**, `kubernetes/apps/catalog/<name>.yaml`, pinned to a tag like the chart versions ([ADR 007](../adr/007-external-apps.md)).

## What the app gives and what the platform gives

| The app repo (`deploy/base`, no namespace) | This repo, from its catalog file |
|---|---|
| A Deployment and a Service `<name>` with the port `http` (80 to 8080) | The namespace and the Application of the app, in an AppProject of its own |
| `/healthz` (liveness) and `/readyz` (readiness, 200 or 503, no body) | The Postgres cluster `<name>-postgres` (CloudNativePG) **with a backup that cannot be turned off**, and its S3 user in RustFS |
| `DATABASE_URL` from the Secret `<name>-postgres-app`, key `uri` | The tailnet Ingress and the sign-in proxy (on unless the file says `sso: false` with a reason) |
| Optional `envFrom` of the ConfigMap `<name>-otel` | The OpenTelemetry settings, the probe on `/readyz`, and an availability SLO |
| The image `app-image` as a placeholder (the digest comes from the catalog) | The image digest, and the new versions (a pull request opened by the release of the app) |

The file, with the checks in [the chart schema](../../kubernetes/platform/app/values.schema.json) (the catalog file is the `app` value of the platform chart):

```yaml
repoURL: https://github.com/<owner>/<repo>   # bernats-homelab/* or Bemesko/*, public
targetRevision: v0.1.0                        # always a vX.Y.Z tag
imageDigest: sha256:...                       # the digest of the image built from that tag
database: {}                                  # present = Postgres + backup; optional: size, backupSchedule, restoreFrom
secrets: [<secret>]                           # optional, in one line: the app's own secrets, Secret <name>-<secret>
sso: true                                     # default; false needs `ssoReason`
host: <name>                                  # optional, the name on the tailnet
```

## Adding an app

The app repo calls the shared pipelines (`lib-app-ci` on every push, `lib-app-release` on a tag, [pipelines/README.md](../../pipelines/README.md)); a repository made from the template already does. Then:

1. In the app repo, push the tag `vX.Y.Z` on `main`. The release builds the image and tells this repository the tag and the digest, and `catalog-update.yaml` opens the onboarding pull request: the file `kubernetes/apps/catalog/<name>.yaml` and the SLO of the app (generated from it). Without the dispatch App in the app repo, run *Actions → catalog-update* here with the repository, the tag and the digest.
2. Edit the file on that branch if the defaults are not right (host, size of the database, `sso: false` with its reason).
3. **On the Pi, on that branch**: `scripts/app-secrets.sh <name>`. It makes the sign-in client and the backup keys (the same key in the app's Secret and in RustFS), writes `kubernetes/workloads/apps/<name>/` and prints nothing secret; re-running keeps what exists, `--rotate` makes new ones. Commit what it lists (or pass `--commit`) and push.
4. Merge the pull request. ArgoCD creates `<name>` and `<name>-platform`; Reloader restarts the proxy once its Secret syncs, and the control node picks up the probes at the next `make control-node` (it reads the same catalog).

A new version: the release job of the app starts `catalog-update.yaml` here with the tag and the digest, and it opens the pull request that changes `targetRevision` and `imageDigest` together, which merges by itself once `ci-ok` is green. Renovate does not touch the catalog, because it could not read a private image. Taking a file out of the catalog never deletes the database: the `<name>-platform` Application stays, and the cluster is deleted by hand.

Repos from the personal `Bemesko` account must be **public**, and so must their GHCR package: the GitHub App credential only covers the org. The e2e walks the whole path with the template itself as a catalog app (`smokeApp`, Ansible `external_apps_smoke_enabled=true`), without a file in the catalog.

## Apps still under `apps:` (until [ADR 033](../adr/033-app-platform-contract.md) phase 4)

`bernats-finances` still carries its own Postgres, backup and Ingress in its repo, and is declared in [kubernetes/apps/values.yaml](../../kubernetes/apps/values.yaml):

```yaml
apps:
  <name>:
    repoURL: https://github.com/<owner>/<repo>
    targetRevision: v0.1.0
```

The Application syncs `deploy/overlays/tailscale`, which ends up at `https://<name>.<your-tailnet>`. A new version is a Renovate pull request (the release asks for it), and `values.schema.json` only accepts `bernats-homelab/*` or `Bemesko/*` repos and `vX.Y.Z` tags. Do not add new apps here: an app is in the catalog or under `apps:`, never both (the chart fails).

Each of these Applications has an AppProject of its own ([ADR 007](../adr/007-external-apps.md)): it accepts only the repo of the app, and only its namespace. The names of the platform ([`reserved-names.yaml`](../../kubernetes/apps/reserved-names.yaml)) are refused.

## Private repos and images (once)

1. **GitHub App** (org → *Settings → Developer settings → GitHub Apps → New*):
   - *Repository permissions → Contents: Read-only*, no webhook;
   - install it on the org with *All repositories*. The credential covers every repo with the `https://github.com/bernats-homelab` prefix;
   - generate a *private key*.
2. **Classic PAT** with only `read:packages` (GHCR does not accept a GitHub App or a fine-grained token for pulls).
3. Fill in with `sops ansible/secrets/secrets.sops.yaml`:
   - `argocd_github_app_id`, `argocd_github_app_installation_id` and `argocd_github_app_private_key` (the whole PEM);
   - `ghcr_pull_username` and `ghcr_pull_token`.

   Then run `make plan` → `make apply`. Ansible creates the `argocd/repo-creds-bernats-homelab` Secret and `/etc/rancher/k3s/registries.yaml`; creating `registries.yaml` restarts k3s once.

Both are optional: without them, apps from public repos with public images already work.
