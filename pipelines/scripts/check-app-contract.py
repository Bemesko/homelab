#!/usr/bin/env python3
"""Checks the platform contract of an app (docs/adr/033) against its rendered `deploy/base`.

    kustomize build deploy/base | check-app-contract.py --name <app>
    check-app-contract.py --name <app> rendered.yaml

The app delivers a Deployment and a Service and nothing of the environment: the platform gives it the namespace, the
Postgres cluster, the Ingress, the sign-in proxy and the telemetry settings. Prints one line per problem and exits 1
if there is any.
"""

from __future__ import annotations

import argparse
import sys

import yaml

# Kinds that belong to the platform or to the cluster, never to the app.
FORBIDDEN_KINDS = {
    "Namespace",
    "Ingress",
    "IngressClass",
    "NetworkPolicy",
    "ClusterRole",
    "ClusterRoleBinding",
    "CustomResourceDefinition",
    "PersistentVolume",
    "StorageClass",
    "Cluster",
    "Database",
    "Backup",
    "ScheduledBackup",
    "ObjectStore",
}
APP_IMAGE = "app-image"


def containers(deployment: dict) -> list[dict]:
    return (deployment.get("spec", {}).get("template", {}).get("spec", {}) or {}).get("containers", []) or []


def pod_spec(deployment: dict) -> dict:
    return deployment.get("spec", {}).get("template", {}).get("spec", {}) or {}


def probe_path(container: dict, kind: str) -> str | None:
    return ((container.get(kind) or {}).get("httpGet") or {}).get("path")


def check(docs: list[dict], name: str) -> list[str]:
    problems: list[str] = []
    docs = [d for d in docs if isinstance(d, dict)]

    for doc in docs:
        kind = doc.get("kind", "?")
        ident = f"{kind}/{(doc.get('metadata') or {}).get('name', '?')}"
        if kind in FORBIDDEN_KINDS:
            problems.append(f"{ident}: the platform owns this kind, not the app")
        if (doc.get("metadata") or {}).get("namespace"):
            problems.append(f"{ident}: sets a namespace; it comes from the Application of the platform")

    deployments = [d for d in docs if d.get("kind") == "Deployment"]
    services = [d for d in docs if d.get("kind") == "Service"]
    deployment = next((d for d in deployments if d["metadata"]["name"] == name), None)
    service = next((s for s in services if s["metadata"]["name"] == name), None)
    if deployment is None:
        problems.append(f"no Deployment named {name}")
    if service is None:
        problems.append(f"no Service named {name}")

    if service is not None:
        ports = {p.get("name"): p for p in (service.get("spec", {}).get("ports") or [])}
        http = ports.get("http")
        if http is None:
            problems.append(f"Service/{name}: no port named http")
        else:
            if http.get("port") != 80:
                problems.append(f"Service/{name}: the port http must be 80, not {http.get('port')}")
            if http.get("targetPort") not in (8080, "http"):
                problems.append(f"Service/{name}: the port http must go to 8080 (or the container port http)")

    if deployment is not None:
        spec = pod_spec(deployment)
        selector = service.get("spec", {}).get("selector", {}) if service else {}
        labels = (deployment.get("spec", {}).get("template", {}).get("metadata", {}) or {}).get("labels", {}) or {}
        if service is not None and not all(labels.get(k) == v for k, v in selector.items()):
            problems.append(f"Service/{name}: its selector does not match the pods of Deployment/{name}")

        cs = containers(deployment)
        if not cs:
            problems.append(f"Deployment/{name}: no containers")
        pod_non_root = bool((spec.get("securityContext") or {}).get("runAsNonRoot"))
        for c in cs:
            cname = c.get("name", "?")
            sc = c.get("securityContext") or {}
            if not (pod_non_root or sc.get("runAsNonRoot")):
                problems.append(f"container {cname}: runAsNonRoot must be true (pod or container)")
            if sc.get("readOnlyRootFilesystem") is not True:
                problems.append(f"container {cname}: readOnlyRootFilesystem must be true (mount an emptyDir for /tmp)")
            if sc.get("allowPrivilegeEscalation") is not False:
                problems.append(f"container {cname}: allowPrivilegeEscalation must be false")

        # The probes and the database belong to the container of the app: the one with the placeholder image.
        app_containers = [c for c in cs if c.get("image") == APP_IMAGE]
        if not app_containers:
            images = ", ".join(sorted({str(c.get("image")) for c in cs})) or "none"
            problems.append(
                f"Deployment/{name}: no container with the image '{APP_IMAGE}' (found: {images}); "
                "deploy/base must not set the image, the platform does (no newName, newTag or digest in `images:`)"
            )
        for c in app_containers:
            if probe_path(c, "livenessProbe") != "/healthz":
                problems.append(f"container {c['name']}: livenessProbe must be an httpGet on /healthz")
            if probe_path(c, "readinessProbe") != "/readyz":
                problems.append(f"container {c['name']}: readinessProbe must be an httpGet on /readyz")
            db = [e for e in (c.get("env") or []) if e.get("name") == "DATABASE_URL"]
            ref = ((db[0].get("valueFrom") or {}).get("secretKeyRef") or {}) if db else {}
            if not db:
                problems.append(f"container {c['name']}: DATABASE_URL is not set")
            elif ref.get("name") != f"{name}-postgres-app" or ref.get("key") != "uri":
                problems.append(
                    f"container {c['name']}: DATABASE_URL must come from the Secret {name}-postgres-app, key uri"
                )
            elif ref.get("optional"):
                problems.append(f"container {c['name']}: DATABASE_URL must not be optional")
            for source in c.get("envFrom") or []:
                cm = (source.get("configMapRef") or {}).get("name")
                if cm == f"{name}-otel" and not source["configMapRef"].get("optional"):
                    problems.append(f"container {c['name']}: the ConfigMap {name}-otel must be optional")
                if cm and cm != f"{name}-otel":
                    problems.append(f"container {c['name']}: envFrom of the ConfigMap {cm}; only {name}-otel is the platform's")

    for extra in sorted({d["metadata"]["name"] for d in deployments} - {name}):
        problems.append(f"Deployment/{extra}: the app is one Deployment named {name}")
    for extra in sorted({s["metadata"]["name"] for s in services} - {name}):
        problems.append(f"Service/{extra}: the app has one Service, named {name}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", required=True, help="name of the app (the Service and the Deployment)")
    parser.add_argument("file", nargs="?", default="-", help="the rendered manifests (default: stdin)")
    args = parser.parse_args()
    text = sys.stdin.read() if args.file == "-" else open(args.file, encoding="utf-8").read()
    docs = [d for d in yaml.safe_load_all(text) if d]
    problems = check(docs, args.name)
    for problem in problems:
        print(f"contract: {problem}")
    if problems:
        print(f"{len(problems)} problem(s): see the platform contract in docs/adr/033-app-platform-contract.md", file=sys.stderr)
        return 1
    print(f"contract: {args.name} follows the platform contract v1")
    return 0


if __name__ == "__main__":
    sys.exit(main())
