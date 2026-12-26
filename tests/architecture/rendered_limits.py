"""Rule about the volumes with a size that cannot be exceeded, on the rendered manifests: C19 (docs/adr/039)."""

import yaml
from arch import Deployed, RuleTest, Violation, deployed, pod_template, read
from test_storage import nas_volumes

DISKS = "ansible/roles/fixed_disks/defaults/main.yaml"


def claims_of(items: list[Deployed]) -> dict[str, dict]:
    """{namespace/claim: what it asks for}. The databases (`Cluster`) are not here: they are data of the owner."""
    found = {}
    for namespace, manifest in items:
        spec, name = manifest.get("spec") or {}, manifest["metadata"]["name"]
        if manifest["kind"] == "PersistentVolumeClaim":
            claims = {name: spec}
        elif manifest["kind"] == "StatefulSet":
            claims = {
                f"{template['metadata']['name']}-{name}-{number}": template["spec"]
                for template in spec.get("volumeClaimTemplates") or []
                for number in range(spec.get("replicas", 1))
            }
        else:
            continue
        found |= {f"{namespace}/{claim}": wanted for claim, wanted in claims.items()}
    return found


def disk_claims(items: list[Deployed], storage_class: str) -> dict[str, str]:
    """{namespace/claim: size} of what asks for a fixed disk."""
    return {
        claim: wanted["resources"]["requests"]["storage"]
        for claim, wanted in claims_of(items).items()
        if wanted.get("storageClassName") == storage_class
    }


def limited_by_program(items: list[Deployed]) -> set[str]:
    """The claims of a Prometheus that deletes its old data by size."""
    return {
        f"{namespace}/{volume['persistentVolumeClaim']['claimName']}"
        for namespace, manifest in items
        if (template := pod_template(manifest))
        and any(str(arg).startswith("--storage.tsdb.retention.size=") for container in template["spec"]["containers"] for arg in container.get("args") or [])
        for volume in template["spec"].get("volumes") or []
        if "persistentVolumeClaim" in volume
    }


def endless_volumes(items: list[Deployed], storage_class: str, nas: set[str]) -> list[Violation]:
    limited = limited_by_program(items)
    return [
        Violation(claim, "is on the disk of the laptop and nothing limits its size: local-path does not enforce it")
        for claim, wanted in claims_of(items).items()
        if wanted.get("storageClassName") != storage_class and claim not in limited and claim.split("/")[1] not in nas
    ]


def without_disk(claims: dict[str, str], volumes: list[dict]) -> list[Violation]:
    """Nothing creates a fixed disk on demand: a claim without one, or that asks for another size, waits forever."""
    sizes = {f"{volume['namespace']}/{volume['claim']}": volume["capacity"] for volume in volumes}
    return [
        Violation(claim, f"asks for {size}, and its disk has {sizes[claim]}" if claim in sizes else "has no disk")
        for claim, size in claims.items()
        if sizes.get(claim) != size
    ]


class RenderedLimitsTest(RuleTest):
    def test_c19_claims(self):
        role = yaml.safe_load(read(DISKS))
        claims = disk_claims(deployed(), role["fixed_disks_storage_class"])
        self.check("C19-claims", claims, without_disk(claims, role["fixed_disks_volumes"]), f"add the claim to fixed_disks_volumes ({DISKS}), with the same size")

    def test_c19_volumes(self):
        storage_class = yaml.safe_load(read(DISKS))["fixed_disks_storage_class"]
        self.check(
            "C19-volumes",
            claims_of(deployed()),
            endless_volumes(deployed(), storage_class, set(nas_volumes())),
            f"logs, telemetry and backups go on a disk of a fixed size ({DISKS}, docs/runbooks/move-to-fixed-disk.md)",
        )

    def test_c19_volumes_bad_cases(self):
        def claim(name, storage_class="local-path"):
            return {"kind": "PersistentVolumeClaim", "metadata": {"name": name}, "spec": {"storageClassName": storage_class}}

        def prometheus(name, *args):
            spec = {"containers": [{"args": list(args)}], "volumes": [{"name": "v", "persistentVolumeClaim": {"claimName": name}}]}
            return {"kind": "Deployment", "metadata": {"name": name}, "spec": {"template": {"spec": spec}}}

        cases = [claim("photos", ""), claim("disk", "fixed"), claim("by-size"), claim("by-time"), claim("logs"), claim("default", None)]
        cases += [prometheus("by-size", "--storage.tsdb.retention.size=6GB"), prometheus("by-time", "--storage.tsdb.retention.time=30d")]
        cases += [{"kind": "Cluster", "metadata": {"name": "database"}, "spec": {"storage": {"size": "1Gi"}}}]
        self.assertBreaks(endless_volumes([Deployed("ns", manifest) for manifest in cases], "fixed", {"photos"}), "ns/by-time", "ns/logs", "ns/default")

    def test_c19_claims_bad_cases(self):
        def wanted(size, storage_class="fixed"):
            return {"storageClassName": storage_class, "resources": {"requests": {"storage": size}}}

        def database(name, **spec):
            return {"kind": "StatefulSet", "metadata": {"name": name}, "spec": {"volumeClaimTemplates": [{"metadata": {"name": "data"}, "spec": wanted("6Gi")}], **spec}}

        def claim(name, *args):
            return {"kind": "PersistentVolumeClaim", "metadata": {"name": name}, "spec": wanted(*args)}

        cases = [database("ok"), database("two", replicas=2), claim("bigger", "9Gi"), claim("none", "1Gi"), claim("other-class", "1Gi", "local-path")]
        items = [Deployed("ns", manifest) for manifest in cases] + [Deployed("elsewhere", database("ok"))]
        volumes = [{"namespace": "ns", "claim": name, "capacity": "6Gi"} for name in ("data-ok-0", "data-two-0", "bigger")]
        self.assertBreaks(without_disk(disk_claims(items, "fixed"), volumes), "ns/data-two-1", "ns/bigger", "ns/none", "elsewhere/data-ok-0")
