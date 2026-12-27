# 007 — Apps from other repos

- **Status:** accepted
- **Date:** 2026-11-02
- **Topic:** Apps from other repos
- **Amended by:** [033](033-app-platform-contract.md) (the version and the image digest of an app live in a catalog file here, and its repo holds only `deploy/base`; the overlays and the database components of the template go away); [021](021-dependency-updates-renovate.md) (Renovate opens the pull request of a new version, and it merges by itself)

## Context

Until now every workload lived in this repo (`kubernetes/workloads/`). For our own apps that mixes the app lifecycle (code, image, version) with the platform's. The idea is for each app to have its own repo in the `bernats-homelab` org, private included, and for the cluster to publish a version chosen here, the same way we already do with third-party charts.

## Decision

- **The `bernats-homelab/repotpl-k8s-app` template.** It brings the layout this repo expects:
  - `deploy/base`, without Ingress, used in CI;
  - `deploy/overlays/tailscale`, used on the laptop;
  - a release workflow (image on GHCR → digest written to `deploy/base` → `vX.Y.Z` tag);
  - CI with the same checks as here (kubeconform, kube-linter, sops, gitleaks) and an e2e on k3s.
- **Only the Application lives here.** Each entry under `apps:` in `kubernetes/apps/values.yaml` becomes an Application (`templates/external-apps.yaml`) that syncs the app repo's `deploy/`.
  - `values.schema.json` requires a `bernats-homelab/*` or `Bemesko/*` repo and a semver tag: promoting a version is a PR here, reviewable like a chart version bump.
- **One AppProject per app** (amended on 2026-12-26, [#285](https://github.com/Bemesko/homelab/issues/285)). It accepts only the repo of the app, only its own namespace, and no cluster-scoped resource other than that `Namespace`. The first version was a single `homelab-apps` project with a list of denied namespaces. The list fell behind, and one app could write in the namespace of another. The chart refuses the names of the platform (`kubernetes/apps/reserved-names.yaml`), which would open its namespaces to an app.
  - *Addendum (2026-11-07):* the personal account was added for `grocery-ops`. Its repos must be public, because the credential (GitHub App) only covers the org.
  - A misbehaving app repo cannot touch ArgoCD, Tailscale, CNPG or the Immich data.
- **Credentials (optional), created by Ansible from `ansible/secrets/` (the ADR 002 path):**

  | For | Credential | Why |
  |---|---|---|
  | Git | GitHub App with *Contents: read-only*, in a `repo-creds` template with the org prefix | no expiry, revocable, native ArgoCD support |
  | Images | Classic PAT with `read:packages` in the k3s `registries.yaml` | GHCR accepts neither an App nor a fine-grained token; on the node, no app needs an `imagePullSecret` |

- **App secrets** with KSOPS, like the ones here: the template's `.sops.yaml` uses the same public keys (WSL + cluster).
- **Smoke test in the e2e.** With `external_apps_smoke_enabled=true` (CI only), the chart syncs the template itself (`smokeApp`, at a published tag) and `e2e-assert.sh` checks `/healthz`.

## Consequences

- **A new app version = a release in its repo + a PR here.** Nothing reaches the cluster without going through this repo, and the e2e here does not break because of an app's `main`. *Amended by [ADR 021](021-dependency-updates-renovate.md) (#42): Renovate opens that PR and it merges by itself, without the e2e, as soon as the release is published.*
- **The e2e depends on an external repo:** the template tag in `smokeApp` and its public GHCR package. Changing that tag is a PR like any other.
- **Private credentials are not tested in CI.** CI has neither the GitHub App nor the PAT, so private repos and images are only exercised on the laptop.
- **The GitHub App credential covers the whole org prefix.** If the App is not installed on a repo, ArgoCD cannot read that repo. Since 2026-11-19 this repo lives in the personal account (`Bemesko/homelab`, public) and no longer needs it.
- **Anyone with push access to an app repo can make ArgoCD decrypt that app's secrets** (cluster key), but only inside the app's namespace, because of the AppProject.
- **An app's key under `apps:` is the name of the Application and, by default, of the namespace.** The chart refuses the names of the platform (`kubernetes/apps/reserved-names.yaml`).
