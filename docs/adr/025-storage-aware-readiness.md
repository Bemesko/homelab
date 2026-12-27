# 025 — Readiness that reflects the NAS storage

- **Status:** accepted for the two Obsidian instances; the Immich variant is documented but not implemented
- **Date:** 2026-11-28
- **Topic:** Storage and backups

## Context

The `notes` SLO ([ADR 024](024-slo-based-alerting.md)) probes Obsidian from outside and expects the `401` of its login. That answer comes before any access to the vault, so a broken NFS mount looked healthy. The NFS port probe only shows that the NAS is listening, not that the laptop can read from it.

## Decision

The Obsidian `readinessProbe` runs `stat -f` on the mounted vault, every 30s with a 5s timeout:

- `statfs` is answered by the NFS server, while listing a directory may be answered by the client cache.
- It goes through the same mount Obsidian uses, with no new secret, endpoint or probe target.
- When it fails three times the pod leaves the Service, the Tailscale Ingress cannot reach a backend and answers `502`, and the existing probe counts a failure.
- Liveness stays on the TCP port: restarting the pod cannot fix the NAS.

Since 2026-12-26 every workload with a volume on the NAS declares what it is worth without it, in the annotation `homelab/nas-dependency`, and a test compares it with the probes (`tests/architecture/rendered_storage.py`):

- `required` (Obsidian, KeePass, RustFS): of no use without the NAS, so the readiness probe checks it. RustFS does it with its own `/health/ready`.
- `partial` (Immich, Nextcloud, Home Assistant): it still does something, so the readiness probe leaves the NAS out.

No liveness or startup probe reads the NAS.

## Rejected alternatives

- **An authenticated HTTP probe:** proves the login, not the vault, and adds a secret on the control node.
- **Mounting the NFS export on the control node:** changes the NAS and tests a path Obsidian does not use.
- **Writing a canary file into the vault:** would see write failures, but the file would sync to every device.

## Consequences

- With the NAS away the Obsidian page is unavailable too; without the vault it was of no use.
- Failures that only affect writes (read-only disk, full disk) and damaged or missing files still go unseen.
- The mounts are `hard` NFSv3: while the NAS is away `stat` blocks until the probe times out.
- In CI the vault is a local-path volume, so the probe passes there without testing NFS.

## Immich: the idea, for later

Immich has the same gap: its probe route queries the database but reads nothing from the NAS. Its chart (0.13.4) fixes the readiness probe to `GET /api/server/ping`, and its values schema allows neither removing that `httpGet` nor an exec type; adding `exec` next to it renders an invalid pod. What renders correctly is a second container that only carries a readiness probe on the mounts, since a pod is ready only when every container is:

```yaml
server:
  controllers:
    main:
      containers:
        storage-check:
          image:
            repository: ghcr.io/immich-app/immich-server
            # renovate: image=ghcr.io/immich-app/immich-server
            tag: <same tag and digest as the main container>
          command: [sleep, infinity]
          resources:
            requests: {cpu: 1m, memory: 8Mi}
            limits: {memory: 32Mi}
          probes:
            readiness:
              enabled: true
              custom: true
              spec:
                exec:
                  command: [stat, -f, /data, /mnt/nas/fotos]
                periodSeconds: 30
                timeoutSeconds: 5
```

Only `helm template` was run for it. Before adopting it: check that the image has `stat` and `sleep`, accept that all of Immich becomes unavailable with the NAS (and that a rollout waits for it), and handle `sleep` as PID 1, which only stops when killed after the grace period.
