# App catalog

One file per app from another repository: `<name>.yaml`. What the app and the platform give each other is
[ADR 033](../../../docs/adr/033-app-platform-contract.md).

<!-- generated:catalog-fields -->
| Field | What it is | Required |
| --- | --- | --- |
| `repoURL` | Repository of the app, of bernats-homelab or Bemesko; a private one only in bernats-homelab | yes |
| `targetRevision` | Release tag, vX.Y.Z | yes |
| `imageDigest` | Digest of the image built from that tag | yes |
| `host` | Name on the tailnet; the default is the name of the file |  |
| `sso` | Sign-in with Tailscale in front of the app; on by default |  |
| `ssoReason` | Why the app has no sign-in; required with `sso: false` |  |
| `secrets` | Secrets of the app itself: each &lt;name> is the Secret &lt;app>-&lt;name> |  |
| `database` | Postgres with a backup that cannot be turned off; `{}` takes the defaults |  |
| `database.size` | Size of the volume |  |
| `database.backupSchedule` | When the daily backup runs (cron with seconds) |  |
| `database.restoreFrom` | Old cluster whose backup this one starts from; only read when it is created |  |
| `database.readOnlyRole` | Name of a second Postgres role that can only read; its URI is the key `uri` of the Secret &lt;app>-postgres-readonly |  |
<!-- /generated -->

## Add an app

Make the repository from [repotpl-k8s-app](https://github.com/bernats-homelab/repotpl-k8s-app) and push a tag `vX.Y.Z`. The
release opens a pull request here, with the file and what is left to do. Later versions merge by themselves.

Taking a file out never deletes the database.
