"""Rules about what is reachable and what a pod may do on the host: E1, E2, E5, E7 and E15."""

from arch import CI_SETTINGS, Deployed, RuleTest, Violation, built, deployed, installed, mappings, pod_template, values_objects

LINTER = "ignore-check.kube-linter.io/"
FUNNEL = "tailscale.com/funnel"
SIGN_IN_PROXY = "quay.io/oauth2-proxy/oauth2-proxy"


def chart_ingresses(values: dict) -> list[dict]:
    """Every enabled `ingress` block of the values of a chart (some charts name them: `ingress.main`)."""
    blocks = [block["ingress"] for block in mappings(values) if isinstance(block.get("ingress"), dict)]
    named = [entry for block in blocks if "enabled" not in block for entry in block.values() if isinstance(entry, dict)]
    return [block for block in blocks + named if block.get("enabled")]


def ingress_class(block: dict) -> str | None:
    return block.get("ingressClassName") or block.get("className")


def tailnet_in_ci(manifests: list[tuple[str, dict]]) -> list[Violation]:
    violations = []
    for path, manifest in manifests:
        name, spec = f"{manifest['kind']}/{manifest['metadata']['name']}", manifest.get("spec") or {}
        notes = {**(manifest["metadata"].get("annotations") or {}), **(manifest["metadata"].get("labels") or {})}
        if manifest["kind"] == "Ingress" or spec.get("loadBalancerClass") == "tailscale" or any("tailscale.com/" in key for key in notes):
            violations.append(Violation(path, f"has {name}, which needs the tailnet"))
    return violations


def exposed(items: list[Deployed], values: dict[str, dict]) -> list[Violation]:
    violations = []
    for item in items:
        manifest, spec = item.manifest, item.manifest.get("spec") or {}
        if manifest["kind"] == "Ingress" and spec.get("ingressClassName") != "tailscale":
            violations.append(Violation(item.subject, f"has the Ingress class {spec.get('ingressClassName')}"))
        if FUNNEL in (manifest["metadata"].get("annotations") or {}):
            violations.append(Violation(item.subject, "is published on the internet (funnel)"))
        if manifest["kind"] == "Service" and (spec.get("type") in ("NodePort", "LoadBalancer") or spec.get("externalIPs")):
            violations.append(Violation(item.subject, f"is reachable from outside the cluster ({spec.get('type')})"))
    for name, settings in values.items():
        for block in chart_ingresses(settings):
            if ingress_class(block) != "tailscale":
                violations.append(Violation(name, f"has the Ingress class {ingress_class(block)}"))
        for block in mappings(settings):
            if FUNNEL in block:
                violations.append(Violation(name, "is published on the internet (funnel)"))
            if block.get("type") in ("NodePort", "LoadBalancer"):
                violations.append(Violation(name, f"is reachable from outside the cluster ({block['type']})"))
    return violations


def without_sign_in(items: list[Deployed], values: dict[str, dict]) -> list[Violation]:
    """Ingresses whose Service does not lead to oauth2-proxy."""
    proxies = [item for item in items if (template := pod_template(item.manifest)) and any(c["image"].startswith(SIGN_IN_PROXY) for c in template["spec"]["containers"])]
    guarded = set()
    for item in items:
        selector = (item.manifest.get("spec") or {}).get("selector") if item.manifest["kind"] == "Service" else None
        for proxy in proxies:
            labels = pod_template(proxy.manifest)["metadata"].get("labels") or {}
            if selector and proxy.namespace == item.namespace and selector.items() <= labels.items():
                guarded.add((item.namespace, item.manifest["metadata"]["name"]))
    violations = []
    for item in items:
        if item.manifest["kind"] != "Ingress":
            continue
        spec = item.manifest["spec"]
        backends = [spec["defaultBackend"]] if "defaultBackend" in spec else []
        backends += [path["backend"] for rule in spec.get("rules") or [] for path in (rule.get("http") or {}).get("paths") or []]
        for name in sorted({backend["service"]["name"] for backend in backends}):
            if (item.namespace, name) not in guarded:
                violations.append(Violation(item.subject, f"goes to {name} without a sign-in proxy"))
    return violations + [Violation(name, "has an Ingress without a sign-in proxy") for name, settings in values.items() if chart_ingresses(settings)]


def on_the_host(items: list[Deployed]) -> list[Violation]:
    violations = []
    for item in items:
        if not (template := pod_template(item.manifest)):
            continue
        spec = template["spec"]
        uses = [field for field in ("hostNetwork", "hostPID", "hostIPC") if spec.get(field)]
        uses += [f"hostPath {volume['hostPath']['path']}" for volume in spec.get("volumes") or [] if "hostPath" in volume]
        uses += [f"hostPort {port['hostPort']}" for container in spec["containers"] for port in container.get("ports") or [] if port.get("hostPort") and not spec.get("hostNetwork")]
        if uses:
            violations.append(Violation(item.subject, f"uses {', '.join(uses)}"))
    return violations


def linter_without_reason(items: list[Deployed]) -> list[Violation]:
    return [
        Violation(f"{item.subject}: {key[len(LINTER):]}", "is ignored without a reason")
        for item in items
        for key, reason in (item.manifest["metadata"].get("annotations") or {}).items()
        if key.startswith(LINTER) and len(str(reason).split()) < 3
    ]


class ExposureTest(RuleTest):
    def test_e1_no_tailnet_in_ci(self):
        _, paths = installed(*CI_SETTINGS)
        manifests = [(path, manifest) for path in sorted(paths) for manifest in built(path)]
        self.check("E1", manifests, tailnet_in_ci(manifests), "move it to overlays/tailscale: the CI installs `base` and has no tailnet (docs/adr/015)")

    def test_e1_bad_cases(self):
        def manifest(kind, spec=None, **metadata):
            return {"kind": kind, "metadata": {"name": "x", **metadata}, "spec": spec or {}}

        cases = [
            ("ok", manifest("Service")),
            ("ingress", manifest("Ingress")),
            ("balancer", manifest("Service", {"loadBalancerClass": "tailscale"})),
            ("annotated", manifest("Service", annotations={"tailscale.com/expose": "true"})),
        ]
        self.assertBreaks(tailnet_in_ci(cases), "ingress", "balancer", "annotated")

    def test_e2_exposure(self):
        self.check(
            "E2",
            [item for item in deployed() if item.manifest["kind"] in ("Ingress", "Service")],
            exposed(deployed(), values_objects()),
            "expose the app with an Ingress of the class `tailscale`. Nothing in this homelab is on the internet",
        )

    def test_e5_host_access(self):
        self.check(
            "E5",
            [item for item in deployed() if pod_template(item.manifest)],
            on_the_host(deployed()),
            "a pod stays out of the network and the files of the host",
        )

    def test_e7_linter_exceptions(self):
        self.check(
            "E7",
            [item for item in deployed() if any(key.startswith(LINTER) for key in item.manifest["metadata"].get("annotations") or {})],
            linter_without_reason(deployed()),
            "write the reason as the value of the annotation",
        )

    def test_e15_sign_in(self):
        self.check(
            "E15",
            [item for item in deployed() if item.manifest["kind"] == "Ingress"],
            without_sign_in(deployed(), values_objects()),
            "point the Ingress to the oauth2-proxy of the app (kubernetes/workloads/obsidian/sso-proxy, docs/adr/031): "
            "straight to the app it skips the sign-in, in silence",
        )

    def test_exposure_bad_cases(self):
        def item(kind, name, spec, notes=None):
            return Deployed("ns", {"kind": kind, "metadata": {"name": name, "annotations": notes}, "spec": spec})

        def ingress(name, service, ingress_class="tailscale", notes=None):
            return item("Ingress", name, {"ingressClassName": ingress_class, "defaultBackend": {"service": {"name": service}}}, notes)

        def deployment(name, notes=None, image="app:1", ports=(), **spec):
            template = {"metadata": {"labels": {"app": name}}, "spec": {"containers": [{"image": image, "ports": list(ports)}], **spec}}
            return item("Deployment", name, {"template": template}, notes)

        items = [
            deployment("proxy", image=f"{SIGN_IN_PROXY}:v7"),
            deployment("app", {f"{LINTER}host-network": "it finds the devices of the house"}),
            deployment("lazy", {f"{LINTER}host-network": "yes"}, hostNetwork=True),
            deployment("files", volumes=[{"hostPath": {"path": "/etc"}}]),
            deployment("port", ports=[{"hostPort": 80}]),
            item("Service", "proxy", {"selector": {"app": "proxy"}}),
            item("Service", "app", {"selector": {"app": "app"}}),
            item("Service", "node", {"type": "NodePort"}),
            ingress("good", "proxy"),
            ingress("direct", "app"),
            ingress("public", "proxy", notes={FUNNEL: "true"}),
            ingress("traefik", "proxy", "traefik"),
        ]
        values = {
            "Application/off": {"ingress": {"enabled": False}},
            "Application/chart": {"server": {"ingress": {"main": {"enabled": True, "className": "tailscale"}}}},
            "Application/open": {"ingress": {"enabled": True, "ingressClassName": "nginx"}, "service": {"type": "NodePort"}},
        }
        self.assertBreaks(exposed(items, values), "Service/ns/node", "Ingress/ns/public", "Ingress/ns/traefik", "Application/open")
        self.assertBreaks(without_sign_in(items, values), "Ingress/ns/direct", "Application/chart", "Application/open")
        self.assertBreaks(on_the_host(items), "Deployment/ns/lazy", "Deployment/ns/files", "Deployment/ns/port")
        self.assertBreaks(linter_without_reason(items), "Deployment/ns/lazy: host-network")
