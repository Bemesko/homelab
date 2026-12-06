"""Unit tests of the platform contract check (pipelines/scripts/check-app-contract.py).

Run: python3 -m unittest discover -s pipelines/tests -v
"""

import copy
import importlib.util
import pathlib
import unittest

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("check_app_contract", HERE.parent / "scripts" / "check-app-contract.py")
contract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contract)

NAME = "demo"


def good() -> list[dict]:
    """The smallest app that follows the contract: a Deployment and a Service."""
    return [
        {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {"name": NAME},
            "spec": {
                "selector": {"matchLabels": {"app": NAME}},
                "template": {
                    "metadata": {"labels": {"app": NAME}},
                    "spec": {
                        "securityContext": {"runAsNonRoot": True},
                        "containers": [
                            {
                                "name": "app",
                                "image": "app-image",
                                "env": [
                                    {
                                        "name": "DATABASE_URL",
                                        "valueFrom": {"secretKeyRef": {"name": f"{NAME}-postgres-app", "key": "uri"}},
                                    }
                                ],
                                "envFrom": [{"configMapRef": {"name": f"{NAME}-otel", "optional": True}}],
                                "livenessProbe": {"httpGet": {"path": "/healthz", "port": "http"}},
                                "readinessProbe": {"httpGet": {"path": "/readyz", "port": "http"}},
                                "securityContext": {"readOnlyRootFilesystem": True, "allowPrivilegeEscalation": False},
                            }
                        ],
                    },
                },
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": NAME},
            "spec": {"selector": {"app": NAME}, "ports": [{"name": "http", "port": 80, "targetPort": 8080}]},
        },
    ]


def container(docs: list[dict]) -> dict:
    return docs[0]["spec"]["template"]["spec"]["containers"][0]


class ContractTest(unittest.TestCase):
    def problems(self, docs: list[dict]) -> str:
        return "\n".join(contract.check(docs, NAME))

    def mutate(self, change) -> str:
        docs = copy.deepcopy(good())
        change(docs)
        return self.problems(docs)

    def test_good_app_passes(self):
        self.assertEqual(contract.check(good(), NAME), [])

    def test_service_port_may_name_the_container_port(self):
        docs = good()
        docs[1]["spec"]["ports"][0]["targetPort"] = "http"
        self.assertEqual(contract.check(docs, NAME), [])

    def test_namespace_is_the_platforms(self):
        self.assertIn("namespace", self.mutate(lambda d: d[0]["metadata"].update(namespace="x")))

    def test_platform_kinds_are_refused(self):
        for kind in ("Ingress", "Namespace", "Cluster", "ScheduledBackup", "ClusterRole"):
            extra = {"apiVersion": "v1", "kind": kind, "metadata": {"name": "x"}}
            self.assertIn("platform owns", self.mutate(lambda d, e=extra: d.append(e)), kind)

    def test_missing_deployment_and_service(self):
        self.assertIn("no Deployment named demo", self.problems(good()[1:]))
        self.assertIn("no Service named demo", self.problems(good()[:1]))

    def test_second_deployment_or_service(self):
        extra = copy.deepcopy(good()[0])
        extra["metadata"]["name"] = "worker"
        self.assertIn("Deployment/worker", self.mutate(lambda d: d.append(extra)))
        extra = copy.deepcopy(good()[1])
        extra["metadata"]["name"] = "admin"
        self.assertIn("Service/admin", self.mutate(lambda d: d.append(extra)))

    def test_service_port(self):
        self.assertIn("must be 80", self.mutate(lambda d: d[1]["spec"]["ports"][0].update(port=8080)))
        self.assertIn("must go to 8080", self.mutate(lambda d: d[1]["spec"]["ports"][0].update(targetPort=3000)))
        self.assertIn("no port named http", self.mutate(lambda d: d[1]["spec"]["ports"][0].update(name="web")))

    def test_service_selector(self):
        self.assertIn("selector", self.mutate(lambda d: d[1]["spec"].update(selector={"app": "other"})))

    def test_image_placeholder(self):
        self.assertIn("app-image", self.mutate(lambda d: container(d).update(image="ghcr.io/x/y:v1@sha256:abc")))

    def test_probes(self):
        self.assertIn("/healthz", self.mutate(lambda d: container(d).update(livenessProbe={"tcpSocket": {"port": 8080}})))
        self.assertIn("/readyz", self.mutate(lambda d: container(d)["readinessProbe"]["httpGet"].update(path="/healthz")))
        self.assertIn("/readyz", self.mutate(lambda d: container(d).pop("readinessProbe")))

    def test_database_url(self):
        self.assertIn("DATABASE_URL is not set", self.mutate(lambda d: container(d).pop("env")))
        ref = lambda d: container(d)["env"][0]["valueFrom"]["secretKeyRef"]  # noqa: E731
        self.assertIn("demo-postgres-app", self.mutate(lambda d: ref(d).update(name="db")))
        self.assertIn("key uri", self.mutate(lambda d: ref(d).update(key="url")))
        self.assertIn("optional", self.mutate(lambda d: ref(d).update(optional=True)))

    def test_otel_config_map(self):
        self.assertIn("must be optional", self.mutate(lambda d: container(d)["envFrom"][0]["configMapRef"].pop("optional")))
        self.assertIn("only demo-otel", self.mutate(lambda d: container(d)["envFrom"].append({"configMapRef": {"name": "mine"}})))

    def test_hardening(self):
        self.assertIn("runAsNonRoot", self.mutate(lambda d: d[0]["spec"]["template"]["spec"].pop("securityContext")))
        self.assertIn("readOnlyRootFilesystem", self.mutate(lambda d: container(d)["securityContext"].update(readOnlyRootFilesystem=False)))
        self.assertIn("allowPrivilegeEscalation", self.mutate(lambda d: container(d)["securityContext"].pop("allowPrivilegeEscalation")))

    def test_container_level_non_root_is_enough(self):
        def change(docs):
            docs[0]["spec"]["template"]["spec"].pop("securityContext")
            container(docs)["securityContext"]["runAsNonRoot"] = True

        docs = copy.deepcopy(good())
        change(docs)
        self.assertEqual(contract.check(docs, NAME), [])


if __name__ == "__main__":
    unittest.main()
