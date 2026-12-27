# 033 — The platform contract for apps from other repos

- **Status:** accepted. The platform side is built (the chart `kubernetes/platform/app`, the ApplicationSets and the catalog, the secrets script, the probes and the SLOs derived from it); the shared pipelines and the new template are in use; the move of `bernats-finances` is still to do (roadmap below)
- **Date:** 2026-12-05
- **Topic:** Apps from other repos (start here)
- **Amends:** [007](007-external-apps.md) (what an app repo holds, and where its version and image digest live), [014](014-postgres-backups-barman-rustfs.md) (the backup comes from the platform, not from the app's overlay) and [031](031-sso-tsidp.md) (the sign-in proxy of an app comes from the platform)

## Context

An app from another repo ([ADR 007](007-external-apps.md)) is one entry under `apps:` here, but everything the app needs from this cluster is spread over two repos and several manual steps:

- **In the app repo** (copied from the template): the Postgres as a CloudNativePG `Cluster`, its Barman Cloud backup, the Ingress on the tailnet and the telemetry settings, all in `deploy/overlays/tailscale` and `deploy/components/*`. The app is tied to CNPG, RustFS and Tailscale, which exist only in this environment, and a copy that drifts from the template is a backup that silently stops.
- **Here**: an entry in `ssoApps`, a directory `workloads/<app>-sso`, a `setup_app_sso` line in `scripts/sso-clients.sh`, a key in `rustfs/cnpg-users.sops.yaml` (the same value as in the app's secret), an SLO spec and, on the control node, a probe in the inventory. The order matters (proxy, probe, then the Ingress of the app; the first rollout of an Obsidian proxy burned an SLO for 30 minutes by doing it the other way round) and none of it is checked.

Almost every app that will come is a Nuxt PWA with Postgres, so the cluster can have an opinion. The goal is that adding an app is a release and one pull request, and that an app cannot be deployed without a backup.

## Decision

### The contract

**The app repo** holds the code, the `Dockerfile` and `deploy/base`, and nothing that belongs to this environment. `deploy/base` has:

- a Deployment and a Service named after the app (the namespace is the name of the app, set by the Application) with a port named `http` (80 → 8080), a non-root user and a read-only root filesystem;
- `/healthz` (liveness) and `/readyz` (readiness; it asks the database). Both answer 200 or 503 with no detail in the body: `/readyz` is reached without the sign-in (below);
- `DATABASE_URL` from the Secret `<app>-postgres-app`, key `uri` (it is what CloudNativePG creates for a Cluster `<app>-postgres`; any provider that makes that Secret fits, and the app's CI makes it with a plain Postgres);
- `envFrom` of the optional ConfigMap `<app>-otel` and telemetry that follows the instrumentation contract (`service.name` equal to the name of the app, the OTel HTTP and runtime metrics, JSON logs with `trace_id`);
- the image as the placeholder `app-image` in `images:` of its `kustomization.yaml`. The app never writes a digest in its own repo.
- No Ingress, `Cluster`, namespace or cluster-scoped resource. The AppProject refuses the last one already ([ADR 007](007-external-apps.md)).

**The platform** gives the app, from its catalog file (`kubernetes/apps/catalog/<app>.yaml`, a Helm chart in `kubernetes/platform/app`):

| From the catalog | The platform creates |
|---|---|
| a `database` key | the `Cluster` `<app>-postgres` (CNPG, `local-path`), its `ObjectStore` on RustFS (`s3://cnpg/<namespace>/`, 14-day window) and a daily `ScheduledBackup`. **There is no way to ask for a database without the backup** |
| `sso` (default `true`) | an oauth2-proxy `<app>-sso` with the Tailscale sign-in ([ADR 031](031-sso-tsidp.md)); `sso: false` needs an `ssoReason` |
| `secrets` (a list of names) | nothing by itself: it declares that `kubernetes/workloads/apps/<app>/<name>.sops.yaml` holds the Secret `<app>-<name>`, a credential of the app itself (added for the Home Assistant token of `grocery-ops`). The render fails when the file is missing. The app reads it with an optional `envFrom` |
| always | the Ingress on the tailnet (to the proxy when it is on, to the Service of the app when not) and the ConfigMap `<app>-otel` |

The base backup time comes from the name of the app: a slot of 5 minutes between 02:00 and 04:59 UTC (`adler32sum` of the name), so nobody picks one and two apps rarely share it; `database.backupSchedule` overrides it. This replaces the fixed schedule of [ADR 014](014-postgres-backups-barman-rustfs.md) for new apps. The window stays well before the NAS replica (06:00 UTC); Immich (02:00) and Home Assistant (02:20) keep their times and may share a slot with an app by chance, which only means two backups at once.

**The sign-in proxy lets `/readyz` through** (`--skip-auth-route`), so the probe of the SLO always asks the same route, whatever the order of a rollout, and the SLO sees the database again (behind the proxy, `/api/...` redirected and the check was lost, [ADR 031](031-sso-tsidp.md)). Besides it, each app with the proxy is probed on `/oauth2/auth` (401 without a session), which proves the proxy and the sign-in path. Both feed the SLO of the app: the probes come from the catalog (`otel_host_agent_catalog_probes` on the control node, with the tailnet domain the Pi reports, so `local.yaml` gets nothing) and `scripts/generate-slos.sh` writes an availability SLO per catalog app (journey, 99%, `probe=~"<app>|<app>-sso"`, the worst of the two counts) next to the specs by hand. A catalog app with a spec of its own is an error: the move of an old app (phase 4) deletes its spec. The sign-in provider has an SLO of its own on the existing `idp` probe (`specs/sso.yaml`).

### One file per app, one schema

`kubernetes/apps/catalog/<app>.yaml` is the whole declaration of an app: `repoURL`, `targetRevision`, `imageDigest` and the options above. There is no second schema: **the file is the `app` value of the platform chart**, so `values.schema.json` of the chart is its schema (a repository of the organization or of the personal account, a semver tag, a digest, a reason when the sign-in is off, nothing the schema does not know). `scripts/render-manifests.sh` renders the chart for every catalog file, which fails a bad file in `make test` and in the CI.

Apps in `apps:` ([ADR 007](007-external-apps.md)) keep working as they are until they move (below). A name cannot be in both places, and cannot end in `-sso` or `-platform` (the names of what the platform creates); the chart fails to render in both cases.

### ApplicationSets, not templates

Two ApplicationSets (`kubernetes/apps/templates/app-sets.yaml`) read the catalog with the git files generator at the revision of this chart, and create two Applications per app:

- `<app>`: the app's repo at its tag, path `deploy/base`, in an AppProject of its own, with `kustomize.images` setting `app-image=ghcr.io/<owner>/<repo>:<tag>@<digest>` from the file;
- `<app>-platform`: the platform chart with the catalog file as its values, and `kubernetes/workloads/apps/<app>` as a second source for the secrets of the app (`<app>-sso`, `<app>-postgres-s3`, KSOPS), in the `default` project.

Decisions inside it:

- **Files, not the SCM provider generator.** That generator finds repos by topic and would follow whatever they release; promoting a version stays a pull request here ([ADR 007](007-external-apps.md)).
- **Digest in the catalog, put there by the release.** The tag of an app is created by the push of a tag (roadmap, phase 2), so the commit it points at cannot hold the digest of the image built from it, and moving a published tag is not an option. The digest lives here, where a pull request and the CI guard it. Renovate is not what writes it: it would have to read the GHCR package, and GHCR does not accept a GitHub App token (only a classic PAT with `read:packages`, which would be a second credential of Renovate in the Actions secrets, [ADR 021](021-dependency-updates-renovate.md)), so an app with a private image would never be bumped. Instead the release job of the app, which has the tag and the digest in hand, starts a `workflow_dispatch` of this repository (`catalog-update.yaml`, inputs `repo`, `tag`, `digest` and, for a new app whose name is not its repository's, `name`) with the same dispatch GitHub App as today (it only has *Actions: write* here). The workflow checks the inputs (the repository is `bernats-homelab/*` or `Bemesko/*` and public, the tag is `vX.Y.Z`, exists and is on the default branch, the digest has the `sha256:` form, a bump is to a newer tag than the one in the catalog and a published tag never gets a second digest: `scripts/catalog-update.sh`, with tests) and opens the pull request: the file of the app with the new `targetRevision` and `imageDigest`, or, for an app that is not in the catalog yet, the onboarding pull request with its file and its regenerated SLO. One mechanism serves onboarding and every update, and the bump keeps the `homelab-app` rules (no wait, no e2e for a new version of one of our apps: `scripts/ci-changes.sh` reads the catalog the same way it reads `apps:`). Renovate keeps the apps still under `apps:` and `smokeApp`. What the dispatch can do is bounded: it can only point an app of the catalog at an image of its own repository, and the pull request goes through `ci-ok` like any other.
- **The platform Applications are never deleted by a removal.** The `app-platform` ApplicationSet has `preserveResourcesOnDeletion` and its template carries no resources finalizer, so deleting a file of the catalog does not delete the Postgres of the app and its volume. Retiring an app is a manual step: look at the data, take a last backup, then delete the `Cluster` and the Application.
- **No order between the two Applications.** ApplicationSets are outside the sync waves of this chart, so the app may start before its database exists and wait (a missing Secret keeps a pod from starting, nothing worse); both create the namespace. The Reloader Application, which needs the namespaces to exist, gets a `retry` and the names of the catalog apps (read from the file names, `.Files.Glob`) in its list.
- **In the CI** (`tailscaleOperator.enabled: false`, `nasStorage.enabled: false`) the chart renders no Ingress and no proxy, and the Postgres has no backup: there is no tailnet and no RustFS. The backup objects are what the e2e of the platform cannot test; the Cluster, its Secret and the `ScheduledBackup` of the production path are tested.

### Alternatives for the manifest

| Tool | Why not (for now) |
|---|---|
| **kro** (`ResourceGraphDefinition`) | The shape fits exactly (a schema for an app, expanded to resources), but the upstream documentation still says it is not for production and the API may change, and it is one more controller on a notebook that has no memory left. The chart's values schema is the schema a `ResourceGraphDefinition` would take, so moving later costs little. |
| **Score** (`score-k8s`) | It describes the workload itself, which would duplicate the `deploy/base` the app keeps, it generates manifests before the deploy (a CI step that commits them) and the provisioners for Postgres and the backup would be ours anyway. |
| **Crossplane** | Compositions, providers and a controller for what a Helm chart does with no controller. |
| **Argo CD SCM provider generator** | See above: it follows releases on its own. |

### Versions: two things called v1

`contract: v1` (the platform contract, this ADR) and `@v1` (the tags of the shared pipelines, [`pipelines/`](../../pipelines/README.md)) are different. The contract has no version field in the catalog yet, because there is only one; a breaking change of it will come as a new field with a period where both work, announced by the contract check of the pipelines. The pipelines get immutable tags `v1.Y.Z` and a moving `v1`, so a breaking change is a `v2` and a deprecation warning in the workflows of `v1` points at it.

## Roadmap

| Phase | What | State |
|---|---|---|
| 1 (3 PRs) | This ADR, the chart, the ApplicationSets, the catalog, Renovate and `ci-changes.sh` · the secrets script (`scripts/app-secrets.sh`), probes and SLOs derived from the catalog · docs and the e2e of the smoke app through the catalog | done: the platform (#192), the derived secrets, probes and SLOs (#193), and the docs and the smoke app in the e2e (this one) |
| 2 (3 PRs) | Shared pipelines `v1` (#40): versioning (`pipelines-release.yaml`, `pipelines/deprecations.yaml`) and this decision · CI and the contract check (`lib-app-ci`) · release by tag (`lib-app-release`) and `catalog-update.yaml`, which opens the onboarding and bump pull requests; a ruleset for the `v*.*.*` tags in `infra/github` ([ADR 020](020-github-rules-as-code.md), applied from the control node) | done |
| 3 | The template rewritten (Nuxt, Postgres, `deploy/base` only, English, local development with Docker Compose) | done: the template `v1.0.0`, and `notes-demo` as the first app made from it |
| 4 | Move `grocery-ops` and `bernats-finances` to the catalog (below), then close the AppProject to Ingress and CNPG kinds and remove `ssoApps` | in progress: `grocery-ops` moved on 2026-12-26 (#303) |
| 5 | Dashboards and alerts that find an app by `service_name` (#41) | |

## Moving the apps that exist

Each of them has a `Cluster` `<app>-db` in its own repo, with a backup in `s3://cnpg/<namespace>/` under the server name `<app>-db`. The new cluster is `<app>-postgres`, a different object, so the old one stays until the new one is proven:

1. A release of the app marks the old `Cluster`, `ObjectStore` and S3 Secret with `argocd.argoproj.io/sync-options: Prune=false,Delete=false`. Both are needed: `Prune=false` only holds during a sync, and an app that leaves `apps:` has its Application deleted with the resources finalizer, a cascade that only `Delete=false` stops. (The first version of this list had only `Prune=false`.)
2. A release of the app with only `deploy/base`. It is not deployed yet: it cannot run from `apps:`.
3. The app stops, `pg_switch_wal()` closes the WAL and its archive is checked. The backup is restored next to the original (`make restore`) and compared table by table. The app stops instead of the database going read-only, because an offline-first app keeps its queue while the server is down but discards changes that keep failing.
4. The old Application is deleted without its resources, so that it does not meet the one of the same name that the ApplicationSet creates.
5. One pull request takes the app out of `apps:` and adds its catalog file with `database.restoreFrom: <app>-db`: the new cluster starts from that backup (`bootstrap.recovery`, through the same `ObjectStore`). It has to be one step, because a name cannot be in both places and the platform only creates the database of an app in the catalog.
6. The old `Cluster` leaves the backups and hibernates; a week later it and its volume are deleted by hand.

Steps 3, 4 and 6 are `make move-app` and `make move-app-finish` (`ansible/move-app.yaml`), with the merge of step 5 in between and `make move-app-undo` instead of it. When to use them and what stays by hand are in [the runbook](../runbooks/move-app-to-catalog.md).

## Consequences

- **A new app is a tag, the pull request that the first release opens, and one command for the secrets** (roadmap, phases 1 and 2); nothing else here. The SLO, the probes, the Ingress, the proxy, the database and its backup come from the file.
- **The app loses the say over Postgres** (version, parameters, extensions): the platform pins one image for everyone, grouped with the others by Renovate and never automerged (a major version migrates the data). An app that needs an extension gets a catalog option when the case comes, or leaves the contract.
- **Not tested by the chart tests, only by the e2e (`e2e-full`):** that the ApplicationSets are fine with an empty catalog, a multi-source Application with a KSOPS directory, and the image override. They render and pass the schema; the generator itself runs only in ArgoCD.
- **The e2e walks the path with the template itself, not with a file of the catalog.** `smokeApp` (CI only) becomes one more element of both ApplicationSets, through a `list` generator with the keys of a catalog file, so production never has it and the CI does not need a second catalog. The e2e asserts what the platform half gives (the Application in its own AppProject, the Postgres cluster ready, the Secret `<app>-postgres-app` with a `uri`, and no backup, because there is no RustFS in CI). Since the template v1 (phase 3) it also asks the app for `/readyz` and its notes, which proves that the app reads the database. `ScheduledBackup` and the WAL archive are covered by the chart tests, and for real by the first restore (phase 4).
- **The reserved names of the platform** (`grafana`, `immich`...) are in `kubernetes/apps/reserved-names.yaml`, and the chart refuses an app with one of them, in the catalog or under `apps:` ([ADR 007](007-external-apps.md)).
- **The dispatch is only as trusted as the dispatch App key** that each app repository holds: whoever has it can start `catalog-update.yaml` with any inputs. The workflow validates them and the result is a pull request, but the bump of an existing app is automerged without an e2e, so a wrong digest of its own image reaches the cluster. If that is too loose, the next step is to make the workflow check the digest against the registry for public packages, or to stop automerging the bumps.
