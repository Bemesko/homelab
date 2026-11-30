#!/usr/bin/env bash
# Finishes the Nextcloud secrets (docs/adr/028). Run it on the control node (the Pi), where the age key is,
# once before the first sync:
#   scripts/nextcloud-secrets.sh <tailnet-fqdn> <lan-domain>
#   e.g. nextcloud.<tailnet>.ts.net  nextcloud.<name>.duckdns.org
# 1. sets the trusted domains (the names the browser and the apps use) in the credentials Secret;
# 2. copies the RustFS secret key of the nextcloud Postgres backups into rustfs-cnpg-users, so the user
#    cnpg-nextcloud that the provisioning Job creates has the same key as the ObjectStore credentials.
# Re-running it with the same arguments changes nothing but the SOPS metadata.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly REPO_ROOT
readonly CREDENTIALS="${REPO_ROOT}/kubernetes/workloads/nextcloud/overlays/tailscale/credentials.sops.yaml"
readonly S3="${REPO_ROOT}/kubernetes/workloads/nextcloud/database/overlays/nas/s3.sops.yaml"
readonly CNPG_USERS="${REPO_ROOT}/kubernetes/workloads/rustfs/cnpg-users.sops.yaml"

if [[ $# -ne 2 ]]; then
  echo "Usage: $0 <tailnet-fqdn> <lan-domain>" >&2
  exit 1
fi
tailnet_fqdn="$1"
lan_domain="$2"
for name in "${tailnet_fqdn}" "${lan_domain}"; do
  if ! [[ "${name}" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]]; then
    echo "ERROR: '${name}' is not a host name (lower case letters, digits, dots and dashes)" >&2
    exit 1
  fi
done

# Space separated: the image's entrypoint splits NEXTCLOUD_TRUSTED_DOMAINS on spaces.
domains="${tailnet_fqdn} ${lan_domain}"
sops set "${CREDENTIALS}" '["stringData"]["NEXTCLOUD_TRUSTED_DOMAINS"]' "$(jq -Rn --arg v "${domains}" '$v')"

secret_key="$(sops decrypt --extract '["stringData"]["ACCESS_SECRET_KEY"]' "${S3}")"
sops set "${CNPG_USERS}" '["stringData"]["cnpg-nextcloud"]' "$(jq -Rn --arg v "${secret_key}" '$v')"

echo "OK: trusted domains and cnpg-nextcloud set. Review with 'sops <file>' and commit:"
echo "  ${CREDENTIALS#"${REPO_ROOT}"/}"
echo "  ${CNPG_USERS#"${REPO_ROOT}"/}"
