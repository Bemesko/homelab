"""Rules about the machines (Ansible, OpenTofu, runners): B14, C7, C10, C12, C13, C16, C17, C18, C20 and F9."""

import re

import yaml
from arch import ROOT, RuleTest, Violation, ansible_files, read, tasks, tracked_files, without_comments

GROUP_VARS = "ansible/group_vars/"
OTEL_DEFAULTS = "ansible/roles/otel_host_agent/defaults/main.yaml"
SERVICE_NAME = "otel_host_agent_service_name"
UPDATES_DEFAULTS = "ansible/roles/os_updates/defaults/main.yaml"
# Losing one of these loses data or a machine the free tier may not give back.
PROTECTED_RESOURCES = {"hcloud_storage_box", "oci_core_instance", "github_repository"}
CLAUDE_LAUNCHERS = {
    "ansible/roles/claude_code/templates/claude-remote-control.service.j2": r"^Environment=DISABLE_AUTOUPDATER=1$",
    "ansible/roles/claude_code/templates/profile.sh.j2": r"^export DISABLE_AUTOUPDATER=1$",
}
# "docker.io/" is the registry, not the package.
SYSTEM_DOCKER = re.compile(r"(?<![\w./-])(docker\.io(?!/)|docker-ce(-cli)?|containerd\.io|moby-engine|podman-docker)(?![\w-])")
UNATTENDED = re.compile(r"\bmake\b.*\s(plan|apply|control-node|control-access)\b|\bansible-playbook\b.*\b(site|control-node)\.yaml\b")
WOL_UNIT = "homelab-wol"


def own_runners(workflows: dict[str, dict]) -> list[Violation]:
    violations = []
    for path, workflow in workflows.items():
        for name, job in workflow["jobs"].items():
            runner = job.get("runs-on")
            if runner is not None and not re.fullmatch(r"(ubuntu|windows|macos)-[\w.-]+", str(runner)):
                violations.append(Violation(f"{path}:{name}", f"runs on {runner}"))
    return violations


def unprotected_resources(files: dict[str, str]) -> list[Violation]:
    violations = []
    for path, text in files.items():
        for kind, name, body in re.findall(r'^resource "(\w+)" "(\w+)" \{\n(.*?)^\}', text, re.MULTILINE | re.DOTALL):
            body = without_comments(body)
            if kind not in PROTECTED_RESOURCES:
                continue
            if not re.search(r"^\s*prevent_destroy\s*=\s*true\s*$", body, re.MULTILINE):
                violations.append(Violation(f"{kind}.{name}", f"has no prevent_destroy ({path})"))
            if kind == "hcloud_storage_box" and not re.search(r"^\s*delete_protection\s*=\s*true\s*$", body, re.MULTILINE):
                violations.append(Violation(f"{kind}.{name}", f"has no delete_protection ({path})"))
    return violations


def system_docker(files: dict[str, str]) -> list[Violation]:
    return [
        Violation(path, f"names the package {match.group(1)}")
        for path, text in files.items()
        for match in [SYSTEM_DOCKER.search(without_comments(text))]
        if match
    ]


def wol_started(files: dict[str, list]) -> list[Violation]:
    violations = []
    for path, content in files.items():
        for task in tasks(content):
            for key, arguments in task.items():
                if key == "name" or WOL_UNIT not in str(arguments):
                    continue
                state = arguments.get("state") if isinstance(arguments, dict) else None
                command = str(arguments)
                if state in ("started", "restarted", "reloaded") or re.search(r"systemctl.*(start|--now)", command):
                    violations.append(Violation(path, f"task '{task.get('name')}' starts {WOL_UNIT}"))
    return violations


def unattended_runs(files: dict[str, str]) -> list[Violation]:
    violations = []
    for path, text in files.items():
        scheduled = re.findall(r"^\s*Exec\w+=.*$", text, re.MULTILINE)
        if "ansible.builtin.cron" in text or "/etc/cron" in text:
            scheduled += without_comments(text).splitlines()
        violations += [Violation(path, f"runs `{line.strip()}`") for line in scheduled if UNATTENDED.search(line)]
    return violations


def undeclared_keys(value, option: dict, path: str) -> list[Violation]:
    """The keys of a role default that its argument spec does not declare, also inside lists and dictionaries."""
    if isinstance(value, list):
        return [violation for item in value for violation in undeclared_keys(item, option, path)]
    options = option.get("options")
    if not isinstance(value, dict) or not options:
        return []
    violations = []
    for key, item in value.items():
        if key in options:
            violations += undeclared_keys(item, options[key], f"{path}.{key}")
        else:
            violations.append(Violation(f"{path}.{key}", "is in the defaults but not in meta/argument_specs.yaml"))
    return violations


def repeated_names(names: dict[str, str]) -> list[Violation]:
    return [
        Violation(path, f"has the same service.name as {', '.join(others)}: {name}")
        for path, name in names.items()
        for others in [[other for other, value in names.items() if value == name and other != path]]
        if others
    ]


class RunnersTest(RuleTest):
    def test_b14_only_github_runners(self):
        workflows = {path: yaml.safe_load(read(path)) for path in tracked_files() if re.match(r"\.github/workflows/.+\.ya?ml$", path)}
        self.check(
            "B14",
            workflows,
            own_runners(workflows),
            "this repository is public: a pull request from outside could run code on our machine. A job that needs the Pi "
            "goes in the private operations repository (#297)",
        )

    def test_b14_bad_cases(self):
        jobs = {
            "ok": {"runs-on": "ubuntu-26.04"},
            "reusable": {"uses": "./x.yaml"},
            "label": {"runs-on": "self-hosted"},
            "list": {"runs-on": ["self-hosted", "arm64"]},
            "expression": {"runs-on": "${{ inputs.runner }}"},
        }
        self.assertBreaks(own_runners({"w": {"jobs": jobs}}), "w:label", "w:list", "w:expression")


class HostsTest(RuleTest):
    def test_c7_cloud_nodes_are_agents(self):
        # The k3s role also refuses it on the host, where an inventory could override this file.
        values = yaml.safe_load(read(f"{GROUP_VARS}k3s_agent.yaml"))
        self.assertEqual(values.get("k3s_mode"), "agent", "C7: a cloud node is never a k3s server (docs/adr/029)")

    def test_c10_protected_resources(self):
        files = {path: read(path) for path in tracked_files() if re.match(r"infra/.+\.tf$", path)}
        found = set(re.findall(r'^resource "(\w+)"', "\n".join(files.values()), re.MULTILINE))
        self.assertEqual(PROTECTED_RESOURCES - found, set(), "C10: these resources are gone; did they move?")
        self.check("C10", files, unprotected_resources(files), "a wrong `tofu apply` would delete it: put the protection back")

    def test_c10_bad_cases(self):
        def resource(name, body, kind="hcloud_storage_box"):
            return f'resource "{kind}" "{name}" {{\n{body}\n}}\n'

        keep = "  lifecycle {\n    prevent_destroy = true\n  }"
        text = resource("ok", f"  delete_protection = true\n{keep}") + resource("no_api_lock", keep)
        text += resource("bare", "", "oci_core_instance") + resource("off", keep.replace("true", "false"), "oci_core_instance")
        text += resource("commented", keep.replace("prevent", "# prevent"), "oci_core_instance") + resource("other", "", "oci_core_vcn")
        self.assertBreaks(
            unprotected_resources({"x.tf": text}),
            "hcloud_storage_box.no_api_lock",
            "oci_core_instance.bare",
            "oci_core_instance.off",
            "oci_core_instance.commented",
        )

    def test_c12_claude_code_does_not_update_itself(self):
        violations = [
            Violation(path, "does not turn the auto-updater off")
            for path, line in CLAUDE_LAUNCHERS.items()
            if not re.search(line, read(path), re.MULTILINE)
        ]
        self.check("C12", CLAUDE_LAUNCHERS, violations, "the version only moves through a reviewed Renovate pull request (docs/adr/026)")

    def test_c13_no_system_docker(self):
        files = ansible_files(".yaml", ".yml", ".j2", ".sh")
        self.check(
            "C13",
            files,
            system_docker(files),
            "access to a system dockerd is the same as root on the host. Docker here is the rootless static build of the "
            "claude_code role (docs/adr/026)",
        )

    def test_c13_bad_cases(self):
        files = {
            "ok": "# never docker.io\nimage: docker.io/library/busybox\nhost: registry-1.docker.io\nurl: https://x/docker-29.tgz",
            "list": "name: [curl, docker.io]",
            "item": "  - docker-ce\n",
        }
        self.assertBreaks(system_docker(files), "list", "item")

    def test_c16_kernel_out_of_automatic_updates(self):
        for path in tracked_files():
            if path != UPDATES_DEFAULTS and not (path.startswith(GROUP_VARS) and "os_updates_blacklist" in read(path)):
                continue
            blacklist = yaml.safe_load(read(path))["os_updates_blacklist"]
            self.assertIn(
                "linux-",
                blacklist,
                f"C16: {path} lets unattended-upgrades install a kernel, which broke Postgres on 2026-11-11 (docs/adr/010). "
                "The maintenance window of #296 replaces this rule",
            )

    def test_c17_wake_on_lan_only_at_boot(self):
        files = {path: yaml.safe_load(text) for path, text in ansible_files(".yaml").items() if "secrets" not in path}
        self.check(
            "C17",
            [path for path in files if "wol_sender/tasks" in path],
            wol_started(files),
            "only enable the unit: starting it would power on machines that are off on purpose (docs/adr/018)",
        )

    def test_c17_bad_cases(self):
        def unit(**arguments):
            return [{"name": "t", "ansible.builtin.systemd_service": {"name": "homelab-wol.service", **arguments}}]

        files = {
            "ok": unit(enabled=True),
            "started": unit(state="started"),
            "block": [{"block": unit(state="restarted")}],
            "command": [{"name": "t", "ansible.builtin.command": "systemctl enable --now homelab-wol"}],
        }
        self.assertBreaks(wol_started(files), "started", "block", "command")

    def test_c18_no_unattended_apply(self):
        files = ansible_files(".j2", ".yaml", ".service", ".timer")
        self.check(
            "C18",
            [path for path, text in files.items() if re.search(r"^\s*ExecStart=", text, re.MULTILINE)],
            unattended_runs(files),
            "a person runs plan, apply and control-node and reads the result (docs/adr/016)",
        )

    def test_c18_bad_cases(self):
        files = {
            "ok": "ExecStart=/usr/bin/make restore-drill APP=x\n# make apply\n",
            "make": "ExecStart=/usr/bin/make -C /srv apply\n",
            "playbook": "ExecStartPre=/usr/bin/ansible-playbook site.yaml --check\n",
            "cron": "ansible.builtin.cron:\n  job: cd homelab && make control-node\n",
        }
        self.assertBreaks(unattended_runs(files), "make", "playbook", "cron")

    def test_c20_defaults_match_the_argument_spec(self):
        checked, violations = [], []
        for path in tracked_files():
            match = re.fullmatch(r"ansible/roles/(\w+)/meta/argument_specs\.yaml", path)
            defaults = f"ansible/roles/{match.group(1)}/defaults/main.yaml" if match else ""
            if not match or not (ROOT / defaults).is_file():
                continue
            checked.append(path)
            options = yaml.safe_load(read(path))["argument_specs"]["main"].get("options") or {}
            for name, value in (yaml.safe_load(read(defaults)) or {}).items():
                violations += undeclared_keys(value, options.get(name, {}), name)
        self.check(
            "C20",
            checked,
            violations,
            "declare the key in the argument spec of the role: Ansible refuses it there and stops `make apply` in the middle, "
            "and the e2e does not run the roles that need the NAS",
        )

    def test_c20_bad_cases(self):
        option = {"options": {"name": {}, "nested": {"options": {"a": {}}}, "free": {"type": "dict"}}}
        good = {"name": "x", "nested": {"a": 1}, "free": {"anything": 1}}
        self.assertEqual(undeclared_keys([good], option, "v"), [])
        self.assertBreaks(undeclared_keys([good, {"owner": 33, "nested": {"b": 1}}], option, "v"), "v.owner", "v.nested.b")

    def test_f9_one_service_name_per_kind_of_host(self):
        names = {OTEL_DEFAULTS: yaml.safe_load(read(OTEL_DEFAULTS))[SERVICE_NAME]}
        for group in ("control_node", "k3s_agent"):
            path = f"{GROUP_VARS}{group}.yaml"
            # Without its own value the group falls back to the default, the one of the notebook.
            names[path] = yaml.safe_load(read(path)).get(SERVICE_NAME, names[OTEL_DEFAULTS])
        self.check(
            "F9",
            names,
            repeated_names(names),
            f"set {SERVICE_NAME}: the host-silent alert looks at the name, so a shared one hides a host that went silent (docs/adr/008)",
        )

    def test_f9_bad_cases(self):
        self.assertBreaks(repeated_names({"a": "x", "b": "x", "c": "y"}), "a", "b")
