"""Rule about the observability pipeline: F6 (everything arrives through the collector, docs/adr/008)."""

import yaml
from arch import Deployed, RuleTest, Violation, deployed

SCRAPE_KINDS = {"ServiceMonitor", "PodMonitor", "ScrapeConfig", "Probe"}


def scraping(items: list[Deployed]) -> list[Violation]:
    violations = []
    for item in items:
        if item.manifest["kind"] in SCRAPE_KINDS:
            violations.append(Violation(item.subject, "asks Prometheus to scrape"))
        config = (item.manifest.get("data") or {}).get("prometheus.yml") if item.manifest["kind"] == "ConfigMap" else None
        if config and (yaml.safe_load(config).get("scrape_configs") or yaml.safe_load(config).get("scrape_config_files")):
            violations.append(Violation(item.subject, "has scrape_configs"))
    return violations


class ObservabilityTest(RuleTest):
    def test_f6_nothing_scrapes(self):
        self.check(
            "F6",
            [item for item in deployed() if "prometheus.yml" in (item.manifest.get("data") or {})],
            scraping(deployed()),
            "add the target to the otel-agent (kubernetes/values/otel-agent.yaml): the backends only receive (docs/adr/008)",
        )

    def test_f6_bad_cases(self):
        def config(name, text):
            return Deployed("o", {"kind": "ConfigMap", "metadata": {"name": name}, "data": {"prometheus.yml": text}})

        monitor = Deployed("o", {"kind": "ServiceMonitor", "metadata": {"name": "m"}})
        cases = [config("ok", "scrape_configs:\n"), config("bad", "scrape_configs: [{job_name: x}]"), monitor]
        self.assertBreaks(scraping(cases), "ConfigMap/o/bad", "ServiceMonitor/o/m")
