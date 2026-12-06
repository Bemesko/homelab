# Shared pipeline library

Pipeline pieces the homelab app repositories use by reference, never by copy (#40, [ADR 021](../docs/adr/021-dependency-updates-renovate.md)). A fix here reaches every app at its next run.

## Layout

| Kind | Where | How an app uses it |
|---|---|---|
| Composite action (steps inside a job) | `pipelines/actions/<name>/action.yaml` | `uses: Bemesko/homelab/pipelines/actions/<name>@v1` in a step |
| Reusable workflow (whole jobs) | `.github/workflows/lib-<name>.yaml` | `uses: Bemesko/homelab/.github/workflows/lib-<name>.yaml@v1` in a job |

GitHub only loads reusable workflows from `.github/workflows/`, without subfolders, so only composite actions live in this folder; the scripts and fixtures the workflows use are in `scripts/` and `fixtures/` here (the workflows check this folder out at the ref the caller uses).

## Versions

The pipelines are versioned apart from everything else in this repository, and apart from the contract of an app (`contract: v1` in the catalog, [ADR 033](../docs/adr/033-app-platform-contract.md)):

- `v1.Y.Z` is an immutable tag; `v1` is a tag that moves to the latest `v1.Y.Z`. Callers use `@v1`, so a fix reaches them at their next run, and a breaking change needs a new major (`v2`) that they move to on purpose.
- Cut one with *Actions → pipelines-release → Run workflow* from `main` (it refuses a version that exists). It also makes a GitHub Release whose notes list the pull requests since the previous one.
- A major on its way out is listed in [deprecations.yaml](deprecations.yaml); the reusable workflows warn in the run of a caller that is on it.
- Until the first tag exists (`v1.0.0`), callers that already use a piece (`dispatch-homelab-update`) reference `@main`, and the reusable workflows need `pipelines-ref: main` (their default is `v1`); move them to `@v1` after the first release.

## Layout of this folder

| Path | What |
|---|---|
| `actions/` | composite actions |
| `scripts/check-app-contract.py` | the platform contract check of a rendered `deploy/base` |
| `scripts/check-deprecations.py` | the `::warning::` for a caller on a deprecated major |
| `scripts/render-fixtures.sh` | writes the platform fixtures for one app |
| `fixtures/platform/` | what the platform gives an app in the cluster, as throwaway CI objects: a Postgres, the Secret `<app>-postgres-app`, the `<app>-otel` ConfigMap and a collector that prints what it receives (`__APP__` is the app name) |
| `tests/` | unit tests of the scripts and `fixture-app`, the app the self-test runs against |

## Self-test

`pipelines-test.yaml` runs the unit tests and `lib-app-ci` against `tests/fixture-app`, a small Node app that follows the contract. The homelab CI (`ci.yaml`, job `pipelines`) runs it, and `ci-ok` waits for it, on a pull request that changes `pipelines/`, a `lib-*` workflow or the k3s version. Run it by hand from *Actions → pipelines-test*. Locally:

```bash
python3 -m unittest discover -s pipelines/tests -v
kubectl kustomize pipelines/tests/fixture-app/deploy/base | python3 pipelines/scripts/check-app-contract.py --name fixture-app
```

## Rules

- A change that is not backwards compatible (a removed or renamed input, another behaviour of a step) is a new major, never a `v1.Y.Z`. `main` only takes pull requests with a green `ci-ok`, but the homelab CI does not run these files yet, so check a change in one app before cutting a release.
- Public repository: no secrets, hostnames or tailnet names. Credentials arrive as inputs from the caller.
- Pin third-party actions by commit SHA.

## Reusable workflows

### `lib-app-ci`

The CI of an app: the same checks in every repository, so a golden-path app carries one thin workflow.

```yaml
jobs:
  ci:
    uses: Bemesko/homelab/.github/workflows/lib-app-ci.yaml@v1
    with:
      name: my-app # the name of the catalog file: Deployment, Service and service.name
      node-version: "26"
      unit-command: npm ci && npm test
      smoke-path: /api/things # optional: must answer 200 with the database
```

| Job | What it checks |
|---|---|
| `contract` | `kubectl kustomize deploy/base` against the platform contract v1 ([ADR 033](../docs/adr/033-app-platform-contract.md)): a Deployment and a Service named `<name>` and nothing of the environment (no namespace, Ingress or database objects), the placeholder image `app-image`, `/healthz` and `/readyz`, `DATABASE_URL` from `<name>-postgres-app`, hardening. It prints every problem |
| `unit` | `unit-command` (only when set) |
| `e2e` | k3s of the cluster's version (read from the playbook's variables, never copied), the image built from the Dockerfile, `deploy/base` on top of `fixtures/platform`; waits for Available; `/healthz` and `/readyz` answer; `/readyz` goes 503 (the pod leaves the Service without restarting) while the database is down and comes back; `smoke-path`; the collector received `service.name`, `http.server.request.duration`, `nodejs.eventloop` and each line of `telemetry-expect` |

`pipelines-ref` (default `v1`) is the ref of this repository that holds the scripts and fixtures; keep it at the major the workflow is called at. The workflow also prints the deprecation notice of its major (`deprecations.yaml`, read from `main`).

### `lib-app-release`

The release of an app, started by the push of a version tag (the app's own `release.yaml` is a caller of a few lines, see the header of [lib-app-release.yaml](../.github/workflows/lib-app-release.yaml)). It checks that the tag is `vMAJOR.MINOR.PATCH` and on the default branch, builds `ghcr.io/<repository>:<tag>` from the Dockerfile and pushes it, makes the GitHub Release, and tells the homelab the tag and the digest (`dispatch-homelab-update` → `catalog-update.yaml`, which opens the onboarding or bump pull request). Run again for the same tag it keeps the image that is there: a published tag never moves, and nothing is written to the app repository, because the tag points at the commit that was built.

| Input | |
|---|---|
| `name` | the name of the app, only when it is not the repository's (a new app) |
| `working-directory`, `dockerfile` | where the app is |
| `homelab-dispatch-client-id` and the secret `homelab-dispatch-private-key` | the dispatch App ([ADR 021](../docs/adr/021-dependency-updates-renovate.md#the-dispatch-app-bemesko-homelab-dispatch)); without them the release still happens and the notice is skipped (start *catalog-update* by hand) |

The package must be public, like the repository: ArgoCD pulls it without credentials. Set it once, in the package settings on GitHub, after the first release. The tag ruleset (`v*.*.*` only from `main`) lives in `infra/github`.

## Actions

### `dispatch-homelab-update`

Last step of an app's release job (`lib-app-release` does it for an app of the catalog). With `tag` and `digest` it starts `catalog-update.yaml` of the homelab, which opens the onboarding or the bump pull request (a bump is automerged). Without them (an app still under `apps:`) it starts the homelab's Renovate workflow, which opens (and automerges) the pull request with the new tag.

```yaml
- name: Update the homelab
  uses: Bemesko/homelab/pipelines/actions/dispatch-homelab-update@main
  with:
    client-id: ${{ vars.HOMELAB_DISPATCH_CLIENT_ID }}
    private-key: ${{ secrets.HOMELAB_DISPATCH_PRIVATE_KEY }}
```

It never fails the release: without the variable it does nothing, and an error is a warning. The daily Renovate run is the fallback. Credentials: [ADR 021](../docs/adr/021-dependency-updates-renovate.md#the-dispatch-app-bemesko-homelab-dispatch). Organization secrets do not reach private repositories on the Free plan, so a private app needs them in the repository itself.
