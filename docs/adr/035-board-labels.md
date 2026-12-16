# 035 — Board status mirrored as issue labels

- **Status:** accepted
- **Date:** 2026-12-16

## Context

The Homelab Roadmap board (`users/Bemesko/projects/2`) orders the work of `homelab`, `grocery-ops` and `bernats-finances-v4`: a Status column (New, Later, Next, Now, Done) with WIP limits and a Class of service. Claude, which does much of the triage and the work, reads issues and labels well but reads the board poorly. The priority must also be visible from each repository alone.

## Decision

- **The board stays the source of truth, labels are a copy.** Every open issue or pull request on the board carries `status:new|later|next|now` and, when it has one, `class:expedite|fixed-date|standard|intangible`. A closed or merged item carries neither: Done is "closed". Other labels are never touched.
- **`scripts/sync-board-labels.py` makes the copy**, run by `.github/workflows/board-labels.yaml` every 15 minutes and on demand (with a dry run). A user-owned project sends no webhook or Actions event, so polling is the only way; a run is two GraphQL queries plus one call per changed item.
- **A label changed by hand is put back on the next run.** To change a priority, move the item on the board.
- **A classic personal access token**, `BOARD_SYNC_TOKEN` in the repository's Actions secrets, with `read:project` and `repo`. Fine-grained tokens and GitHub Apps cannot read a user-owned project, and `repo` is the narrowest classic scope that writes labels in the private `bernats-finances-v4`. The workflow has no `pull_request` trigger, so code from a fork never runs with it.

### Alternatives

- **Move the board to the `bernats-homelab` organization.** An org project sends `projects_v2_item` events and a GitHub App can read it, so no personal token would be needed. It changes the board's URL and owner; worth doing if the token becomes a problem.
- **Labels as the source and the board as the copy.** The board's views and WIP counts are what the owner uses to plan, so they stay primary.
- **Keep them in sync by hand.** It drifted within days.

## Consequences

- **Up to 15 minutes of delay** between a move on the board and the label.
- **One more credential in the Actions secrets**, besides the Renovate and `bemesko-site-dispatch` App keys. The token can write to every repository of its owner: it expires (one year at most) and is renewed by hand. Without it the workflow only logs a notice.
- **A repository added to the board is synced with no change here**, as long as the token's owner can write to it. Missing labels are created by GitHub with the default colour.

## Setup

1. Create a classic token at *Settings → Developer settings → Personal access tokens (classic)* with `repo` and `read:project`, expiring in one year at most.
2. `gh secret set BOARD_SYNC_TOKEN -R Bemesko/homelab` and paste it.
3. *Actions → board-labels → Run workflow* with "dry run" ticked, then without.
