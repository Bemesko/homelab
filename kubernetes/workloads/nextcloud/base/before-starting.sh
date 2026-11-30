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
for app in files_external calendar contacts tasks deck; do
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

# Group and users. A user is only created when missing: passwords changed in the UI are kept.
step "group and users"
occ group:list --output=json | grep -q '"familia"' || occ group:add familia
for pair in "bernardo:${NC_USER_BERNARDO_PASSWORD:-}" "natalia:${NC_USER_NATALIA_PASSWORD:-}"; do
  user=${pair%%:*}
  password=${pair#*:}
  [ -n "${password}" ] || continue
  if ! occ user:info "${user}" >/dev/null 2>&1; then
    OC_PASS="${password}"
    export OC_PASS
    occ user:add --password-from-env --display-name="${user}" --group=familia "${user}"
    unset OC_PASS
  fi
done

# The SSD root of the NAS, read-only (only when the volume is mounted: not in CI). The previews are
# turned off for it so browsing does not make Nextcloud read and thumbnail the whole collection.
if [ -d /mnt/nas-ssd ]; then
  step "external storage"
  # The JSON escapes the slashes ("\/mnt\/nas-ssd"), so the match is on the name alone.
  if ! occ files_external:list --output=json | grep -q 'nas-ssd'; then
    # Prints "Storage created with id N"; the digits are the id.
    id=$(occ files_external:create "NAS SSD" local null::null -c datadir=/mnt/nas-ssd | tr -dc '0-9')
    occ files_external:applicable --add-group=familia "${id}"
    occ files_external:option "${id}" readonly true
    occ files_external:option "${id}" enable_sharing false
    occ files_external:option "${id}" previews false
    occ files_external:option "${id}" filesystem_check_changes 1
  fi
fi
step "done"
