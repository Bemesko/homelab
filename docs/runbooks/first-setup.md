# First setup

## 1. Tools

On the control node, `make control-node` installs the runtime tools for you (see [Control node](control-node.md)). On a development machine (Linux x86_64, for example WSL):

```bash
make deps                 # tools with pinned version/sha256 in ~/.local/bin + Ansible collections
pre-commit install
```

`make deps` installs everything on x86_64 and only the runtime tools (no pre-commit, ansible-lint or kubeconform) on aarch64. The repo can live under `/mnt/c/...`. The `Makefile` exports `ANSIBLE_CONFIG`, because under `/mnt/c` Ansible ignores the `ansible.cfg` of a world-writable directory. Commit **from WSL** so the hooks run; if one slips through, the CI `lint` job runs the same hooks.

## 2. SSH access to the laptop

The control node's own SSH key is authorized by Ansible (`make control-access`, add only; see [Control node](control-node.md)). For a first machine that has no key on the hosts yet, `ssh-copy-id` still works:

```bash
ssh-copy-id <user>@<magicdns-hostname>
cp ansible/inventory/inventory.example.yaml ansible/inventory/local.yaml   # and fill it in
```

## 3. age keys

Each machine that edits secrets has its own age identity, and one **recovery** key exists only in the password manager. The control node creates its identity itself (`make control-node` prints its public key). Create the recovery key once:

```bash
age-keygen   # public key (age1...) → .sops.yaml, `recovery`; private key (AGE-SECRET-KEY-1...) → password manager only
```

Never commit or paste the private part. Every public key goes in `.sops.yaml`, followed by `sops updatekeys <file>` on each `*.sops.yaml`. Without a private key that is a recipient, the secrets cannot be decrypted.

## 4. Tailscale (admin console)

1. In the policy, under `tagOwners`, add:
   ```json
   "tag:k8s-operator": ["autogroup:admin"],
   "tag:k8s": ["tag:k8s-operator"]
   ```
2. Under Trust credentials, create an **OAuth client** with the *Devices Core* and *Auth Keys* (write) scopes and the `tag:k8s-operator` tag.
3. Under DNS, keep **MagicDNS** and **HTTPS Certificates** enabled.
4. For the control node, add `"tag:control-node": ["autogroup:admin"]` under `tagOwners`, then create a **tagged, pre-authorized auth key** (Settings → Keys) with that tag. It goes in `ansible/secrets/secrets.sops.yaml` as `tailscale_auth_key`; it is only used while the Pi is not logged in.

## 5. Secrets

```bash
cp ansible/secrets/secrets.example.yaml ansible/secrets/secrets.sops.yaml
sops ansible/secrets/secrets.sops.yaml   # fill in the OAuth client id/secret and the control node's tailscale_auth_key
```

If the file already exists in plain text, encrypt it with `sops --encrypt --in-place ...`. The `sops-encrypted` hook blocks committing a decrypted file.

Also fill in `sops_age_cluster_key` with the cluster's age private key, which KSOPS uses. Generate it with `age-keygen` and put the matching public key in `.sops.yaml`, in the `kubernetes/` rule.
