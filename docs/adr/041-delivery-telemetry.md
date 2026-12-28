# 041 — Telemetry of the releases, read from GitHub

- **Status:** accepted
- **Date:** 2026-12-27
- **Topic:** Observability
- **Issue:** #273
- **Relates to:** [008](008-observability-otel-lgtm.md) (the pipeline it uses), [015](015-ci-flow-and-required-checks.md) (the CI job), [033](033-app-platform-contract.md) (how a release of an app gets here)
- **Enforced by:** `scripts/check-fixes-release.py`, `tests/delivery/test_delivery.py`, `tests/delivery/test_pipelines.py`, `tests/delivery/test_suspects.py`

## Context

Nothing said how many releases of the homelab work, or how long a bad one takes to repair, so the work on the platform was prioritized by impression.

A green CI does not answer it: it runs before the deploy, and the new versions of our own apps skip the e2e. ArgoCD knows whether an Application is healthy, but not which pull request changed it, and a healthy app can still be wrong.

## Decision

### What the words mean

- **A release** is a pull request merged to `main` that changes something deployed (`kubernetes/` or `ansible/`, without their documents and tests). Counting the documentation too would make the rate look better than it is.
- **A release failed** when a later pull request says so: `Fixes-release: #123` in its description, or a revert. A fix made in the repository of an app says it there, with the pull request or the version (`Fixes-release: v1.3.0`), and the failure is of the update that brought that version here.
- **The time to repair** goes from the merge of the bad release to the merge of its last fix; for an app, to the update that brings the fix here.
- **The lead time** goes from the first commit to the merge. For an app it starts in the repository of the app and ends when the homelab gets the version.

### A fix has to name its release

The CI job `fixes-release` refuses a pull request that looks like a fix of something deployed (by its title or its branch) and has no `Fixes-release:` line. `Fixes-release: none` is a valid answer: not every fix repairs a release.

### The cluster only suggests

Someone can forget to declare a failure. So the CronJob also asks Prometheus what got worse in the two hours after each release: an Application that is Degraded or was not deployed, a container that cannot run, or a journey that burns its error budget. Merges come in bursts, so time alone blames the wrong one: the release also has to change what broke, or something it needs, and of two the later one is listed. When many unrelated things break at the same moment, or the laptop or the NAS does not answer, nobody is blamed. A problem has to last as long as its alert waits, or a slow deploy would count. The rule is `is_suspect()` in `suspects.py`. It never enters the rate: a person confirms it with `Fixes-release:`, or dismisses it with `Release-ok: <why>` in the description of the release.

The suspects are computed again each time too, so a new rule also judges the last 30 days.

### How the numbers get here

A CronJob asks the GitHub API every hour and sends metrics to the `otel-gateway`. It computes the last 12 months again each time and labels them by month. So GitHub is the history: the 30 days of Prometheus do not limit it, there is no database, and hours without a run lose nothing.

The runs of GitHub Actions go another way, because there are hundreds a day and each one matters by itself. Every job is an event in Loki, kept 30 days, and every run is a trace in Tempo, kept 7. The CronJob asks Loki which runs it has and sends only the others, up to 6 days back, so it keeps no state here either.

The token only reads. It is a fine-grained token of `bernats-homelab`, because one of the apps is private.

## Rejected alternatives

- **The GitHub receiver of the OpenTelemetry Collector, by webhook:** GitHub would have to reach the cluster, and nothing here is open to the internet.
- **The same receiver, by scraping:** it has pull requests and branches, but no releases or failures, and it is alpha.
- **Sending from GitHub Actions through Tailscale:** it lets the workflows of a public repository into the tailnet, and what is sent while the laptop is off is lost.
- **Deciding that a release failed from the state of the cluster:** on a single node, a stall of the disk would blame whatever was merged before it, and a bug that leaves the app running would go unseen.

## Consequences

- **The rate depends on what people declare.** A fix with another kind of title and no line counts as a success. In the repositories of the apps their own CI asks for the line, and a new app has to add that job.
- **For what Ansible deploys the numbers end at the merge.** `make apply` runs later, by hand, and is not measured. For the same reason it is never a suspect.
- **The month is the one of the release,** so the numbers of a past month change when a late fix arrives.
- **The apps are measured from 2026-11-24.** Before, their versions were pushed to `main` without a pull request, so the releases of that November are also too few.
- **After an edit of the description the job has to be run again by hand.** Starting the workflow on every edit would repeat the e2e.
- **A pipeline event older than one hour before the newest one of its repository is never sent.** Loki would refuse it. It takes a run that ends between two readings of GitHub, and the second one failing, to lose any.
- **A flaky job is one that failed and then passed when run again.** One that nobody runs again counts only as failed.
- **The token expires.** Then the numbers stop, and the alert `delivery-stale` says so in Grafana, without an email.
