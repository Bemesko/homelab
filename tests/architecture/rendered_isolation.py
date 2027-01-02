"""Rules about the apps from other repositories: D4 (they reach only their own namespace), D5 (the names of the platform)."""

import pathlib
import shutil
import subprocess
import tempfile

import yaml

from arch import ROOT, RuleTest, Violation, applications, helm_apps, read, sources

SYSTEM_NAMESPACES = {"default", "kube-system", "kube-public", "kube-node-lease"}
OUTSIDE_THE_CHART = {"root", "claude-access"}  # the root Application and a namespace, both from Ansible
EVERYTHING = ("offsiteBackup.enabled=true",)


def open_projects(projects: list[dict]) -> list[Violation]:
    violations = []
    for project in projects:
        spec = project["spec"]
        repos = spec.get("sourceRepos") or []
        namespaces = [destination.get("namespace", "*") for destination in spec.get("destinations") or []]
        cluster = spec.get("clusterResourceWhitelist") or []
        wild = any(set("*?![") & set(value) for value in repos + namespaces)
        if wild or len(repos) != 1 or len(namespaces) != 1:
            violations.append(Violation(project["metadata"]["name"], "accepts more than one repository and one namespace"))
        elif any(item["kind"] != "Namespace" or item.get("name") != namespaces[0] for item in cluster):
            violations.append(Violation(project["metadata"]["name"], "accepts cluster-scoped resources besides its own Namespace"))
    return violations


def unrestricted_apps(items: list[dict], platform_repo: str) -> list[Violation]:
    """What comes from the repository of an app and is not in the AppProject with the name of the app."""
    violations = []
    for item in items:
        template = item["spec"]["template"] if item["kind"] == "ApplicationSet" else item
        foreign = any("chart" not in source and source["repoURL"] != platform_repo for source in sources(template))
        if foreign and template["spec"]["project"] != template["metadata"]["name"]:
            violations.append(Violation(item["metadata"]["name"], f"is in the AppProject {template['spec']['project']}, not in its own"))
    return violations


def unreserved(names: set[str], reserved: list[str]) -> list[Violation]:
    return [Violation(name, "is a name of the platform that an app could take") for name in sorted(names - set(reserved))]


class IsolationTest(RuleTest):
    def test_d4_each_app_in_its_own_project(self):
        manifests = helm_apps()
        projects = [manifest for manifest in manifests if manifest["kind"] == "AppProject"]
        items = [manifest for manifest in manifests if manifest["kind"] in ("Application", "ApplicationSet")]
        repo = yaml.safe_load(read("kubernetes/apps/values.yaml"))["repoURL"]
        self.check(
            "D4",
            projects,
            open_projects(projects) + unrestricted_apps(items, repo),
            "give the app an AppProject with its repository and its namespace (kubernetes/apps/templates/appprojects.yaml)",
        )

    def test_d4_bad_cases(self):
        def project(name, repos, namespaces, cluster=()):
            spec = {"sourceRepos": repos, "destinations": [{"namespace": item} for item in namespaces], "clusterResourceWhitelist": list(cluster)}
            return {"metadata": {"name": name}, "spec": spec}

        own = {"group": "", "kind": "Namespace", "name": "ok"}
        self.assertBreaks(
            open_projects(
                [
                    project("ok", ["r"], ["ok"], [own]),
                    project("any-repo", ["https://github.com/org/*"], ["a"]),
                    project("two", ["r"], ["a", "b"]),
                    project("denied", ["r"], ["!argocd"]),
                    project("every-namespace", ["r"], ["a"], [{"group": "", "kind": "Namespace"}]),
                    project("cluster", ["r"], ["a"], [{"group": "*", "kind": "*"}]),
                ]
            ),
            "any-repo",
            "two",
            "denied",
            "every-namespace",
            "cluster",
        )

        def app(name, project, repo):
            return {"kind": "Application", "metadata": {"name": name}, "spec": {"project": project, "source": {"repoURL": repo}}}

        items = [app("ok", "ok", "theirs"), app("ours", "default", "ours"), app("loose", "default", "theirs")]
        self.assertBreaks(unrestricted_apps(items, "ours"), "loose")

    def test_d5_the_names_of_the_platform_are_reserved(self):
        repo = yaml.safe_load(read("kubernetes/apps/values.yaml"))["repoURL"]
        platform = [item for item in applications(*EVERYTHING) if all("chart" in source or source["repoURL"] == repo for source in sources(item))]
        names = {item["metadata"]["name"] for item in platform} | {item["spec"]["destination"]["namespace"] for item in platform}
        reserved = yaml.safe_load(read("kubernetes/apps/reserved-names.yaml"))
        self.check(
            "D5",
            platform,
            unreserved(names | SYSTEM_NAMESPACES | OUTSIDE_THE_CHART, reserved),
            "add the name to kubernetes/apps/reserved-names.yaml, so that the chart refuses an app with it",
        )

    def test_d5_the_chart_refuses_an_app_with_such_a_name(self):
        with tempfile.TemporaryDirectory() as directory:
            chart = pathlib.Path(shutil.copytree(ROOT / "kubernetes/apps", pathlib.Path(directory) / "apps"))
            shutil.copy(chart / "catalog/grocery-ops.yaml", chart / "catalog/nextcloud.yaml")
            result = subprocess.run(["helm", "template", "apps", str(chart)], capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('the name "nextcloud" belongs to the platform', result.stderr)

    def test_d5_bad_case(self):
        self.assertBreaks(unreserved({"grafana", "new"}, ["grafana", "old"]), "new")
