"""homelab-health.py tells the Claude session on the laptop what changed (docs/adr/040): what it reports, and what it hides."""

import contextlib
import importlib.util
import io
import json
import pathlib
import subprocess
import unittest
from unittest import mock

SCRIPT = pathlib.Path(__file__).parents[2] / "scripts/homelab-health.py"
spec = importlib.util.spec_from_file_location("homelab_health", SCRIPT)
health = importlib.util.module_from_spec(spec)
spec.loader.exec_module(health)

HOUR = 3600


def key(**labels) -> tuple:
    return tuple(sorted(labels.items()))


def alert(name: str, severity: str = "info", **labels) -> tuple:
    return key(alertname=name, severity=severity, grafana_folder="Homelab", **labels)


class AlertsTest(unittest.TestCase):
    def alerts(self, fired: dict, now=(), before=()) -> list[str]:
        """`fired` has the minutes of each alert."""
        answers = [{name: minutes * 60 / health.STEP for name, minutes in fired.items()}, dict.fromkeys(now, 1.0), dict.fromkeys(before, 1.0)]
        with mock.patch.object(health, "values", side_effect=answers):
            return health.alerts(24 * HOUR)

    def test_state(self):
        new, old, ended = alert("New"), alert("Old"), alert("Ended")
        lines = self.alerts({ended: 60, old: 1440, new: 10}, now=[new, old], before=[old])
        self.assertEqual([line.split()[0] for line in lines], ["NEW", "ONGOING", "ENDED"])

    def test_one_line_for_each_alert(self):
        fired = {alert("Restarting", pod=f"pod-{number}"): 60 for number in range(8)}
        lines = self.alerts(fired, now=list(fired))
        self.assertEqual(len(lines), 1)
        self.assertIn("+3 (it fired for 60m in total)", lines[0])

    def test_short_info_alerts_are_only_counted(self):
        blip = alert("Blip")
        self.assertEqual(self.alerts({blip: 5}), [])
        self.assertIn("and 1 of severity info", self.alerts({blip: 5, alert("Real", "critical"): 5})[-1])

    def test_a_query_that_failed_is_not_the_alert(self):
        failed = alert("Laptop on battery", "warning", datasource_uid="loki", ref_id="A")
        self.assertEqual(self.alerts({failed: 10}), [])
        lines = self.alerts({failed: 60}, now=[failed])
        self.assertEqual(lines, ["NEW [info] Grafana could not query loki, for these rules: Laptop on battery (it fired for 60m in total)"])


class ChangesTest(unittest.TestCase):
    def test_growth_needs_proportion_and_size(self):
        now = {key(c="leak"): 400.0, key(c="small"): 30.0, key(c="big"): 1100.0, key(c="new"): 900.0}
        before = {key(c="leak"): 100.0, key(c="small"): 10.0, key(c="big"): 1000.0}
        with mock.patch.object(health, "values", side_effect=[now, before]):
            self.assertEqual(health.growth(HOUR, "%s%s", 1.5, 50, str), ["leak: 100.0 -> 400.0"])

    def test_a_burst_is_one_line(self):
        each = {key(namespace="a", container=str(number)): 1.0 for number in range(9)} | {key(namespace="b", container="loop"): 7.0}
        with (
            mock.patch.object(health, "prometheus", return_value=[{"values": [[600, "0"], [1200, "16"]]}]),
            mock.patch.object(health, "values", return_value=each),
        ):
            lines = health.restarts(0, 24 * HOUR)
        self.assertEqual(len(lines), 2)
        self.assertIn("BURST: about 16", lines[0])
        self.assertEqual(lines[1], "b/loop: 7 restarts")

    def test_the_title_of_a_merge(self):
        log = "a\t10\tMerge pull request #7 from x/y\tFix it\n\nmore\0\nb\t20\tAdd that (#8)\t\0"
        with mock.patch.object(health, "run", return_value=log):
            self.assertEqual(health.merges(), [("a", 10, "#7 Fix it"), ("b", 20, "Add that (#8)")])
            self.assertEqual([health.merged(number)[0] for number in (7, 8)], ["a", "b"])


class ReportTest(unittest.TestCase):
    NAMES = {key(host_name="real-name", job="homelab-host"): 1.0}

    def report(self, names=None, **sections) -> tuple[int, str]:
        quiet = {name: mock.Mock(return_value=[]) for name in ("alerts", "restarts", "applications", "memory", "cpu", "disks", "merges")}
        output = io.StringIO()
        values = mock.Mock(side_effect=names) if isinstance(names, Exception) else mock.Mock(return_value=names or self.NAMES)
        with mock.patch.multiple(health, **quiet | sections, values=values), mock.patch("sys.argv", ["x"]), contextlib.redirect_stdout(output):
            return health.main(), output.getvalue()

    def test_nothing_to_say(self):
        code, text = self.report()
        self.assertEqual((code, text.split()[0], text.count("\n")), (0, "OK", 1))

    def test_the_name_of_the_host_is_hidden(self):
        _, text = self.report(alerts=lambda _window: ["Disk full: real-name"])
        self.assertIn("Disk full: homelab-host", text)
        self.assertNotIn("real-name", text)

    def test_without_the_names_nothing_is_shown(self):
        code, text = self.report(names=ValueError("x"), alerts=lambda _window: ["Disk full: real-name"])
        self.assertEqual(code, 1)
        self.assertNotIn("real-name", text)

    def test_a_check_that_fails_is_not_ok(self):
        failure = subprocess.CalledProcessError(1, "kubectl", stderr="Forbidden")
        code, text = self.report(memory=mock.Mock(side_effect=failure))
        self.assertEqual((code, text.split()[0]), (1, "ATTENTION"))
        self.assertIn("COULD NOT CHECK: Forbidden", text)

    def test_it_only_reads(self):
        commands = []
        answer = json.dumps({"data": {"result": []}, "items": []})
        with (
            mock.patch.object(health, "run", side_effect=lambda *command: commands.append(command) or (answer if command[0] == "kubectl" else "")),
            mock.patch("sys.argv", ["x"]),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            health.main()
        self.assertEqual({command[1] if command[0] == "git" else "get" for command in commands}, {"get", "log"})
        self.assertTrue(all("get" in command for command in commands if command[0] == "kubectl"))


if __name__ == "__main__":
    unittest.main()
