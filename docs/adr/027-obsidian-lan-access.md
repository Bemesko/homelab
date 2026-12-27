# 027 — Obsidian on the home network: DuckDNS certificate, with an IP fallback

- **Status:** accepted
- **Date:** 2026-11-29
- **Topic:** Household services

## Context

Both Obsidian instances ([ADR 006](006-obsidian-nas-nfs.md), [ADR 022](022-second-obsidian-instance.md)) were reachable only through the tailnet. Computers at home should also reach them without Tailscale, with the same basic auth.

The image needs a secure context (WebCodecs), so plain HTTP on the LAN does not work. The repository is public, and nothing may be exposed to the internet.

## Decision

- **A name under DuckDNS with a Let's Encrypt certificate.** `<name>.duckdns.org` points to the laptop's fixed LAN address ([ADR 018](018-wake-on-lan-from-control-node.md)), and each vault is `<vault>.<name>.duckdns.org`. The certificate comes from the DNS-01 challenge, so no port is opened on the router.
- **Traefik as a plain Deployment** (`workloads/lan-proxy`), with the file provider only: no chart, CRDs or API access. It listens on port 443 of the node (k3s ServiceLB) and forwards to the same Services as the tailnet Ingresses, so each instance keeps its own basic auth.
- **One wildcard certificate** (`*.<name>.duckdns.org`). DuckDNS holds a single TXT record per domain, so only one challenge runs at a time.
- **The domain, token and ACME e-mail live in a SOPS Secret** of the `tailscale` overlay. The DuckDNS A record is set by hand on the DuckDNS site.
- **A fallback by IP:** a NodePort per instance (30001 `borbsidian`, 30002 `natsidian`) to the image's own HTTPS port, with its self-signed certificate. It works without DuckDNS or the internet.
- The tailnet Ingresses do not change here. (Since [ADR 031](031-sso-tsidp.md) they point at an `oauth2-proxy` that signs the owner in with Tailscale; the routes and NodePorts of this ADR still go straight to the Service with the basic auth, and are the one path without SSO.)

## Rejected alternatives

- **Plain HTTP on the node IP.** The browser blocks what the interface needs; every computer would need a flag, and the password would travel in clear text.
- **nip.io or sslip.io.** They only translate a name into an address. We cannot write their DNS records, so there is no certificate for a private address.
- **Only the self-signed certificate.** Every computer has to accept a warning. Kept as the fallback.
- **Our own CA with cert-manager.** The CA has to be installed on every device.
- **cert-manager with a third-party DuckDNS webhook, or the Traefik chart.** More components and permissions than two fixed routes need.

## Consequences

- Ports 443, 30001 and 30002 are open on every interface of the laptop: the home network, any Wi-Fi it joins and the tailnet. The only protection is the basic auth, with no limit on attempts, and the container has a terminal.
- The name and the private address are public (DNS and Certificate Transparency). The DuckDNS token can change every name of the account.
- DuckDNS has no service guarantee. When it or the internet is down, use the address by IP.
- CI runs `base`: it checks the routes with Traefik's self-signed certificate, not the issuance through DuckDNS. Nothing alerts on certificate expiry.
- A new instance (see ADR 022) also needs its NodePort service, its route in `routes.yaml.tmpl` and its e2e check.
