# Working in this repository

Only what no check tells you. What is where: [README.md](README.md). Why: [docs/README.md](docs/README.md).

## Never

- **When an architecture test fails, fix the change, not the test.** NEVER add an exception, raise a limit, or loosen, skip or delete a rule in `tests/architecture/` unless the owner approved that specific exception in the conversation. If the rule looks wrong or cannot be met, stop and ask, with the reason. A green CI is never the reason
- Never push to `main`: it takes pull requests with `ci-ok` green
- Never change the GitHub rules in the UI or with `gh api`: only through `infra/github/` (ADR 020)
- Never write the hostname, the user, or the paths and IDs of the NAS in a versioned file: they live in `ansible/inventory/local.yaml`
- Never widen the limits of the `claude` user to make a test pass (ADRs 026, 040)
- Nothing in a cloud node may need the LAN, and its first boot is cloud-init, never Ansible (ADR 029)

## Where to change things

- **Secrets:** only on the control node, the one machine with an age key. Credentials live only in `*.sops.yaml` files
- **Versions:** chart versions only in `kubernetes/apps/values.yaml`. After editing a version by hand, run `scripts/update-checksums.sh <depName>`. A new kind of version pin needs a Renovate manager (ADR 021)
- **Generated files:** change the source and run the generator. Documentation: `make docs`. SLOs: `base/slos/specs/`, then `scripts/generate-slos.sh`. Community dashboards: `scripts/vendor-dashboards.sh`. The SLO and the probes of a catalog app come from its file
- **A new rule** is a test in `tests/architecture/` or a native mechanism, never a sentence here (ADR 037)
- **Documentation** never describes what the code says: generate it, or leave it out

## Before you finish

- Everything in the repository is in English
- `make test-changed` before a push; `make test` for a change to the manifests
- On the machines: `make plan`, then `make apply`
