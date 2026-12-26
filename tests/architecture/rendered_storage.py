"""Rules about storage and backups, on the rendered manifests: C8, D8, D9, D10, D18, E3 (the cluster side), E4 and E14."""

import pathlib

from arch import RuleTest, Violation, built, installed, rendered, tracked_files
from test_storage import nas_volumes

CLOUD_TAINT = {"key": "node.homelab/location", "value": "cloud", "effect": "NoSchedule"}
NAS_DEPENDENCY = "homelab/nas-dependency"
# HTTP readiness endpoints that answer for the disk, by container. RustFS counts its drives towards the read quorum.
STORAGE_ENDPOINTS = {"rustfs": "/health/ready"}


def pod_template(manifest: dict) -> dict | None:
    spec = manifest.get("spec") or {}
    if manifest["kind"] == "CronJob":
        return spec["jobTemplate"]["spec"]["template"]
    return spec.get("template") if manifest["kind"] in ("Deployment", "StatefulSet", "DaemonSet", "Job") else None


def subject(manifest: dict) -> str:
    return f"{manifest['kind']}/{manifest['metadata']['name']}"


def claims(manifest: dict) -> dict[str, tuple[str, bool]]:
    """{volume: (claim, read-only)} of the pods of a workload."""
    found = {}
    for volume in pod_template(manifest)["spec"].get("volumes") or []:
        if claim := volume.get("persistentVolumeClaim"):
            found[volume["name"]] = (claim["claimName"], claim.get("readOnly", False))
    for template in manifest["spec"].get("volumeClaimTemplates") or []:
        found[template["metadata"]["name"]] = (template["metadata"]["name"], False)
    return found


def storage_used(manifest: dict, nas: set[str]) -> set[str]:
    """Where the volumes of a workload live: "nas", "local-path" (every other claim: it is the default class), or both."""
    return {"nas" if claim in nas else "local-path" for claim, _ in claims(manifest).values()}


def tolerates(toleration: dict, taint: dict) -> bool:
    """As Kubernetes decides it: an empty key (with Exists) or an empty effect matches any, and the operator defaults to Equal."""
    if toleration.get("effect") not in (None, "", taint["effect"]):
        return False
    if toleration.get("operator", "Equal") == "Exists":
        return toleration.get("key") in (None, "", taint["key"])
    return toleration.get("key") == taint["key"] and toleration.get("value", "") == taint["value"]


def stuck_in_the_cloud(workloads: list[dict], nas: set[str]) -> list[Violation]:
    """C8: workloads that may land on a cloud node and need a volume that does not exist there."""
    return [
        Violation(subject(manifest), f"tolerates the cloud taint and has a volume in {' and '.join(sorted(used))}")
        for manifest in workloads
        if (used := storage_used(manifest, nas))
        and any(tolerates(toleration, CLOUD_TAINT) for toleration in pod_template(manifest)["spec"].get("tolerations") or [])
    ]


def shared_writes(workloads: list[dict]) -> list[Violation]:
    violations = []
    for manifest in workloads:
        if manifest["kind"] != "Deployment":
            continue
        containers = pod_template(manifest)["spec"]["containers"]
        mounted = {mount["name"] for container in containers for mount in container.get("volumeMounts") or [] if not mount.get("readOnly")}
        written = [claim for volume, (claim, read_only) in claims(manifest).items() if volume in mounted and not read_only]
        if not written:
            continue
        spec, where = manifest["spec"], f"and writes to {', '.join(sorted(written))}"
        if spec.get("replicas", 1) > 1:
            violations.append(Violation(subject(manifest), f"has {spec['replicas']} replicas {where}"))
        if (strategy := (spec.get("strategy") or {}).get("type", "RollingUpdate")) != "Recreate":
            violations.append(Violation(subject(manifest), f"uses {strategy} {where}"))
    return violations


def undeclared_nas(workloads: list[dict], nas: set[str]) -> list[Violation]:
    violations = []
    for manifest in workloads:
        if manifest["kind"] not in ("Deployment", "StatefulSet", "DaemonSet") or "nas" not in storage_used(manifest, nas):
            continue
        template, name = pod_template(manifest), subject(manifest)
        volumes = {volume for volume, (claim, _) in claims(manifest).items() if claim in nas}
        ready = killed = False
        for container in template["spec"]["containers"]:
            paths = [mount["mountPath"] for mount in container.get("volumeMounts") or [] if mount["name"] in volumes]

            def reads(probe: str) -> bool:
                command = " ".join(((container.get(probe) or {}).get("exec") or {}).get("command") or [])
                return any(path in command for path in paths)

            endpoint = ((container.get("readinessProbe") or {}).get("httpGet") or {}).get("path")
            ready |= reads("readinessProbe") or (endpoint is not None and endpoint == STORAGE_ENDPOINTS.get(container["name"]))
            killed |= reads("livenessProbe") or reads("startupProbe")
        # Some charts only take annotations for the pod.
        notes = {**((template.get("metadata") or {}).get("annotations") or {}), **(manifest["metadata"].get("annotations") or {})}
        declared = notes.get(NAS_DEPENDENCY)
        if declared not in ("required", "partial"):
            violations.append(Violation(name, f"uses the NAS and does not declare `{NAS_DEPENDENCY}: required` or `partial`"))
        elif ready != (declared == "required"):
            violations.append(Violation(name, f"declares `{declared}`, but its readiness probe {'checks' if ready else 'does not check'} the NAS"))
        if killed:
            violations.append(Violation(name, "is restarted when the NAS is slow: its liveness or startup probe reads it"))
    return violations


def direct_nfs(manifests: list[dict], nas: set[str]) -> list[Violation]:
    violations = []
    for manifest in manifests:
        spec = manifest.get("spec") or {}
        if manifest["kind"] == "PersistentVolume":
            violations.append(Violation(subject(manifest), "is a volume the nas_storage role does not know"))
        elif manifest["kind"] == "PersistentVolumeClaim" and spec.get("storageClassName") == "" and spec.get("volumeName") not in nas:
            violations.append(Violation(subject(manifest), f"asks for the volume {spec.get('volumeName')}, which nas_storage_volumes does not have"))
        elif (template := pod_template(manifest)) and any("nfs" in volume for volume in template["spec"].get("volumes") or []):
            violations.append(Violation(subject(manifest), "mounts NFS directly"))
    return violations


def database_problems(manifests: list[dict]) -> dict[str, list[Violation]]:
    """{rule: violations} of the Postgres clusters, with the backups next to them."""
    problems: dict[str, list[Violation]] = {"D8": [], "D9": [], "D10": [], "D18": []}
    stores = {manifest["metadata"]["name"]: manifest["spec"] for manifest in manifests if manifest["kind"] == "ObjectStore"}
    schedules = [manifest for manifest in manifests if manifest["kind"] == "ScheduledBackup" and not manifest["spec"].get("suspend")]
    for cluster in (manifest for manifest in manifests if manifest["kind"] == "Cluster"):
        name, spec = subject(cluster), cluster["spec"]
        archivers = [plugin for plugin in spec.get("plugins") or [] if plugin.get("isWALArchiver") and plugin.get("enabled", True)]
        store = stores.get(archivers[0]["parameters"].get("barmanObjectName")) if archivers else None
        if not archivers:
            problems["D8"].append(Violation(name, "archives no WAL"))
        elif store is None:
            problems["D8"].append(Violation(name, "archives to an ObjectStore that does not exist"))
        elif (store["configuration"].get("data") or {}).get("jobs") != 1:
            problems["D18"].append(Violation(name, "uploads its base backups in parallel (no `jobs: 1` in the ObjectStore)"))
        if not any(schedule["spec"]["cluster"]["name"] == cluster["metadata"]["name"] for schedule in schedules):
            problems["D8"].append(Violation(name, "has no ScheduledBackup"))
        for field in ("storage", "walStorage"):
            if (spec.get(field) or {}).get("storageClass", "local-path") != "local-path":
                problems["D10"].append(Violation(name, f"keeps its {field} in {spec[field]['storageClass']}"))
    taken: dict[str, str] = {}
    for schedule in schedules:
        time = " ".join(schedule["spec"]["schedule"].split())
        if time in taken:
            problems["D9"].append(Violation(subject(schedule), f"runs at the same time as {taken[time]} ({time})"))
        taken[time] = subject(schedule)
    return problems


def cluster_databases() -> list[dict]:
    """What the cluster runs: the databases of this repository with the NAS on, and the ones of the catalog."""
    _, paths = installed([])
    catalog = {pathlib.Path(path).stem for path in tracked_files() if pathlib.PurePath(path).match("kubernetes/apps/catalog/*.yaml")}
    platform = [
        manifest
        for source, manifest in rendered()
        if source == "app/templates/database.yaml" and manifest["metadata"]["name"].split("-postgres")[0] in catalog
    ]
    return [manifest for path in sorted(paths) for manifest in built(path)] + platform


def workloads() -> list[dict]:
    return [manifest for _, manifest in rendered() if pod_template(manifest)]


class StorageTest(RuleTest):
    def test_c8_cloud_workloads(self):
        nas = set(nas_volumes())
        self.check(
            "C8",
            [manifest for manifest in workloads() if pod_template(manifest)["spec"].get("tolerations")],
            stuck_in_the_cloud(workloads(), nas),
            "the cloud nodes reach neither the NAS nor the disk of the laptop: drop the toleration or the volume (docs/adr/029)",
        )

    def test_c8_bad_cases(self):
        def workload(name, claim, *tolerations):
            volumes = [{"name": "v", "persistentVolumeClaim": {"claimName": claim}}] if claim else []
            spec = {"template": {"spec": {"containers": [], "volumes": volumes, "tolerations": list(tolerations)}}}
            return {"kind": "Deployment", "metadata": {"name": name}, "spec": spec}

        cloud = {"key": "node.homelab/location", "operator": "Equal", "value": "cloud", "effect": "NoSchedule"}
        cases = [
            workload("stays-home", "photos"),
            workload("no-volume", None, cloud),
            workload("other-taint", "photos", {"key": "gpu", "operator": "Exists"}),
            workload("other-value", "photos", {**cloud, "value": "garage"}),
            workload("other-effect", "photos", {**cloud, "effect": "NoExecute"}),
            workload("nas", "photos", cloud),
            workload("local", "config", cloud),
            workload("default-operator", "photos", {"key": "node.homelab/location", "value": "cloud"}),
            workload("any-value", "photos", {"key": "node.homelab/location", "operator": "Exists"}),
            workload("any-taint", "photos", {"operator": "Exists"}),
        ]
        broken = ["nas", "local", "default-operator", "any-value", "any-taint"]
        self.assertBreaks(stuck_in_the_cloud(cases, {"photos"}), *(f"Deployment/{name}" for name in broken))

    def test_databases(self):
        manifests = cluster_databases()
        clusters = [manifest for manifest in manifests if manifest["kind"] == "Cluster"]
        problems = database_problems(manifests)
        fixes = {
            "D8": "add the WAL archiver, the ObjectStore and the ScheduledBackup, as in kubernetes/workloads/nextcloud/database/overlays/nas (docs/adr/014)",
            "D9": "give each backup a time of its own: together they overload the NAS (docs/post-mortem)",
            "D10": "keep Postgres on `local-path`: NFS can corrupt it (docs/adr/014)",
            "D18": "set `data.jobs: 1` in the ObjectStore: parallel uploads overload the NAS (docs/adr/014)",
        }
        for rule, fix in fixes.items():
            with self.subTest(rule):
                self.check(rule, clusters, problems[rule], fix)

    def test_databases_bad_cases(self):
        def cluster(name, store=None, **spec):
            plugins = [{"isWALArchiver": True, "parameters": {"barmanObjectName": store}}] if store else []
            return {"kind": "Cluster", "metadata": {"name": name}, "spec": {"plugins": plugins, "storage": {}, **spec}}

        def store(name, **data):
            return {"kind": "ObjectStore", "metadata": {"name": name}, "spec": {"configuration": {"data": data}}}

        def backup(name, time, **spec):
            return {"kind": "ScheduledBackup", "metadata": {"name": name}, "spec": {"cluster": {"name": name}, "schedule": time, **spec}}

        cases = [cluster("ok", "one"), store("one", jobs=1), backup("ok", "0 0 1 * * *")]
        cases += [cluster("no-archive"), backup("no-archive", "0 0  1 * * *")]
        cases += [cluster("lost-store", "gone"), backup("lost-store", "0 0 2 * * *")]
        cases += [cluster("no-schedule", "one", walStorage={"storageClass": "nfs"}), backup("no-schedule", "0 0 3 * * *", suspend=True)]
        cases += [cluster("parallel", "many", storage={"storageClass": "nfs"}), store("many"), backup("parallel", "0 0 4 * * *")]
        problems = database_problems(cases)
        self.assertBreaks(problems["D8"], "Cluster/no-archive", "Cluster/lost-store", "Cluster/no-schedule")
        self.assertBreaks(problems["D9"], "ScheduledBackup/no-archive")
        self.assertBreaks(problems["D10"], "Cluster/no-schedule", "Cluster/parallel")
        self.assertBreaks(problems["D18"], "Cluster/parallel")

    def test_e3_nas_only_through_the_role(self):
        nas = set(nas_volumes())
        self.check(
            "E3",
            [manifest for _, manifest in rendered() if manifest["kind"] == "PersistentVolumeClaim" and manifest["metadata"]["name"] in nas],
            direct_nfs([manifest for _, manifest in rendered()], nas),
            "add the volume to nas_storage_volumes (ansible/roles/nas_storage/defaults/main.yaml), which decides whether it is read-only",
        )

    def test_e3_bad_cases(self):
        def claim(name, volume, storage_class=""):
            return {"kind": "PersistentVolumeClaim", "metadata": {"name": name}, "spec": {"storageClassName": storage_class, "volumeName": volume}}

        pod = {"template": {"spec": {"containers": [], "volumes": [{"name": "x", "nfs": {"server": "nas"}}]}}}
        cases = [
            claim("known", "photos"),
            claim("local", None, "local-path"),
            claim("unknown", "other"),
            {"kind": "PersistentVolume", "metadata": {"name": "own"}, "spec": {}},
            {"kind": "Deployment", "metadata": {"name": "inline"}, "spec": pod},
        ]
        self.assertBreaks(direct_nfs(cases, {"photos"}), "PersistentVolumeClaim/unknown", "PersistentVolume/own", "Deployment/inline")

    def test_e4_nas_dependency(self):
        nas = set(nas_volumes())
        self.check(
            "E4",
            [manifest for manifest in workloads() if "nas" in storage_used(manifest, nas)],
            undeclared_nas(workloads(), nas),
            f"annotate the workload with `{NAS_DEPENDENCY}`. `required`: of no use without the NAS, and the readiness probe checks "
            "it (`stat -f <mount>`). `partial`: it still does something, and the readiness probe leaves the NAS out. Liveness "
            "never reads the NAS: a restart cannot fix it (docs/adr/025)",
        )

    def test_e4_bad_cases(self):
        stat = {"exec": {"command": ["stat", "-f", "/data"]}}
        http = {"httpGet": {"path": "/health/ready"}}

        def workload(name, declared, claim="photos", container="main", on_pod=False, **probes):
            notes = {NAS_DEPENDENCY: declared} if declared else {}
            containers = [{"name": container, "volumeMounts": [{"name": "v", "mountPath": "/data"}], **probes}]
            volumes = [{"name": "v", "persistentVolumeClaim": {"claimName": claim}}]
            template = {"metadata": {"annotations": notes if on_pod else {}}, "spec": {"containers": containers, "volumes": volumes}}
            return {"kind": "Deployment", "metadata": {"name": name, "annotations": {} if on_pod else notes}, "spec": {"template": template}}

        cases = [
            workload("required", "required", readinessProbe=stat),
            workload("partial", "partial", readinessProbe=http),
            workload("local", None, claim="config"),
            workload("rustfs", "required", container="rustfs", on_pod=True, readinessProbe=http),
            workload("silent", None, readinessProbe=stat),
            workload("typo", "optional", readinessProbe=stat),
            workload("not-checked", "required", readinessProbe=http),
            workload("checked", "partial", readinessProbe=stat),
            workload("killed", "partial", livenessProbe=stat),
        ]
        broken = ["silent", "typo", "not-checked", "checked", "killed"]
        self.assertBreaks(undeclared_nas(cases, {"photos"}), *(f"Deployment/{name}" for name in broken))

    def test_e14_one_writer(self):
        self.check(
            "E14",
            [manifest for manifest in workloads() if claims(manifest)],
            shared_writes(workloads()),
            "one replica and `strategy: {type: Recreate}`: with RollingUpdate the new pod writes to the volume while the old one still does",
        )

    def test_e14_bad_cases(self):
        def workload(name, kind="Deployment", read_only=False, **spec):
            volumes = [{"name": "v", "persistentVolumeClaim": {"claimName": "c"}}]
            containers = [{"volumeMounts": [{"name": "v", "mountPath": "/data", "readOnly": read_only}]}]
            return {"kind": kind, "metadata": {"name": name}, "spec": {"template": {"spec": {"containers": containers, "volumes": volumes}}, **spec}}

        recreate = {"type": "Recreate"}
        cases = [
            workload("ok", strategy=recreate, replicas=1),
            workload("reader", read_only=True, replicas=2),
            workload("ordered", kind="StatefulSet"),
            workload("default"),
            workload("two", strategy=recreate, replicas=2),
        ]
        self.assertBreaks(shared_writes(cases), "Deployment/default", "Deployment/two")
