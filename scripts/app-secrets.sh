#!/usr/bin/env bash
# Makes the secrets of an app of the catalog (docs/adr/033). Run it on the control node (the Pi), where the age key is:
#   scripts/app-secrets.sh <app> [<tailnet-domain>] [--rotate] [--commit]
# The app has its file in kubernetes/apps/catalog/<app>.yaml already (the pull request that onboards it). From that file:
#   - sign-in (on unless the file says `sso: false`): a client for the app in tsidp, its cookie secret and the proxy
#     configuration, in kubernetes/workloads/apps/<app>/sso.sops.yaml (Secret <app>-sso), and the client in the clients
#     file of tsidp;
#   - database (a `database` key): the S3 keys of its backup, in kubernetes/workloads/apps/<app>/backup-s3.sops.yaml
#     (Secret <app>-postgres-s3), and the same key for the user cnpg-<app> in kubernetes/workloads/rustfs/cnpg-users.sops.yaml,
#     so the two never need to be copied by hand. A key that user already has is kept: an app that moves here from its
#     own Postgres still needs it for the old backups (docs/runbooks/move-app-to-catalog.md);
#   - read-only role (`database.readOnlyRole`): its password and its URI, in
#     kubernetes/workloads/apps/<app>/postgres-readonly.sops.yaml (Secret <app>-postgres-readonly);
#   - the app's own secrets (`secrets: [name]`): kubernetes/workloads/apps/<app>/<name>.sops.yaml (Secret <app>-<name>). Only
#     you know the values, so you write and encrypt the file; the script checks it and adds it to the generator.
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

# The app's own secrets come first: a missing one stops the script before it makes any credential.
own_secrets_list="$(catalog_list "${app}" secrets)"
own_secrets=()
[[ -z "${own_secrets_list}" ]] || mapfile -t own_secrets <<<"${own_secrets_list}"
for own in "${own_secrets[@]}"; do
  own_file="${secrets_dir}/${own}.sops.yaml"
  if [[ ! -f "${own_file}" ]]; then
    {
      echo "ERROR: ${own_file#"${REPO_ROOT}"/} is missing: catalog/${app}.yaml lists the secret '${own}'."
      echo "Write it as a Secret named ${app}-${own} (type Opaque, stringData) and encrypt it in place:"
      echo "  sops encrypt --in-place ${own_file#"${REPO_ROOT}"/}"
      echo "If the cluster already has it, copy it without a plain-text file:"
      echo "  kubectl -n ${app} get secret ${app}-${own} -o json |"
      echo "    jq '{apiVersion, kind, metadata: {name: .metadata.name}, type, stringData: (.data | map_values(@base64d))}' |"
      echo "    sops encrypt --filename-override ${own_file#"${REPO_ROOT}"/} --input-type json --output-type yaml /dev/stdin >${own_file#"${REPO_ROOT}"/}"
    } >&2
    exit 1
  fi
  if ! grep -qxE "[[:space:]]+name: \"?${app}-${own}\"?" "${own_file}"; then
    echo "ERROR: ${own_file#"${REPO_ROOT}"/} must hold the Secret ${app}-${own}" >&2
    exit 1
  fi
  "${REPO_ROOT}/scripts/check-sops-encrypted.sh" "${own_file}"
done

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
    s3_key=""
    # The keys of the file are in plain text, so this tells "no such user" from a file that cannot be decrypted.
    if [[ "${rotate}" != true ]] && grep -qE "^[[:space:]]+cnpg-${app}:" "${RUSTFS_USERS_FILE}"; then
      s3_key="$(sops_get "${RUSTFS_USERS_FILE}" "cnpg-${app}")"
    fi
    [[ -n "${s3_key}" ]] || s3_key="$(openssl rand -hex 20)"
    sops_put "${s3_file}" ACCESS_SECRET_KEY "${s3_key}"
  fi
  # The user cnpg-<namespace> only reaches s3://cnpg/<namespace>/ (kubernetes/workloads/rustfs); the namespace is the app.
  sops_put "${RUSTFS_USERS_FILE}" "cnpg-${app}" "${s3_key}"
  generators+=(backup-s3.sops.yaml)
fi

# --- Read-only role of the database ---------------------------------------------------------------------------------
read_only_role="$(catalog_read_only_role "${app}")"
if [[ -n "${read_only_role}" ]]; then
  ro_file="${secrets_dir}/postgres-readonly.sops.yaml"
  if [[ ! -f "${ro_file}" ]]; then
    # CloudNativePG reads `username` and `password`, and the label makes it read them again when they change.
    cat >"${ro_file}" <<YAML
apiVersion: v1
kind: Secret
metadata:
  name: ${app}-postgres-readonly
  labels:
    cnpg.io/reload: "true"
type: kubernetes.io/basic-auth
stringData:
  username: unset
  password: unset
  uri: unset
YAML
    sops encrypt --in-place "${ro_file}"
  fi
  ro_password="$(sops_get "${ro_file}" password)"
  if [[ "${rotate}" == true || "${ro_password}" == "unset" ]]; then
    ro_password="$(openssl rand -hex 24)"
    sops_put "${ro_file}" password "${ro_password}"
  fi
  sops_put "${ro_file}" username "${read_only_role}"
  # The same host and database as the `uri` CloudNativePG writes for the owner.
  sops_put "${ro_file}" uri "postgresql://${read_only_role}:${ro_password}@${app}-postgres-rw.${app}:5432/app"
  generators+=(postgres-readonly.sops.yaml)
fi

for own in "${own_secrets[@]}"; do
  generators+=("${own}.sops.yaml")
done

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
