#!/usr/bin/env bash
# Makes the secrets of an app of the catalog (docs/adr/033). Run it on the control node (the Pi), where the age key is:
#   scripts/app-secrets.sh <app> [<tailnet-domain>] [--rotate] [--commit]
# The app has its file in kubernetes/apps/catalog/<app>.yaml already (the pull request that onboards it). From that file:
#   - sign-in (on unless the file says `sso: false`): a client for the app in tsidp, its cookie secret and the proxy
#     configuration, in kubernetes/workloads/apps/<app>/sso.sops.yaml (Secret <app>-sso), and the client in the clients
#     file of tsidp;
#   - database (a `database` key): the S3 keys of its backup, in kubernetes/workloads/apps/<app>/backup-s3.sops.yaml
#     (Secret <app>-postgres-s3), and the same key for the user cnpg-<app> in kubernetes/workloads/rustfs/cnpg-users.sops.yaml,
#     so the two never need to be copied by hand.
# Nothing is shown. Re-running keeps what exists and only refreshes what is derived (the proxy configuration); --rotate
# makes new credentials. The tailnet domain is the one of this machine unless it is given (<name>.ts.net).
# Afterwards: commit (or pass --commit), push, and merge the pull request of the app.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly REPO_ROOT
readonly CLIENTS_FILE="kubernetes/workloads/tsidp/base/clients.sops.yaml"
readonly RUSTFS_USERS_FILE="kubernetes/workloads/rustfs/cnpg-users.sops.yaml"

usage() {
  echo "Usage: $0 <app> [<tailnet-domain>] [--rotate] [--commit]" >&2
  exit 1
}

rotate=false
commit=false
args=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --rotate)
      rotate=true
      shift
      ;;
    --commit)
      commit=true
      shift
      ;;
    -*) usage ;;
    *)
      args+=("$1")
      shift
      ;;
  esac
done
[[ ${#args[@]} -ge 1 && ${#args[@]} -le 2 ]] || usage
app="${args[0]}"

# sops finds .sops.yaml from the working directory.
cd "${REPO_ROOT}"
# shellcheck source=lib/sso.sh
source "${REPO_ROOT}/scripts/lib/sso.sh"

if ! [[ "${app}" =~ ^[a-z0-9]([-a-z0-9]{0,38}[a-z0-9])?$ ]]; then
  echo "ERROR: '${app}' is not an app name (lower case letters, digits and dashes, up to 40)" >&2
  exit 1
fi
if [[ ! -f "${CATALOG_DIR}/${app}.yaml" ]]; then
  echo "ERROR: kubernetes/apps/catalog/${app}.yaml does not exist: the app is onboarded by its file first (docs/adr/033)" >&2
  exit 1
fi

# The MagicDNS suffix of this machine's tailnet, as tailscale reports it (no trailing dot).
tailnet_domain="${args[1]:-}"
if [[ -z "${tailnet_domain}" ]]; then
  tailnet_domain="$(tailscale status --json | jq -r '.CurrentTailnet.MagicDNSSuffix // .MagicDNSSuffix // empty')"
  tailnet_domain="${tailnet_domain%.}"
fi
if ! [[ "${tailnet_domain}" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]]; then
  echo "ERROR: '${tailnet_domain}' is not a host name: pass the tailnet domain (<name>.ts.net)" >&2
  exit 1
fi

secrets_dir="$(catalog_secrets_dir "${app}")"
mkdir -p "${secrets_dir}"

# A Secret the way the others of the repo are, encrypted where it stays (.sops.yaml picks the recipients). Only when it
# does not exist yet: the values are filled in afterwards.
new_secret() { # <file> <secret-name> <key>=<value>...
  local file="$1" name="$2" pair
  shift 2
  [[ -f "${file}" ]] && return 0
  {
    printf 'apiVersion: v1\nkind: Secret\nmetadata:\n  name: %s\ntype: Opaque\nstringData:\n' "${name}"
    for pair in "$@"; do
      printf '  %s: %s\n' "${pair%%=*}" "$(json_string "${pair#*=}")"
    done
  } >"${file}"
  sops encrypt --in-place "${file}"
}

generators=()

# --- Sign-in ------------------------------------------------------------------------------------------------------
if catalog_has_sso "${app}"; then
  sso_file="${secrets_dir}/sso.sops.yaml"
  new_secret "${sso_file}" "${app}-sso" OAUTH2_PROXY_CLIENT_ID=unset OAUTH2_PROXY_CLIENT_SECRET=unset \
    OAUTH2_PROXY_COOKIE_SECRET=unset OAUTH2_PROXY_REDIRECT_URL=unset ALPHA_CONFIG=unset
  setup_app_sso "${app}" "$(catalog_value "${app}" host "${app}")" "http://${app}:80" "${sso_file}"
  # The client joins the others in the clients file of tsidp (the same entries sso-clients.sh writes for every app).
  # An older client of the same app (before --rotate) is dropped, so none is left behind with a secret nobody uses.
  clients="$(sops_get "${CLIENTS_FILE}" oidc-funnel-clients.json)"
  sops_put "${CLIENTS_FILE}" oidc-funnel-clients.json \
    "$(jq -c --arg app "${app}" --argjson entry "${app_sso_clients[0]}" \
      'with_entries(select(.value.client_name != $app)) + $entry' <<<"${clients}")"
  generators+=(sso.sops.yaml)
fi

# --- Database backup ---------------------------------------------------------------------------------------------
if catalog_has_key "${app}" database; then
  s3_file="${secrets_dir}/backup-s3.sops.yaml"
  new_secret "${s3_file}" "${app}-postgres-s3" "ACCESS_KEY_ID=cnpg-${app}" ACCESS_SECRET_KEY=unset
  s3_key="$(sops_get "${s3_file}" ACCESS_SECRET_KEY)"
  if [[ "${rotate}" == true || "${s3_key}" == "unset" ]]; then
    s3_key="$(openssl rand -hex 20)"
    sops_put "${s3_file}" ACCESS_SECRET_KEY "${s3_key}"
  fi
  # The user cnpg-<namespace> only reaches s3://cnpg/<namespace>/ (kubernetes/workloads/rustfs); the namespace is the app.
  sops_put "${RUSTFS_USERS_FILE}" "cnpg-${app}" "${s3_key}"
  generators+=(backup-s3.sops.yaml)
fi

# --- The directory the platform Application reads (docs/adr/033) ------------------------------------------------------
# It always exists, with or without secrets: it is the second source of the Application.
if [[ ${#generators[@]} -gt 0 ]]; then
  {
    cat <<YAML
# KSOPS: decrypts the files below while rendering (ArgoCD repo-server).
# In offline validation (pre-commit/CI) scripts/ksops-stub.py stands in for ksops.
apiVersion: viaduct.ai/v1
kind: ksops
metadata:
  name: ${app}-secrets
  annotations:
    config.kubernetes.io/function: |
      exec:
        path: ksops
files:
YAML
    printf '  - ./%s\n' "${generators[@]}"
  } >"${secrets_dir}/secret-generator.yaml"
  cat >"${secrets_dir}/kustomization.yaml" <<YAML
# The secrets of ${app} (docs/adr/033), written by scripts/app-secrets.sh. The namespace comes from the Application.
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
generators:
  - secret-generator.yaml
YAML
else
  cat >"${secrets_dir}/kustomization.yaml" <<YAML
# ${app} needs no secrets from the platform (no sign-in, no database), but the Application reads this directory.
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources: []
YAML
fi

files=("kubernetes/workloads/apps/${app}")
if catalog_has_key "${app}" database; then
  files+=("${RUSTFS_USERS_FILE}")
fi
if catalog_has_sso "${app}"; then
  files+=("${CLIENTS_FILE}")
fi

if [[ "${commit}" == true ]]; then
  git add -- "${files[@]}"
  git commit -q -m "Add the secrets of ${app} (docs/adr/033)"
  echo "OK: committed the secrets of ${app}. Push the branch."
else
  echo "OK: the secrets of ${app} are ready. Review with 'sops <file>' and commit (or re-run with --commit):"
  printf '  %s\n' "${files[@]}"
fi
if catalog_has_sso "${app}"; then
  echo "After ArgoCD syncs, Reloader restarts the proxy of ${app}."
fi
if catalog_has_key "${app}" database; then
  echo "RustFS provisions the backup user cnpg-${app} once its Secret syncs."
fi
