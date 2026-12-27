# Troubleshooting

- **Firewall enabled on the laptop.** The preflight warns but changes nothing. If pods cannot reach the API, open the k3s ranges manually (`10.42.0.0/16` pods, `10.43.0.0/16` services).
- **ArgoCD does not open at `https://argocd.<tailnet>`.** Check the Tailscale policy and tags and run `kubectl -n tailscale logs deploy/operator`.
- **Postgres hangs on startup, "too many clients" or a pod stuck in `Terminating`** (Ubuntu 26.04, kernel 7.0.0-42+). `dmesg` shows `apparmor="DENIED" operation="signal" ... peer="cri-containerd.apparmor.d//&unconfined"`. The `base` role installs a fixed AppArmor profile for the containers (workaround for [containerd#14485](https://github.com/containerd/containerd/issues/14485)). Run `make apply`; the profile is replaced in the kernel and also applies to running containers.
- **Rootless Docker does not start for `claude`.** `sudo systemctl --user -M claude@ status docker` and `journalctl _UID=$(id -u claude)`; on Ubuntu look for `apparmor="DENIED"` mentioning rootlesskit (the profile is `claude-code-rootlesskit`). The role installs the `iptables` package: Docker runs it inside its own network namespace, so it changes no rule on the host.
- **Ansible ignores `ansible.cfg`.** Use the `make` targets, or export `ANSIBLE_CONFIG=$PWD/ansible/ansible.cfg`.
