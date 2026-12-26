"""Rules about the way in to the hosts and about the NAS (docs/adr/038): C1, C2 (its closed list of exceptions) and C4."""

import re

import yaml
from arch import RuleTest, Violation, ansible_files, load_exceptions, read, tasks, tracked_files, without_comments

GUARD = "lan_guard"
ROLES = "ansible/roles/"
# The secrets are encrypted, and the example inventory only holds data.
SKIP = ("ansible/secrets/", "ansible/inventory/")

ACCESS = re.compile(
    r"tailscale\s+(up|down|logout|login|set|switch)\b|tailscaled|name:\s*[\"']?(tailscale|ssh)[\"']?\s*$"
    r"|\bufw\b|iptables|nftables|\bnft\b|firewalld|netplan|NetworkManager|nmcli|systemd-networkd|networkctl|resolvectl"
    r"|\bsshd\b|ssh\.service|ssh\.socket|sshd_config|/etc/ssh/|authorized_key"
    r"|/etc/network/|/etc/systemd/network/|\bip\s+(-\S+\s+)*(addr|address|link|route|rule)\s+(add|del|delete|set|replace|change|flush)\b",
    re.IGNORECASE,
)
# A unit that only starts after another one changes nothing in it.
ORDERING = re.compile(r"^\s*(After|Before|Wants|Requires|BindsTo|PartOf)=")

# What openmediavault generates from its own database, or manages with its own commands. An item leaves with the migration (#295).
OMV_OWNED = re.compile(
    r"/etc/(exports|fstab|hosts|hostname|resolv\.conf|netplan|network/|systemd/network|ssh/sshd_config|samba|default/nfs"
    r"|postfix|monit|nginx|proftpd|chrony|smartd\.conf|collectd|php)"
    r"|openmediavault|\bomv-[a-z]+|\bexportfs\b|hostnamectl"
    r"|^\s*-?\s*(ansible\.posix\.mount|ansible\.builtin\.hostname|community\.general\.(nmcli|filesystem|parted)):",
    re.IGNORECASE | re.MULTILINE,
)


def role_of(path: str) -> str:
    """The directory of the role, or the file itself outside the roles."""
    return "/".join(path.split("/")[:3]) if path.startswith(ROLES) else path


def access_changes(files: dict[str, str]) -> list[tuple[str, str]]:
    """(path, line) of everything that can change the way in to a host."""
    return [
        (path, line.strip())
        for path, text in files.items()
        for line in without_comments(text).splitlines()
        if ACCESS.search(line) and not ORDERING.match(line)
    ]


def is_guarded(role: str, files: dict[str, str]) -> bool:
    """The role proves the second way in, and only then arms a rollback that works without Ansible."""
    for path, text in files.items():
        if not path.startswith(f"{role}/tasks/"):
            continue
        guarded = False
        for task in tasks(yaml.safe_load(text)):
            include = task.get("ansible.builtin.include_role") or task.get("ansible.builtin.import_role") or {}
            guarded = guarded or include.get("name") == GUARD
            if guarded and re.search(r"systemd-run\b.*--on-active", str(task), re.DOTALL):
                return True
    return False


def unguarded_changes(files: dict[str, str], whole_roles: set[str]) -> list[Violation]:
    violations = []
    for path, line in access_changes(files):
        role = role_of(path)
        if not is_guarded(role, files):
            # An exception is one line, or a whole role that only configures the control node itself.
            subject = role if role in whole_roles else f"{path}: {line}"
            violations.append(Violation(subject, f"can change Tailscale, SSH, the firewall or the network ({path})"))
    return violations


def nas_roles(playbooks: dict[str, str], files: dict[str, str]) -> set[str]:
    """The roles that run on the NAS: in a play for it, or delegated to it."""
    names = set()
    for text in playbooks.values():
        for play in yaml.safe_load(text):
            if re.search(r"\b(nas|all)\b", str(play.get("hosts", ""))):
                names |= {role if isinstance(role, str) else role.get("role", role.get("name")) for role in play.get("roles", [])}
    names |= {path.split("/")[2] for path, text in files.items() if path.startswith(ROLES) and re.search(r"delegate_to:.*\bnas\b", text)}
    return names


def omv_writes(roles: set[str], files: dict[str, str]) -> list[Violation]:
    return [
        Violation(path, f"touches `{match.group(0).strip()}`, which belongs to openmediavault")
        for path, text in files.items()
        if path.startswith(ROLES) and path.split("/")[2] in roles
        for match in [OMV_OWNED.search(without_comments(text))]
        if match
    ]


def all_ansible_files() -> dict[str, str]:
    paths = [path for path in tracked_files() if path.startswith("ansible/") and not path.startswith(SKIP)]
    return {path: read(path) for path in paths}


def playbook_files() -> dict[str, str]:
    return {path: text for path, text in ansible_files(".yaml").items() if re.match(r"ansible/[^/]+\.yaml$", path) and "hosts:" in text}


class AccessTest(RuleTest):
    def test_c1_changes_to_the_way_in_are_guarded(self):
        files = all_ansible_files()
        whole_roles = {subject for subject in load_exceptions("C1") if re.fullmatch(rf"{ROLES}\w+", subject)}
        self.check(
            "C1",
            access_changes(files),
            unguarded_changes(files, whole_roles),
            f"in the tasks of the role, include the role `{GUARD}` (it proves that the host can be reached without the tailnet) "
            "and then arm a rollback with `systemd-run --on-active`, as `host_network` does (docs/adr/038)",
        )

    def test_c1_bad_cases(self):
        guard = f"- name: g\n  ansible.builtin.include_role:\n    name: {GUARD}\n"
        arm = "- name: a\n  ansible.builtin.command: systemd-run --unit=x --on-active=60s /x\n"
        change = "- name: c\n  ansible.builtin.command: tailscale set --ssh\n"
        files = {
            "ansible/roles/good/tasks/main.yaml": guard + arm + change,
            "ansible/roles/good/templates/x.j2": "netplan: x",
            "ansible/roles/reads/tasks/main.yaml": "# iptables\n- name: r\n  ansible.builtin.command: tailscale status\n",
            "ansible/roles/reads/templates/x.service.j2": "After=tailscaled.service\n",
            "ansible/roles/no_guard/tasks/main.yaml": arm + change,
            "ansible/roles/no_rollback/tasks/main.yaml": guard + change,
            "ansible/roles/late_guard/tasks/main.yaml": arm + guard + change,
            "ansible/roles/template/templates/x.j2": "iptables -F",
            "ansible/roles/script/files/x": "#!/bin/sh\nip route del default\n",
            "ansible/play.yaml": "- hosts: x\n  tasks:\n    - name: s\n      ansible.builtin.service:\n        name: ssh\n",
            "ansible/roles/old_marker/tasks/main.yaml": "- name: o\n  ansible.builtin.command: ufw reset # lockout-safe\n",
            "ansible/roles/pi/tasks/main.yaml": change,
        }
        command = "ansible.builtin.command:"
        self.assertBreaks(
            unguarded_changes(files, {"ansible/roles/pi"}),
            f"ansible/roles/no_guard/tasks/main.yaml: {command} tailscale set --ssh",
            f"ansible/roles/no_rollback/tasks/main.yaml: {command} tailscale set --ssh",
            f"ansible/roles/late_guard/tasks/main.yaml: {command} tailscale set --ssh",
            "ansible/roles/template/templates/x.j2: iptables -F",
            "ansible/roles/script/files/x: ip route del default",
            "ansible/play.yaml: name: ssh",
            f"ansible/roles/old_marker/tasks/main.yaml: {command} ufw reset # lockout-safe",
            "ansible/roles/pi",
        )

    def test_c4_nas_files_of_openmediavault(self):
        files = all_ansible_files()
        roles = nas_roles(playbook_files(), files)
        self.check(
            "C4",
            roles,
            omv_writes(roles, files),
            "openmediavault rewrites these files from its own database, so the change would be lost or break its next one. "
            "Change it in its UI, or move the item out of it first (#295, docs/adr/038)",
        )

    def test_c4_bad_cases(self):
        playbooks = {"site": "- hosts: nas\n  roles: [plain, {role: exports}]\n- hosts: k3s_server:nas\n  roles: [mounts]\n- hosts: k3s_server\n  roles: [laptop]\n"}
        files = {
            "ansible/roles/plain/tasks/main.yaml": "# never /etc/exports\n- ansible.builtin.copy: {dest: /etc/systemd/logind.conf.d/90-x.conf}",
            "ansible/roles/exports/templates/x.sh.j2": "echo x >> /etc/exports",
            "ansible/roles/mounts/tasks/main.yaml": "- name: m\n  ansible.posix.mount:\n    path: /x",
            "ansible/roles/laptop/tasks/main.yaml": "- ansible.builtin.copy: {dest: /etc/fstab}",
            "ansible/roles/delegated/tasks/main.yaml": "- ansible.builtin.command: omv-salt deploy run nfs\n  delegate_to: nas",
        }
        self.assertBreaks(
            omv_writes(nas_roles(playbooks, files), files),
            "ansible/roles/exports/templates/x.sh.j2",
            "ansible/roles/mounts/tasks/main.yaml",
            "ansible/roles/delegated/tasks/main.yaml",
        )
