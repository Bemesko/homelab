#!/usr/bin/env python3
"""Writes the parts of the documentation that describe the code, from the code (docs/adr/037).

  scripts/generate-docs.py            rewrites the generated blocks
  scripts/generate-docs.py --check    fails if one of them is not what the code says

A block is what is between `<!-- generated:<name> -->` and `<!-- /generated -->` in the files of DOCUMENTS. Change the
source, never the block. Needs helm and kustomize, no network and no key. No version goes in: every update would make
the documents old.
"""

import argparse
import functools
import json
import pathlib
import posixpath
import re
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/architecture"))

import arch  # noqa: E402

DOCUMENTS = ("README.md", "docs/README.md", "kubernetes/apps/catalog/README.md", "pipelines/README.md")
BLOCK = re.compile(r"(<!-- generated:([a-z-]+) -->\n).*?(<!-- /generated -->)", re.DOTALL)

# The machines, by the group of the inventory that the playbooks run on.
MACHINES = {
    "control_node": "Control node<br>Raspberry Pi",
    "k3s_server": "Laptop<br>k3s server",
    "k3s_agent": "Cloud workers<br>optional",
    "nas": "NAS<br>openmediavault",
}
PLAYBOOKS = ("ansible/site.yaml", "ansible/control-node.yaml")

CATALOG_SCHEMA = "kubernetes/platform/app/values.schema.json"

# What each directory is for. When one directory of a parent is here, all of its versioned directories have to be.
LAYOUT = {
    ".claude": "skills of the Claude session on the laptop",
    ".github": "workflows and their local actions",
    "ansible": "playbooks and roles that configure the machines",
    "docs/adr": "the decisions and their reasons",
    "docs/post-mortem": "incidents and what they taught",
    "docs/runbooks": "what to do when the tools are down, and moves not finished yet",
    "hosts": "files applied by hand on the NAS",
    "infra/cloud-init": "first boot of the cloud workers",
    "infra/github": "branch rules (OpenTofu)",
    "infra/hetzner": "off-site backup box (OpenTofu)",
    "infra/oracle": "cloud worker (OpenTofu)",
    "infra/tailscale": "what the policy of the tailnet needs, applied by hand",
    "kubernetes/apps": "what ArgoCD installs (app-of-apps chart), with the chart versions and the app catalog",
    "kubernetes/bootstrap": "the first ArgoCD Application",
    "kubernetes/platform": "what an app from another repo gets: database, address, sign-in, telemetry",
    "kubernetes/values": "settings of the upstream charts",
    "kubernetes/workloads": "our own manifests (kustomize)",
    "pipelines": "CI pieces that the app repositories use by reference",
    "renovate": "update rules shared with the app repositories",
    "scripts": "generators, checks and secret tools",
    "tests": "the rules of the repository as tests, and unit tests of the scripts",
}

# The order of the topics in the index. Each ADR names its own (`- **Topic:** <topic>`), and one of each topic, the
# closest to how things work today, adds `(start here)`.
TOPICS = (
    "Cluster and GitOps",
    "Secrets and sign-in",
    "Control node, access and hosts",
    "Network and power",
    "Storage and backups",
    "Household services",
    "Observability",
    "Apps from other repos",
    "CI, versions and rules",
    "Claude Code",
    "Documentation",
)


class SourceError(Exception):
    """The code does not say what the documentation needs."""


def table(header: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    # GitHub drops what looks like an HTML tag, such as `<APP>`.
    lines = [tuple(cell.replace("|", r"\|").replace("<", "&lt;") for cell in row) for row in rows]
    return "\n".join(f"| {' | '.join(line)} |" for line in (header, ("---",) * len(header), *lines))


# --- Services and architecture ---


def hosts_of(node) -> set[str]:
    """The names on the tailnet in an Ingress, or in the Ingress settings of a chart."""
    found = set()
    for mapping in arch.mappings(node):
        for entry in mapping["hosts"] if isinstance(mapping.get("hosts"), list) else []:
            found.add(entry if isinstance(entry, str) else entry.get("host"))
        if isinstance(mapping.get("hostname"), str):
            found.add(mapping["hostname"])
    return found - {None}


def description_of(application: dict) -> str:
    """The `Description` in `spec.info`, which the UI of ArgoCD shows too."""
    return next((item["value"] for item in application["spec"].get("info", []) if item["name"] == "Description"), "")


def nas_volumes() -> dict[str, list[str]]:
    """{namespace: the exports of the NAS it mounts}."""
    volumes = yaml.safe_load(arch.read("ansible/roles/nas_storage/defaults/main.yaml"))["nas_storage_volumes"]
    found: dict[str, list[str]] = {}
    for volume in volumes:
        found.setdefault(volume["namespace"], []).append(f"`{volume['export']}`{' (read-only)' if volume['read_only'] else ''}")
    return found


def home_names() -> set[str]:
    """The names that lan-proxy answers for on the home network."""
    return set(re.findall(r"Host\(`([a-z0-9-]+)\.", arch.read("kubernetes/workloads/lan-proxy/base/routes.yaml.tmpl")))


def external(name: str, app: dict, database: bool) -> dict:
    repository = app["repoURL"].removeprefix("https://github.com/")
    return {
        "name": name,
        "description": f"App from [{repository}]({app['repoURL']})",
        "host": app.get("host", name),
        "database": database,
        "exports": [],
    }


@functools.cache
def inventory() -> tuple[list[dict], list[str]]:
    """(what a person opens, the names of the other Applications)."""
    applications = arch.applications()
    manifests = {
        application["metadata"]["name"]: [
            manifest
            for source in arch.sources(application)
            if str(source.get("path", "")).startswith("kubernetes/workloads/")
            for manifest in arch.built(source["path"])
        ]
        for application in applications
    }
    with_database = {
        application["spec"]["destination"]["namespace"]
        for application in applications
        if any(manifest["kind"] == "Cluster" for manifest in manifests[application["metadata"]["name"]])
    }
    declared = yaml.safe_load(arch.read("kubernetes/apps/values.yaml"))["apps"] or {}
    # An app under `apps` brings its own Postgres, in its own repository.
    services = [external(name, app, True) for name, app in declared.items()]
    for path in arch.tracked_files():
        if pathlib.PurePath(path).match("kubernetes/apps/catalog/*.yaml"):
            app = yaml.safe_load(arch.read(path))
            services.append(external(pathlib.PurePath(path).stem, app, "database" in app))

    exports, platform = nas_volumes(), []
    for application in applications:
        name, namespace = application["metadata"]["name"], application["spec"]["destination"]["namespace"]
        if name in declared:
            continue
        settings = [(source.get("helm") or {}).get("valuesObject") for source in arch.sources(application)]
        ingresses = [manifest["spec"] for manifest in manifests[name] if manifest["kind"] == "Ingress"]
        hosts = hosts_of(settings) | hosts_of(ingresses)
        if not hosts:
            platform.append(name)
            continue
        if not description_of(application):
            raise SourceError(f"Application {name}: add `spec.info` with a `Description` to its template in kubernetes/apps/templates")
        services += [
            {
                "name": name,
                "description": description_of(application),
                "host": host,
                "database": namespace in with_database,
                "exports": exports.get(namespace, []),
            }
            for host in sorted(hosts)
        ]
    # `immich-database` and `argocd-sso` are parts of a service, not of the platform.
    parts = tuple(f"{service['name']}-" for service in services)
    return sorted(services, key=lambda service: service["name"]), sorted(name for name in platform if not name.startswith(parts))


def services_table() -> str:
    services, _ = inventory()
    at_home = home_names()
    rows = []
    for service in services:
        data = [f"NAS: {', '.join(service['exports'])}"] if service["exports"] else []
        data += ["Postgres"] if service["database"] else []
        address = f"`{service['host']}`{', also at home' if service['host'] in at_home else ''}"
        rows.append((service["name"], service["description"], address, "; ".join(data) or "—"))
    return table(("Service", "What it is", "Name on the tailnet", "Data on the NAS and in Postgres"), rows)


def machines() -> list[str]:
    """The groups the playbooks run on, in order."""
    groups: list[str] = []
    for path in PLAYBOOKS:
        for play in yaml.safe_load(arch.read(path)):
            groups += [group for group in play["hosts"].split(":") if group not in groups]
    if unknown := set(groups) - MACHINES.keys():
        raise SourceError(f"{', '.join(sorted(unknown))}: name the machine in MACHINES of scripts/generate-docs.py")
    return groups


def architecture() -> str:
    services, platform = inventory()
    at_home = home_names()
    groups = machines()
    lines = ["```mermaid", "flowchart LR"]
    lines += ['  git["This repository"]', '  people(["Devices on the tailnet"])', '  home(["Devices at home"])']
    lines += [f'  {group}["{MACHINES[group]}"]' for group in groups if group not in ("k3s_server", "nas")]
    lines.append(f'  subgraph k3s_server["{MACHINES["k3s_server"].replace("<br>", ": ")}"]')
    kinds = {
        "stored": ("Files on the NAS", [service for service in services if service["exports"]]),
        "apps": ("Apps with only a database", [s for s in services if not s["exports"] and s["database"]]),
        "tools": ("Other pages", [s for s in services if not s["exports"] and not s["database"]]),
    }
    kinds = {key: value for key, value in kinds.items() if value[1]}
    for key, (title, members) in kinds.items():
        lines.append(f'    {key}["<b>{title}</b><br>{"<br>".join(service["name"] for service in members)}"]')
    lines += [f'    platform["<b>Platform</b><br>{"<br>".join(platform)}"]', '    postgres[("Postgres")]', "  end"]
    lines.append(f'  nas[("{MACHINES["nas"]}")]')
    lines += [f"  control_node -- Ansible --> {group}" for group in groups if group != "control_node"]
    lines.append("  git -- ArgoCD --> k3s_server")
    lines += [f"  people --> {key}" for key in kinds]
    lines += [f"  home -- lan-proxy --> {key}" for key, (_, members) in kinds.items() if at_home & {member["host"] for member in members}]
    lines += [f"  {key} --> postgres" for key, (_, members) in kinds.items() if any(member["database"] for member in members)]
    lines += ["  stored -- NFS --> nas"] if "stored" in kinds else []
    lines += ["  postgres -- backups --> nas"] if any("`backups`" in exports for exports in nas_volumes().values()) else []
    return "\n".join([*lines, "```"])


# --- Commands, checks, directories, roles ---


def commands() -> str:
    targets = re.findall(r"^([a-z-]+):.*?## (.+)$", arch.read("Makefile"), re.MULTILINE)
    return table(("Command", "What it does"), [(f"`make {target}`", linked(text)) for target, text in targets])


def checks() -> str:
    names, plain = [], []
    for repository in yaml.safe_load(arch.read(".pre-commit-config.yaml"))["repos"]:
        for hook in repository["hooks"]:
            if "name" in hook:
                names.append((f"`{hook['id']}`", linked(hook["name"])))
            else:
                plain.append(f"`{hook['id']}`")
    jobs = yaml.safe_load(arch.read(".github/workflows/ci.yaml"))["jobs"]["ci-ok"]["needs"]
    return "\n\n".join(
        [
            f"A pull request needs `ci-ok`, which waits for {', '.join(f'`{job}`' for job in jobs)}. The job `lint` runs the hooks of pre-commit:",
            table(("Hook", "What it checks"), names),
            f"Hooks from other projects: {', '.join(plain)}.",
        ]
    )


def layout_problems(directories: set[str], described: dict[str, str]) -> list[str]:
    """`directories` has every versioned directory, with its parents."""
    parents = {posixpath.dirname(path) for path in described} | {""}
    # A parent whose children are described is not described itself.
    expected = {path for path in directories if posixpath.dirname(path) in parents and path not in parents}
    return [f"{path}: describe it in LAYOUT of scripts/generate-docs.py" for path in sorted(expected - described.keys())] + [
        f"{path}: is in LAYOUT of scripts/generate-docs.py but does not exist" for path in sorted(described.keys() - directories)
    ]


def layout() -> str:
    directories = {str(parent) for path in arch.tracked_files() for parent in pathlib.PurePosixPath(path).parents} - {"."}
    if problems := layout_problems(directories, LAYOUT):
        raise SourceError("\n".join(problems))
    return table(("Directory", "What is in it"), [(f"[`{path}`]({path})", text) for path, text in sorted(LAYOUT.items())])


def plays() -> str:
    parts = []
    for path in PLAYBOOKS:
        for play in yaml.safe_load(arch.read(path)):
            rows = []
            for role in play["roles"]:
                specs = yaml.safe_load(arch.read(f"ansible/roles/{role['role']}/meta/argument_specs.yaml"))
                rows.append(
                    (
                        f"[`{role['role']}`](../ansible/roles/{role['role']})",
                        linked(specs["argument_specs"]["main"]["short_description"], "adr/"),
                        f"`{role['when'].removesuffix(' | bool')}`" if "when" in role else "always",
                    )
                )
            parts.append(f"**{play['name']}** (`{path}`, on `{play['hosts']}`)")
            parts.append(table(("Role, in order", "What it does", "Runs when"), rows))
    return "\n\n".join(parts)


# --- Index of the documents ---


@functools.cache
def adr_paths() -> dict[str, str]:
    """{number: file name}."""
    paths = [pathlib.PurePosixPath(path) for path in arch.tracked_files() if path.startswith("docs/adr/")]
    return {path.name[:3]: path.name for path in paths}


def linked(text: str, base: str = "docs/adr/") -> str:
    """Turns `docs/adr/NNN` and `ADR NNN` into links."""

    def link(match: re.Match) -> str:
        number = match.group(1)
        return f"[ADR {number}]({base}{adr_paths()[number]})" if number in adr_paths() else match.group(0)

    return re.sub(r"(?:docs/adr/|ADR )(\d{3})\b", link, text)


def title(path: str) -> str:
    heading = re.search(r"^# (.+)$", arch.read(path), re.MULTILINE)
    if not heading:
        raise SourceError(f"{path}: has no title")
    return heading.group(1)


def decisions_index(documents: dict[str, str]) -> str:
    """`documents` is {file name: text}, of the ADRs."""
    topics: dict[str, list[tuple[bool, str]]] = {topic: [] for topic in TOPICS}
    for name, text in sorted(documents.items()):
        header = text.split("\n## ")[0]
        topic = re.search(r"^- \*\*Topic:\*\* (.+?)( \(start here\))?$", header, re.MULTILINE)
        if not topic or topic.group(1) not in topics:
            raise SourceError(f"docs/adr/{name}: needs a `- **Topic:** <topic>` line in the header, one of: {'; '.join(TOPICS)}")
        entry = f"[{name[:3]}](adr/{name}) {re.search(r'^# [0-9]+ — (.+)$', header, re.MULTILINE).group(1)}"
        status = re.search(r"^- \*\*Status:\*\* (\w+)", header, re.MULTILINE).group(1)
        entry += "" if status == "accepted" else f" ({status})"
        topics[topic.group(1)].append((topic.group(2) is None, f"**{entry}**" if topic.group(2) else entry))
    for topic, entries in topics.items():
        if entries and sum(not later for later, _ in entries) != 1:
            raise SourceError(f"{topic}: exactly one of its ADRs has to say `(start here)`")
    return "\n\n".join(
        f"**{topic}**\n\n" + "\n".join(f"- {entry}" for _, entry in sorted(entries, key=lambda entry: entry[0]))
        for topic, entries in topics.items()
        if entries
    )


def decisions() -> str:
    return decisions_index({name: arch.read(f"docs/adr/{name}") for name in adr_paths().values()})


def documents_list(directory: str) -> str:
    paths = [path for path in arch.tracked_files() if path.startswith(f"docs/{directory}/")]
    return "\n".join(f"- [{title(path)}]({path.removeprefix('docs/')})" for path in sorted(paths))


# --- Interfaces: the catalog file and the shared pipelines ---


def fields(schema: dict, prefix: str = "") -> list[tuple[str, str, str]]:
    rows = []
    for name, field in schema["properties"].items():
        if "description" not in field:
            raise SourceError(f"{CATALOG_SCHEMA}: `{prefix}{name}` needs a `description`")
        rows.append((f"`{prefix}{name}`", field["description"], "yes" if name in schema.get("required", []) else ""))
        rows += fields(field, f"{prefix}{name}.") if "properties" in field else []
    return rows


def catalog_fields() -> str:
    schema = json.loads(arch.read(CATALOG_SCHEMA))["properties"]["app"]
    return table(("Field", "What it is", "Required"), fields(schema))


def interface(path: str) -> str:
    """The inputs, secrets and outputs of a reusable workflow or of a composite action."""
    definition = yaml.load(arch.read(path), Loader=yaml.BaseLoader)  # noqa: S506 (BaseLoader keeps `on` a string)
    definition = definition["on"]["workflow_call"] if "on" in definition else definition
    rows = [
        (f"`{name}`", kind[:-1], entry["description"], "yes" if entry.get("required") == "true" else "")
        for kind in ("inputs", "secrets", "outputs")
        for name, entry in definition.get(kind, {}).items()
    ]
    return table(("Name", "Kind", "What it is", "Required"), rows)


def pipelines() -> str:
    paths = [
        path
        for path in arch.tracked_files()
        if re.fullmatch(r"\.github/workflows/lib-[^/]+\.yaml|pipelines/actions/[^/]+/action\.yaml", path)
    ]
    names = {path: re.search(r"lib-[^/.]+|(?<=actions/)[^/]+", path).group() for path in paths}
    return "\n\n".join(f"**[`{names[path]}`](../{path})**\n\n{interface(path)}" for path in sorted(paths))


BLOCKS = {
    "architecture": architecture,
    "services": services_table,
    "commands": commands,
    "checks": checks,
    "layout": layout,
    "plays": plays,
    "decisions": decisions,
    "catalog-fields": catalog_fields,
    "pipelines": pipelines,
    "runbooks": lambda: documents_list("runbooks"),
    "post-mortems": lambda: documents_list("post-mortem"),
}


def rewrite(text: str, blocks=BLOCKS) -> str:
    """The document with its generated blocks written again."""

    def block(match: re.Match) -> str:
        if match.group(2) not in blocks:
            raise SourceError(f"there is no generated block called '{match.group(2)}'")
        return f"{match.group(1)}{blocks[match.group(2)]()}\n{match.group(3)}"

    return BLOCK.sub(block, text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="only fail if a document is old")
    check = parser.parse_args().check
    old = []
    for path in DOCUMENTS:
        text = arch.read(path)
        try:
            new = rewrite(text)
        except SourceError as error:
            print(f"ERROR: {error}", file=sys.stderr)
            return 1
        if new != text:
            old.append(path)
            if not check:
                (ROOT / path).write_text(new, encoding="utf-8")
    if check and old:
        print(f"ERROR: {', '.join(old)} no longer says what the code says: run `make docs` and commit", file=sys.stderr)
        return 1
    print(f"{'OK' if check or not old else 'Wrote'}: {', '.join(DOCUMENTS if check or not old else old)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
