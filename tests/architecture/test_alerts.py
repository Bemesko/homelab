"""Rules about the alerts: F2 (which ones send email), F5 (the restore drill) and F8 (the heartbeat)."""

import yaml
from arch import RuleTest, Violation, read, tracked_files

OBSERVABILITY = "kubernetes/workloads/observability/"
CONTACT_POINTS = OBSERVABILITY + "overlays/tailscale/contact-points.yaml"
HEARTBEAT = OBSERVABILITY + "overlays/tailscale/heartbeat.yaml"
DRILL = "ansible/roles/control_node_restore_drill/defaults/main.yaml"


def alert_rules() -> list[dict]:
    rules = []
    for path in tracked_files():
        if path.startswith(OBSERVABILITY) and path.endswith(".yaml") and not path.endswith(".sops.yaml") and "/slos/" not in path:
            document = yaml.safe_load(read(path))
            for group in (document.get("groups") or []) if isinstance(document, dict) else []:
                rules += group["rules"]
    return rules


def emails(rules: list[dict]) -> list[Violation]:
    return [
        Violation(rule["uid"], f"sends email (severity {severity})")
        for rule in rules
        if (severity := (rule.get("labels") or {}).get("severity")) != "info"
    ]


def drills_without_alert(apps: list[str], rules: list[dict]) -> list[Violation]:
    prefix = "restore-drill-missing-"
    watched = {rule["uid"][len(prefix):]: rule for rule in rules if rule["uid"].startswith(prefix)}
    violations = [Violation(app, "is restored every week and no alert notices when that stops") for app in apps if app not in watched]
    violations += [Violation(app, "has an alert for a drill that does not run") for app in watched if app not in apps]
    for app, rule in watched.items():
        if not any(f"app={app}`" in str(query["model"].get("expr")) for query in rule["data"]):
            violations.append(Violation(app, "has an alert that looks for the drill of another app"))
    return violations


def broken_heartbeat(policy: dict, rule: dict) -> list[Violation]:
    violations = []
    first = (policy.get("routes") or [{}])[0]
    if first.get("receiver") != "heartbeat" or first.get("object_matchers") != [["heartbeat", "=", "true"]]:
        violations.append(Violation("route", "the heartbeat is not the first route"))
    if first.get("mute_time_intervals") or first.get("active_time_intervals"):
        violations.append(Violation("mute", "the heartbeat route has hours without pings"))
    if (rule.get("labels") or {}).get("heartbeat") != "true":
        violations.append(Violation("label", "the rule has no label `heartbeat: \"true\"`"))
    if rule.get("isPaused"):
        violations.append(Violation("paused", "the rule is paused"))
    # OK and not Alerting: without Prometheus the pings have to stop.
    if (rule.get("noDataState"), rule.get("execErrState")) != ("OK", "OK"):
        violations.append(Violation("states", "the rule keeps pinging when Prometheus does not answer"))
    query, threshold = rule["data"][0]["model"], rule["data"][-1]["model"]
    evaluators = [condition["evaluator"] for condition in threshold.get("conditions") or []]
    if query.get("expr") != "vector(1)" or evaluators != [{"type": "gt", "params": [0]}]:
        violations.append(Violation("condition", "the rule does not fire all the time"))
    return violations


class AlertsTest(RuleTest):
    def test_f2_alerts_by_email(self):
        rules = alert_rules()
        self.check(
            "F2",
            rules,
            emails(rules),
            "use `severity: info`. An alert sends email only if no SLO can see the problem and someone has to act (docs/adr/024)",
        )

    def test_f2_bad_cases(self):
        cases = [{"uid": "ok", "labels": {"severity": "info"}}, {"uid": "mail", "labels": {"severity": "warning"}}, {"uid": "none"}]
        self.assertBreaks(emails(cases), "mail", "none")

    def test_f5_drills_have_an_alert(self):
        apps = yaml.safe_load(read(DRILL))["control_node_restore_drill_apps"]
        self.check("F5", apps, drills_without_alert(apps, alert_rules()), "one rule per app of the drill in alerts/restore.yaml (docs/adr/035)")

    def test_f5_bad_cases(self):
        def rule(app, looks_for):
            return {"uid": f"restore-drill-missing-{app}", "data": [{"model": {"expr": f"|= `restore drill passed: app={looks_for}`"}}]}

        rules = [rule("ok", "ok"), rule("copied", "ok"), rule("gone", "gone"), {"uid": "other"}]
        self.assertBreaks(drills_without_alert(["ok", "copied", "new"], rules), "copied", "gone", "new")

    def test_f8_heartbeat(self):
        policy = yaml.safe_load(read(CONTACT_POINTS))["policies"][0]
        rule = yaml.safe_load(read(HEARTBEAT))["groups"][0]["rules"][0]
        self.check("F8", policy, broken_heartbeat(policy, rule), "without its pings the external service reports the homelab as down (docs/adr/023)")

    def test_f8_bad_cases(self):
        route = {"receiver": "heartbeat", "object_matchers": [["heartbeat", "=", "true"]]}
        always = {"conditions": [{"evaluator": {"type": "gt", "params": [0]}}]}
        rule = {"labels": {"heartbeat": "true"}, "noDataState": "OK", "execErrState": "OK", "data": [{"model": {"expr": "vector(1)"}}, {"model": always}]}
        self.assertBreaks(broken_heartbeat({"routes": [route]}, rule))
        self.assertBreaks(broken_heartbeat({"routes": [{"receiver": "email"}, route]}, rule), "route")
        self.assertBreaks(broken_heartbeat({"routes": [{**route, "mute_time_intervals": ["night"]}]}, rule), "mute")
        bad = {**rule, "labels": {}, "isPaused": True, "noDataState": "Alerting", "data": [{"model": {"expr": "up"}}, {"model": always}]}
        self.assertBreaks(broken_heartbeat({"routes": [route]}, bad), "label", "paused", "states", "condition")
