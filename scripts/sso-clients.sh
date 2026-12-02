#!/usr/bin/env bash
# Finishes the SSO secrets (docs/adr/031). Run it on the control node (the Pi), where the age key is:
#   scripts/sso-clients.sh <tailnet-domain> <admin-email>[,<admin-email>...] [--rotate]
#   e.g. <name>.ts.net  you@example.com,other@example.com
# 1. gives each app that signs in with Tailscale (today: Grafana) an OIDC client id and secret, generated here and
#    written only to SOPS files, never shown;
# 2. turns the app's sign-in on and sets who is an administrator (the e-mails; everyone else is a viewer);
# 3. writes the clients file of tsidp (kubernetes/workloads/tsidp/base/clients.sops.yaml) from those same files, so
#    the provider and the apps always agree.
# Re-running it with the same arguments keeps the credentials and changes nothing but the SOPS metadata;
# --rotate generates new ones. Afterwards commit the files and restart the pods (the script says which).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly REPO_ROOT
readonly CLIENTS_FILE="${REPO_ROOT}/kubernetes/workloads/tsidp/base/clients.sops.yaml"
readonly GRAFANA_FILE="${REPO_ROOT}/kubernetes/workloads/observability/overlays/tailscale/grafana-sso.sops.yaml"
# The clients file is read by tsidp as it is: the zero time stands for "not recorded", and it keeps re-runs identical.
readonly CREATED_AT="0001-01-01T00:00:00Z"

usage() {
  echo "Usage: $0 <tailnet-domain> <admin-email>[,<admin-email>...] [--rotate]" >&2
  exit 1
}

rotate=false
args=()
for arg in "$@"; do
  if [[ "${arg}" == "--rotate" ]]; then
    rotate=true
  else
    args+=("${arg}")
  fi
done
[[ ${#args[@]} -eq 2 ]] || usage
tailnet_domain="${args[0]}"
admin_emails="${args[1]}"

if ! [[ "${tailnet_domain}" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]]; then
  echo "ERROR: '${tailnet_domain}' is not a host name (lower case letters, digits, dots and dashes)" >&2
  exit 1
fi
# The e-mails go inside single quotes in a JMESPath rule: no quotes, spaces or backslashes allowed.
IFS=',' read -r -a emails <<<"${admin_emails}"
for email in "${emails[@]}"; do
  if ! [[ "${email}" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]]; then
    echo "ERROR: '${email}' is not an e-mail address" >&2
    exit 1
  fi
done

# JSON string for `sops set`.
json_string() {
  jq -Rn --arg v "$1" '$v'
}

sops_get() { # <file> <key>
  sops decrypt --extract "[\"stringData\"][\"$2\"]" "$1"
}

sops_put() { # <file> <key> <value>
  sops set "$1" "[\"stringData\"][\"$2\"]" "$(json_string "$3")"
}

# Keeps the credentials of a client that already has them, unless --rotate.
ensure_credentials() { # <file> <id-key> <secret-key>; prints "<id> <secret>"
  local file="$1" id_key="$2" secret_key="$3" id secret
  id="$(sops_get "${file}" "${id_key}")"
  if [[ "${rotate}" == true || "${id}" == "unset" ]]; then
    id="$(openssl rand -hex 16)"
    secret="$(openssl rand -hex 32)"
    sops_put "${file}" "${id_key}" "${id}"
    sops_put "${file}" "${secret_key}" "${secret}"
  else
    secret="$(sops_get "${file}" "${secret_key}")"
  fi
  echo "${id} ${secret}"
}

# One entry of the tsidp clients file (the format of oidc-funnel-clients.json).
client_entry() { # <id> <secret> <name> <redirect-uri>
  jq -cn --arg id "$1" --arg secret "$2" --arg name "$3" --arg uri "$4" --arg created "${CREATED_AT}" \
    '{($id): {client_id: $id, client_secret: $secret, client_name: $name, redirect_uris: [$uri], redirect_uri: $uri, created_at: $created}}'
}

# --- Grafana ----------------------------------------------------------------------------------------------------
read -r grafana_id grafana_secret < <(
  ensure_credentials "${GRAFANA_FILE}" GF_AUTH_GENERIC_OAUTH_CLIENT_ID GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET
)
quoted=()
for email in "${emails[@]}"; do
  quoted+=("'${email}'")
done
list="$(
  IFS=,
  echo "${quoted[*]}"
)"
sops_put "${GRAFANA_FILE}" GF_AUTH_GENERIC_OAUTH_ROLE_ATTRIBUTE_PATH "contains([${list}], email) && 'Admin' || 'Viewer'"
sops_put "${GRAFANA_FILE}" GF_AUTH_GENERIC_OAUTH_ENABLED true

# --- tsidp ------------------------------------------------------------------------------------------------------
clients="$(client_entry "${grafana_id}" "${grafana_secret}" "Grafana" "https://grafana.${tailnet_domain}/login/generic_oauth" |
  jq -sc 'add')"
sops_put "${CLIENTS_FILE}" oidc-funnel-clients.json "${clients}"

echo "OK: Grafana sign-in turned on, tsidp clients written. Review with 'sops <file>' and commit:"
echo "  ${GRAFANA_FILE#"${REPO_ROOT}"/}"
echo "  ${CLIENTS_FILE#"${REPO_ROOT}"/}"
echo "After ArgoCD syncs, restart both so they read them:"
echo "  kubectl -n tsidp rollout restart deploy/tsidp"
echo "  kubectl -n observability rollout restart deploy/grafana"
