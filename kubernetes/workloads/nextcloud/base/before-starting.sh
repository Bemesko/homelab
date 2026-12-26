#!/bin/sh
# Runs on every start of the nextcloud container, after the installation/upgrade and before Apache
# (/docker-entrypoint-hooks.d/before-starting). Everything here is idempotent: a second run changes nothing.
# The image's entrypoint runs hook scripts as www-data, who owns the files; run by hand as root (the e2e does),
# occ goes through runuser. Either way occ ends up running as www-data.
set -eu

occ() {
  if [ "$(id -u)" = 0 ]; then
    runuser -u www-data -- php /var/www/html/occ "$@"
  else
    php /var/www/html/occ "$@"
  fi
}
# Progress markers for the container log (never a password or a domain).
step() { echo "before-starting: $*"; }

# Apps of this installation (docs/adr/030). app:install fails when the app is already installed (and for
# the apps that ship with Nextcloud, such as files_external, which only need enabling), so it is only tried
# when the app is missing from the enabled list. The app store needs the internet: when an app cannot be
# installed the server still starts (it is a file server first) and the failure is logged, never fatal.
step "apps"
for app in files_external calendar contacts tasks deck user_oidc; do
  # shellcheck disable=SC2016 # $argv is PHP's, not the shell's
  if ! occ app:list --output=json | php -r 'exit(isset(json_decode(file_get_contents("php://stdin"), true)["enabled"][$argv[1]]) ? 0 : 1);' "${app}"; then
    occ app:install "${app}" || occ app:enable "${app}" || echo "before-starting: WARNING: app ${app} could not be installed or enabled" >&2
  fi
done

# Trusted domains. The chart only passes `localhost` to the installer (the tailnet name must not be versioned);
# the real names come from the Secret, space separated, and go to indices 10 and up, so the installer's own
# entries (0 and 1) are never touched. Setting the same value again changes nothing.
step "trusted domains"
index=10
for domain in ${NC_EXTRA_TRUSTED_DOMAINS:-}; do
  occ config:system:set trusted_domains "${index}" --value="${domain}"
  index=$((index + 1))
done

# Settings. The cache and the file locking (APCu + Valkey) come from REDIS_HOST: the image writes
# its own redis.config.php, so they are not repeated here.
step "settings"
occ config:system:set default_phone_region --value=BR
occ config:system:set maintenance_window_start --type=integer --value=5
occ config:system:set trashbin_retention_obligation --value='auto, 30'
occ background:cron

# Metrics of the database (CNPG). The installer revokes CONNECT on the database from PUBLIC, which also shuts out
# the exporter (cnpg_metrics_exporter): it then logs a FATAL on every scrape. `app` owns the database, so it can
# grant it back. The nextcloud image has no psql: PHP does it.
step "database metrics"
# A failure only warns: monitoring must not keep the file server down.
# shellcheck disable=SC2016 # the PHP is single quoted on purpose
php -r '
  $db = getenv("POSTGRES_DB");
  $pdo = new PDO("pgsql:host=" . getenv("POSTGRES_HOST") . ";dbname=" . $db, getenv("POSTGRES_USER"), getenv("POSTGRES_PASSWORD"));
  $pdo->exec("GRANT CONNECT ON DATABASE \"" . $db . "\" TO cnpg_metrics_exporter");
' || echo "before-starting: WARNING: the metrics exporter could not be granted access to the database" >&2

# Group. The people are not created here: they sign in with Tailscale (below) and the first login creates the
# account (docs/adr/031). The group exists up front because the External Storage below is restricted to it; the
# provider puts every person in it, from the `groups` claim of the token. The local `admin` comes from the installer.
step "group"
occ group:list --output=json | grep -q '"homelab-users"' || occ group:add homelab-users

# Sign-in with Tailscale (tsidp, docs/adr/031): the OIDC provider of the user_oidc app. The client and the discovery
# URI come from the optional Secret `nextcloud-sso`, written by scripts/sso-clients.sh; without it (CI, before the
# script) nothing is configured and only the local login exists. Running it again rewrites the same settings.
# - The user id is the `preferred_username` claim (the part of the e-mail before the `@`), not a hash, so the names
#   in the UI and on the disk are readable. Nextcloud links a login to an existing user only by this id, never by
#   e-mail.
# - The groups of the token are created and joined on login, but only the two names the tailnet policy uses.
# - tsidp is a node of the tailnet (100.x addresses): Nextcloud treats those as local and refuses to call them
#   unless local remote servers are allowed.
oidc_ready() {
  for value in "${NC_OIDC_CLIENT_ID:-}" "${NC_OIDC_CLIENT_SECRET:-}" "${NC_OIDC_DISCOVERY_URI:-}"; do
    case "${value}" in "" | unset) return 1 ;; esac
  done
}
if oidc_ready; then
  step "single sign-on"
  occ config:system:set allow_local_remote_servers --type=boolean --value=true
  occ user_oidc:provider Tailscale \
    --clientid="${NC_OIDC_CLIENT_ID}" \
    --clientsecret-env=NC_OIDC_CLIENT_SECRET \
    --discoveryuri="${NC_OIDC_DISCOVERY_URI}" \
    --unique-uid=0 \
    --mapping-uid=preferred_username \
    --group-provisioning=1 \
    --mapping-groups=groups \
    --group-whitelist-regex='/^homelab-(users|admins)$/'
fi

# The SSD root of the NAS, read-only (only when the volume is mounted: not in CI). The previews are
# turned off for it so browsing does not make Nextcloud read and thumbnail the whole collection.
if [ -d /mnt/nas-ssd ]; then
  step "external storage"
  # The JSON escapes the slashes ("\/mnt\/nas-ssd"), so the match is on the name alone.
  if ! occ files_external:list --output=json | grep -q 'nas-ssd'; then
    occ files_external:create "NAS SSD" local null::null -c datadir=/mnt/nas-ssd >/dev/null
  fi
  # The id of the mount (from the JSON, whose slashes are escaped, so the match is on the folder name).
  # shellcheck disable=SC2016 # the PHP is single quoted on purpose
  id=$(occ files_external:list --output=json | php -r '
    foreach (json_decode(file_get_contents("php://stdin"), true) as $mount) {
      if (basename($mount["configuration"]["datadir"] ?? "") === "nas-ssd") { echo $mount["mount_id"]; break; }
    }')
  [ -n "${id}" ] || {
    echo "before-starting: ERROR: the NAS SSD mount was not found in files_external:list" >&2
    exit 1
  }
  # Everyone who signs in is in homelab-users; `familia` was the group of the two local users of the first hook.
  occ files_external:applicable --add-group=homelab-users --remove-group=familia "${id}"
  occ files_external:option "${id}" readonly true
  occ files_external:option "${id}" enable_sharing false
  occ files_external:option "${id}" previews false
  occ files_external:option "${id}" filesystem_check_changes 1
fi
step "done"
