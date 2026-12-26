variable "github_token_personal" {
  description = "Fine-grained token owned by the Bemesko account (Administration: read and write on the repositories in scope)"
  type        = string
  sensitive   = true
}

variable "github_token_org" {
  description = "Fine-grained token whose resource owner is bernats-homelab (Administration: read and write on the repositories in scope)"
  type        = string
  sensitive   = true
}

variable "topic" {
  description = "GitHub topic that puts a public repository in scope (added by hand: `gh repo edit --add-topic`)"
  type        = string
  default     = "homelab-managed"
}

variable "strict_repos" {
  description = "owner/name of the repositories that get the strict profile (PR + ci-ok); see also app_ci_repos"
  type        = set(string)
  default     = ["Bemesko/homelab"]
}

variable "app_ci_repos" {
  description = "owner/name of the app repositories whose main also takes only PRs with a green ci-ok. Their CI must have a ci-ok job and no workflow may push to main. Every other discovered repository gets the app profile"
  type        = set(string)
  default     = ["Bemesko/grocery-ops"]
}

variable "required_approvals" {
  description = "Approvals the strict and app-ci profiles ask for. 0 while every PR is opened and merged by one person; raise it when the other person starts reviewing"
  type        = number
  default     = 0
}

variable "require_code_owner_review" {
  description = "Strict and app-ci profiles: also require a review from the owners in .github/CODEOWNERS (only takes effect with required_approvals >= 1)"
  type        = bool
  default     = false
}

variable "allow_auto_merge" {
  description = "Allow auto-merge on every repository in scope (`gh pr merge --auto`: the PR merges by itself when the required checks pass)"
  type        = bool
  default     = true
}
