"""Rules about the volumes of the NAS, on the nas_storage role: D19 and E3 (docs/adr/011)."""

import yaml
from arch import RuleTest, Violation, ansible_files, read, tasks

DEFAULTS = "ansible/roles/nas_storage/defaults/main.yaml"
# Every export of the NAS, by what the cluster may do with it. A new one has to be put on one side.
READ_ONLY_EXPORTS = {"photos"}  # the root of the SSD, with everything the owner cannot lose
WRITABLE_EXPORTS = {"backups", "data", "home_assistant", "keepass", "natsidian", "nextcloud", "obsidian"}


def nas_volumes() -> dict[str, dict]:
    return {volume["name"]: volume for volume in yaml.safe_load(read(DEFAULTS))["nas_storage_volumes"]}


def writable_photos(volumes: dict[str, dict]) -> list[Violation]:
    violations = []
    for name, volume in volumes.items():
        if volume["export"] in READ_ONLY_EXPORTS:
            if volume.get("read_only") is not True or volume["access_mode"] != "ReadOnlyMany" or volume.get("write_test"):
                violations.append(Violation(name, f"can write to the export {volume['export']}"))
        elif volume["export"] not in WRITABLE_EXPORTS:
            violations.append(Violation(name, f"uses the export {volume['export']}, which is in neither list"))
    return violations


def definitions(files: dict[str, str]) -> list[tuple[str, dict]]:
    """(file, manifest) of every persistent volume that Ansible creates."""
    found = []
    for path, text in files.items():
        if "PersistentVolume" not in text:
            continue
        for task in tasks(yaml.safe_load(text)):
            manifest = (task.get("kubernetes.core.k8s") or {}).get("definition")
            if isinstance(manifest, dict) and manifest.get("kind") == "PersistentVolume":
                found.append((path, manifest))
    return found


def not_retained(volumes: list[tuple[str, dict]]) -> list[Violation]:
    return [
        Violation(path, f"creates a volume with the policy {policy}")
        for path, manifest in volumes
        if (policy := manifest["spec"].get("persistentVolumeReclaimPolicy")) != "Retain"
    ]


class NasStorageTest(RuleTest):
    def test_d19_volumes_are_retained(self):
        volumes = definitions(ansible_files(".yaml"))
        self.check("D19", volumes, not_retained(volumes), "use `persistentVolumeReclaimPolicy: Retain`: removing a volume must never remove the files on the NAS")

    def test_d19_bad_cases(self):
        def task(spec):
            return yaml.safe_dump([{"block": [{"kubernetes.core.k8s": {"definition": {"kind": "PersistentVolume", "spec": spec}}}]}])

        files = {"ok": task({"persistentVolumeReclaimPolicy": "Retain"}), "delete": task({"persistentVolumeReclaimPolicy": "Delete"}), "none": task({})}
        self.assertBreaks(not_retained(definitions(files)), "delete", "none")

    def test_e3_photos_are_read_only(self):
        volumes = nas_volumes()
        self.check(
            "E3-exports",
            volumes,
            writable_photos(volumes),
            "the photos and the root of the SSD are always read-only. Put a new export in READ_ONLY_EXPORTS or in WRITABLE_EXPORTS",
        )

    def test_e3_bad_cases(self):
        photos = {"export": "photos", "read_only": True, "access_mode": "ReadOnlyMany"}
        volumes = {
            "ok": photos,
            "writable": {**photos, "read_only": False},
            "mode": {**photos, "access_mode": "ReadWriteOnce"},
            "data": {"export": "data", "read_only": False, "access_mode": "ReadWriteOnce"},
            "new": {"export": "music", "read_only": True, "access_mode": "ReadOnlyMany"},
        }
        self.assertBreaks(writable_photos(volumes), "writable", "mode", "new")
