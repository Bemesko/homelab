#!/usr/bin/env bash
# Functions shared by scripts/sso-clients.sh and scripts/app-secrets.sh (docs/adr/031, docs/adr/033). Source it, never run it.
# The caller sets: REPO_ROOT, tailnet_domain, rotate (true|false). Everything is written with SOPS, nothing is printed.
# shellcheck disable=SC2154  # REPO_ROOT, tailnet_domain and rotate come from the script that sources this file

# The zero time stands for "not recorded" in the clients file of tsidp, and it keeps re-runs identical.
readonly CREATED_AT="0001-01-01T00:00:00Z"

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
client_entry() { # <id> <secret> <name> <redirect-uri>...; the first redirect URI is the main one
  local id="$1" secret="$2" name="$3"
  shift 3
  jq -cn --arg id "${id}" --arg secret "${secret}" --arg name "${name}" --arg created "${CREATED_AT}" \
    '{($id): {client_id: $id, client_secret: $secret, client_name: $name, redirect_uris: $ARGS.positional, redirect_uri: $ARGS.positional[0], created_at: $created}}' \
    --args "$@"
}

# The `providers` block of an alpha file: the tsidp client of one proxy.
alpha_providers() { # <client-id> <client-secret>
  cat <<YAML
providers:
  - id: tsidp
    provider: oidc
    clientID: "$1"
    clientSecret: "$2"
    scope: openid email profile
    code_challenge_method: S256
    oidcConfig:
      issuerURL: https://idp.${tailnet_domain}
      emailClaim: email
      audienceClaims: [aud]
      userIDClaim: email
YAML
}

# oauth2-proxy alpha configuration of the sign-in in front of an app from another repo (docs/adr/031).
alpha_config_app() { # <client-id> <client-secret> <upstream-uri>
  cat <<YAML
server:
  bindAddress: 0.0.0.0:4180
upstreamConfig:
  upstreams:
    - id: app
      path: /
      uri: $3
$(alpha_providers "$1" "$2")
YAML
}

# The Tailscale sign-in in front of an app from another repo: one client and one Secret each. Anyone in the tailnet may
# sign in. The app's own Service is not touched: the platform points the tailnet Ingress at the Service <app>-sso.
# Collects what the caller needs afterwards: the files written (app_sso_files) and the clients for tsidp (app_sso_clients).
app_sso_files=()
app_sso_clients=()
setup_app_sso() { # <app> <ingress-host> <upstream-uri> <sops-file>
  local app="$1" host="$2" upstream="$3" file="$4" id secret cookie
  read -r id secret < <(ensure_credentials "${file}" OAUTH2_PROXY_CLIENT_ID OAUTH2_PROXY_CLIENT_SECRET)
  cookie="$(sops_get "${file}" OAUTH2_PROXY_COOKIE_SECRET)"
  if [[ "${rotate}" == true || "${cookie}" == "unset" ]]; then
    sops_put "${file}" OAUTH2_PROXY_COOKIE_SECRET "$(openssl rand -hex 16)"
  fi
  sops_put "${file}" ALPHA_CONFIG "$(alpha_config_app "${id}" "${secret}" "${upstream}")"
  sops_put "${file}" OAUTH2_PROXY_REDIRECT_URL "https://${host}.${tailnet_domain}/oauth2/callback"
  app_sso_files+=("${file#"${REPO_ROOT}"/}")
  app_sso_clients+=("$(client_entry "${id}" "${secret}" "${app}" "https://${host}.${tailnet_domain}/oauth2/callback")")
}

# --- The catalog of apps (docs/adr/033) -----------------------------------------------------------------------------
# shellcheck source=catalog.sh
source "${REPO_ROOT}/scripts/lib/catalog.sh"

catalog_secrets_dir() { # <app>
  echo "${REPO_ROOT}/kubernetes/workloads/apps/$1"
}
