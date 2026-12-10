#!/usr/bin/env bash
# Finishes the SSO secrets (docs/adr/031). Run it on the control node (the Pi), where the age key is:
#   scripts/sso-clients.sh <tailnet-domain> [--rotate] [--owner <vault>=<e-mail>]...
#   e.g. <name>.ts.net; the owner of a vault (borbsidian or natsidian) is the one e-mail that may open it (docs/adr/031)
# 1. gives each app that signs in with Tailscale (today: Grafana, ArgoCD, Nextcloud, Immich and the Obsidian proxies) an OIDC client id and secret, generated
#    here and written only to SOPS files, never shown;
# 2. turns the app's sign-in on (Grafana; ArgoCD's is on in its Application; Nextcloud's start hook registers the
#    provider once the client and the discovery URI are set). Who is an administrator is not decided
#    here: it is the `homelab-admins` group, which the tailnet policy adds to the token (docs/adr/031);
# 3. writes the clients file of tsidp (kubernetes/workloads/tsidp/base/clients.sops.yaml) from those same files, so
#    the provider and the apps always agree.
# Re-running it keeps the credentials and changes nothing but the SOPS metadata; --rotate generates new ones. A vault
# owner is kept too, so --owner is only needed the first time or to change it.
# Afterwards commit the files: once ArgoCD syncs them, Reloader restarts the pods that read them (docs/adr/032).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly REPO_ROOT
readonly ARGOCD_FILE="${REPO_ROOT}/kubernetes/workloads/argocd-sso/base/argocd-sso.sops.yaml"
readonly NEXTCLOUD_FILE="${REPO_ROOT}/kubernetes/workloads/nextcloud/overlays/tailscale/nextcloud-sso.sops.yaml"
readonly NEXTCLOUD_CREDENTIALS="${REPO_ROOT}/kubernetes/workloads/nextcloud/overlays/tailscale/credentials.sops.yaml"
readonly IMMICH_FILE="${REPO_ROOT}/kubernetes/workloads/immich/sso/immich-sso.sops.yaml"
readonly OBSIDIAN_DIR="${REPO_ROOT}/kubernetes/workloads/obsidian/overlays/tailscale"
readonly HOME_ASSISTANT_FILE="${REPO_ROOT}/kubernetes/workloads/home-assistant/overlays/tailscale/home-assistant-sso.sops.yaml"
readonly NATSIDIAN_DIR="${REPO_ROOT}/kubernetes/workloads/natsidian/overlays/tailscale"
readonly KEEPASS_DIR="${REPO_ROOT}/kubernetes/workloads/keepass/overlays/tailscale"
readonly CLIENTS_FILE="${REPO_ROOT}/kubernetes/workloads/tsidp/base/clients.sops.yaml"
readonly GRAFANA_FILE="${REPO_ROOT}/kubernetes/workloads/observability/overlays/tailscale/grafana-sso.sops.yaml"

# shellcheck source=lib/sso.sh
source "${REPO_ROOT}/scripts/lib/sso.sh"

usage() {
  echo "Usage: $0 <tailnet-domain> [--rotate] [--owner <vault>=<e-mail>]..." >&2
  exit 1
}

rotate=false
args=()
declare -A owners=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --rotate)
      rotate=true
      shift
      ;;
    --owner)
      [[ $# -ge 2 && "$2" =~ ^(borbsidian|natsidian|keepass)=[^[:space:]=@]+@[^[:space:]=@]+$ ]] || usage
      owners["${2%%=*}"]="${2#*=}"
      shift 2
      ;;
    *)
      args+=("$1")
      shift
      ;;
  esac
done
[[ ${#args[@]} -eq 1 ]] || usage
tailnet_domain="${args[0]}"

if ! [[ "${tailnet_domain}" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]]; then
  echo "ERROR: '${tailnet_domain}' is not a host name (lower case letters, digits, dots and dashes)" >&2
  exit 1
fi

# --- Grafana ----------------------------------------------------------------------------------------------------
read -r grafana_id grafana_secret < <(
  ensure_credentials "${GRAFANA_FILE}" GF_AUTH_GENERIC_OAUTH_CLIENT_ID GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET
)
# The administrators used to be an e-mail list here; now the group in the token decides (grafana.ini in the Application),
# so the old rule is removed: an environment variable would win over the Application's setting.
if sops decrypt --extract '["stringData"]["GF_AUTH_GENERIC_OAUTH_ROLE_ATTRIBUTE_PATH"]' "${GRAFANA_FILE}" >/dev/null 2>&1; then
  sops unset "${GRAFANA_FILE}" '["stringData"]["GF_AUTH_GENERIC_OAUTH_ROLE_ATTRIBUTE_PATH"]'
fi
sops_put "${GRAFANA_FILE}" GF_AUTH_GENERIC_OAUTH_ENABLED true

# --- ArgoCD -----------------------------------------------------------------------------------------------------
read -r argocd_id argocd_secret < <(ensure_credentials "${ARGOCD_FILE}" clientID clientSecret)

# --- Nextcloud --------------------------------------------------------------------------------------------------
read -r nextcloud_id nextcloud_secret < <(ensure_credentials "${NEXTCLOUD_FILE}" NC_OIDC_CLIENT_ID NC_OIDC_CLIENT_SECRET)
sops_put "${NEXTCLOUD_FILE}" NC_OIDC_DISCOVERY_URI "https://idp.${tailnet_domain}/.well-known/openid-configuration"
# The first passwords of the two local users are not used any more: the people sign in with Tailscale (docs/adr/031).
for key in NC_USER_BERNARDO_PASSWORD NC_USER_NATALIA_PASSWORD; do
  if sops decrypt --extract "[\"stringData\"][\"${key}\"]" "${NEXTCLOUD_CREDENTIALS}" >/dev/null 2>&1; then
    sops unset "${NEXTCLOUD_CREDENTIALS}" "[\"stringData\"][\"${key}\"]"
  fi
done

# --- Immich -----------------------------------------------------------------------------------------------------
read -r immich_id immich_secret < <(ensure_credentials "${IMMICH_FILE}" clientId clientSecret)
# The `oauth` block of the Immich config file; the server's init container joins it to the plain settings. A new
# person who signs in gets an account (autoRegister), and a person whose e-mail already has one is linked to it.
# The password login stays on (the default) as the way in when the provider is down.
immich_oauth="oauth:
  enabled: true
  issuerUrl: https://idp.${tailnet_domain}
  clientId: ${immich_id}
  clientSecret: ${immich_secret}
  scope: openid email profile
  buttonText: Login with Tailscale
  autoRegister: true
  autoLaunch: false"
sops_put "${IMMICH_FILE}" oauth.yaml "${immich_oauth}"

# --- Home Assistant ---------------------------------------------------------------------------------------------
read -r ha_id ha_secret < <(ensure_credentials "${HOME_ASSISTANT_FILE}" AUTH_OIDC_CLIENT_ID AUTH_OIDC_CLIENT_SECRET)
# The `auth_oidc` package (docs/adr/031), mounted under /config/packages: the component itself is installed by an init
# container. Everyone in the tailnet may sign in and gets the user role; the group `homelab-admins` makes an administrator
# (roles are only applied when the Home Assistant user is first created). The tsidp token already carries `groups`
# through extraClaims, so the groups scope is not asked for. The local login stays on.
ha_package="auth_oidc:
  client_id: ${ha_id}
  client_secret: ${ha_secret}
  discovery_url: https://idp.${tailnet_domain}/.well-known/openid-configuration
  display_name: Tailscale
  roles:
    admin: homelab-admins
  features:
    include_groups_scope: false"
sops_put "${HOME_ASSISTANT_FILE}" auth_oidc.yaml "${ha_package}"

# --- Obsidian ---------------------------------------------------------------------------------------------------
# One oauth2-proxy per vault in front of the tailnet Ingress; the home network path keeps the basic auth (ADR 027).
# The image still asks for that basic auth, so the proxy sends it for the person who signed in: the header is built
# here from obsidian-auth, so it follows the password if that changes (re-run without --rotate).
# oauth2-proxy alpha configuration of one vault (docs/adr/031).
alpha_config() { # <client-id> <client-secret> <service>
  cat <<YAML
server:
  bindAddress: 0.0.0.0:4180
upstreamConfig:
  upstreams:
    - id: $3
      path: /
      # The Service \`$3\` of the same namespace (port 80 -> the Selkies web server). WebSockets pass through.
      uri: http://$3:80
injectRequestHeaders:
  # The image still asks for its own basic auth; the proxy sends it for the person who signed in (UPSTREAM_AUTHORIZATION).
  - name: Authorization
    values:
      - secretSource:
          fromEnv: UPSTREAM_AUTHORIZATION
$(alpha_providers "$1" "$2")
YAML
}

obsidian_missing_owner=()
obsidian_client_entries=()
setup_vault() { # <vault> <overlay-directory> [<service> [<label>]]  (KeePassXC reuses this, docs/adr/034)
  local vault="$1" dir="$2" service="${3:-obsidian}" label="${4:-Obsidian (${1})}" file id secret cookie user password email
  file="${dir}/${service}-sso.sops.yaml"
  read -r id secret < <(ensure_credentials "${file}" OAUTH2_PROXY_CLIENT_ID OAUTH2_PROXY_CLIENT_SECRET)
  cookie="$(sops_get "${file}" OAUTH2_PROXY_COOKIE_SECRET)"
  if [[ "${rotate}" == true || "${cookie}" == "unset" ]]; then
    sops_put "${file}" OAUTH2_PROXY_COOKIE_SECRET "$(openssl rand -hex 16)"
  fi
  # With --alpha-config the proxy has no flags for the provider, the upstream or the bind address: all of it is this file.
  # It lives in the Secret because the client id and the tailnet name stay out of Git.
  sops_put "${file}" ALPHA_CONFIG "$(alpha_config "${id}" "${secret}" "${service}")"
  sops_put "${file}" OAUTH2_PROXY_REDIRECT_URL "https://${vault}.${tailnet_domain}/oauth2/callback"
  user="$(sops_get "${dir}/auth.sops.yaml" CUSTOM_USER)"
  password="$(sops_get "${dir}/auth.sops.yaml" PASSWORD)"
  sops_put "${file}" UPSTREAM_AUTHORIZATION "Basic $(printf '%s:%s' "${user}" "${password}" | base64 -w0)"
  if [[ -n "${owners[${vault}]:-}" ]]; then
    email="${owners[${vault}],,}"
    sops_put "${file}" OWNER_EMAILS "${email}"
  elif [[ "$(sops_get "${file}" OWNER_EMAILS)" == "unset" ]]; then
    obsidian_missing_owner+=("${vault}")
  fi
  obsidian_client_entries+=("$(client_entry "${id}" "${secret}" "${label}" "https://${vault}.${tailnet_domain}/oauth2/callback")")
}
setup_vault borbsidian "${OBSIDIAN_DIR}"
setup_vault natsidian "${NATSIDIAN_DIR}"
# The same stack for the KeePass database: its own Service, Secret and sign-in client (the vault name is also the tailnet host).
setup_vault keepass "${KEEPASS_DIR}" keepass "KeePassXC"

# --- Apps from other repos (docs/adr/031, docs/adr/033) ---------------------------------------------------------------
# The Tailscale sign-in in front of an app: one client and one Secret each. Anyone in the tailnet may sign in. The app's
# own Service is not touched: the platform points the tailnet Ingress at the Service <app>-sso.
# Legacy (the apps listed in `ssoApps` of kubernetes/apps/values.yaml): the Secret lives in kubernetes/workloads/<app>-sso.
setup_app_sso grocery-ops grocery-ops http://grocery-ops:80 "${REPO_ROOT}/kubernetes/workloads/grocery-ops-sso/sso.sops.yaml"
# The apps of the catalog with sign-in on (the default): scripts/app-secrets.sh makes the file of a new one; here a
# re-run (--rotate, or a new tailnet domain) refreshes them all.
while IFS= read -r catalog_app; do
  catalog_has_sso "${catalog_app}" || continue
  setup_app_sso "${catalog_app}" "$(catalog_value "${catalog_app}" host "${catalog_app}")" "http://${catalog_app}:80" \
    "$(catalog_secrets_dir "${catalog_app}")/sso.sops.yaml"
done < <(catalog_apps)

# --- tsidp ------------------------------------------------------------------------------------------------------
# The second redirect URI of ArgoCD is the one `argocd login --sso` uses (not tried yet).
clients="$(
  {
    client_entry "${grafana_id}" "${grafana_secret}" "Grafana" "https://grafana.${tailnet_domain}/login/generic_oauth"
    client_entry "${argocd_id}" "${argocd_secret}" "ArgoCD" "https://argocd.${tailnet_domain}/auth/callback" \
      "http://localhost:8085/auth/callback"
    client_entry "${nextcloud_id}" "${nextcloud_secret}" "Nextcloud" "https://nextcloud.${tailnet_domain}/apps/user_oidc/code"
    # The second and third are the user settings page (linking an account) and the mobile app.
    client_entry "${immich_id}" "${immich_secret}" "Immich" "https://fotos.${tailnet_domain}/auth/login" \
      "https://fotos.${tailnet_domain}/user-settings" "app.immich:///oauth-callback"
    # The same callback serves the browser and the device-code sign-in of the phone app.
    client_entry "${ha_id}" "${ha_secret}" "Home Assistant" "https://casa.${tailnet_domain}/auth/oidc/callback"
    printf '%s\n' "${obsidian_client_entries[@]}" "${app_sso_clients[@]}"
  } | jq -sc 'add'
)"
sops_put "${CLIENTS_FILE}" oidc-funnel-clients.json "${clients}"

echo "OK: Grafana sign-in turned on, ArgoCD, Nextcloud, Immich, Home Assistant, Obsidian, KeePassXC and app sign-in clients set, tsidp clients written. Review with 'sops <file>' and commit:"
echo "  ${GRAFANA_FILE#"${REPO_ROOT}"/}"
echo "  ${ARGOCD_FILE#"${REPO_ROOT}"/}"
echo "  ${NEXTCLOUD_FILE#"${REPO_ROOT}"/}"
echo "  ${NEXTCLOUD_CREDENTIALS#"${REPO_ROOT}"/}"
echo "  ${IMMICH_FILE#"${REPO_ROOT}"/}"
echo "  ${HOME_ASSISTANT_FILE#"${REPO_ROOT}"/}"
for dir in "${OBSIDIAN_DIR}" "${NATSIDIAN_DIR}"; do
  echo "  ${dir#"${REPO_ROOT}"/}/obsidian-sso.sops.yaml"
done
echo "  ${KEEPASS_DIR#"${REPO_ROOT}"/}/keepass-sso.sops.yaml"
for file in "${app_sso_files[@]}"; do
  echo "  ${file}"
done
echo "  ${CLIENTS_FILE#"${REPO_ROOT}"/}"
for vault in "${obsidian_missing_owner[@]}"; do
  echo "WARNING: ${vault} has no owner yet, so nobody can open it through the tailnet: run again with --owner ${vault}=<e-mail>" >&2
done
echo "After ArgoCD syncs, tsidp, Grafana and Nextcloud restart by themselves (Reloader, docs/adr/032; Nextcloud takes a few minutes), and so do Immich, Home Assistant, the Obsidian proxies and the app proxies."
echo "If one does not: kubectl -n <namespace> rollout restart deploy/<name>"
