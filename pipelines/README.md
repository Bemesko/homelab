# Shared pipelines

What the app repositories use by reference, never by copy ([ADR 021](../docs/adr/021-dependency-updates-renovate.md)).
How to call each one is at the top of its file.

<!-- generated:pipelines -->
**[`lib-app-ci`](../.github/workflows/lib-app-ci.yaml)**

| Name | Kind | What it is | Required |
| --- | --- | --- | --- |
| `name` | input | Name of the app: its Deployment, its Service and its service.name (the name of the catalog file) | yes |
| `working-directory` | input | Folder of the app inside the repository (deploy/base, the Dockerfile and the unit command are relative to it) |  |
| `dockerfile` | input | Dockerfile, relative to working-directory |  |
| `node-version` | input | Node.js version for the unit command (actions/setup-node); empty uses the one of the runner |  |
| `unit-command` | input | Unit tests, run in working-directory (for example `npm ci && npm test`); empty skips the job |  |
| `smoke-path` | input | Path of the app that must answer 200 with the database (for example /api/categories); empty skips it |  |
| `smoke-expect` | input | Text that the body of smoke-path must contain; empty accepts any 200 |  |
| `telemetry-expect` | input | Extra lines, one per line, the collector must have received (for example a span name); the contract's own are always checked |  |
| `pipelines-ref` | input | Ref of Bemesko/homelab that holds the scripts and the fixtures; the same major as the one this workflow is called at |  |

**[`lib-app-release`](../.github/workflows/lib-app-release.yaml)**

| Name | Kind | What it is | Required |
| --- | --- | --- | --- |
| `name` | input | Name of the app, as in the catalog (needed when it is not the name of the repository) |  |
| `working-directory` | input | Folder of the app inside the repository (the Dockerfile is relative to it) |  |
| `dockerfile` | input | Dockerfile, relative to working-directory |  |
| `homelab-dispatch-client-id` | input | Client ID of the bemesko-homelab-dispatch GitHub App; empty skips the notice (the release still happens) |  |
| `pipelines-ref` | input | Ref of Bemesko/homelab that holds the scripts and actions; the same major as the one this workflow is called at |  |
| `homelab-dispatch-private-key` | secret | Private key of the bemesko-homelab-dispatch GitHub App |  |
| `image` | output | The image of the release, ghcr.io/&lt;repository>:&lt;tag> |  |
| `digest` | output | The digest of that image |  |

**[`dispatch-homelab-update`](../pipelines/actions/dispatch-homelab-update/action.yaml)**

| Name | Kind | What it is | Required |
| --- | --- | --- | --- |
| `client-id` | input | Client ID of the bemesko-homelab-dispatch GitHub App. Empty (App not set up in this repository) skips the step. |  |
| `private-key` | input | Private key of the bemesko-homelab-dispatch GitHub App. |  |
| `repo` | input | Repository of the app, owner/name. Only with tag and digest. |  |
| `name` | input | Name of the app when it is not the name of the repository (a new app only). Only with tag and digest. |  |
| `tag` | input | Release tag (vMAJOR.MINOR.PATCH) just published. With digest, the app is updated through catalog-update.yaml. |  |
| `digest` | input | Digest (sha256:...) of the image pushed for the tag. |  |
<!-- /generated -->

## Versions

- Callers use `@v1`, a tag that moves to the latest `v1.Y.Z`. Cut one with *Actions → pipelines-release*, from `main`.
- A removed or renamed input, or another behaviour, is a new major. The old one goes in [deprecations.yaml](deprecations.yaml).
- The self-test does not cover `lib-app-release` nor the actions: try a change in one app before a release.
- After the first release of an app, make its package public in the settings of GitHub. ArgoCD pulls it without credentials.
