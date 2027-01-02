"""Rules of the CI: D15 (names of the shared workflows), G2 (ci-ok waits for every job) and G3 (which changes run the e2e)."""

import os
import pathlib
import re
import subprocess
import tempfile
import unittest

import yaml
from arch import ROOT, RuleTest, Violation, read, tracked_files

GATE = "ci-ok"


def jobs_outside_the_gate(jobs: dict) -> list[Violation]:
    gate = jobs[GATE]
    violations = [
        Violation(name, f"is not in the `needs` of {GATE}")
        for name in jobs
        if name != GATE and name not in gate["needs"]
    ]
    # Without it the gate is skipped when a job fails, and a skipped required check does not block the merge.
    if gate.get("if") != "always()":
        violations.append(Violation(GATE, "does not run with `if: always()`"))
    return violations


class GateTest(RuleTest):
    def test_g2_ci_ok_needs_every_job(self):
        jobs = yaml.safe_load(read(".github/workflows/ci.yaml"))["jobs"]
        self.check(
            "G2",
            len(jobs) > 1,
            jobs_outside_the_gate(jobs),
            f"{GATE} is the only check required to merge, and Renovate automerges on it: add the job to its `needs` (docs/adr/015)",
        )

    def test_g2_bad_cases(self):
        self.assertBreaks(jobs_outside_the_gate({"lint": {}, "new": {}, GATE: {"if": "always()", "needs": ["lint"]}}), "new")
        self.assertBreaks(jobs_outside_the_gate({"lint": {}, GATE: {"needs": ["lint"]}}), GATE)


def misnamed_workflows(workflows: dict[str, str], others: dict[str, str]) -> list[Violation]:
    """A reusable workflow is for the other repositories unless this one calls it."""
    called = {name for text in workflows.values() for name in re.findall(r"uses: \./\.github/workflows/(\S+)", text)}
    shared = {name for text in (workflows | others).values() for name in re.findall(r"Bemesko/homelab/\.github/workflows/([\w.-]+)@", text, re.IGNORECASE)}
    violations = []
    for name, text in workflows.items():
        triggers = yaml.safe_load(text).get(True) or {}  # YAML reads the key `on` as a boolean
        if "workflow_call" in triggers and not name.startswith("lib-") and (name in shared or name not in called):
            violations.append(Violation(name, "is a workflow for other repositories without the prefix `lib-`"))
    return violations


class SharedWorkflowsTest(RuleTest):
    def test_d15_names(self):
        workflows = {pathlib.PurePath(path).name: read(path) for path in tracked_files() if path.startswith(".github/workflows/")}
        documents = {path: read(path) for path in tracked_files() if path.startswith("pipelines/") and path.endswith((".md", ".yaml"))}
        self.check(
            "D15",
            [name for name in workflows if name.startswith("lib-")],
            misnamed_workflows(workflows, documents),
            "rename it to .github/workflows/lib-<name>.yaml: the prefix tells which files the apps depend on (pipelines/README.md)",
        )

    def test_d15_bad_cases(self):
        reusable = "on:\n  workflow_call:\n"
        workflows = {
            "lib-ok.yaml": reusable,
            "internal.yaml": reusable,
            "ci.yaml": "on: {push: {}}\njobs: {a: {\n uses: ./.github/workflows/internal.yaml\n}}\n",
            "orphan.yaml": reusable,
            "both.yaml": reusable + "# uses: ./.github/workflows/both.yaml\n",
        }
        self.assertBreaks(misnamed_workflows(workflows, {"doc": "uses: Bemesko/homelab/.github/workflows/both.yaml@v1"}), "orphan.yaml", "both.yaml")


def unused_mirrors(mirrors: dict, image_registry: str) -> list[Violation]:
    return [Violation(name, f"no image comes from it (the Redis of ArgoCD comes from {image_registry})") for name in mirrors if name != image_registry]


class RegistryMirrorTest(RuleTest):
    def test_the_mirror_of_the_e2e_matches_the_image(self):
        inventory = yaml.safe_load(read("ansible/inventory/ci.yaml"))
        mirrors = inventory["all"]["children"]["k3s_server"]["hosts"]["ci"]["k3s_registry_mirrors"]
        redis = yaml.safe_load(read("kubernetes/values/argocd.yaml"))["redis"]["image"]["repository"]
        self.check(
            "ci-mirror",
            mirrors,
            unused_mirrors(mirrors, redis.split("/")[0]),
            "containerd ignores a mirror under another name, and the runners get 429 from the registry: use the registry of the image",
        )

    def test_the_mirror_of_the_e2e_bad_cases(self):
        self.assertBreaks(unused_mirrors({"old.example": {}}, "new.example"), "old.example")


APPS_VALUES = "kubernetes/apps/values.yaml"
CATALOG_APP = "kubernetes/apps/catalog/demo.yaml"
BASE = {
    APPS_VALUES: "smokeApp: {repoURL: a, targetRevision: v1.0.0}\ncharts:\n  loki: {version: 1.0.0}\n",
    CATALOG_APP: "repoURL: a\ntargetRevision: v1.0.0\nimageDigest: sha256:a\nhost: demo\n",
    "README.md": "text\n",
    "gone.txt": "text\n",
}


class ClassificationTest(unittest.TestCase):
    """Runs scripts/ci-changes.sh against a throwaway repository, one commit per case."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = pathlib.Path(directory.name)
        # Inside a git hook these variables point at the real repository.
        self.env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        self.git("init", "-q")
        self.base = self.commit(BASE)

    def git(self, *args: str) -> str:
        identity = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
        command = ["git", *identity, *args]
        return subprocess.run(command, cwd=self.repo, env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files: dict) -> str:
        for path, content in files.items():
            target = self.repo / path
            if content is None:
                target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "--no-verify", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def classify(self, files: dict, event: str = "pull_request") -> dict[str, str]:
        self.git("reset", "-q", "--hard", self.base)
        self.commit(files)
        env = {**self.env, "EVENT_NAME": event, "BASE_SHA": self.base}
        script = str(ROOT / "scripts" / "ci-changes.sh")
        output = subprocess.run([script], cwd=self.repo, env=env, check=True, capture_output=True, text=True).stdout
        return dict(line.split("=", 1) for line in output.splitlines())

    def assertProfile(self, profile: str, files: dict) -> None:
        with self.subTest(files=list(files), profile=profile):
            result = self.classify(files)
            self.assertEqual(result["e2e_profile"], profile)
            self.assertEqual(result["e2e"], "false" if profile == "none" else "true")

    def test_g3_a_file_alone(self):
        for path, profile in {
            "README.md": "none",
            "docs/adr/001-a.md": "none",
            "renovate.json": "none",
            "infra/github/main.tf": "none",
            "pipelines/scripts/a.py": "none",
            "scripts/homelab-health.py": "none",
            "tests/architecture/test_docs.py": "none",
            "kubernetes/values/loki.yaml": "full",
            "kubernetes/workloads/immich/base/a.yaml": "full",
            "kubernetes/platform/app/Chart.yaml": "full",
            "kubernetes/apps/templates/loki.yaml": "lite",
            "ansible/site.yaml": "lite",
            "scripts/e2e-assert.sh": "lite",
            "scripts/e2e-assert-apps.sh": "full",
            ".github/workflows/ci.yaml": "lite",
            "tests/ci-age.key": "lite",
            "a/new/path.txt": "lite",
        }.items():
            self.assertProfile(profile, {path: "changed\n"})

    def test_g3_the_highest_profile_wins(self):
        self.assertProfile("lite", {"README.md": "changed\n", "ansible/site.yaml": "a\n"})
        self.assertProfile("full", {"ansible/site.yaml": "a\n", "kubernetes/values/loki.yaml": "a\n", "README.md": "changed\n"})

    def test_g3_a_deleted_file_counts(self):
        self.assertProfile("lite", {"gone.txt": None})

    def test_g3_versions_of_our_apps_do_not_deploy_the_platform(self):
        values, app = BASE[APPS_VALUES], BASE[CATALOG_APP]
        self.assertProfile("none", {APPS_VALUES: "# comment\n" + values})
        self.assertProfile("none", {CATALOG_APP: app.replace("v1.0.0", "v1.1.0").replace("sha256:a", "sha256:b")})

    def test_g3_any_other_change_to_an_app_is_a_deploy(self):
        values, app = BASE[APPS_VALUES], BASE[CATALOG_APP]
        self.assertProfile("full", {APPS_VALUES: values.replace("version: 1.0.0", "version: 1.0.1")})
        self.assertProfile("full", {APPS_VALUES: values.replace("v1.0.0", "v1.1.0")})
        self.assertProfile("full", {APPS_VALUES: values.replace("repoURL: a", "repoURL: b")})
        self.assertProfile("full", {APPS_VALUES: values + "apps:\n  demo: {repoURL: a, targetRevision: v1.0.0}\n"})
        self.assertProfile("full", {APPS_VALUES: "not: [valid\n"})
        self.assertProfile("full", {CATALOG_APP: app.replace("host: demo", "host: other")})
        self.assertProfile("full", {CATALOG_APP: None})
        self.assertProfile("full", {"kubernetes/apps/catalog/new.yaml": app})

    def test_g3_pipelines(self):
        for path, expected in {
            "pipelines/scripts/a.py": "true",
            ".github/workflows/lib-app-ci.yaml": "true",
            "ansible/group_vars/all/main.yaml": "true",
            "ansible/site.yaml": "false",
        }.items():
            with self.subTest(path):
                self.assertEqual(self.classify({path: "changed\n"})["pipelines"], expected)

    def test_g3_only_pull_requests_are_classified(self):
        self.assertEqual(self.classify({"ansible/site.yaml": "a\n"}, event="push")["e2e_profile"], "none")


if __name__ == "__main__":
    unittest.main()
