# 028 — ADRs and post mortems published on the portfolio site

- **Status:** accepted
- **Date:** 2026-11-30
- **Topic:** Documentation (start here)
- **Amended by:** [037](037-architecture-tests.md) (the format of the documents is checked in this repository too)

## Context

The ADRs and post mortems are the part of this repository that explains *why* things are the way they are, and the part most worth showing. On GitHub they are reachable, but only for someone who already knows the repository: there is no index, and the post mortem folder has no entry point at all. The portfolio (`bemesko.github.io`, a static Astro site) already presents the homelab as a case study and is the natural place for a public link to each document.

Both repositories are public and the documents hold no secrets (gitleaks runs here), so nothing has to be filtered. A second documentation site (MkDocs, Docusaurus) was not wanted: one more thing to host, theme and keep up to date.

## Decision

- **This repository stays the source of truth.** Nobody edits ADRs or post mortems in the site's repository.
- **The site pulls the documents at build time** (`scripts/fetch-homelab-docs.mjs` there): a shallow, sparse clone of `docs/adr` and `docs/post-mortem` from `main`, written to a git-ignored folder. The output is `/homelab` (an index), `/homelab/adr/<file name>/` and `/homelab/post-mortem/<file name>/`, so the URL of a document is its file name and does not change.
- **The script adapts GitHub-flavoured markdown to the site**: the ADR header (`# NNN — Title`, `- **Status:**`, `- **Date:**`) becomes front matter; links between ADRs become site links, other relative links point to the file on GitHub; `owner/repo#N` and `#N` become issue links; `<placeholders>` outside code are escaped.
- **The site build fails if the documents cannot be read or an ADR does not follow the header format**, rather than publish an empty or broken `/homelab`. The failure shows in the site's deploy, never in this repository's CI.
- **`publish-docs` starts a site deploy** when `docs/adr/**` or `docs/post-mortem/**` change on `main`. It uses a GitHub App (`bemesko-site-dispatch`) that only has *Actions: write* on the site repository, the same scheme as `dispatch-homelab-update` ([ADR 021](021-dependency-updates-renovate.md)). Without the App (variable `SITE_DISPATCH_CLIENT_ID` unset) the workflow only logs a notice, and the site's own schedule (every other day) picks the change up.

## Rejected alternatives

- **Copying the documents into the site's repository.** Two sources of truth that drift; every ADR becomes two pull requests.
- **A git submodule.** The pointer has to be bumped by hand or by a bot on every ADR, and it still needs the same normalisation step.
- **A dedicated docs site (MkDocs, Docusaurus, GitHub Pages of this repository).** Another site to maintain, with its own look, when the portfolio is meant to be the single public face.
- **Relying only on the site's schedule.** Simple and needs no credential, but a new ADR can take up to two days to appear. Kept as the fallback.
- **A personal access token instead of an App.** Tied to a person, broader than needed, and it expires.

## Consequences

- **The ADR and post mortem formats are now a contract with the site.** An ADR needs `# NNN — Title` as its first heading plus the `Status` and `Date` lines, and its file name must start with `NNN-`; a post mortem needs an H1 and is named `YYYY-MM-DD-slug.md`. A document that breaks this makes the site deploy fail until it is fixed here. `AGENTS.md` says so.
- **Renaming a file changes its public URL.** ADRs are rarely renamed, so this is accepted.
- **A second credential in this repository's Actions secrets:** the `bemesko-site-dispatch` App key, next to the Renovate one. It can only start workflows on the site, and the workflow has no `pull_request` trigger and no `contents` write permission.
- **Images in a post mortem are linked from `github.com/user-attachments`**, so they only show while GitHub serves them. Documents that must outlive that should keep their images in the repository.
- The site depends on this repository being public. If it goes private, the fetch needs a read token.
- Setting up the App is manual: create it with *Actions: write*, install it on `bemesko.github.io` only, then `gh variable set SITE_DISPATCH_CLIENT_ID --repo Bemesko/homelab --body '<client id>'` and `gh secret set SITE_DISPATCH_PRIVATE_KEY --repo Bemesko/homelab --env github-apps < <key file>.pem`.
