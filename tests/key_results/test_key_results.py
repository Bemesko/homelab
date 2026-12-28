"""The key results as recording rules (docs/adr/042)."""

import copy
import importlib.util
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import yaml

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("generate_key_results", HERE.parents[1] / "scripts/generate-key-results.py")
generator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generator)

HAND = {"name": "Upkeep", "objective": 256, "unit": "hours", "better": "lower", "baseline": None, "target": 4, "value": None, "measured": None}
SOURCE = {"bad_minute": "vector(1) < 0", "key_results": [HAND], "data_sets": [{"name": "Photos", "restore_tested": None}]}
DAY = 86400


def changed(**fields) -> dict:
    source = copy.deepcopy(SOURCE)
    source["key_results"][0].update(fields)
    return source


def promtool(rules: str, test: str) -> subprocess.CompletedProcess:
    # 30 days are more samples than its engine takes.
    rules = rules.replace("[30d:1m]", "[3h:1m]")
    with tempfile.TemporaryDirectory() as directory:
        work = pathlib.Path(directory)
        (work / "rules.yaml").write_text(rules, encoding="utf-8")
        (work / "a.test.yaml").write_text(test, encoding="utf-8")
        return subprocess.run(["promtool", "test", "rules", "a.test.yaml"], cwd=work, capture_output=True, text=True, check=False)


class GeneratorTest(unittest.TestCase):
    def records(self, source: dict) -> dict[str, dict]:
        groups = yaml.safe_load(generator.generate(source))["groups"]
        return {rule["record"]: rule for group in groups for rule in group["rules"] if "key_result" in rule["record"]}

    def test_no_number_makes_no_series(self):
        self.assertEqual(set(self.records(SOURCE)), {"homelab:key_result:info", "homelab:key_result:target"})

    def test_a_number_by_hand(self):
        found = self.records(changed(value=0, measured=date(2026, 12, 31), baseline=9))
        self.assertEqual(found["homelab:key_result:value"]["expr"], "vector(0)")
        self.assertEqual(found["homelab:key_result:baseline"]["expr"], "vector(9)")
        self.assertIn("<= bool", found["homelab:key_result:met"]["expr"])
        self.assertEqual(found["homelab:key_result:info"]["labels"]["source"], "by hand, 2026-12-31")

    def test_what_it_refuses(self):
        self.assertEqual(generator.problems(SOURCE), [])
        for fields, message in (
            ({"value": 3}, "the day it was measured"),
            ({"value": 3, "measured": "december"}, "the day it was measured"),
            ({"value": "3h", "measured": date(2026, 12, 31)}, "value is not a number"),
            ({"query": "up"}, "a query or a value"),
            ({"better": "more"}, "better is"),
            ({"target": None}, "has no target"),
            ({"tarjet": 1}, "unknown tarjet"),
        ):
            self.assertRegex("\n".join(generator.problems(changed(**fields))), message)
        self.assertIn("Upkeep: is twice in key_results", generator.problems({**SOURCE, "key_results": [HAND, HAND]}))
        self.assertRegex(generator.problems({**SOURCE, "data_sets": [{"name": "Photos", "restore_tested": "2026-13-01"}]})[0], "is not a day")


@unittest.skipUnless(shutil.which("promtool"), "needs promtool (make deps)")
class RulesTest(unittest.TestCase):
    def test_the_rules_of_the_repository(self):
        rules = (generator.DIR / "rules.yaml").read_text(encoding="utf-8")
        checked = subprocess.run(["promtool", "check", "rules", generator.DIR / "rules.yaml"], capture_output=True, text=True, check=False)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        done = promtool(rules, (HERE / "rules.test.yaml").read_text(encoding="utf-8"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_protected_needs_the_copy_and_a_recent_restore(self):
        # The time of promtool starts in 1970.
        sets = [{"name": "recent", "restore_tested": date(1970, 3, 1)}, {"name": "old", "restore_tested": date(1970, 1, 2)}, {"name": "never"}]
        rules = generator.generate({**SOURCE, "data_sets": sets})
        for last_backup, protected in ((99 * DAY, 1), (90 * DAY, 0), (None, 0)):
            backup = [{"series": 'kube_cronjob_status_last_successful_time{namespace="backup"}', "values": f"{last_backup}x2400"}] if last_backup else []
            samples = [
                {"labels": f'homelab:data_set:protected{{data_set="{name}",kind="files"}}', "value": value}
                for name, value in (("recent", protected), ("old", 0), ("never", 0))
            ]
            test = {"interval": "1h", "input_series": backup, "promql_expr_test": [{"expr": "homelab:data_set:protected", "eval_time": "2400h", "exp_samples": samples}]}
            done = promtool(rules, yaml.safe_dump({"rule_files": ["rules.yaml"], "evaluation_interval": "1h", "tests": [test]}))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def run_rules(self, series: dict[str, str], expected: list[dict], days: int = 40):
        test = {"interval": "1h", "input_series": [{"series": name, "values": values} for name, values in series.items()]}
        test["promql_expr_test"] = [{**item, "eval_time": f"{days * 24}h"} for item in expected]
        rules = (generator.DIR / "rules.yaml").read_text(encoding="utf-8")
        done = promtool(rules, yaml.safe_dump({"rule_files": ["rules.yaml"], "evaluation_interval": "1h", "tests": [test]}))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_days_with_an_email(self):
        name = "Days with an alert by email (30 days)"
        value = f'homelab:key_result:value{{key_result="{name}"}}'
        firing = 'GRAFANA_ALERTS{{alertstate="firing",severity="{}",alertname="{}"}}'.format
        beat = {'GRAFANA_ALERTS{alertstate="firing",severity="info",heartbeat="true"}': "1x960"}
        # Day 20: two alerts of one problem. Day 30: another. An info does not send an email.
        alerts = {firing("warning", "a"): "_x485 1 1 1", firing("critical", "b"): "_x486 1", firing("warning", "c"): "_x730 1", firing("info", "d"): "1x960"}
        self.run_rules({**beat, **alerts}, [{"expr": value, "exp_samples": [{"labels": value, "value": 2}]}])
        self.run_rules(beat, [{"expr": value, "exp_samples": [{"labels": value, "value": 0}]}])
        # Grafana sends nothing: unknown, not zero.
        self.run_rules({}, [{"expr": value, "exp_samples": []}])

    def test_services_in_use(self):
        value = 'homelab:key_result:value{key_result="Household services used in the last 7 days"}'
        alive = {'homelab_delivery_apps{source="catalog"}': "2x960"}
        used = 'homelab_delivery_last_use_timestamp_seconds{{service="{}"}}'.format
        photos = 'immich_asset_repository_get_for_thumbnail_duration_count{job="immich/immich"}'
        old, recent = {used("notes"): f"{32 * DAY}x960"}, {used("files"): f"{34 * DAY}x960"}
        cases = (
            ({}, 0),
            (old, 0),
            ({**old, **recent}, 1),
            # The first use makes the series, already high, and nobody comes back.
            ({**recent, photos: "_x840 161x119"}, 2),
            ({photos: "100x840 109x119"}, 1),
            # Used long ago: the series stays.
            ({photos: "100x700 109x259"}, 0),
        )
        runs = [({**alive, **series}, [{"labels": value, "value": services}]) for series, services in cases]
        # The job does not run: unknown, not zero.
        runs.append((recent, []))
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda run: self.run_rules(run[0], [{"expr": value, "exp_samples": run[1]}]), runs))

    def test_a_drill_counts_by_itself(self):
        tested = 'homelab:data_set:restore_tested{data_set="Database of immich"}'
        rules = generator.generate({**SOURCE, "data_sets": [{"name": "Database of immich", "namespace": "immich", "restore_tested": date(1970, 1, 3)}]})
        for drill, latest in (("500000", 500000), ("9", 2 * DAY)):
            test = {
                "interval": "1h",
                "input_series": [{"series": 'homelab_delivery_restore_passed_timestamp_seconds{app="immich",job="delivery"}', "values": f"{drill}x5"}],
                "promql_expr_test": [{"expr": tested, "eval_time": "240h", "exp_samples": [{"labels": tested[:-1] + ',kind="database"}', "value": latest}]}],
            }
            done = promtool(rules, yaml.safe_dump({"rule_files": ["rules.yaml"], "evaluation_interval": "1h", "tests": [test]}))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
