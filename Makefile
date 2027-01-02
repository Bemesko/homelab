# Run in WSL (control machine). CI calls the same targets.
SHELL := /usr/bin/env bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help

# On /mnt/c Ansible ignores ansible.cfg in the cwd (world-writable directory); ANSIBLE_CONFIG solves it.
export ANSIBLE_CONFIG := $(CURDIR)/ansible/ansible.cfg
export PATH := $(HOME)/.local/bin:$(PATH)

# Colored Ansible output even when piped (JOURNAL's tee, assert-idempotent.sh). NO_COLOR=1 make ... disables it.
ifndef NO_COLOR
export ANSIBLE_FORCE_COLOR := 1
endif

# ASK_BECOME_PASS=0 when the laptop's sudo does not ask for a password (NOPASSWD).
ASK_BECOME_PASS ?= 1
BECOME_FLAGS := $(if $(filter 1,$(ASK_BECOME_PASS)),--ask-become-pass,)
PLAYBOOK := ansible-playbook $(BECOME_FLAGS)
INVENTORY := ansible/inventory/local.yaml

# On the control node (Raspberry Pi) every run is also written to the journal as `homelab-ansible`
# (the host collector ships it to Loki) and traced by the Ansible OpenTelemetry callback through
# the collector on localhost. Elsewhere none of this applies. Issue #32.
# The journal gets the text without the colors: with an escape character in it, journald's JSON has the line as a list of
# bytes, and the alert on `failed=N` finds nothing.
JOURNAL :=
ifeq ($(shell uname -m),aarch64)
export ANSIBLE_CALLBACKS_ENABLED := community.general.opentelemetry
export ANSIBLE_LOG_PATH := $(HOME)/.ansible/log/ansible.log
export OTEL_SERVICE_NAME := homelab-ansible
export OTEL_EXPORTER_OTLP_ENDPOINT := http://127.0.0.1:4317
export OTEL_EXPORTER_OTLP_PROTOCOL := grpc
export OTEL_EXPORTER_OTLP_TIMEOUT := 3000
JOURNAL := 2>&1 | tee >(sed -u 's/\x1b\[[0-9;]*m//g' | systemd-cat -t homelab-ansible)
endif

# Base for `make test-changed` (the branch is compared against it).
BASE_REF ?= origin/main

# OpenTofu (Hetzner Storage Box): HCLOUD_TOKEN and TF_VAR_state_passphrase come from SOPS.
TOFU_DIR := infra/hetzner
TOFU := sops exec-env $(TOFU_DIR)/secrets.sops.yaml

# OpenTofu (cloud worker nodes, ADR 029): the credentials and TF_VAR_* come from each directory's secrets.sops.yaml.
ORACLE_DIR := infra/oracle
ORACLE_TOFU := sops exec-env $(ORACLE_DIR)/secrets.sops.yaml

# OpenTofu (GitHub branch rules, ADR 020): TF_VAR_github_token_personal, TF_VAR_github_token_org and TF_VAR_state_passphrase come from SOPS.
GITHUB_DIR := infra/github
GITHUB_TOFU := sops exec-env $(GITHUB_DIR)/secrets.sops.yaml

.PHONY: help docs deps lint test-changed test-unit test-render test check-inventory plan apply idempotency kernel-upgrade kubeconfig control-access control-node reset \
	restore restore-drill restore-clean move-app move-app-finish move-app-undo sso app-secrets nextcloud-secrets network-check cloud-remove tofu-plan tofu-apply backup-secret github-plan github-apply oracle-plan oracle-apply

help: ## List the targets
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}'

deps: ## Install the control machine tools (pinned versions; runtime tools only on aarch64)
	./scripts/setup-control-node.sh

docs: ## Write again the parts of the documentation that come from the code
	./scripts/generate-docs.py

lint: ## All pre-commit hooks on all files
	pre-commit run --all-files

test-changed: ## pre-commit only on the files this branch changed (quick check before pushing)
	pre-commit run --from-ref $(BASE_REF) --to-ref HEAD

test-unit: ## helm lint + helm unittest of the app-of-apps, platform and restore charts
	helm lint --strict kubernetes/apps
	helm lint --strict kubernetes/platform/app -f kubernetes/platform/app/ci/example.yaml
	helm lint --strict kubernetes/platform/restore -f kubernetes/platform/restore/ci/example.yaml
	helm unittest kubernetes/apps kubernetes/platform/app kubernetes/platform/restore

# The architecture rules read what the two validations rendered, instead of downloading the upstream charts again.
test-render: RENDERED_DIR := $(CURDIR)/.cache/rendered
test-render: ## Render the repo manifests and upstream charts, validate them (kubeconform/kube-linter, architecture rules) and check chart images
	RENDERED_DIR=$(RENDERED_DIR) ./scripts/validate-manifests.sh local
	RENDERED_DIR=$(RENDERED_DIR) ./scripts/validate-manifests.sh upstream
	python3 scripts/check-chart-images.py
	RENDERED_DIR=$(RENDERED_DIR) python3 -m unittest discover -s tests/architecture -p 'rendered_*.py'

test: lint test-unit test-render ## Everything that runs without a cluster

check-inventory:
	@test -f $(INVENTORY) || { echo "Create $(INVENTORY) from ansible/inventory/inventory.example.yaml"; exit 1; }

plan: check-inventory ## Dry run (--check --diff) against the laptop
	cd ansible && $(PLAYBOOK) site.yaml --check --diff $(JOURNAL)

# The control node (Raspberry Pi, aarch64) only has the runtime tools, so lint runs where pre-commit exists.
apply: check-inventory $(if $(shell PATH="$(HOME)/.local/bin:$$PATH" command -v pre-commit),lint,) ## Apply to the laptop (runs lint first when pre-commit is installed)
	cd ansible && $(PLAYBOOK) site.yaml $(JOURNAL)

idempotency: check-inventory ## Re-apply and fail if anything changes
	cd ansible && ../scripts/assert-idempotent.sh site.yaml $(BECOME_FLAGS)

kernel-upgrade: check-inventory ## Upgrade the kernel of the laptop and the cloud nodes, reboot what waits for it and validate the cluster (ADR 010)
	cd ansible && $(PLAYBOOK) kernel-upgrade.yaml

# Restore an app's Postgres from its backups next to the original (docs/runbooks/restore-postgres.md). APP is the
# namespace; CLUSTER, TARGET_TIME (UTC) and EXTRA_ARGS are optional.
RESTORE = cd ansible && ansible-playbook restore-postgres.yaml -e postgres_restore_app=$(APP) \
	$(if $(CLUSTER),-e postgres_restore_cluster=$(CLUSTER)) $(if $(TARGET_TIME),-e postgres_restore_target_time=$(TARGET_TIME)) $(EXTRA_ARGS)

restore: ## Restore APP's database into <APP>-restore and keep it (TARGET_TIME=... for a point in time)
	$(RESTORE) -e postgres_restore_mode=restore $(JOURNAL)

restore-drill: ## Rehearse a point-in-time restore of APP: verify, report RPO/RTO, clean up (writes marker rows)
	$(RESTORE) -e postgres_restore_mode=drill $(JOURNAL)

restore-clean: ## Delete the database restored from APP
	$(RESTORE) -e postgres_restore_mode=clean $(JOURNAL)

# Move an app with data from `apps:` to the catalog (docs/runbooks/move-app-to-catalog.md). The merge is between the first two.
# SHRINKING (public.<table>,...) names tables that may have fewer rows once the app runs again.
MOVE_APP = cd ansible && ansible-playbook move-app.yaml -e app_move_app=$(APP) $(if $(PR),-e app_move_pr=$(PR)) \
	$(if $(SHRINKING),-e app_move_shrinking_tables=$(SHRINKING)) $(EXTRA_ARGS)

move-app: ## Stop APP, prove its backup and let go of it, ready to merge pull request PR (moves it to the catalog)
	$(MOVE_APP) -e app_move_mode=start $(JOURNAL)

move-app-finish: ## After the merge: check APP's data in the new database, back it up, put the old one to sleep
	$(MOVE_APP) -e app_move_mode=finish $(JOURNAL)

move-app-undo: ## Instead of the merge: start APP again on the old database
	$(MOVE_APP) -e app_move_mode=undo $(JOURNAL)

# The secrets are made on the control node, where the age key is. ARGS has the options of each script (see its header).
TAILNET = $(shell tailscale status --json | jq -r .MagicDNSSuffix)

sso: ## Make the clients of the sign-in for every app (ARGS="--owner <vault>=<e-mail>" the first time, --rotate for new ones)
	./scripts/sso-clients.sh $(TAILNET) $(ARGS)

app-secrets: ## Make the secrets of APP, from its catalog file (ARGS=--commit commits them)
	./scripts/app-secrets.sh $(APP) $(ARGS)

nextcloud-secrets: ## Set the names Nextcloud answers for and the key of its backups (LAN_DOMAIN=<name>.duckdns.org)
	./scripts/nextcloud-secrets.sh nextcloud.$(TAILNET) nextcloud.$(LAN_DOMAIN)

network-check: check-inventory ## Check that the laptop uses the cable and that the node has its tailnet address (read-only)
	cd ansible && $(PLAYBOOK) network-check.yaml

cloud-remove: check-inventory ## Take the cloud node NODE out of the cluster and remove its agent (asks for confirmation)
	@test -n "$(NODE)" || { echo "NODE=<host of the k3s_agent group>"; exit 1; }
	cd ansible && $(PLAYBOOK) remove-agent.yaml --limit "$(NODE)" -e reset_agent_drain=true

kubeconfig: check-inventory ## Update ~/.kube/notebook.yaml
	cd ansible && $(PLAYBOOK) site.yaml --tags kubeconfig $(JOURNAL)

control-access: check-inventory ## Authorize the control node's SSH keys on the hosts (add only; issue #32)
	cd ansible && $(PLAYBOOK) control-node.yaml --tags keys,control_access

# On the Pi itself the control node is the local machine: no SSH to itself, and only its own play.
CONTROL_NODE_ARGS ?= $(if $(filter aarch64,$(shell uname -m)),--connection local --limit control_node,)

control-node: check-inventory ## Configure the control node (Raspberry Pi; base, Tailscale, keys, toolchain; issue #32)
	cd ansible && $(PLAYBOOK) control-node.yaml $(CONTROL_NODE_ARGS) $(JOURNAL)

reset: check-inventory ## Remove k3s from the laptop (asks for confirmation)
	cd ansible && $(PLAYBOOK) reset.yaml

tofu-plan: ## OpenTofu: show what changes on the Hetzner Storage Box
	$(TOFU) 'tofu -chdir=$(TOFU_DIR) init -input=false -lockfile=readonly >/dev/null && tofu -chdir=$(TOFU_DIR) plan -input=false'

tofu-apply: ## OpenTofu: apply to the Storage Box (bills the Hetzner account; asks for confirmation)
	$(TOFU) 'tofu -chdir=$(TOFU_DIR) init -input=false -lockfile=readonly >/dev/null && tofu -chdir=$(TOFU_DIR) apply -input=false'

backup-secret: ## Fill in the restic repository and known_hosts from the OpenTofu state
	$(TOFU) ./scripts/backup-fill-secret.sh

github-plan: ## OpenTofu: show what changes in the GitHub rulesets (read-only)
	$(GITHUB_TOFU) 'tofu -chdir=$(GITHUB_DIR) init -input=false -lockfile=readonly >/dev/null && tofu -chdir=$(GITHUB_DIR) plan -input=false'

github-apply: ## OpenTofu: apply the GitHub rulesets (changes who can push to main; asks for confirmation)
	$(GITHUB_TOFU) 'tofu -chdir=$(GITHUB_DIR) init -input=false -lockfile=readonly >/dev/null && tofu -chdir=$(GITHUB_DIR) apply -input=false'

oracle-plan: ## OpenTofu: show what changes on the Oracle Cloud node (read-only)
	$(ORACLE_TOFU) 'tofu -chdir=$(ORACLE_DIR) init -input=false -lockfile=readonly >/dev/null && tofu -chdir=$(ORACLE_DIR) plan -input=false'

oracle-apply: ## OpenTofu: create/update the Oracle Cloud node (Always Free; asks for confirmation)
	$(ORACLE_TOFU) 'tofu -chdir=$(ORACLE_DIR) init -input=false -lockfile=readonly >/dev/null && tofu -chdir=$(ORACLE_DIR) apply -input=false'
