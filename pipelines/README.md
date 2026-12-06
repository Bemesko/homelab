# Shared pipeline library

Pipeline pieces the homelab app repositories use by reference, never by copy (#40, [ADR 021](../docs/adr/021-dependency-updates-renovate.md)). A fix here reaches every app at its next run.

## Layout

| Kind | Where | How an app uses it |
|---|---|---|
| Composite action (steps inside a job) | `pipelines/actions/<name>/action.yaml` | `uses: Bemesko/homelab/pipelines/actions/<name>@v1` in a step |
| Reusable workflow (whole jobs) | `.github/workflows/lib-<name>.yaml` | `uses: Bemesko/homelab/.github/workflows/lib-<name>.yaml@v1` in a job |

GitHub only loads reusable workflows from `.github/workflows/`, without subfolders, so only composite actions can live in this folder. There is no reusable workflow yet.

## Versions

The pipelines are versioned apart from everything else in this repository, and apart from the contract of an app (`contract: v1` in the catalog, [ADR 033](../docs/adr/033-app-platform-contract.md)):

- `v1.Y.Z` is an immutable tag; `v1` is a tag that moves to the latest `v1.Y.Z`. Callers use `@v1`, so a fix reaches them at their next run, and a breaking change needs a new major (`v2`) that they move to on purpose.
- Cut one with *Actions → pipelines-release → Run workflow* from `main` (it refuses a version that exists). It also makes a GitHub Release whose notes list the pull requests since the previous one.
- A major on its way out is listed in [deprecations.yaml](deprecations.yaml); the reusable workflows warn in the run of a caller that is on it.
- Until the first tag exists (`v1.0.0`), callers that already use a piece (`dispatch-homelab-update`) reference `@main`; move them to `@v1` after the first release.

## Rules

- A change that is not backwards compatible (a removed or renamed input, another behaviour of a step) is a new major, never a `v1.Y.Z`. `main` only takes pull requests with a green `ci-ok`, but the homelab CI does not run these files yet, so check a change in one app before cutting a release.
- Public repository: no secrets, hostnames or tailnet names. Credentials arrive as inputs from the caller.
- Pin third-party actions by commit SHA.

## Actions

### `dispatch-homelab-update`

Last step of an app's release job: starts the homelab's Renovate workflow, which opens (and automerges) the pull request with the new tag.

```yaml
- name: Update the homelab
  uses: Bemesko/homelab/pipelines/actions/dispatch-homelab-update@main
  with:
    client-id: ${{ vars.HOMELAB_DISPATCH_CLIENT_ID }}
    private-key: ${{ secrets.HOMELAB_DISPATCH_PRIVATE_KEY }}
```

It never fails the release: without the variable it does nothing, and an error is a warning. The daily Renovate run is the fallback. Credentials: [ADR 021](../docs/adr/021-dependency-updates-renovate.md#the-dispatch-app-bemesko-homelab-dispatch). Organization secrets do not reach private repositories on the Free plan, so a private app needs them in the repository itself.
