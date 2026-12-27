"""Rules about versions (docs/adr/021): B3, B4, B7 (what the CI never installs outside Kubernetes), B10, B11, B12 and D20."""

import fnmatch
import json
import re

import yaml
from arch import RuleTest, Violation, read, tracked_files

CHECKSUMS = "scripts/update-checksums.sh"
VALUES = re.compile(r"kubernetes/(values/.+|platform/[^/]+/values)\.yaml$")
DIGEST = r"sha256:[0-9a-f]{64}"
# processor of the otel-gateway -> (app whose bug it hides, the only minor version that has it)
LOG_WORKAROUNDS = {"filter/tempo_idle": ("Tempo", "3.1."), "filter/grafana_manifests": ("Grafana", "13.3.")}
SHA_PIN = re.compile(r"^(?:readonly )?(\w*sha256\w*)(?:: |=)\"?[0-9a-f]{64}\"?$", re.IGNORECASE)
RENOVATE_PIN = re.compile(r"^# renovate: datasource=\S+ depName=(\S+)")

# What no job of the CI runs, or what a person has to read first. The images and charts are derived in rendered_versions.py.
NEVER_ALONE = {
    "syncthing/syncthing": "only runs on the NAS",
    "opentelemetry-sdk": "only runs on the control node",
    "tailscale/tailscale": "the CI has no tailnet",
    "open-telemetry/opentelemetry-collector-releases": "the CI does not install the package of the hosts",
    "@anthropic-ai/claude-code": "runs unattended with the owner's token (docs/adr/026)",
    "christiaangoossens/hass-oidc-auth": "the sign-in of Home Assistant needs the tailnet",
    "immich": "migrates its database",
    "ghcr.io/immich-app/immich-server": "migrates its database",
    "ghcr.io/cloudnative-pg/postgresql": "holds the data of every app",
    "ghcr.io/tensorchord/vchord-scratch": "extension of the Postgres of Immich",
    "lscr.io/linuxserver/obsidian": "no test opens the vaults",
    "slok/sloth": "changes the generated SLO rules",
}


def automerges(dependency: str, config: dict) -> bool:
    """What Renovate does with a minor or a patch of the dependency. As there, the last rule that matches wins."""
    merges = bool(config.get("automerge"))
    for rule in config["packageRules"]:
        names = rule.get("matchDepNames")
        if "automerge" not in rule or not names or not any(fnmatch.fnmatchcase(dependency, name) for name in names):
            continue
        # A rule for some kinds of update leaves the others as they were.
        if rule["automerge"] or not rule.get("matchUpdateTypes"):
            merges = rule["automerge"]
    return merges


def merges_alone(dependencies: dict[str, str], config: dict) -> list[Violation]:
    return [
        Violation(name, f"is merged with no one looking, and it {reason}" if reason.startswith("only") else f"is merged with no one looking: {reason}")
        for name, reason in dependencies.items()
        if automerges(name, config)
    ]


def unmarked_tags(files: dict[str, str]) -> list[Violation]:
    violations = []
    for path, text in files.items():
        lines = text.splitlines()
        for number, line in enumerate(lines):
            if not re.match(r"\s*tag:", line):
                continue
            before, after = lines[number - 1] if number else "", lines[number + 1] if number + 1 < len(lines) else ""
            if not re.match(r"\s*# renovate: image=\S+$", before):
                violations.append(Violation(f"{path}:{number + 1}", "has no `# renovate: image=` comment right above"))
            if not (re.search(rf"@{DIGEST}$", line) or re.match(rf"\s*(digest|sha): {DIGEST}$", after)):
                violations.append(Violation(f"{path}:{number + 1}", "has no digest in the tag or in the next line"))
    return violations


def checksum_pins(script: str) -> dict[str, set[str]]:
    """{dependency: files} of VERSION_PINS, with the file constants resolved."""
    constants = dict(re.findall(r'^readonly (\w+)="\$\{REPO_ROOT\}/(.+)"$', script, re.MULTILINE))
    pins: dict[str, set[str]] = {}
    for dependency, constant in re.findall(r'^  "(\S+) \$\{(\w+)\} \w+"$', script, re.MULTILINE):
        pins.setdefault(dependency, set()).add(constants[constant])
    return pins


def checksum_mismatches(pins: dict[str, set[str]], config: dict, files: dict[str, str]) -> list[Violation]:
    violations, in_renovate = [], {}
    for rule in config["packageRules"]:
        if "postUpgradeTasks" in rule:
            in_renovate |= dict.fromkeys(rule["matchDepNames"], set(rule["postUpgradeTasks"]["fileFilters"]))
    violations += [Violation(name, f"is in {CHECKSUMS}, not in the postUpgradeTasks of renovate.json") for name in pins.keys() - in_renovate.keys()]
    violations += [Violation(name, f"is in the postUpgradeTasks of renovate.json, not in {CHECKSUMS}") for name in in_renovate.keys() - pins.keys()]
    for name in pins.keys() & in_renovate.keys():
        if missing := pins[name] - in_renovate[name]:
            violations.append(Violation(name, f"renovate.json does not commit {', '.join(sorted(missing))}"))
    # Every sha256 in a file belongs to the version above it.
    for path, text in files.items():
        dependency = None
        for line in text.splitlines():
            if match := RENOVATE_PIN.match(line):
                dependency = match.group(1)
            elif (match := SHA_PIN.match(line)) and dependency not in pins:
                violations.append(Violation(f"{path}: {match.group(1)}", f"belongs to {dependency or 'no `# renovate:` comment'}, which {CHECKSUMS} does not know"))
    return violations


def differing(versions: dict[str, str]) -> list[Violation]:
    """Everything that is not at the most common version."""
    values = list(versions.values())
    common = max(values, key=values.count)
    return [Violation(place, f"is at {value}, the others at {common}") for place, value in versions.items() if value != common]


def outlived_workarounds(gateway: dict, tags: dict[str, str]) -> list[Violation]:
    """Log filters for a bug of one minor version, still there with another one."""
    violations = []
    for processor, (app, minor) in LOG_WORKAROUNDS.items():
        if processor in gateway["config"]["processors"] and not tags[app].startswith(minor):
            violations.append(Violation(processor, f"was only for {app} {minor}*, and {app} is at {tags[app].split('@')[0]}"))
    return violations


def pipelines_at_main(files: dict[str, str]) -> list[Violation]:
    pattern = re.compile(r"Bemesko/homelab/\S+@main\b", re.IGNORECASE)
    return [
        Violation(f"{path}:{number}", "uses a shared pipeline at the main branch")
        for path, text in files.items()
        for number, line in enumerate(text.splitlines(), 1)
        if pattern.search(line)
    ]


def found(pattern: str, path: str) -> str:
    return re.search(pattern, read(path), re.MULTILINE).group(1)


class VersionsTest(RuleTest):
    def test_b3_tags_in_values(self):
        files = {path: read(path) for path in tracked_files() if VALUES.match(path)}
        self.check(
            "B3",
            [path for path, text in files.items() if re.search(r"^\s*tag:", text, re.MULTILINE)],
            unmarked_tags(files),
            "write `# renovate: image=<repository>` right above the tag, and the digest. Without them Renovate never updates "
            "the image, in silence (docs/adr/021)",
        )

    def test_b3_bad_cases(self):
        digest = "sha256:" + "a" * 64
        good = f"# renovate: image=x/y\ntag: v1@{digest}\nother:\n  # renovate: image=x/z\n  tag: v1\n  digest: {digest}\n"
        bad = f"tag: v1@{digest}\n# renovate: image=x/y\n\ntag: v1@{digest}\n# renovate: image=x/y\ntag: v1\nrepository: x\n"
        self.assertBreaks(unmarked_tags({"good": good, "bad": bad}), "bad:1", "bad:4", "bad:6")

    def test_b4_checksums(self):
        pins = checksum_pins(read(CHECKSUMS))
        paths = [path for path in tracked_files() if re.match(r"ansible/(group_vars/all/main|roles/[^/]+/defaults/main)\.yaml$|scripts/[^/]+\.sh$|kubernetes/.+\.env$", path)]
        self.check(
            "B4",
            pins,
            checksum_mismatches(pins, json.loads(read("renovate.json")), {path: read(path) for path in paths}),
            f"a pinned download needs the `# renovate:` comment above its version, an entry in {CHECKSUMS} and one in the "
            "postUpgradeTasks of renovate.json: otherwise the version moves and its sha256 does not (docs/adr/021)",
        )

    def test_b4_bad_cases(self):
        script = 'readonly A="${REPO_ROOT}/a.sh"\nreadonly B="${REPO_ROOT}/b.yaml"\n  "ok/ok ${A} X"\n  "only/script ${A} Y"\n  "other/file ${B} z"\n'
        names = ["ok/ok", "only/renovate", "other/file"]
        config = {"packageRules": [{"matchDepNames": names, "postUpgradeTasks": {"fileFilters": ["a.sh"]}}]}
        sha = "a" * 64
        text = f'readonly EARLY_SHA256="{sha}"\n# renovate: datasource=x depName=ok/ok\nreadonly X="v1"\nreadonly X_SHA256="{sha}"\n'
        text += f"# renovate: datasource=x depName=new/tool\nnew_version: v1\nnew_sha256: {sha}\n"
        self.assertBreaks(
            checksum_mismatches(checksum_pins(script), config, {"a.sh": text}),
            "only/script",
            "only/renovate",
            "other/file",
            "a.sh: EARLY_SHA256",
            "a.sh: new_sha256",
        )

    def test_b7_never_merged_alone(self):
        self.check(
            "B7",
            NEVER_ALONE,
            merges_alone(NEVER_ALONE, json.loads(read("renovate.json"))),
            "keep `automerge: false` for it in renovate.json: ArgoCD deploys what is merged (docs/adr/021)",
        )

    def test_b7_bad_cases(self):
        rules = [
            {"matchDepNames": ["held", "x/held-*", "back"], "automerge": False},
            {"matchDepNames": ["majors"], "matchUpdateTypes": ["major"], "automerge": False},
            {"matchDepNames": ["back"], "automerge": True},
            {"matchDepNames": ["held"], "groupName": "g"},
        ]
        names = dict.fromkeys(["held", "x/held-1", "back", "majors", "forgotten"], "reason")
        self.assertBreaks(merges_alone(names, {"automerge": True, "packageRules": rules}), "back", "majors", "forgotten")

    def test_b10_one_kubernetes_minor(self):
        versions = {
            "ansible/group_vars/all/main.yaml (k3s_version)": found(r"^k3s_version: v(\d+\.\d+)\.", "ansible/group_vars/all/main.yaml"),
            "scripts/setup-control-node.sh (KUBECTL_VERSION)": found(r'^readonly KUBECTL_VERSION="v(\d+\.\d+)\.', "scripts/setup-control-node.sh"),
            "scripts/validate-manifests.sh (KUBERNETES_VERSION)": found(r'^readonly KUBERNETES_VERSION="(\d+\.\d+)\.', "scripts/validate-manifests.sh"),
        }
        self.check("B10", versions, differing(versions), "move k3s, kubectl and the schemas to the same Kubernetes minor (docs/adr/021)")

    def test_b11_one_collector_version(self):
        image = r"opentelemetry-collector-contrib:(\d\S*?)@"
        versions = {
            "ansible/group_vars/all/main.yaml": found(r"^otel_host_agent_version: (\S+)$", "ansible/group_vars/all/main.yaml"),
            "hosts/nas/otel-collector/compose.yaml": found(image, "hosts/nas/otel-collector/compose.yaml"),
            "pipelines/fixtures/platform/otelcol.yaml": found(image, "pipelines/fixtures/platform/otelcol.yaml"),
        }
        for release in ("otel-agent", "otel-gateway"):
            path = f"kubernetes/values/{release}.yaml"
            versions[path] = str(yaml.safe_load(read(path))["image"]["tag"])
        self.check("B11", versions, differing(versions), "the collectors share their configuration: move them together (docs/adr/008)")

    def test_b10_b11_bad_cases(self):
        self.assertBreaks(differing({"a": "1.37", "b": "1.37", "c": "1.36"}), "c")

    def test_b12_log_workarounds(self):
        gateway = yaml.safe_load(read("kubernetes/values/otel-gateway.yaml"))
        tags = {
            "Tempo": str(yaml.safe_load(read("kubernetes/values/tempo.yaml"))["tempo"]["tag"]),
            "Grafana": str(yaml.safe_load(read("kubernetes/values/grafana.yaml"))["image"]["tag"]),
        }
        self.check(
            "B12",
            list(tags),
            outlived_workarounds(gateway, tags),
            "remove the processor and its entry in the logs pipeline of kubernetes/values/otel-gateway.yaml, in the pull "
            "request that moves the app. Then look in its logs for the lines it dropped: after Tempo 3.1 the warn may "
            "still be there (docs/adr/008)",
        )

    def test_b12_bad_cases(self):
        filtered = {"config": {"processors": {"filter/tempo_idle": {}, "filter/grafana_manifests": {}}}}
        current = {"Tempo": "3.1.2@sha256:x", "Grafana": "13.3.4-distroless@sha256:x"}
        self.assertBreaks(outlived_workarounds(filtered, current | {"Tempo": "3.2.0@sha256:x"}), "filter/tempo_idle")
        self.assertBreaks(outlived_workarounds(filtered, current | {"Grafana": "13.4.0@sha256:x"}), "filter/grafana_manifests")
        self.assertBreaks(outlived_workarounds(filtered, current))
        self.assertBreaks(outlived_workarounds({"config": {"processors": {}}}, {"Tempo": "3.2.0", "Grafana": "13.4.0"}))

    def test_d20_pipelines_by_major(self):
        files = {path: read(path) for path in tracked_files() if path.endswith((".md", ".yaml", ".yml"))}
        self.check(
            "D20",
            [path for path, text in files.items() if "Bemesko/homelab/" in text],
            pipelines_at_main(files),
            "use the major tag (`@v1`): a change on main would reach every app at once (pipelines/README.md)",
        )

    def test_d20_bad_cases(self):
        use = "uses: Bemesko/homelab/pipelines/actions/x@"
        self.assertBreaks(pipelines_at_main({"a": f"{use}v1\n{use}main\n", "b": "uses: other/repo/x@main"}), "a:2")
