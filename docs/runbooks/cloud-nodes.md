# Cloud worker nodes (free tiers)

Free-tier VMs join the cluster as k3s **agents** ([ADR 029](../adr/029-cloud-worker-nodes-free-tier.md)): an Oracle Always Free Ampere A1 (arm64, 2 OCPU / 12 GB). The control plane stays on the notebook. Nothing is created until you run the steps below.

0. **Oracle account:** create a *Free Tier* account and **do not upgrade it to Pay As You Go**: a free-only tenancy cannot create paid resources, so it cannot be billed (the card is only for verification). Oracle has no hard spending cap on upgraded accounts, only budget alerts ([ADR 029](../adr/029-cloud-worker-nodes-free-tier.md#billing-and-spending-limits-oracle)). Choose the home region carefully: it cannot be changed, and Always Free resources only exist there.
1. **Tailscale admin console** (policy): add `"tag:homelab-cloud": ["autogroup:admin"]` under `tagOwners`, and an ACL that lets that tag reach only the notebook (tcp 6443 and 10250, udp 8472) and the otel gateway, and the control node reach the tag (ssh). Create a **one-use, pre-authorized key with the shortest expiry the console offers**, tagged `tag:homelab-cloud`, for each VM.
2. **Secrets, on the Pi:**
   - `sops ansible/secrets/secrets.sops.yaml`: set `k3s_agent_token` (`openssl rand -hex 32`).
   - Oracle: `sops infra/oracle/secrets.sops.yaml` with `TF_VAR_tenancy_ocid`, `TF_VAR_user_ocid`, `TF_VAR_api_key_fingerprint`, `TF_VAR_api_private_key`, `TF_VAR_region` (the **home** region), `TF_VAR_tailscale_auth_key`, `TF_VAR_ssh_public_keys` (JSON list with the control node's public key) and `TF_VAR_state_passphrase`.
3. **Create the VM:** `make oracle-plan`, then `make oracle-apply` (on "Out of host capacity" retry later or change `availability_domain_index`). The VM shows up in `tailscale status` with the tag within a couple of minutes.
4. **Join the cluster:** add the VM to the `k3s_agent` group of `ansible/inventory/local.yaml` (see `inventory.example.yaml`: MagicDNS name, `cloud_provider`), then `make plan` and `make apply`. The first apply restarts k3s on the notebook once (the new `agent-token`).
5. **Check:** `kubectl get nodes -o wide` shows the node Ready with the taint and the `node.homelab/*` labels; a test pod with the toleration below resolves DNS and reaches a Service on the notebook; a second `make apply` gives `changed=0`.

Run something on the cloud nodes (stateless, no NAS, no `local-path`):

```yaml
spec:
  nodeSelector:
    node.homelab/location: cloud
    kubernetes.io/arch: arm64   # drop it for multi-arch images
  tolerations:
    - {key: node.homelab/location, operator: Equal, value: cloud, effect: NoSchedule}
```

**Remove a node:** `kubectl drain <node> --ignore-daemonsets --delete-emptydir-data`, `kubectl delete node <node>`, `make reset` (it also asks about the agents), take the host out of `local.yaml`, remove `prevent_destroy` in `infra/<provider>/main.tf` and `tofu destroy`.
