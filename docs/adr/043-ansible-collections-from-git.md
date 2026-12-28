# 043 — Ansible collections from their repositories, never from Galaxy

- **Status:** accepted
- **Date:** 2026-12-28
- **Topic:** CI, versions and rules
- **Updates:** [021](021-dependency-updates-renovate.md) (where the versions of the collections come from)
- **Relates to:** [037](037-architecture-tests.md) (the form of the checks)
- **Enforced by:** `scripts/setup-control-node.sh`, `tests/architecture/test_collections.py`

## Context

Ansible Galaxy was taken offline on 2026-12-26, and on 2026-12-28 its team [confirmed a security incident](https://forum.ansible.com/t/47041). The company that reported it dates the attack to 2026-12-07. No altered collection had been named when this was written, and the copies checked on the control node and on the laptop were identical to the official code. It still showed four problems here:

- **A version in Galaxy is only a name.** The registry decides what it contains, so pinning `14.1.0` does not pin the code. The collections run with the age key and with root on the hosts.
- **A dependency had no pin.** `community.general` brought in `community.library_inventory_filtering_v1`, any version from 1.0.0, and no file here said so.
- **Renovate stopped.** It gives up on the whole repository when a registry answers 5xx, and the run still ends green.
- **The setup of the tools stopped** wherever there was no cache.

## Decision

1. **Every collection comes from its GitHub repository, pinned by commit**, with the release in a comment. Renovate moves both together.
2. **The dependencies of a collection are declared too**, in the same file and in the same way.
3. **Nothing may fall back to Galaxy.** The install runs with `--offline`, which accepts Git repositories but no registry: a dependency that is not declared fails the CI, instead of being downloaded.

The automerge of the collections stays on, with the 3 days of wait of ADR 021.

## Rejected alternatives

- **Galaxy with pinned versions**, as before: easier to read, and it resolves the dependencies alone, but it has the problems above. With four collections and one dependency between them, that saves little.
- **Tags instead of commits:** shorter, but a tag can be moved to other code.
- **The `ansible` package of PyPI:** one pin for everything, but it brings dozens of collections we do not use, and each one waits for the release of the package.
- **Copies of the collections in this repository:** nothing to download, but thousands of files of other people to keep up to date.

## Consequences

- When an update of a collection needs a new dependency, its pull request fails in the CI until a person adds it to `ansible/requirements.yml`.
- We depend on GitHub alone, which this repository already needed for everything else.
- A commit protects the version in use, not the next one: a malicious release in an official repository would be proposed like any other. The wait of 3 days makes that less likely, and does not prevent it.
