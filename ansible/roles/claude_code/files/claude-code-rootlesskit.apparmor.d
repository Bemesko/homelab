# Managed by Ansible (homelab), role claude_code.
#
# Rootless Docker needs rootlesskit to create a user namespace. With
# kernel.apparmor_restrict_unprivileged_userns=1 (Ubuntu) an unconfined process may not do that
# with capabilities. Ubuntu ships the `rootlesskit` profile for /usr/bin/rootlesskit only; the
# binary of this role lives under /opt, so it gets its own profile (another name: two profiles
# cannot share one). Same content as Ubuntu's: unconfined, plus the userns permission.

abi <abi/4.0>,

#include <tunables/global>

profile claude-code-rootlesskit /opt/docker/*/rootlesskit flags=(unconfined) {
  userns,

  # Site-specific additions and overrides (see local/README).
  include if exists <local/claude-code-rootlesskit>
}
