# App secrets (KSOPS)

1. Create the Secret in plain text next to the app, for example `kubernetes/workloads/<app>/base/<name>.sops.yaml`, and encrypt it **in place**:
   ```bash
   sops encrypt --in-place kubernetes/workloads/<app>/base/<name>.sops.yaml
   ```
   `.sops.yaml` picks the recipients by path (the Pi, the recovery key and the cluster) and encrypts only `data`/`stringData`.
2. Declare a KSOPS generator in the kustomization. The template is [secret-generator.yaml](../../kubernetes/workloads/hello-world/base/secret-generator.yaml):
   ```yaml
   generators:
     - secret-generator.yaml
   ```
3. Commit and push. ArgoCD decrypts while rendering and applies the Secret.

To edit it later, use `sops kubernetes/workloads/<app>/base/<name>.sops.yaml`. In pre-commit and CI, which have no key, `scripts/ksops-stub.py` stands in for KSOPS: it generates the Secret with placeholder values only to validate the structure.

The `tests/ci-age.key` key is **public** and only exists so the hello-world demo runs in the e2e. The `sops-encrypted` hook blocks any other file encrypted to it.
