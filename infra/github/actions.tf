# What GitHub Actions may do in the homelab repository, which is public (docs/adr/020).

# The keys of our GitHub Apps live here, not in the secrets of the repository: only a job on `main` gets them, so a pull
# request cannot, whatever its workflow says.
resource "github_repository_environment" "github_apps" {
  provider = github.personal

  repository        = "homelab"
  environment       = "github-apps"
  can_admins_bypass = false

  deployment_branch_policy {
    protected_branches     = false
    custom_branch_policies = true
  }
}

resource "github_repository_environment_deployment_policy" "github_apps_main" {
  provider = github.personal

  repository     = github_repository_environment.github_apps.repository
  environment    = github_repository_environment.github_apps.environment
  branch_pattern = "main"
}

# A tag of an action can be moved to other code; the full commit SHA cannot. GitHub refuses to run anything else.
resource "github_actions_repository_permissions" "homelab" {
  provider = github.personal

  repository           = "homelab"
  allowed_actions      = "all"
  sha_pinning_required = true
}
