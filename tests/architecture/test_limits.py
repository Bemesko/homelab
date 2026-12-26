"""Rule about what grows on the disk of a host: C19 (docs/adr/039)."""

import re

import yaml
from arch import RuleTest, Violation, ansible_files, without_comments

JOURNAL_LIMIT = re.compile(r"^\s*SystemMaxUse=\{\{ (\w+) \}\}$", re.MULTILINE)
SIZE = re.compile(r"[1-9]\d*[KMG]")
# A file that a service or a script keeps appending to. The journal has a limit; a plain file has none.
APPENDS = re.compile(r"\bStandard(?:Output|Error)=append:\S+|\btee (?:-a|--append)\b.*|>>\s*[\"']?(?:/|~|\$)\S*")


def role_of(path: str) -> str:
    match = re.match(r"ansible/roles/(\w+)/", path)
    return match.group(1) if match else ""


def journal_roles(files: dict[str, str]) -> dict[str, str]:
    """{role that limits the journal: the variable with the size}."""
    return {
        role_of(path): match.group(1)
        for path, text in files.items()
        for match in [JOURNAL_LIMIT.search(without_comments(text))]
        if match and role_of(path)
    }


def unlimited_journals(playbooks: dict[str, list], roles: dict[str, str]) -> list[Violation]:
    """The groups of hosts that no play limits. A role with a `when` does not count: it may not run."""
    groups, limited = set(), set()
    for plays in playbooks.values():
        for play in plays:
            hosts = {group for group in str(play.get("hosts", "")).split(":") if group not in ("", "localhost")}
            groups |= hosts
            names = [{"role": role} if isinstance(role, str) else role for role in play.get("roles") or []]
            if any(role.get("role") in roles and "when" not in role for role in names):
                limited |= hosts
    return [Violation(group, "no play limits the journal of these hosts") for group in sorted(groups - limited)]


def weak_roles(files: dict[str, str], roles: dict[str, str]) -> list[Violation]:
    """The roles whose limit would not hold: another drop-in wins over it, or the log files are left out."""
    violations = []
    for role in roles:
        text = without_comments("\n".join(text for path, text in files.items() if role_of(path) == role))
        for name in re.findall(r"dest: /etc/systemd/journald\.conf\.d/(\S+)", text):
            if not name.startswith("99-"):
                violations.append(Violation(role, f"{name} loses to a later drop-in of the system: name it 99-*"))
        if not re.search(r"\bmaxsize ", text):
            violations.append(Violation(role, "limits the journal but no log file (logrotate `maxsize`)"))
    return violations


def bad_sizes(variables: dict[str, dict], names: set[str]) -> list[Violation]:
    return [
        Violation(f"{path}: {name}", f"{values[name]} is not a size")
        for path, values in variables.items()
        for name in sorted(names & set(values or {}))
        if not SIZE.fullmatch(str(values[name]))
    ]


def endless_files(files: dict[str, str]) -> list[Violation]:
    violations = []
    for path, text in files.items():
        text = without_comments(text)
        violations += [Violation(path, f"appends to a file: {match.group(0)}") for match in APPENDS.finditer(text)]
        if "/etc/logrotate.d/" in text:
            for body in re.findall(r"^[^\n]*\S \{\n(.*?)^\s*\}$", text, re.MULTILINE | re.DOTALL):
                if not re.search(r"^\s*(max)?size \d+[kMG]?$", body, re.MULTILINE) or not re.search(r"^\s*rotate \d+$", body, re.MULTILINE):
                    violations.append(Violation(path, "rotates a log without a size and a number of files"))
    return violations


class LimitsTest(RuleTest):
    def test_c19_journal(self):
        files = ansible_files(".yaml", ".j2")
        playbooks = {path: yaml.safe_load(text) for path, text in files.items() if re.fullmatch(r"ansible/[\w-]+\.yaml", path)}
        playbooks = {path: plays for path, plays in playbooks.items() if isinstance(plays, list)}
        roles = journal_roles(files)
        variables = {path: yaml.safe_load(text) for path, text in files.items() if re.search(r"/(defaults|group_vars)/", path)}
        self.check(
            "C19-journal",
            playbooks and roles,
            unlimited_journals(playbooks, roles) + weak_roles(files, roles) + bad_sizes(variables, set(roles.values())),
            "add the role `log_limits`, without `when`, to the play of these hosts, with a size such as 500M (docs/adr/039)",
        )

    def test_c19_journal_bad_cases(self):
        roles = journal_roles({
            "ansible/roles/limit/tasks/main.yaml": "content: |\n  SystemMaxUse={{ limit_size }}",
            "ansible/roles/comment/tasks/main.yaml": "# SystemMaxUse={{ size }}",
        })
        self.assertEqual(roles, {"limit": "limit_size"})
        plays = {
            "site": [
                {"hosts": "laptop", "roles": [{"role": "limit"}]},
                {"hosts": "cloud", "roles": ["limit"]},
                {"hosts": "nas", "roles": [{"role": "limit", "when": "enabled"}]},
                {"hosts": "laptop:pi", "roles": [{"role": "base"}]},
                {"hosts": "localhost"},
            ]
        }
        self.assertBreaks(unlimited_journals(plays, roles), "nas", "pi")
        self.assertBreaks(bad_sizes({"ok": {"size": "500M"}, "empty": {"size": ""}, "percent": {"size": "10%"}, "zero": {"size": 0}}, {"size"}), "empty: size", "percent: size", "zero: size")

        name = "dest: /etc/systemd/journald.conf.d/"
        files = {
            "ansible/roles/ok/tasks/main.yaml": f"{name}99-limit.conf\nmaxsize 10M",
            "ansible/roles/early/tasks/main.yaml": f"{name}10-limit.conf\nmaxsize 10M",
            "ansible/roles/files/tasks/main.yaml": f"{name}99-limit.conf",
        }
        self.assertBreaks(weak_roles(files, dict.fromkeys(["ok", "early", "files"], "size")), "early", "files")

    def test_c19_files(self):
        files = ansible_files(".yaml", ".j2", ".sh") | {
            path: text for path, text in ansible_files("").items() if "/files/" in path
        }
        self.check(
            "C19-files",
            files,
            endless_files(files),
            "write to the journal, which has a limit, or rotate the file with `maxsize` and `rotate` in /etc/logrotate.d (docs/adr/039)",
        )

    def test_c19_files_bad_cases(self):
        def rotation(*lines):
            return "dest: /etc/logrotate.d/app\ncontent: |\n  /var/log/app.log {\n" + "".join(f"      {line}\n" for line in lines) + "  }"

        files = {
            "journal": "StandardOutput=journal",
            "unit": "StandardOutput=append:/var/log/app.log",
            "script": 'echo hello >> "$LOG"',
            "tee": "run | tee -a /var/log/app.log",
            "comment": "# echo >> /var/log/app.log",
            "rotated": rotation("weekly", "maxsize 10M", "rotate 4"),
            "by-time": rotation("weekly", "rotate 4"),
            "forever": rotation("maxsize 10M"),
        }
        self.assertBreaks(endless_files(files), "unit", "script", "tee", "by-time", "forever")
