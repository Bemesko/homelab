# 029 — Cloud worker node on the Oracle Cloud Always Free tier

- **Status:** accepted (issue #44); merged **inactive**: nothing is created until someone runs `make oracle-apply`
- **Date:** 2026-11-30
- **Topic:** Cluster and GitOps

## Context

The cluster has one node, the notebook (k3s server, SQLite datastore, flannel over `tailscale0`, [017](017-notebook-wired-network.md)). Goal: more CPU and memory at no cost, for what does not need the NAS or the home LAN (SSO, development, stateless apps). Redundancy of the control plane was also asked for.

Free tiers checked on 2026-11-29 (confirm the terms before applying; they change without notice):

| Provider | Free compute | Verdict |
|---|---|---|
| **Oracle Always Free** | Ampere A1 (arm64) **2 OCPU / 12 GB** in total (cut from 4 / 24 on 2026-06-15), 200 GB block storage, 10 TB/month egress. Idle instances (p95 CPU < 20% for 7 days) can be reclaimed. | **Yes**: one VM with all of it |
| Google Cloud | one `e2-micro` (x86_64, 1 GB RAM) in `us-west1`, `us-central1` or `us-east1`; about 1 GB/month of free egress (not verified against Google's page) | **Left out for now**: 1 GB of RAM leaves nothing after the k3s agent, and every packet to the tailnet is egress, billed beyond the free amount with no way to cap it. Can be added later with the same pattern |
| Oracle AMD micro | 1/8 OCPU, 1 GB | No: the k3s agent and Tailscale take most of it |
| AWS, Azure | credits for 6 / 12 months, nothing permanent | No |
| alwaysdata, GratisVPS, AlaVPS, others | shared hosting or terms that could not be verified | No: no kubelet, or not reliable |

## Decision

- **Role: agents only.** The VMs join the notebook's k3s as workers (`k3s_agent` group, role `k3s` with `k3s_mode: agent`). They hold no secrets, no kubeconfig and no age key.
- **One A1 VM with the whole 2 OCPU / 12 GB**, not two: less per-node overhead, and room for bigger pods.
- **Opt-in scheduling.** Cloud nodes register with the taint `node.homelab/location=cloud:NoSchedule` and the labels `node.homelab/{location,provider}`. Nothing that exists today moves: a workload goes there only with the toleration (and `nodeSelector kubernetes.io/arch` when the image is not multi-arch). The `otel-agent` DaemonSet tolerates the taint, so logs and metrics of the node reach the gateway.
- **Workloads there must not need the NAS, the home LAN or `local-path`.** The NFS exports exist only on the LAN, and a `local-path` volume does not follow the pod. Stateless apps only.
- **Network.** The node joins the tailnet at first boot (cloud-init); k3s uses `node-ip` = tailnet IPv4 and `flannel-iface: tailscale0`, as on the notebook. The agent reaches the server's API at `https://<notebook MagicDNS>:6443` (already in `tls-san`). No inbound port from the internet except udp 41641 (direct Tailscale connections); **no SSH from the internet**. Latency to the server only affects the kubelet's heartbeat: a lost link marks the node NotReady (an `info` alert, `k8s-node-notready`), it does not touch the notebook's workloads.
- **Provisioning.** OpenTofu in `infra/oracle`, same pattern as `infra/hetzner` ([019](019-offsite-backup-hetzner-restic.md)): state encrypted by OpenTofu and committed, credentials in `secrets.sops.yaml` (Pi and recovery key). Validations in the variables refuse sizes outside the free tier; `prevent_destroy` and `ignore_changes` on the instance (the cloud-init auth key is one-use, so a new image or user data must never recreate it). Ansible keeps the inventory model: the VMs go in the gitignored `local.yaml`.
- **First boot is outside Ansible.** cloud-init creates the Ansible user (keys of the control node, no password, no root), installs Tailscale and runs `tailscale up` with a one-use, short-lived, pre-authorized key tagged `tag:homelab-cloud`. On Oracle it also opens `tailscale0` in the image's iptables. This is the same exception as the control node's Tailscale ([016](016-control-node-raspberry-pi.md)): it only happens on a VM that does not exist yet, never on the notebook, and the playbook still never changes Tailscale, SSH or the firewall (hook `no-lockout`). After that the VMs are managed by `make apply` like the notebook (`site.yaml`, play "Join the cloud worker nodes").
- **Join token.** `k3s_agent_token` (SOPS, `ansible/secrets`) is set on the server as `agent-token` and on the agents as `token`. It admits agents only, never servers. Setting it restarts k3s on the notebook once (the API is unavailable for a few seconds; running pods are not affected).
- **No HA control plane now.** See below.

## Why not a redundant control plane

k3s HA needs an embedded etcd (`cluster-init`) with an odd number of servers, so three: the notebook and two clouds. That means:

- **Quorum:** the notebook's API would depend on reaching two of the three over the internet. A home outage (or a Tailscale hiccup) leaves the notebook without quorum, so the *one* node that runs everything loses its API. Today it keeps working alone. With one server the cluster is more available at home, not less.
- **Secrets:** every server holds the datastore, i.e. all Secrets, on a public cloud.
- **Latency:** etcd is sensitive to heartbeats above ~100 ms; the notebook to Oracle `sa-*`/`us-*` over the tailnet is borderline.
- **Migration:** SQLite → etcd on the live notebook is a one-way change, and is exactly what issue #43 (rehearsed k3s upgrade) is meant to make safe.

Revisit when (a) #43 is done, (b) the NAS-free workloads justify depending on the cloud, and (c) there is a second home node (a second server at home, plus one cloud, is the smallest layout where losing the internet keeps quorum).

## Consequences and risks

- **Reclamation:** Oracle can reclaim idle Always Free instances (CPU, network and, on A1, memory all below 20% over 7 days, see "Billing" below), and a lightly used agent will fit that. Losing the node costs only capacity; that is accepted.
- **"Out of host capacity"** is common for A1 on `tofu apply`: retry, or change `availability_domain_index`.
- **Labels and taints are registration-time only.** To change them, delete the Node and restart the agent.
- **Secrets on the VM:** the auth key lives in the instance metadata (readable from the VM). Use a one-use key with the shortest expiry the console offers, and revoke it once the node has joined. A pod scheduled there can read the Secrets it mounts, nothing else (NodeRestriction); pods needing sensitive Secrets should not tolerate the taint.
- **Not exercised in CI:** the runner has one machine. CI covers lint, `tofu validate` and the server's `agent-token`; the join is verified by hand ([runbook](../runbooks/cloud-nodes.md)).
- **Removing a node:** `kubectl drain` and `kubectl delete node`, `make reset` (agents play), then `tofu destroy` after removing `prevent_destroy`.

## Billing and spending limits (Oracle)

Oracle has **no hard spending cap on a paid account**: budgets and alert rules only send e-mails. What is a hard limit is the account state. Checked on 2026-11-30 against Oracle's [Free Tier FAQ](https://www.oracle.com/cloud/free/faq/) and the [Always Free Resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) page:

- **Sign-up.** One free account per person. The card (credit, or debit that works like one; no prepaid, virtual single-use or PIN-only debit) is for identity verification: Oracle may place a temporary authorization hold, removed by the bank in about 3 to 5 days, with no charge.
- **Free Trial.** US$ 300 of credit for up to 30 days. Paid resources created during the trial are reclaimed when it ends.
- **Free-tier account that is not upgraded.** After the trial it keeps the Always Free resources "for an unlimited period" and cannot create paid ones; Always Free resources cannot be turned into paid ones until the account is upgraded. With nothing paid to create, nothing can be billed. This is the closest thing to a hard limit.
- **Pay As You Go.** Oracle does not charge for Always Free resources after an upgrade, only for usage above the Always Free limits, and there is no cap on that. Oracle suggests the upgrade for "out of host capacity" (it "gives you access to more types of Compute resources") and says such accounts "are subject to different capacity limits". It does **not** say that upgraded accounts are exempt from idle reclamation. Its page points to **compartment quotas** to "control resource consumption": unlike a budget, a quota refuses to create resources, so an upgraded tenancy with a quota that allows only the Always Free shapes and sizes would be a second way to get a hard limit (not implemented; compute, block volume and network need their own entries and outbound data cannot be capped).
- **A1 above the allowance.** If a tenancy has more A1 OCPU or memory than the Always Free total when the trial ends, all its A1 instances are disabled and deleted after 30 days unless the account is upgraded. The OpenTofu validations keep the node inside the allowance, so this must not happen.
- **"Out of host capacity"** is documented as a temporary lack of Always Free shapes in the home region. Oracle's advice: try another availability domain (`availability_domain_index`), wait, or upgrade; the FAQ says it "might take several days".
- **Idle accounts.** An account left idle for 30 days or more "may be deemed abandoned" and suspended or terminated. A running node is the activity, but keep logging in from time to time.

**Decision: stay on the free-only account.** The owner wants a hard limit; an upgraded tenancy trades it for better capacity. A mistake would hit the tenancy's own limits (the apply fails) rather than the card. The `oci_budget_budget` and its alert rule exist but are off (`payg_budget_guard = false`): turn them on, with `budget_alert_email`, **if the tenancy is ever upgraded**, and remember they alert, never stop.

**Allowance (Always Free Resources page).** VM.Standard.A1.Flex: 1,500 OCPU-hours and 9,000 GB-hours per month, i.e. **2 OCPU / 12 GB** in total, as one instance or two of 1 OCPU. Block storage: **200 GB** for boot and block volumes together (minimum boot volume 50 GB), five backups, and only in the home region (outside it, regular prices apply). Outbound data: **10 TB per month**. Ubuntu is among the supported A1 images. The variable validations in `infra/oracle` match these numbers.

**Idle reclamation.** An instance is idle, and may be reclaimed, when during 7 days **all** of these hold: CPU p95 below 20%, network below 20% and (A1 only) memory below 20%. A k3s agent with a few small pods will probably meet all three, so **expect the node to be reclaimed** unless it does real work. Losing it costs capacity only.

**Not verified:** the Ubuntu 26.04 image name in the home region (visible only in the console or the API), and whether a stopped or reclaimed instance can simply be started again.

Consequences of staying free-only: the node may be stopped when idle and A1 capacity may be unavailable for days. Neither affects the notebook; both only reduce the extra capacity.
