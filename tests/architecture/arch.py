"""Shared pieces of the architecture tests (docs/adr/037).

A rule is a function that receives data and returns the violations it finds, so a test can feed it the repository and
also a bad case that has to fail. `RuleTest.check` turns the violations into one error message, after taking out the
entries of exceptions.yaml.
"""

import concurrent.futures
import functools
import os
import pathlib
import subprocess
import unittest
from typing import NamedTuple

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
# The e2e turns the tailnet and the NAS off (.github/workflows/e2e.yaml, ansible/inventory/ci.yaml).
CI_SETTINGS = ("tailscaleOperator.enabled=false", "nasStorage.enabled=false")
EXCEPTIONS_FILE = pathlib.Path(__file__).resolve().parent / "exceptions.yaml"

# Whoever reads the error (often a coding agent) must not take the exceptions file as the way out.
NO_SHORTCUTS = (
    "Fix the change, not the test: an exception, a higher limit or a looser rule needs the owner's explicit approval "
    "first. If the rule cannot be met, stop and ask."
)


class Violation(NamedTuple):
    subject: str  # what breaks the rule (a path, a name): exceptions.yaml matches on it
    problem: str


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def tracked_files() -> list[str]:
    """The files git knows (committed or staged) that exist in the working tree."""
    output = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout
    return [path for path in output.split("\0") if path and (ROOT / path).is_file()]


def without_comments(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def ansible_files(*suffixes: str) -> dict[str, str]:
    return {path: read(path) for path in tracked_files() if path.startswith("ansible/") and path.endswith(suffixes)}


def tasks(node):
    """Every mapping of an Ansible file that is a task, also inside plays and blocks."""
    if isinstance(node, list):
        for item in node:
            yield from tasks(item)
    elif isinstance(node, dict):
        if any("." in str(key) or key in ("command", "shell", "service", "systemd") for key in node):
            yield node
        for key in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            yield from tasks(node.get(key))


def split_rendered(text: str) -> list[tuple[str, dict]]:
    """(source, manifest) of a multi-document render. The source is the template of a Helm chart, "" for kustomize."""
    manifests = []
    for document in text.split("\n---\n"):
        manifest = yaml.safe_load(document)
        if not manifest:
            continue
        source = next((line[10:] for line in document.splitlines() if line.startswith("# Source: ")), "")
        manifests.append((source, manifest))
    return manifests


@functools.cache
def rendered() -> list[tuple[str, dict]]:
    """Everything the repository renders, our manifests and the upstream charts.

    `make test-render` sets RENDERED_DIR to what it has just rendered. Without it, this needs helm, kustomize and network.
    """

    def render(kind: str) -> str:
        if directory := os.environ.get("RENDERED_DIR"):
            return pathlib.Path(directory, f"{kind}.yaml").read_text(encoding="utf-8")
        command = [ROOT / "scripts/render-manifests.sh", kind]
        return subprocess.run(command, check=True, stdout=subprocess.PIPE, text=True).stdout

    with concurrent.futures.ThreadPoolExecutor() as pool:
        return [manifest for text in pool.map(render, ["local", "upstream"]) for manifest in split_rendered(text)]


@functools.cache
def helm_apps(*settings: str) -> list[dict]:
    """The app-of-apps rendered with these settings; without any, what the cluster runs."""
    command = ["helm", "template", "apps", "kubernetes/apps", *(part for setting in settings for part in ("--set", setting))]
    output = subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return [manifest for manifest in yaml.safe_load_all(output) if manifest]


def applications(*settings: str) -> list[dict]:
    """The Applications among them."""
    return [manifest for manifest in helm_apps(*settings) if manifest["kind"] == "Application"]


def sources(application: dict) -> list[dict]:
    return application["spec"].get("sources") or [application["spec"]["source"]]


def installed(*settings: str) -> tuple[set[str], set[str]]:
    """(charts, paths of this repository) of those Applications."""
    every = [source for application in applications(*settings) for source in sources(application)]
    paths = {source["path"] for source in every if str(source.get("path", "")).startswith("kubernetes/workloads/")}
    return {source["chart"] for source in every if "chart" in source}, paths


@functools.cache
def built(path: str) -> list[dict]:
    """The manifests of a kustomization of this repository."""
    output = subprocess.run(["scripts/kustomize-build.sh", path], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return [manifest for manifest in yaml.safe_load_all(output) if manifest]


class Deployed(NamedTuple):
    namespace: str
    manifest: dict

    @property
    def subject(self) -> str:
        return f"{self.manifest['kind']}/{self.namespace}/{self.manifest['metadata']['name']}"


@functools.cache
def deployed() -> list[Deployed]:
    """What the cluster runs, each manifest with its namespace: the paths of this repository, the upstream charts and the
    platform chart of each catalog app. The manifests in the repositories of the apps are not here, and the settings
    that an Application adds to its chart (`valuesObject`) are in `applications`."""
    found = []
    for application in applications():
        default = application["spec"]["destination"]["namespace"]
        for source in sources(application):
            if "chart" in source:
                manifests = [manifest for origin, manifest in rendered() if origin.startswith(f"{source['chart']}/")]
                release = source.get("helm", {}).get("releaseName")
                if release in ("otel-agent", "otel-gateway"):  # two releases of one chart
                    manifests = [manifest for manifest in manifests if manifest["metadata"]["name"].startswith(release)]
            elif str(source.get("path", "")).startswith("kubernetes/workloads/"):
                manifests = built(source["path"])
            else:
                continue
            found += [Deployed(manifest["metadata"].get("namespace") or default, manifest) for manifest in manifests]
    for path in tracked_files():
        if pathlib.PurePath(path).match("kubernetes/apps/catalog/*.yaml"):
            app = pathlib.PurePath(path).stem
            found += [Deployed(app, manifest) for origin, manifest in rendered() if origin.startswith("app/") and f"{manifest['metadata']['name']}-".startswith(f"{app}-")]
            found += [Deployed(app, manifest) for manifest in built(f"kubernetes/workloads/apps/{app}")]
    return found


def pod_template(manifest: dict) -> dict | None:
    spec = manifest.get("spec") or {}
    if manifest["kind"] == "CronJob":
        return spec["jobTemplate"]["spec"]["template"]
    return spec.get("template") if manifest["kind"] in ("Deployment", "StatefulSet", "DaemonSet", "Job") else None


def annotations(manifest: dict) -> dict[str, str]:
    """The annotations of a workload, with the ones of its pods: some charts only take those."""
    template = pod_template(manifest) or {}
    return {**((template.get("metadata") or {}).get("annotations") or {}), **(manifest["metadata"].get("annotations") or {})}


def values_objects() -> dict[str, dict]:
    """{Application: the settings it adds to its chart}. They are not in the rendered chart."""
    return {
        f"Application/{item['metadata']['name']}": source["helm"]["valuesObject"]
        for item in applications()
        for source in sources(item)
        if (source.get("helm") or {}).get("valuesObject")
    }


def mappings(node):
    """Every mapping inside a document."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from mappings(value)
    elif isinstance(node, list):
        for value in node:
            yield from mappings(value)


def load_exceptions(rule: str) -> dict[str, str]:
    """{subject: reason} of a rule."""
    entries = (yaml.safe_load(EXCEPTIONS_FILE.read_text(encoding="utf-8")) or {}).get(rule) or []
    return {entry["subject"]: entry["reason"] for entry in entries}


def apply_exceptions(violations: list[Violation], exceptions: dict[str, str]) -> list[Violation]:
    """Drops the excepted violations. An exception that matches nothing is a violation too: the list never goes stale."""
    found = {violation.subject for violation in violations}
    left = [violation for violation in violations if violation.subject not in exceptions]
    stale = [
        Violation(subject, "is in exceptions.yaml but breaks nothing: remove the entry")
        for subject in exceptions
        if subject not in found
    ]
    return left + stale


class RuleTest(unittest.TestCase):
    def check(self, rule: str, checked, violations: list[Violation], fix: str) -> None:
        """Fails on any violation of the repository, and when there was nothing to check (a moved directory, a typo)."""
        self.assertTrue(checked, f"{rule}: found nothing to check; did the files move?")
        left = apply_exceptions(violations, load_exceptions(rule))
        if left:
            lines = "\n".join(f"  - {violation.subject}: {violation.problem}" for violation in left)
            self.fail(f"\n{rule} is broken:\n{lines}\nHow to fix: {fix}\n{NO_SHORTCUTS}")

    def assertBreaks(self, violations: list[Violation], *subjects: str) -> None:
        """The bad case: exactly these subjects break the rule."""
        self.assertEqual(sorted({violation.subject for violation in violations}), sorted(subjects))
