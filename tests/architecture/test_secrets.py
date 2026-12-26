"""Rules about secrets: A3 (SOPS recipients), A6 (personal data), A7 (OpenTofu state), A8 (Actions secrets), A9 (keys of the GitHub Apps), A10 (heartbeat), E13 (KSOPS)."""

import json
import posixpath
import re
import tomllib
import unittest

import yaml
from arch import RuleTest, Violation, read, tracked_files

SOPS_CONFIG = ".sops.yaml"
HEARTBEAT = "kubernetes/workloads/observability/overlays/tailscale/grafana-heartbeat.sops.yaml"
# The keys of our GitHub Apps, plus the token every run gets.
ACTIONS_SECRETS = {
    "GITHUB_TOKEN",
    "HOMELAB_DISPATCH_PRIVATE_KEY",
    "RENOVATE_APP_PRIVATE_KEY",
    "SITE_DISPATCH_PRIVATE_KEY",
}
APP_KEYS = ACTIONS_SECRETS - {"GITHUB_TOKEN"}


def recipients_off(files: dict[str, dict], rules: list[dict]) -> list[Violation]:
    violations = []
    for path, content in files.items():
        rule = next((rule for rule in rules if re.search(rule["path_regex"], path)), None)
        if rule is None:
            violations.append(Violation(path, f"no rule of {SOPS_CONFIG} matches its path"))
            continue
        metadata = content.get("sops") or {}
        expected = {key.strip() for key in rule["age"].split(",")}
        found = {entry["recipient"] for entry in metadata.get("age") or []}
        if found != expected:
            violations.append(
                Violation(path, f"missing recipients {sorted(expected - found)}, extra recipients {sorted(found - expected)}")
            )
        others = [name for name in ("pgp", "kms", "gcp_kms", "azure_kv", "hc_vault") if metadata.get(name)]
        if others:
            violations.append(Violation(path, f"can also be opened with {', '.join(others)}"))
    return violations


def states_in_clear(files: dict[str, str]) -> list[Violation]:
    violations = []
    for path, text in files.items():
        state = json.loads(text)
        if not state.get("encrypted_data") or "resources" in state or "outputs" in state:
            violations.append(Violation(path, "is not encrypted"))
    return violations


def unknown_actions_secrets(files: dict[str, str]) -> list[Violation]:
    violations = []
    for path, text in files.items():
        # What a reusable workflow declares is given by its caller, in the caller's own repository. YAML reads `on` as True.
        triggers = (yaml.safe_load(text) or {}).get(True)
        call = triggers.get("workflow_call") if isinstance(triggers, dict) else None
        known = ACTIONS_SECRETS | set((call or {}).get("secrets") or {})
        if re.search(r"^\s*secrets:\s*inherit\b", text, re.MULTILINE):
            violations.append(Violation(path, "hands over every secret (secrets: inherit)"))
        for expression in re.findall(r"\$\{\{(.*?)\}\}", text, re.DOTALL):
            for name in re.findall(r"\bsecrets\b(?:\.([\w-]+))?", expression):
                if name not in known:
                    violations.append(Violation(path, f"uses the secret {name or '(all of them)'}"))
    return violations


def exposed_app_keys(workflows: dict[str, str]) -> list[Violation]:
    """The keys of our GitHub Apps are in an environment that GitHub restricts to `main`. A job that asks for one without
    the environment only works while the key is also a secret of the repository, which any branch can read."""
    violations = []
    for path, text in workflows.items():
        workflow = yaml.safe_load(text)
        for name, job in (workflow.get("jobs") or {}).items():
            environment = job.get("environment")
            environment = environment.get("name") if isinstance(environment, dict) else environment
            if any(f"secrets.{key}" in json.dumps(job) for key in APP_KEYS) and environment != "github-apps":
                violations.append(Violation(f"{path}: {name}", "uses the key of a GitHub App outside the environment github-apps"))
    return violations


def heartbeat_missing(content: dict) -> list[Violation]:
    value = (content.get("stringData") or content.get("data") or {}).get("HEARTBEAT_URL")
    # SOPS leaves an empty value in clear text, so it shows without the key.
    if not str(value or "").startswith("ENC["):
        return [Violation(HEARTBEAT, "HEARTBEAT_URL is empty or missing")]
    return []


def not_generated(files: dict[str, dict]) -> list[Violation]:
    """SOPS files that no KSOPS generator, itself listed in a kustomization, turns into a Secret."""

    def beside(path: str, name: str) -> str:
        return posixpath.normpath(posixpath.join(posixpath.dirname(path), name))

    generators = {beside(path, name) for path, content in files.items() if path.endswith("/kustomization.yaml") for name in content.get("generators") or []}
    generated = {beside(path, name) for path in generators if (files.get(path) or {}).get("kind") == "ksops" for name in files[path].get("files") or []}
    return [Violation(path, "never becomes a Secret in the cluster") for path in files if path.endswith(".sops.yaml") and path not in generated]


class SecretsTest(RuleTest):
    def test_a3_sops_recipients(self):
        rules = yaml.safe_load(read(SOPS_CONFIG))["creation_rules"]
        files = {path: yaml.safe_load(read(path)) for path in tracked_files() if path.endswith(".sops.yaml") and path != SOPS_CONFIG}
        self.check(
            "A3",
            files,
            recipients_off(files, rules),
            f"on the control node, `sops updatekeys <file>`. The recipients come from {SOPS_CONFIG}: without the recovery "
            "key a secret is lost with the Pi, and an extra key opens what it should not (docs/adr/002)",
        )

    def test_a3_bad_cases(self):
        def encrypted(*keys, **others):
            return {"sops": {"age": [{"recipient": key} for key in keys], **others}}

        rules = [{"path_regex": "^a/", "age": "pi,\nrecovery"}]
        files = {
            "a/ok": encrypted("recovery", "pi"),
            "a/no-recovery": encrypted("pi"),
            "a/extra": encrypted("pi", "recovery", "ci"),
            "a/pgp": encrypted("pi", "recovery", pgp=[{}]),
            "b/no-rule": encrypted("pi", "recovery"),
        }
        self.assertBreaks(recipients_off(files, rules), "a/no-recovery", "a/extra", "a/pgp", "b/no-rule")

    def test_a7_state_is_encrypted(self):
        files = {path: read(path) for path in tracked_files() if re.search(r"\.tfstate(\.|$)", path)}
        self.check(
            "A7",
            files,
            states_in_clear(files),
            "take it out of the commit and run tofu through the Makefile, which encrypts the state (docs/adr/020). "
            "What it holds is already exposed if it was pushed: rotate it",
        )

    def test_a7_bad_cases(self):
        files = {
            "ok": '{"serial": 1, "encrypted_data": "x"}',
            "clear": '{"serial": 1, "resources": []}',
            "both": '{"encrypted_data": "x", "resources": []}',
        }
        self.assertBreaks(states_in_clear(files), "clear", "both")

    def test_a8_actions_secrets(self):
        files = {path: read(path) for path in tracked_files() if re.match(r"(\.github|pipelines/actions)/.+\.ya?ml$", path)}
        self.check(
            "A8",
            [path for path, text in files.items() if "secrets." in text],
            unknown_actions_secrets(files),
            "this repository is public and its workflows only hold the keys of our GitHub Apps. Other credentials stay in "
            "SOPS, on the control node (docs/adr/016, docs/adr/021)",
        )

    def test_a8_bad_cases(self):
        files = {
            "ok": "key: ${{ secrets.GITHUB_TOKEN }}\nrun: scripts/app-secrets.sh ${{ inputs.app }}",
            "declared": "on: {workflow_call: {secrets: {app-key: {required: true}}}}\nkey: ${{ secrets.app-key }}",
            "undeclared": "on: {workflow_call: {secrets: {app-key: {required: true}}}}\nkey: ${{ secrets.other-key }}",
            "new": "key: ${{ secrets.KUBECONFIG }}",
            "index": "key: ${{ secrets['GITHUB_TOKEN'] }}",
            "all": "env: ${{ toJSON(secrets) }}",
            "inherit": "    secrets: inherit",
        }
        self.assertBreaks(unknown_actions_secrets(files), "undeclared", "new", "index", "all", "inherit")

    def test_a9_app_keys_in_the_environment(self):
        workflows = {path: read(path) for path in tracked_files() if path.startswith(".github/workflows/")}
        self.check(
            "A9",
            [path for path, text in workflows.items() if any(f"secrets.{key}" in text for key in APP_KEYS)],
            exposed_app_keys(workflows),
            "add `environment: github-apps` to the job (docs/adr/020)",
        )

    def test_a9_bad_cases(self):
        def workflow(environment):
            return f"jobs: {{a: {{{environment} steps: [{{with: {{key: '${{{{ secrets.RENOVATE_APP_PRIVATE_KEY }}}}'}}}}]}}}}"

        workflows = {"ok": workflow("environment: github-apps,"), "none": workflow(""), "other": workflow("environment: {name: production},")}
        self.assertBreaks(exposed_app_keys(workflows), "none: a", "other: a")

    def test_a10_heartbeat_url(self):
        content = yaml.safe_load(read(HEARTBEAT))
        self.check(
            "A10",
            content,
            heartbeat_missing(content),
            "set the ping URL with `sops` on the control node. Without it nobody is told that the homelab is down (docs/adr/023)",
        )

    def test_a10_bad_cases(self):
        self.assertEqual(heartbeat_missing({"stringData": {"HEARTBEAT_URL": "ENC[x]"}}), [])
        for content in ({}, {"stringData": {"HEARTBEAT_URL": ""}}, {"stringData": {"HEARTBEAT_URL": None}}):
            self.assertBreaks(heartbeat_missing(content), HEARTBEAT)


class GeneratorTest(RuleTest):
    def test_e13_every_secret_is_generated(self):
        paths = [path for path in tracked_files() if path.startswith("kubernetes/workloads/") and re.search(r"(/kustomization|generator|\.sops)\.yaml$", path)]
        files = {path: yaml.safe_load(read(path)) for path in paths}
        self.check(
            "E13",
            [path for path in files if path.endswith(".sops.yaml")],
            not_generated(files),
            "list the file in a KSOPS generator, and the generator under `generators` of the kustomization next to it",
        )

    def test_e13_bad_cases(self):
        files = {
            "a/kustomization.yaml": {"generators": ["secret-generator.yaml"]},
            "a/secret-generator.yaml": {"kind": "ksops", "files": ["./ok.sops.yaml"]},
            "a/ok.sops.yaml": {},
            "a/forgotten.sops.yaml": {},
            "b/secret-generator.yaml": {"kind": "ksops", "files": ["./loose.sops.yaml"]},
            "b/loose.sops.yaml": {},
        }
        self.assertBreaks(not_generated(files), "a/forgotten.sops.yaml", "b/loose.sops.yaml")


class PersonalDataTest(unittest.TestCase):
    """A6 is enforced by gitleaks. This keeps its rules working and the hook reading more than the staged diff."""

    def caught(self, text: str) -> bool:
        for rule in tomllib.loads(read(".gitleaks.toml"))["rules"]:
            for match in re.finditer(rule["regex"], text):
                allowed = [regex for entry in rule.get("allowlists", []) for regex in entry["regexes"]]
                if not any(re.search(regex, match.group()) for regex in allowed):
                    return True
        return False

    def test_a6_rules(self):
        # In pieces, or this file would break the rule.
        bad = ["3c:52:82:" + "1a:2b:3c", "3C-52-82-" + "1A-2B-3C", "192.168." + "15.20/24", "100.101." + "102.103"]
        bad += ["someone@" + "gmail.com", "my-house." + "duckdns.org", "tail1234" + ".ts.net"]
        for text in bad:
            self.assertTrue(self.caught(f"value: {text}\n"), f"A6: gitleaks lets {text} through")
        for text in ("aa:bb:cc:dd:ee:ff", "192.168.0.0/16", "100.100.100.100", "you@example.com", "<name>.duckdns.org", "10.42.0.0/16"):
            self.assertFalse(self.caught(f"value: {text}\n"), f"A6: gitleaks refuses {text}")

    def test_a6_hook_scans_every_file(self):
        repos = yaml.safe_load(read(".pre-commit-config.yaml"))["repos"]
        hooks = [hook for repo in repos for hook in repo["hooks"] if hook["id"] == "gitleaks"]
        self.assertEqual(
            [hook.get("entry") for hook in hooks],
            ["scripts/scan-secrets.sh"],
            "A6: the stock gitleaks hook reads the staged diff, which is empty in the CI",
        )
