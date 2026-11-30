# 027 — Cloud worker nodes on free tiers (Oracle Cloud and Google Cloud)

- **Status:** accepted (issue #44); merged **inactive**: nothing is created until someone runs `make oracle-apply` / `make gcp-apply`
- **Date:** 2026-11-30

## Context

The cluster has one node, the notebook (k3s server, SQLite datastore, flannel over `tailscale0`, [017](017-notebook-wired-network.md)). Goal: more CPU and memory at no cost, for what does not need the NAS or the home LAN (SSO, development, stateless apps). Redundancy of the control plane was also asked for.

Free tiers checked on 2026-11-29 (confirm the terms before applying; they change without notice):

| Provider | Free compute | Verdict |
|---|---|---|
| **Oracle Always Free** | Ampere A1 (arm64) **2 OCPU / 12 GB** in total (cut from 4 / 24 on 2026-06-15), 200 GB block storage, 10 TB/month egress. Idle instances (p95 CPU < 20% for 7 days) can be reclaimed. | **Yes**: one VM with all of it |
| **Google Cloud** | one `e2-micro` (x86_64, 2 shared vCPU, 1 GB) in `us-west1`, `us-central1` or `us-east1`; 30 GB standard disk; **1 GB/month** of egress | **Yes**, small and *metered*: `us-east1` |
| Oracle AMD micro | 1/8 OCPU, 1 GB | No: the k3s agent and Tailscale take most of it |
| AWS, Azure | credits for 6 / 12 months, nothing permanent | No |
| alwaysdata, GratisVPS, AlaVPS, others | shared hosting or terms that could not be verified | No: no kubelet, or not reliable |

## Decision

- **Role: agents only.** The VMs join the notebook's k3s as workers (`k3s_agent` group, role `k3s` with `k3s_mode: agent`). They hold no secrets, no kubeconfig and no age key.
- **One A1 VM with the whole 2 OCPU / 12 GB**, not two: less per-node overhead, and room for bigger pods. One more `e2-micro` in GCP, marked metered.
- **Opt-in scheduling.** Cloud nodes register with the taint `node.homelab/location=cloud:NoSchedule` and the labels `node.homelab/{location,provider,metered}`. Nothing that exists today moves: a workload goes there only with the toleration (and `nodeSelector kubernetes.io/arch` when the image is not multi-arch). The `otel-agent` DaemonSet tolerates the taint and skips metered nodes (every log line would leave a 1 GB/month budget).
- **Workloads there must not need the NAS, the home LAN or `local-path`.** The NFS exports exist only on the LAN, and a `local-path` volume does not follow the pod. Stateless apps only.
- **Network.** The node joins the tailnet at first boot (cloud-init); k3s uses `node-ip` = tailnet IPv4 and `flannel-iface: tailscale0`, as on the notebook. The agent reaches the server's API at `https://<notebook MagicDNS>:6443` (already in `tls-san`). No inbound port from the internet except udp 41641 (direct Tailscale connections); **no SSH from the internet**. Latency to the server only affects the kubelet's heartbeat: a lost link marks the node NotReady (an `info` alert, `k8s-node-notready`), it does not touch the notebook's workloads.
- **Provisioning.** OpenTofu in `infra/oracle` and `infra/gcp`, same pattern as `infra/hetzner` ([019](019-offsite-backup-hetzner-restic.md)): state encrypted by OpenTofu and committed, credentials in `secrets.sops.yaml` (Pi and recovery key). Validations in the variables refuse sizes outside the free tier; an Oracle budget of US$ 1 with an alert on any spend; `prevent_destroy` and `ignore_changes` on the instance (the cloud-init auth key is one-use, so a new image or user data must never recreate it). Ansible keeps the inventory model: the VMs go in the gitignored `local.yaml`.
- **First boot is outside Ansible.** cloud-init creates the Ansible user (keys of the control node, no password, no root), installs Tailscale and runs `tailscale up` with a one-use, short-lived, pre-authorized key tagged `tag:homelab-cloud`. On Oracle it also opens `tailscale0` in the image's iptables. This is the same exception as the control node's Tailscale ([016](016-control-node-raspberry-pi.md)): it only happens on a VM that does not exist yet, never on the notebook, and the playbook still never changes Tailscale, SSH or the firewall (hook `no-lockout`). After that the VMs are managed by `make apply` like the notebook (`site.yaml`, play "Join the cloud worker nodes").
- **Join token.** `k3s_agent_token` (SOPS, `ansible/secrets`) is set on the server as `agent-token` and on the agents as `token`. It admits agents only, never servers. Setting it restarts k3s on the notebook once (the API is unavailable for a few seconds; running pods are not affected).
- **No HA control plane now.** See below.

## Why not a redundant control plane

k3s HA needs an embedded etcd (`cluster-init`) with an odd number of servers, so three: the notebook and two clouds. That means:

- **Quorum:** the notebook's API would depend on reaching two of the three over the internet. A home outage (or a Tailscale hiccup) leaves the notebook without quorum, so the *one* node that runs everything loses its API. Today it keeps working alone. With one server the cluster is more available at home, not less.
- **Secrets:** every server holds the datastore, i.e. all Secrets, on a public cloud.
- **Latency:** etcd is sensitive to heartbeats above ~100 ms; the notebook to Oracle `sa-*`/`us-*` over the tailnet is borderline.
- **Migration:** SQLite → etcd on the live notebook is a one-way change, and is exactly what issue #43 (rehearsed k3s upgrade) is meant to make safe.
- The 1 GB e2-micro cannot be an etcd member.

Revisit when (a) #43 is done, (b) the NAS-free workloads justify depending on the cloud, and (c) there is a second home node (a second server at home, plus one cloud, is the smallest layout where losing the internet keeps quorum).

## Consequences and risks

- **Reclamation:** Oracle may stop idle instances. Mitigation: upgrade the tenancy to Pay As You Go (nothing is billed within the free limits, and the budget alert warns otherwise); *confirm in the current terms before relying on it*. Losing the node costs nothing but capacity.
- **"Out of host capacity"** is common for A1 on `tofu apply`: retry, or change `availability_domain_index`.
- **Egress (GCP):** 1 GB/month. Keep metered nodes out of every DaemonSet and out of heavy workloads.
- **Labels and taints are registration-time only.** To change them, delete the Node and restart the agent.
- **Secrets on the VM:** the auth key lives in the instance metadata (readable from the VM). Use a one-use key that expires in an hour. A pod scheduled there can read the Secrets it mounts, nothing else (NodeRestriction); pods needing sensitive Secrets should not tolerate the taint.
- **Not exercised in CI:** the runner has one machine. CI covers lint, `tofu validate` and the server's `agent-token`; the join is verified by hand (README).
- **Removing a node:** `kubectl drain` and `kubectl delete node`, `make reset` (agents play), then `tofu destroy` after removing `prevent_destroy`.
