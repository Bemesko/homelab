"""Rule about the volumes with a size that cannot be exceeded, on the rendered manifests: C19 (docs/adr/039)."""

import yaml
from arch import Deployed, RuleTest, Violation, deployed, read

DISKS = "ansible/roles/fixed_disks/defaults/main.yaml"


def disk_claims(items: list[Deployed], storage_class: str) -> dict[str, str]:
    """{namespace/claim: size} of what asks for a fixed disk."""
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
        for claim, wanted in claims.items():
            if wanted.get("storageClassName") == storage_class:
                found[f"{namespace}/{claim}"] = wanted["resources"]["requests"]["storage"]
    return found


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
