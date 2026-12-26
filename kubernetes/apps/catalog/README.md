# App catalog

One file per app from another repository, named after the app: `<name>.yaml` becomes the namespace, the Service of the
app's `deploy/base` and the host on the tailnet. The `apps` and `app-platform` ApplicationSets
(`templates/app-sets.yaml`) read these files; what the platform gives the app is described in
[ADR 033](../../../docs/adr/033-app-platform-contract.md) and in the chart `kubernetes/platform/app`.

```yaml
repoURL: https://github.com/<owner>/<repo>   # bernats-homelab or Bemesko, public for Bemesko
targetRevision: vX.Y.Z                       # a release tag, never a branch (the release of the app bumps it)
imageDigest: sha256:...                      # of ghcr.io/<owner>/<repo>:<targetRevision> (the release of the app bumps it)
host: <name>                                 # optional, name on the tailnet
sso: true                                    # optional, default true; false needs `ssoReason`
database: {}                                 # optional: Postgres with backup; size, backupSchedule, restoreFrom
secrets: [alexa]                             # optional, in one line: the app's own secrets (Secret <name>-alexa)
```

The file is checked by the schema of the platform chart (`kubernetes/platform/app/values.schema.json`), which
`scripts/render-manifests.sh` renders for each file. The secrets of the app (`<name>-sso`, `<name>-postgres-s3`) are in
`kubernetes/workloads/apps/<name>/`, written by `scripts/app-secrets.sh` on the control node.

A secret of the app itself (an API token, say) is declared in `secrets` and lives next to those two, as
`<secret>.sops.yaml` with the Secret `<name>-<secret>`. Write it and encrypt it in place before running the script, which
adds it to the generator. In the app, read it with `envFrom` and `optional: true`: the CI of the app does not have it.
