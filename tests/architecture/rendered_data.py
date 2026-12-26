"""Rules about data, on the rendered manifests: D17 (Argo CD never deletes a database or a volume)."""

from arch import RuleTest, Violation, rendered, split_rendered

SYNC_OPTIONS = "argocd.argoproj.io/sync-options"
DATA_KINDS = {"PersistentVolumeClaim", "Cluster"}
# Ansible applies this chart, not Argo CD, and the restored database is there to be thrown away.
NOT_ARGOCD = "restore/"


def option(manifest: dict, name: str) -> str | None:
    """Value of a sync option as Argo CD reads it: when the option repeats, the first one counts."""
    annotation = (manifest["metadata"].get("annotations") or {}).get(SYNC_OPTIONS, "")
    for item in annotation.split(","):
        key, _, value = item.strip().partition("=")
        if key == name:
            return value
    return None


def holds_data(source: str, manifest: dict) -> bool:
    if source.startswith(NOT_ARGOCD):
        return False
    if manifest["kind"] == "StatefulSet":
        return bool(manifest["spec"].get("volumeClaimTemplates"))
    return manifest["kind"] in DATA_KINDS


def deletable_data(manifests: list[tuple[str, dict]]) -> list[Violation]:
    violations = set()
    for source, manifest in manifests:
        if not holds_data(source, manifest):
            continue
        metadata = manifest["metadata"]
        subject = "/".join(filter(None, [manifest["kind"], metadata.get("namespace"), metadata["name"]]))
        if manifest["kind"] == "StatefulSet":
            # Argo CD does not track the claims of a StatefulSet. Kubernetes keeps them, unless this policy says otherwise.
            policy = manifest["spec"].get("persistentVolumeClaimRetentionPolicy") or {}
            if "Delete" in policy.values():
                violations.add(Violation(subject, "deletes its volumes (persistentVolumeClaimRetentionPolicy)"))
            continue
        missing = [f"{name}=false" for name in ("Prune", "Delete") if option(manifest, name) != "false"]
        if missing:
            violations.add(Violation(subject, f"has no {' and no '.join(missing)} in {SYNC_OPTIONS}"))
    return sorted(violations)


class DeletableDataTest(RuleTest):
    def test_d17_argocd_never_deletes_data(self):
        self.check(
            "D17",
            [manifest for source, manifest in rendered() if holds_data(source, manifest)],
            deletable_data(rendered()),
            f"annotate it with `{SYNC_OPTIONS}: Prune=false,Delete=false`, next to the options it already has. "
            "Prune=false holds during a sync (a renamed or removed manifest), Delete=false when the whole Application "
            "goes; helm.sh/resource-policy only covers the second. To remove the data for good, delete it by hand",
        )

    def test_d17_bad_cases(self):
        def claim(name, options=None, kind="PersistentVolumeClaim"):
            return "", {"kind": kind, "metadata": {"name": name, "annotations": options and {SYNC_OPTIONS: options}}}

        def stateful(name, policy):
            spec = {"volumeClaimTemplates": [{}], "persistentVolumeClaimRetentionPolicy": policy}
            return "", {"kind": "StatefulSet", "metadata": {"name": name}, "spec": spec}

        cases = [
            claim("ok", "SkipDryRunOnMissingResource=true, Prune=false,Delete=false"),
            claim("bare"),
            claim("only-prune", "Prune=false"),
            claim("only-delete", "Delete=false"),
            claim("first-counts", "Prune=true,Prune=false,Delete=false"),
            claim("database", "SkipDryRunOnMissingResource=true", kind="Cluster"),
            claim("not-data", kind="ConfigMap"),
            stateful("keeps", {"whenDeleted": "Retain", "whenScaled": "Retain"}),
            stateful("drops", {"whenDeleted": "Delete", "whenScaled": "Retain"}),
            ("restore/templates/cluster.yaml", claim("restored", kind="Cluster")[1]),
        ]
        self.assertBreaks(
            deletable_data(cases),
            "PersistentVolumeClaim/bare",
            "PersistentVolumeClaim/only-prune",
            "PersistentVolumeClaim/only-delete",
            "PersistentVolumeClaim/first-counts",
            "Cluster/database",
            "StatefulSet/drops",
        )

    def test_split_rendered_keeps_the_source(self):
        text = "---\n# Source: a/b.yaml\nkind: A\n---\nkind: B\n---\n# only a comment\n"
        self.assertEqual(split_rendered(text), [("a/b.yaml", {"kind": "A"}), ("", {"kind": "B"})])
