# Product direction

What the homelab is for, and where it is going next. How it is built lives in the [README](README.md) and the [ADRs](docs/adr/). The live order of work is on the [board](https://github.com/users/Bemesko/projects/2) (Area = homelab).

## Who it is for

In order of importance:

1. **The household:** services Bernardo and Natalia use every day (photos, files, Home Assistant, backups).
2. **The apps:** the platform that runs [grocery-ops](https://github.com/Bemesko/grocery-ops), bernats-finances and the apps that come next.
3. **Portfolio and learning:** a lab for platform and SRE work. Each objective ends with a case study on [bemesko.github.io](https://bemesko.github.io/).
4. **Independence from cloud services:** moving data and costs off Google and similar services.

## Objectives (cycle ending March 2027)

Each objective is a parent issue; its deliverables are the sub-issues. At most two are active at a time.

| Priority | Objective | State |
|---|---|---|
| 1 | [#253](https://github.com/Bemesko/homelab/issues/253) A reliable foundation: stays up, never loses data | active |
| 2 | [#254](https://github.com/Bemesko/homelab/issues/254) A platform that makes new apps cheap to build and run | active |
| next | [#255](https://github.com/Bemesko/homelab/issues/255) The household gets more out of the homelab | next cycle |
| next | [#256](https://github.com/Bemesko/homelab/issues/256) Running the cluster takes little upkeep | next cycle |

### Why this order

- **Foundation first.** Heavy disk I/O on the laptop stalls the control plane, and the NAS has no off-site copy. Restores are rehearsed for one database only (a weekly drill of grocery-ops). Everything else sits on top of this.
- **Platform second.** It makes every future app cheaper, both to build and to maintain, and it is strong portfolio material. grocery-ops and bernats-finances are its first customers.
- **Household and upkeep wait.** They are valuable, but two active objectives keep the focus. The Google Drive mirror (#241) waits with the household objective.

## Principles

- **An objective is done when its key results are met and its case study is published.**
- **Key results start from a measured baseline.** Where there is none yet, measuring it is the first step. The monthly review reads them in the dashboard "Key results" in Grafana, and updates the ones measured by hand in [`key-results.yaml`](kubernetes/workloads/observability/base/slos/key-results/key-results.yaml).
- **App ideas are not deliverables.** Issues labelled `app-idea` are future products. After triage (#246) an idea gets its own repository, product doc and objectives, and the homelab issue is closed with a link to it. The homelab only provides the platform.
- **Third-party services are configuration, not products.** Nextcloud, Immich, Home Assistant and Frigate stay in this backlog.
