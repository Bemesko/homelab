# 037 — Rules are tests, not prose

- **Status:** accepted
- **Date:** 2026-12-26
- **Topic:** CI, versions and rules
- **Issue:** #299
- **Enforced by:** `tests/architecture/test_docs.py`, `tests/architecture/test_framework.py`, `scripts/generate-docs.py`
- **Updates:** [028](028-docs-on-portfolio-site.md) (a document in the wrong format now fails here, before the site's deploy)

## Context

The rules of this repository were written in 42 Markdown files. A survey of all of them on 2026-12-25 found 90 invariants: 25 had a check, 7 had a partial one, 52 existed only as prose and 6 were already broken. For example, the list of namespaces that external apps may not touch had missed three platform namespaces (#285).

Prose does not stop anyone, and often nobody is there to read it: Renovate automerges on a green `ci-ok` ([021](021-dependency-updates-renovate.md)).

## Decision

1. **A rule is code that fails the CI.** Its text leaves `AGENTS.md` in the pull request that adds the check. The error message says what is wrong and how to fix it, and points to the ADR with the reason.
2. **A native mechanism comes first:** GitHub settings, an Argo CD AppProject, a chart's `values.schema.json`, an OpenTofu validation. We write a test only where there is none.
3. **What cannot be checked is not a rule.** It stays as context in the ADR that explains it.

### The tests

- `tests/architecture/`, with Python's `unittest` and PyYAML, like the tests of the shared pipelines: nothing new to install. They run as a pre-commit hook, so in the `lint` job and in `ci-ok`.
- Rules about the final manifests are in the `rendered_*.py` files. They need Helm and the network, so they run in `make test-render` (the `render` job, also in `ci-ok`).
- Secrets and personal data are found by gitleaks (`.gitleaks.toml`). It has to read every versioned file: the stock pre-commit hook reads only the staged diff, which is empty in the CI, so until this change it checked nothing there.
- A rule is a function that takes data and returns violations. Each one has a **bad case** that must fail, and a rule that finds nothing to check fails too, because a renamed directory would otherwise turn it off in silence.
- **Exceptions are a closed list** (`exceptions.yaml`), each with a reason. An entry that no longer matches anything fails.
- **Only the owner approves an exception.** Coding agents tend to edit the exceptions to get a green CI, so `AGENTS.md` forbids it, and every error message says it instead of offering the exceptions file as a way out.

### Keeping prose from coming back

- **A new document needs a place.** ADRs, post mortems and runbooks have their directories. Any other Markdown file needs an approved exception.
- **`AGENTS.md` has a word limit** that only goes down. The README has one too (added on 2026-12-27, #234).
- **What describes the code is generated from it** (added on 2026-12-27, #234): `scripts/generate-docs.py` writes the architecture, services, commands, checks, directories and roles, and the [index](../README.md) of these documents. A hook fails when they are old. That text is outside the word limit, because nobody maintains it.
- **Every relative link has to work** (added on 2026-12-27, #234).
- **Every ADR from this one on says what enforces it**, in the `Enforced by` line: paths of checks that exist, or `none (reason)`. The older ones are exempt.

## Rejected alternatives

- **Conftest (OPA):** another language to maintain, and its YAML parser drops the comments that some rules are about (`# renovate:`).
- **Kyverno or a ValidatingAdmissionPolicy:** they see a change only when it reaches the cluster. They are still needed for what does not pass through this CI (#168).
- **Searching the documents for "never" or "must":** ADRs and runbooks use those words all the time.

## Consequences

- No test understands free text. Someone can still write a rule in an ADR and declare `none`, but has to write why.
- The path in `Enforced by` proves that the check exists, not that it covers the decision. That is left to the review.
- Nothing enforces who approved an exception: an agent works with the owner's account, so the CI cannot tell them apart. The exceptions are in one file so that a change to it stands out in the review.
- Whoever breaks a rule finds out from the CI instead of from `AGENTS.md`, so the error messages have to be good enough to work from.
- The rules arrive in several pull requests (#299). Until a rule has its test, its text stays in `AGENTS.md`.
