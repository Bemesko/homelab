"""Rules about the images of the final manifests (docs/adr/021): B2 (digests) and B7 (what the CI never installs)."""

import json
import re
import subprocess

import yaml
from arch import ROOT, RuleTest, Violation, read, rendered
from test_versions import merges_alone

IMAGE_KEYS = {"image", "imageName", "reference"}
# A full reference with a tag inside any other field: an environment variable or an argument of an operator.
REFERENCE = re.compile(r"(?<![\w/.:-])((?:[a-z0-9.-]+\.[a-z]{2,}/)?[a-z0-9._-]+(?:/[a-z0-9._-]+)+:v?\d[\w.-]*)(@sha256:[0-9a-f]{64})?")
# The e2e turns the tailnet and the NAS off (.github/workflows/e2e.yaml, ansible/inventory/ci.yaml).
CI_SETTINGS = ["tailscaleOperator.enabled=false", "nasStorage.enabled=false"]


def images(node, key: str = ""):
    """Every image reference of a manifest."""
    if isinstance(node, dict):
        for name, value in node.items():
            yield from images(value, name)
    elif isinstance(node, list):
        for value in node:
            yield from images(value, key)
    elif isinstance(node, str) and node:
        if key in IMAGE_KEYS:
            yield node
        elif "://" not in node:
            yield from (tag + digest for tag, digest in REFERENCE.findall(node))


def repository(image: str) -> str:
    return re.sub(r":[^/:]+$", "", image.split("@")[0])


def without_digest(manifests: list[tuple[str, dict]]) -> list[Violation]:
    return [
        Violation(image, f"has no digest ({source or manifest['kind'] + '/' + manifest['metadata']['name']})")
        for source, manifest in manifests
        for image in images(manifest)
        if "@sha256:" not in image
    ]


def installed(settings: list[str]) -> tuple[set[str], set[str]]:
    """(charts, paths of this repository) that the app-of-apps installs with these settings."""
    command = ["helm", "template", "apps", "kubernetes/apps", *(part for setting in settings for part in ("--set", setting))]
    output = subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True).stdout
    charts, paths = set(), set()
    for manifest in yaml.safe_load_all(output):
        if manifest and manifest["kind"] == "Application":
            for source in manifest["spec"].get("sources") or [manifest["spec"]["source"]]:
                charts |= {source["chart"]} if "chart" in source else set()
                paths |= {source["path"]} if str(source.get("path", "")).startswith("kubernetes/workloads/") else set()
    return charts, paths


def dependencies(charts: set[str], paths: set[str]) -> set[str]:
    """The charts, and the repositories of the images that they and the paths bring."""
    names = {repository(image) for source, manifest in rendered() if source.split("/")[0] in charts for image in images(manifest)}
    for path in paths:
        output = subprocess.run(["scripts/kustomize-build.sh", path], cwd=ROOT, check=True, capture_output=True, text=True).stdout
        names |= {repository(image) for manifest in yaml.safe_load_all(output) if manifest for image in images(manifest)}
    return charts | names


class RenderedVersionsTest(RuleTest):
    def test_b2_images_by_digest(self):
        manifests = rendered()
        self.check(
            "B2",
            [image for _, manifest in manifests for image in images(manifest)],
            without_digest(manifests),
            "pin the digest next to the tag, in kubernetes/values/<release>.yaml if the image comes from a chart. If the chart "
            "and the image move together, add it to COUPLED in scripts/check-chart-images.py (docs/adr/021)",
        )

    def test_b2_bad_cases(self):
        digest = "@sha256:" + "a" * 64
        manifest = {
            "kind": "Deployment",
            "metadata": {"name": "x", "labels": {"version": "a/b"}},
            "spec": [
                {"image": f"good/image:v1{digest}"},
                {"image": "short"},
                {"imageName": "ghcr.io/x/postgres:18"},
                {"env": [{"value": "x/proxy:v1.2"}, {"value": f"x/ok:v1{digest}"}], "args": ["--solver-image=quay.io/x/solver:v1"]},
                {"url": "http://x.example/a/b:80"},
            ],
        }
        self.assertBreaks(without_digest([("", manifest)]), "short", "ghcr.io/x/postgres:18", "x/proxy:v1.2", "quay.io/x/solver:v1")

    def test_b7_what_the_ci_never_installs(self):
        charts, paths = installed([])
        ci_charts, ci_paths = installed(CI_SETTINGS)
        untested = dependencies(charts, paths) - dependencies(ci_charts, ci_paths)
        self.check(
            "B7",
            untested,
            merges_alone(dict.fromkeys(sorted(untested), "the e2e never installs it"), json.loads(read("renovate.json"))),
            "add `automerge: false` for it to renovate.json: ArgoCD deploys what is merged (docs/adr/021)",
        )
