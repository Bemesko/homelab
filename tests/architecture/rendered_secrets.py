"""Rules about Reloader (docs/adr/032): E8 (who asks for a restart) and E9 (never for everyone)."""

import yaml
from arch import Deployed, RuleTest, Violation, annotations, applications, deployed, mappings, pod_template, read, tracked_files, values_objects

RELOAD = "secret.reloader.stakater.com/reload"
AUTO = "reloader.stakater.com/auto"


def sops_secrets() -> set[str]:
    return {yaml.safe_load(read(path))["metadata"]["name"] for path in tracked_files() if path.startswith("kubernetes/") and path.endswith(".sops.yaml")}


def secrets_read(node) -> set[str]:
    """The Secrets that the pods read when they start: environment variables and volumes."""
    found = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("secretKeyRef", "secretRef", "secret") and isinstance(value, dict):
                found |= {value.get("name"), value.get("secretName")} - {None}
            found |= secrets_read(value)
    elif isinstance(node, list):
        for value in node:
            found |= secrets_read(value)
    return found


def names(node) -> set[str]:
    """Every string of the settings of a chart."""
    if isinstance(node, dict):
        return set().union(*map(names, node.values()))
    if isinstance(node, list):
        return set().union(*map(names, node))
    return {node} if isinstance(node, str) else set()


def listed(notes: dict) -> set[str]:
    return {name.strip() for name in notes.get(RELOAD, "").split(",")}


def stale_secrets(items: list[Deployed], values: dict[str, tuple[str, dict]], secrets: set[str], watched: set[str]) -> list[Violation]:
    """`values`: {Application: (namespace, the settings it adds to its chart)}."""
    readers = []
    for item in items:
        # A Job or a CronJob reads the Secret on every run.
        if item.manifest["kind"] in ("Deployment", "StatefulSet", "DaemonSet"):
            readers.append((item.subject, item.namespace, secrets_read(pod_template(item.manifest)) & secrets, listed(annotations(item.manifest))))
    for name, (namespace, settings) in values.items():
        reloaded = set().union(*(listed(block) for block in mappings(settings)))
        readers.append((name, namespace, names(settings) & secrets, reloaded))
    violations = []
    for name, namespace, read_at_start, reloaded in readers:
        if missing := read_at_start - reloaded:
            violations.append(Violation(name, f"reads {', '.join(sorted(missing))} and is not restarted when it changes"))
        elif read_at_start and namespace not in watched:
            violations.append(Violation(name, f"asks for a restart in {namespace}, a namespace Reloader does not watch"))
    return violations


def reload_everything(items: list[Deployed], values: dict[str, dict]) -> list[Violation]:
    violations = [Violation(item.subject, f"has {AUTO}: it restarts for any change") for item in items if AUTO in annotations(item.manifest)]
    violations += [Violation(name, f"has {AUTO}: it restarts for any change") for name, settings in values.items() if any(AUTO in block for block in mappings(settings))]
    for item in items:
        if item.namespace != "reloader":
            continue
        if item.manifest["kind"] == "ClusterRole":
            violations.append(Violation(item.subject, "lets Reloader read the Secrets of every namespace"))
        containers = (pod_template(item.manifest) or {"spec": {"containers": []}})["spec"]["containers"]
        if any("--auto-reload-all=true" in (container.get("args") or []) for container in containers):
            violations.append(Violation(item.subject, "restarts everything for any change"))
    own = values.get("Application/reloader", {}).get("reloader", {})
    violations += [Violation("Application/reloader", f"sets {key}") for key in own if key != "namespaces"]
    return violations


class ReloaderTest(RuleTest):
    def test_e8_restart_on_change(self):
        namespaces = {f"Application/{item['metadata']['name']}": item["spec"]["destination"]["namespace"] for item in applications()}
        settings = values_objects()
        values = {name: (namespaces[name], block) for name, block in settings.items()}
        watched = set(settings["Application/reloader"]["reloader"]["namespaces"])
        self.check(
            "E8",
            sops_secrets(),
            stale_secrets(deployed(), values, sops_secrets(), watched),
            f"list the Secret in the annotation `{RELOAD}` of the workload, and its namespace in "
            "kubernetes/apps/templates/reloader.yaml: otherwise the pod keeps the old value, in silence (docs/adr/032)",
        )

    def test_e8_bad_cases(self):
        def item(name, *env, kind="Deployment", reload=None, namespace="watched"):
            container = {"env": [{"valueFrom": {"secretKeyRef": {"name": secret}}} for secret in env]}
            notes = {RELOAD: reload} if reload else {}
            template = {"spec": {"containers": [container], "volumes": [{"secret": {"secretName": "generated"}}]}}
            return Deployed(namespace, {"kind": kind, "metadata": {"name": name, "annotations": notes}, "spec": {"template": template}})

        items = [
            item("ok", "a", "b", reload="a, b"),
            item("job", "a", kind="Job"),
            item("none", "a"),
            item("half", "a", "b", reload="a"),
            item("unwatched", "a", reload="a", namespace="other"),
        ]
        values = {
            "Application/ok": ("watched", {"annotations": {RELOAD: "a"}, "envFromSecret": "a"}),
            "Application/none": ("watched", {"envFromSecrets": [{"name": "b"}]}),
        }
        broken = ["Deployment/watched/none", "Deployment/watched/half", "Deployment/other/unwatched", "Application/none"]
        self.assertBreaks(stale_secrets(items, values, {"a", "b"}, {"watched"}), *broken)

    def test_e9_never_for_everyone(self):
        self.check(
            "E9",
            [item for item in deployed() if item.namespace == "reloader"],
            reload_everything(deployed(), values_objects()),
            "each workload names the Secrets it wants, and Reloader reads only the namespaces in its list (docs/adr/032)",
        )

    def test_e9_bad_cases(self):
        role = Deployed("reloader", {"kind": "ClusterRole", "metadata": {"name": "all"}})
        pod = {"template": {"spec": {"containers": [{"args": ["--auto-reload-all=true"]}]}}}
        every = Deployed("reloader", {"kind": "Deployment", "metadata": {"name": "reloader"}, "spec": pod})
        auto = Deployed("x", {"kind": "Deployment", "metadata": {"name": "auto", "annotations": {AUTO: "true"}}, "spec": {"template": {}}})
        values = {"Application/reloader": {"reloader": {"namespaces": [], "watchGlobally": True}}}
        broken = ["ClusterRole/reloader/all", "Deployment/reloader/reloader", "Deployment/x/auto", "Application/reloader"]
        self.assertBreaks(reload_everything([role, every, auto], values), *broken)
