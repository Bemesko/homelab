# 020 — GitHub branch rules as code (OpenTofu)

- **Status:** accepted
- **Date:** 2026-11-24
- **Topic:** CI, versions and rules
- **Issue:** #39 (follows [ADR 015](015-ci-flow-and-required-checks.md), which chose `ci-ok` as the one required check)

## Context

The `make` targets apply the checked-out branch to the real hosts, so whatever reaches `main` is what Ansible applies. Until now nothing stopped a direct push, a force push or a merge with a red CI. The first fix would be a few `gh api` commands or a click in the UI, but those leave no record, cannot be reviewed and are forgotten for the next repository.

Facts that shaped the design:

- `homelab` and `grocery-ops` live in the **personal** account, the template and `bernats-finances-v4` in the `bernats-homelab` **organization**. Organization-level rulesets would not cover the personal repositories.
- The organization is on the Free plan: GitHub does not enforce rulesets on its **private** repositories (`bernats-finances-v4`).
- Every recent PR was opened and merged by one person with no review; the second person has not committed yet.
- The app repositories' `release.yaml` pushes a "Release vX" commit straight to `main` as `github-actions[bot]`. Their CI has no `ci-ok` job.
- GitHub copies neither rulesets nor topics from a template repository to the repositories created from it.

> **Amended by [ADR 033](033-app-platform-contract.md) (#40):** a second ruleset, `release-tags`, protects the version tags (`v*.*.*`) of every repository in scope. See "Release tags" below.
>
> **Amended on 2026-12-26:** a third profile, `app-ci`, for the app repositories whose `main` can require a PR and `ci-ok`. `grocery-ops` is the first.

## Decision

Rulesets are defined in **OpenTofu** in `infra/github/`, with the same scheme as `infra/hetzner/` (ADR 019): the state is encrypted by OpenTofu (pbkdf2 + AES-GCM) and versioned in git, the token and the passphrase live in `infra/github/secrets.sops.yaml`, and `make github-plan` / `make github-apply` run from the control node through `sops exec-env`. The configuration manages **rulesets and one repository setting, auto-merge**. The provider has no resource for a single repository setting, so each repository is *adopted* with an `import` block as a `github_repository` whose only managed attribute is `allow_auto_merge`: every other attribute is in `lifecycle.ignore_changes` and `prevent_destroy` is on, so it cannot rewrite the description, visibility or merge methods, nor delete a repository. Auto-merge (`gh pr merge --auto`) lets a PR merge by itself once the required checks pass; on the repositories with the `app` profile, which require no checks, it merges at once.

**Scope by topic.** A public repository with the topic `homelab-managed` is in scope; two `github_repositories` data sources (personal account and organization) find them, and a module creates the ruleset in each. A new repository is added by giving it the topic and running `make github-apply`. A `check` block warns at plan time when a repository listed in `strict_repos` or `app_ci_repos` was not found.

**Three profiles**, all on the default branch:

| Profile | Repositories | Rules |
|---|---|---|
| `strict` | `Bemesko/homelab` (variable `strict_repos`) | no deletion, no force push, **PR required** (0 approvals, conversations resolved), **`ci-ok` required** with the branch up to date, pinned to the GitHub Actions app |
| `app-ci` | `Bemesko/grocery-ops` (variable `app_ci_repos`) | the same rules as `strict` on `main`; the release tags follow the `app` profile |
| `app` | every other repository in scope | no deletion and no force push only |

- `ci-ok` is the only required check (ADR 015): a skipped `e2e` counts as passed, and renaming the job breaks the protection.
- **0 approvals** (`required_approvals`) because one person opens and merges every PR; an approval from an account that cannot approve its own PR would only force the admin bypass. `.github/CODEOWNERS` already marks the sensitive areas (`ansible/`, `.sops.yaml`, `kubernetes/apps/`, `.github/`, `infra/`) and asks for review; raise `required_approvals` to 1 and set `require_code_owner_review` when the second person starts reviewing.
- **Emergency bypass:** the repository Admin role, `bypass_mode = pull_request`. When the CI itself is broken, the admin merges a PR over the red check (visible in the PR). A direct push is never allowed. Personal repositories only accept the Admin role as a bypass actor.
- **The `app` profile requires no PR and no check** because a required status check or a PR rule rejects the release workflow's push to `main`. The cost is that an app's `main` accepts direct pushes; the alternatives (a GitHub App as bypass actor, or the release opening a PR with auto-merge) can come later without changing this layout.
- **The `app-ci` profile** is for an app that no longer has that limit. The release of `grocery-ops` is a version tag (ADR 033) and pushes nothing to `main`, and its CI has a `ci-ok` job. That CI includes tests that check the work of the coding agents (architecture rules, mutation testing), and they only protect `main` when a red check blocks the merge. An app moves to this profile when its CI has `ci-ok` and no workflow pushes to `main`: add it to `app_ci_repos`. **Do it in that order**: a required check that never reports blocks every PR.
- Not enabled: linear history (the repository uses merge commits), signed commits (agent and Windows commits are unsigned).

## Consequences

- After the first `make github-apply`, `homelab` `main` takes only PRs with `ci-ok` green. The commit of the updated, encrypted `terraform.tfstate` goes through a PR like any other change; that is the intended flow. Commits that used to land directly on `main` ("Update targetRevision for ...") become PRs.
- `grocery-ops` `main` also takes only PRs with a green `ci-ok`, from the owner too. The admin can still merge a PR over a red check.
- `infra/` changes skip the `e2e` (`scripts/ci-changes.sh`): they never run in the bootstrap, and the `tofu-validate` hook covers fmt and validate.
- A new repository **is not protected until it has the topic and `make github-apply` runs**: the template cannot carry rules or topics. The template's `scripts/init.sh` and README should add the topic (a change in `repotpl-k8s-app`, not here). The plan shows what would change, but nothing runs on a schedule: a drift check in CI would need the token and the passphrase as GitHub secrets, which was left out on purpose.
- `bernats-finances-v4` is private on a Free organization and stays unprotected (the discovery filters `is:public`, so the plan does not try). Making it public or upgrading the plan brings it in with no code change.
- Two **fine-grained** tokens, no classic one: a fine-grained token belongs to a single owner, so one is owned by the `Bemesko` account and one has the `bernats-homelab` organization as resource owner (the organization must allow fine-grained tokens). Each has only **Administration: read and write** on the repositories in scope, with an expiration. They are the most privileged secrets in the repository; they live only in `secrets.sops.yaml` and are opened on the control node. Adding a repository in scope means adding it to the token's repository list too.

## GitHub Actions of the homelab

Added on 2026-12-26 ([ADR 037](037-architecture-tests.md), A9 and B9), in `infra/github/actions.tf`, only for `Bemesko/homelab`: it is public, and its workflows hold the keys of two GitHub Apps.

- **The keys live in the environment `github-apps`, which only accepts `main`.** A secret of the repository is available to a workflow on any branch of it. GitHub refuses the environment to a job from another branch, whatever its workflow says. OpenTofu does not manage the keys themselves: they would end up in its state.
- **GitHub refuses an action that is not pinned by its full commit SHA** (`sha_pinning_required`). A tag can be moved to other code.

### Moving the keys (once)

Until step 3 a job of the environment still finds the key among the secrets of the repository, so nothing stops working in between.

1. On the control node: `make github-apply`.
2. Take both keys from KeePass and store them in the environment:

   ```bash
   gh secret set RENOVATE_APP_PRIVATE_KEY --repo Bemesko/homelab --env github-apps < <renovate key>.pem
   gh secret set SITE_DISPATCH_PRIVATE_KEY --repo Bemesko/homelab --env github-apps < <site key>.pem
   ```

3. Only when `gh secret list --repo Bemesko/homelab --env github-apps` shows both, delete the old ones:

   ```bash
   gh secret delete RENOVATE_APP_PRIVATE_KEY --repo Bemesko/homelab
   gh secret delete SITE_DISPATCH_PRIVATE_KEY --repo Bemesko/homelab
   ```

4. Check: `gh workflow run renovate.yaml --repo Bemesko/homelab -f dry_run=true`, and the same for `publish-docs.yaml` (it deploys the site).

## Release tags

The release of an app is the push of a version tag (ADR 033, `lib-app-release`), and the image, the GitHub Release and the catalog entry are made from it, so a published `vMAJOR.MINOR.PATCH` tag must never move or disappear. The ruleset `release-tags` (target `tag`, pattern `refs/tags/v*.*.*`, in the same module) refuses updates and deletions everywhere. On the `app` and `app-ci` profiles it also refuses creation, except for the repository Admin role (bypass `always`), so only the owner can start a release; the workflow itself checks that the tagged commit is on the default branch, which a tag ruleset cannot. On the `strict` profile (the homelab) creation stays open, because `pipelines-release.yaml` makes the `v1.Y.Z` tags with the repository token; the moving major (`v1`) does not match the pattern and can be moved by it. Nobody bypasses it there. A second person who should be able to release gets the Admin role, or a team is added as a bypass actor.
