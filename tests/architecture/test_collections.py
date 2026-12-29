"""Rules about the Ansible collections (docs/adr/043): B15 (declared and pinned by commit) and B16 (never from Galaxy).

A dependency of a collection that is not declared is not seen here: `ansible-galaxy --offline` fails on it.
"""

import json
import re

import yaml
from arch import RuleTest, Violation, ansible_files, read, tasks, tracked_files, without_comments

REQUIREMENTS = "ansible/requirements.yml"
SETUP = "scripts/setup-control-node.sh"
GALAXY = re.compile(r"ansible-galaxy\s+(?:-\S+\s+)*(?:(?:collection|role)\s+)?(?:install|download)\b.*|\bansible_galaxy_install\b.*")
FILTER = re.compile(r"['\"](community\.\w+)\.\w+['\"]")


def renovate_pin(config: dict) -> re.Pattern:
    """The expression Renovate finds the collections with: what it does not match is never updated."""
    managers = [m for m in config["customManagers"] if any("requirements" in pattern for pattern in m["managerFilePatterns"])]
    return re.compile(managers[0]["matchStrings"][0].replace("(?<", "(?P<"))


def unpinned(text: str, pin: re.Pattern) -> list[Violation]:
    content = yaml.safe_load(text)
    pinned = {f"https://github.com/{match['depName']}.git" for match in pin.finditer(text)}
    violations = [Violation(section, "is not a list of collections") for section in content if section != "collections"]
    for entry in content["collections"]:
        name = entry["name"] if isinstance(entry, dict) else entry
        if name not in pinned:
            violations.append(Violation(name, "is not a GitHub repository pinned by commit, with the release in a comment"))
    return violations


def undeclared(files: dict[str, str], requirements: str) -> list[Violation]:
    """Collections a task or a filter uses. A repository has the name of its collection, sometimes without its `_v1`."""
    declared = {entry["name"].rpartition("/")[2].removesuffix(".git") for entry in yaml.safe_load(requirements)["collections"]}
    violations = []
    for path, text in files.items():
        used = set(FILTER.findall(text))
        for task in tasks(yaml.safe_load(text)):
            used |= {key.rpartition(".")[0] for key in map(str, task) if re.fullmatch(r"\w+\.\w+\.\w+", key)}
        for collection in sorted(used - {"ansible.builtin"}):
            if re.sub(r"_v\d+$", "", collection) not in declared:
                violations.append(Violation(f"{path}: {collection}", f"is not in {REQUIREMENTS}"))
    return violations


def galaxy_installs(files: dict[str, str]) -> list[Violation]:
    return [
        Violation(path, f"can download from Galaxy: `{command[:80]}`")
        for path, text in files.items()
        for command in GALAXY.findall(without_comments(text).replace("\\\n", " "))
        if not re.match(r"ansible-galaxy collection install\b.* --offline\b", command)
    ]


class CollectionsTest(RuleTest):
    def test_b15_declared_by_commit(self):
        requirements = read(REQUIREMENTS)
        files = {path: text for path, text in ansible_files(".yaml").items() if not path.endswith(".sops.yaml")}
        self.check(
            "B15",
            [task for text in files.values() for task in tasks(yaml.safe_load(text))],
            unpinned(requirements, renovate_pin(json.loads(read("renovate.json")))) + undeclared(files, requirements),
            f"declare the collection in {REQUIREMENTS} like the others there: `type: git` and the commit of the release, with "
            "the release in a comment. A version in Galaxy does not pin the code (docs/adr/043)",
        )

    def test_b15_bad_cases(self):
        pin = renovate_pin(json.loads(read("renovate.json")))
        commit = "a" * 40

        def entry(name: str, version: str) -> str:
            return f"  - name: https://github.com/x/{name}.git\n    type: git\n    version: {version}\n"

        text = "collections:\n" + entry("x.good_v", f"{commit} # 1.0.0") + entry("x.tag", "1.0.0") + entry("x.silent", commit)
        text += "  - name: x.galaxy\n    version: 1.0.0\n  - x.bare\nroles:\n  - name: x.role\n"
        repository = "https://github.com/x/{}.git".format
        self.assertBreaks(unpinned(text, pin), repository("x.tag"), repository("x.silent"), "x.galaxy", "x.bare", "roles")

        good = "collections:\n" + entry("x.good", f"{commit} # 1.0.0")
        playbook = "- hosts: all\n  tasks:\n    - block:\n        - x.good_v1.a: {}\n        - ansible.builtin.copy: {}\n        - x.other.b: {}\n"
        role = "- ansible.builtin.set_fact:\n    a: \"{{ b | map('community.missing.c') }}\"\n"
        self.assertBreaks(undeclared({"play": playbook, "role": role}, good), "play: x.other", "role: community.missing")

    def test_b16_never_from_galaxy(self):
        files = {
            path: read(path)
            for path in tracked_files()
            if path == "Makefile" or path.endswith((".sh", ".py", ".yaml", ".yml", ".j2")) and not path.startswith("tests/architecture/")
        }
        violations = galaxy_installs(files)
        if yaml.safe_load(read(".ansible-lint")).get("offline") is not True:
            violations.append(Violation(".ansible-lint", "has no `offline: true`: ansible-lint would install collections by itself"))
        self.check(
            "B16",
            GALAXY.findall(without_comments(files[SETUP])),
            violations,
            f"install only with `ansible-galaxy collection install --offline -r {REQUIREMENTS}`, as {SETUP} does (docs/adr/043)",
        )

    def test_b16_bad_cases(self):
        files = {
            "good": "# ansible-galaxy install x\nansible-galaxy collection install --offline -r a.yml\nansible-galaxy collection list\n",
            "online": "ansible-galaxy collection install -r a.yml\n",
            "split": "ansible-galaxy \\\n  collection install x.y\n",
            "role": "ansible-galaxy role install --offline x\n",
            "short": "ansible-galaxy install x\n",
            "download": "ansible-galaxy collection download x.y\n",
            "module": "- community.general.ansible_galaxy_install:\n",
        }
        self.assertBreaks(galaxy_installs(files), "online", "split", "role", "short", "download", "module")
