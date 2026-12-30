"""The numbers about the releases (docs/adr/041). The pull requests are real ones of this repository, shortened."""

import re
import http.client
import pathlib
import sys
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "kubernetes/workloads/observability/base/delivery"))
import collect  # noqa: E402
import delivery  # noqa: E402

APPS = {"grocery-ops": "Bemesko/grocery-ops", "bernats-finances": "bernats-homelab/bernats-finances-v4"}
VALUES = "kubernetes/apps/values.yaml"
OBSIDIAN = "kubernetes/workloads/obsidian/base/deployment.yaml"
NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def pull(number: int, merged: datetime, title="Change it", body="", branch="claude/x", files=(OBSIDIAN,), hours=1, oid="") -> dict:
    return {
        "number": number, "title": title, "body": body, "branch": branch, "merged": merged,
        "first_commit": merged - hours * HOUR, "oid": oid, "files": list(files),
    }  # fmt: skip


def measured(pulls, apps=None) -> dict:
    return {(name, *labels.values()): value for name, labels, value in delivery.measure(pulls, apps or {}, NOW)}


class KindTest(unittest.TestCase):
    def kind(self, title, files, branch="claude/x"):
        return delivery.kind_of(title, branch, files, APPS)

    def test_a_version_of_our_app(self):
        for title in (
            "Update grocery-ops to v1.1.1",
            "chore(deps): update dependency bemesko/grocery-ops to v0.13.0",
            "chore(deps): update dependency bernats-homelab/bernats-finances-v4 to v2",
            "chore(bernats-finances): update to v2.8.0",
        ):
            self.assertEqual(self.kind(title, [VALUES], "renovate/x"), "app", title)
        self.assertEqual(self.kind("Move grocery-ops to the app catalog", [VALUES]), "platform")

    def test_the_other_kinds(self):
        self.assertEqual(self.kind("chore(deps): update helm release argo-cd to v10.20.4", [VALUES], "renovate/argo-cd-10.x"), "dependency")
        self.assertEqual(self.kind("Limit the logs", ["ansible/site.yaml", "docs/adr/039-x.md"]), "host")
        self.assertEqual(self.kind("Both", ["ansible/site.yaml", OBSIDIAN]), "platform")

    def test_what_is_not_a_release(self):
        files = ["README.md", ".github/workflows/ci.yaml", "infra/github/main.tf", "kubernetes/apps/tests/a_test.yaml", "kubernetes/apps/catalog/README.md"]
        self.assertIsNone(self.kind("Update grocery-ops to v1.1.1", files))


class DeclarationTest(unittest.TestCase):
    def test_reads_the_line(self):
        self.assertEqual(delivery.declaration("Why.\n\nFixes-release: #221, Bemesko/homelab#180\n"), ({221, 180}, []))
        self.assertEqual(delivery.declaration("fixes-release: None\r\n"), (set(), []))
        self.assertEqual(delivery.declaration("Fixes-release: 221"), (set(), ["221"]))

    def test_ignores_the_rest(self):
        self.assertIsNone(delivery.declaration("Fixes #221. <!-- Fixes-release: #1 -->"))
        self.assertEqual(delivery.declaration("Fixes-release: Bemesko/grocery-ops#3")[0], set())

    def test_what_the_ci_refuses(self):
        def refused(title="Change it", branch="claude/x", body="", files=(OBSIDIAN,)):
            return delivery.problem_with(title, branch, body, list(files)) is not None

        for title in ("Roll obsidian back to v1.15.1-ls155", "fix(k3s): wait for the API", "Fix make plan", 'Revert "Put it"'):
            self.assertTrue(refused(title), title)
        self.assertTrue(refused(branch="fix/rustfs-writable-tmp"))
        self.assertTrue(refused(body="Fixes-release: 221"))
        self.assertFalse(refused("Fix it", body="Fixes-release: none"))
        self.assertFalse(refused("Fix it", body="Fixes-release: #221"))
        self.assertFalse(refused("Fix a typo", files=["docs/adr/001-x.md"]))
        self.assertFalse(refused("fix(deps): update helm", branch="renovate/helm"))
        self.assertFalse(refused("Fixed disks for Loki"))


class FailuresTest(unittest.TestCase):
    def test_declared_and_reverted(self):
        start = NOW - 48 * HOUR
        pulls = [
            pull(180, start, oid="d92e7996d9c58b77"),
            pull(181, start + HOUR, body="This reverts commit d92e7996d9c58b77."),
            pull(221, start),
            pull(226, start + 2 * HOUR, body="Fixes-release: #221"),
            pull(230, start),
            pull(231, start + HOUR, body="Reverts Bemesko/homelab#230"),
        ]
        self.assertEqual(delivery.failures(pulls), {180: start + HOUR, 221: start + 2 * HOUR, 230: start + HOUR})

    def test_repaired_only_with_the_last_fix(self):
        start = NOW - 48 * HOUR
        pulls = [pull(1, start), pull(3, start + 5 * HOUR, body="Fixes-release: #1"), pull(2, start + HOUR, body="Fixes-release: #1")]
        self.assertEqual(delivery.failures(pulls), {1: start + 5 * HOUR})

    def test_not_a_failure(self):
        pulls = [
            pull(1, NOW - 9 * HOUR),
            pull(2, NOW - 8 * HOUR, body="Reverts Bemesko/homelab#1\n\nFixes-release: none"),  # undone on purpose
            pull(3, NOW - 7 * HOUR, body="Fixes-release: #4"),  # merged later
            pull(4, NOW - 6 * HOUR, body="Fixes-release: #999"),  # unknown
        ]
        self.assertEqual(delivery.failures(pulls), {})


class MeasureTest(unittest.TestCase):
    def test_the_month_is_the_one_of_the_release(self):
        broken = datetime(2026, 10, 31, 23, tzinfo=timezone.utc)
        found = measured([pull(1, broken), pull(2, broken + 2 * HOUR, body="Fixes-release: #1")])
        self.assertEqual(found["releases", "platform", "2026-10"], 1)
        self.assertEqual(found["failed_releases", "platform", "2026-10"], 1)
        self.assertEqual(found["recovery_time", "2026-10", "0.5"], 7200)
        self.assertEqual(found["failed_releases", "platform", "2026-11"], 0)

    def test_without_releases_there_are_zeros(self):
        found = measured([])
        self.assertEqual({key[2] for key in found}, {"30d", "2026-12"})
        self.assertEqual(set(found.values()), {0})

    def test_a_fix_that_is_not_a_release_still_repairs(self):
        found = measured([pull(1, NOW - 3 * HOUR), pull(2, NOW - HOUR, body="Fixes-release: #1", files=["scripts/x.sh"])])
        self.assertEqual((found["releases", "platform", "30d"], found["failed_releases", "platform", "30d"]), (1, 1))

    def test_an_app_counts_from_its_own_repository(self):
        start = NOW - 48 * HOUR
        app = {
            "repo": APPS["grocery-ops"],
            "pulls": [pull(7, start, hours=2), pull(8, NOW - HOUR)],  # the second waits for a release
            "releases": [((1, 1, 0), start + HOUR), ((1, 1, 1), start + 2 * HOUR)],
        }
        # v1.1.0 never came here: v1.1.1 brought it.
        found = measured([pull(345, start + 4 * HOUR, "Update grocery-ops to v1.1.1", files=[VALUES])], {"grocery-ops": app})
        self.assertEqual(found["releases", "app", "30d"], 1)
        self.assertEqual(found["lead_time", "app", "30d", "0.5"], 6 * 3600)
        self.assertEqual(found["promotion_time", "grocery-ops", "30d", "0.5"], 2.5 * 3600)

    def test_the_apps_that_came_without_a_pull_request_are_left_out(self):
        pushed, start = datetime(2026, 11, 22, 22, tzinfo=timezone.utc), datetime(2026, 11, 28, 15, tzinfo=timezone.utc)
        app = {"repo": APPS["bernats-finances"], "pulls": [pull(5, pushed - HOUR)], "releases": [((0, 6, 0), pushed), ((0, 8, 2), start)]}
        found = measured([pull(103, start + HOUR, "Update bernats-finances to v0.8.2", files=[VALUES])], {"bernats-finances": app})
        self.assertEqual(found["promotion_time", "bernats-finances", "2026-11", "0.9"], 3600)
        self.assertNotIn(("lead_time", "app", "2026-11", "0.5"), found)

    def app_failures(self, *fixes, bumps=((345, "v1.1.0", 0), (350, "v1.1.1", 5))):
        """v1.1.0 brings the pull request #7 to the homelab, and v1.1.1 brings the fixes, 5 hours later."""
        start = datetime(2026, 12, 20, tzinfo=timezone.utc)
        app = {
            "repo": APPS["grocery-ops"],
            "pulls": [pull(7, start - HOUR, oid="abcdef123")] + [pull(8 + i, start + 3 * HOUR, body=body) for i, body in enumerate(fixes)],
            "releases": [((1, 1, 0), start - HOUR / 2), ((1, 1, 1), start + 4 * HOUR)],
        }
        homelab = [pull(number, start + hours * HOUR, f"Update grocery-ops to {version}", files=[VALUES]) for number, version, hours in bumps]
        found = measured(homelab, {"grocery-ops": app})
        return found["failed_releases", "app", "2026-12"], found.get(("recovery_time", "2026-12", "0.5"))

    def test_a_fix_in_the_repository_of_the_app(self):
        for body in ("Fixes-release: #7", "Fixes-release: v1.1.0\r\n", "Fixes-release: Bemesko/grocery-ops#7", "Reverts Bemesko/grocery-ops#7", "This reverts commit abcdef1."):
            self.assertEqual(self.app_failures(body), (1, 5 * 3600), body)
        self.assertEqual(self.app_failures("Fixes-release: #7", "Fixes-release: v1.1.0"), (1, 5 * 3600))

    def test_a_fix_in_the_app_that_is_not_a_failure_here(self):
        for body in ("", "Fixes-release: none", "Fixes-release: v9.9.9", "Fixes-release: Bemesko/homelab#7", "Fixes-release: v1.1.1"):
            self.assertEqual(self.app_failures(body), (0, None), body)
        # The homelab got both versions in one update, or has only the bad one so far.
        self.assertEqual(self.app_failures("Fixes-release: #7", bumps=((350, "v1.1.1", 5),)), (0, None))
        self.assertEqual(self.app_failures("Fixes-release: #7", bumps=((345, "v1.1.0", 0),)), (0, None))

    def test_quantile(self):
        self.assertEqual(delivery.quantile([4], 0.9), 4)
        self.assertEqual(delivery.quantile([30, 10, 20], 0.5), 20)
        self.assertAlmostEqual(delivery.quantile([0, 10], 0.9), 9)


class CollectTest(unittest.TestCase):
    def test_the_apps_come_from_the_repository(self):
        values = pathlib.Path(__file__).parents[2] / VALUES
        catalog = {path.name: path.read_text() for path in (values.parent / "catalog").iterdir()}
        apps = collect.apps_in(values.read_text(), catalog)
        self.assertEqual(set(apps), {path.removesuffix(".yaml") for path in catalog if path.endswith(".yaml")} | {"bernats-finances"})
        self.assertEqual(apps["bernats-finances"], "bernats-homelab/bernats-finances-v4")
        self.assertEqual(collect.apps_in("apps: {}\n\nsmokeApp:\n  a:\n    repoURL: https://github.com/a/b\n", {}), {})

    def test_stops_at_the_first_old_one(self):
        def page(dates, more):
            return {"page": {"nodes": [{"updatedAt": date} for date in dates], "pageInfo": {"hasNextPage": more, "endCursor": "x"}}}

        answers = [page(["2026-12-20T00:00:00Z"], True), page(["2026-12-10T00:00:00Z", "2026-11-01T00:00:00Z"], True)]
        with mock.patch.object(collect, "ask", side_effect=answers) as ask:
            found = list(collect.pages("query", "a/b", "updatedAt", datetime(2026, 12, 1, tzinfo=timezone.utc)))
        self.assertEqual((len(found), ask.call_count), (2, 2))

    def test_an_answer_with_errors_is_a_failure(self):
        partial = {"data": {"repository": {"page": {}}}, "errors": [{"type": "FORBIDDEN", "message": "secret"}]}
        with mock.patch.object(collect, "post", return_value=partial), mock.patch.dict("os.environ", GITHUB_TOKEN="x"):
            with self.assertRaisesRegex(RuntimeError, "a/b: FORBIDDEN$"):
                collect.ask("query", "a/b")

    def test_otlp(self):
        points = [("releases", {"kind": "app", "period": "30d"}, 3), ("lead_time", {"kind": "app"}, 60.0), ("releases", {"kind": "host"}, 0)]
        metrics = collect.otlp(points, 5)["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]
        self.assertEqual([(metric["name"], metric.get("unit")) for metric in metrics], [("homelab.delivery.releases", None), ("homelab.delivery.lead_time", "s")])
        self.assertEqual(metrics[0]["gauge"]["dataPoints"][1]["asDouble"], 0)


class RetryTest(unittest.TestCase):
    def read(self, *outcomes):
        """What came out, how many tries it took and how long it waited."""
        call = mock.Mock(side_effect=outcomes)
        with mock.patch.object(collect.time, "sleep") as sleep, mock.patch.object(collect.sys, "stderr"):
            try:
                found = collect.retried(call)
            except (OSError, http.client.IncompleteRead) as error:
                found = error
        return found, call.call_count, [args[0] for args, _ in sleep.call_args_list]

    def error(self, code):
        error = urllib.error.HTTPError("https://api.github.com", code, "x", None, None)
        self.addCleanup(error.close)
        return error

    def test_what_passes_is_tried_again(self):
        passing = [self.error(502), self.error(503), self.error(504), TimeoutError(), ConnectionResetError()]
        passing += [urllib.error.URLError(TimeoutError()), http.client.IncompleteRead(b"")]
        for error in passing:
            self.assertEqual(self.read(error, {"a": 1}), ({"a": 1}, 2, [2]), error)

    def test_gives_up_after_the_third_try(self):
        last = self.error(504)
        self.assertEqual(self.read(self.error(504), self.error(504), last), (last, 3, [2, 8]))

    def test_an_answer_that_will_not_change_is_not_asked_again(self):
        for code in (401, 403, 404, 500):
            error = self.error(code)
            self.assertEqual(self.read(error), (error, 1, []), code)

    def test_both_apis_of_github_are_tried_again(self):
        with mock.patch.object(collect.time, "sleep"), mock.patch.object(collect.sys, "stderr"), mock.patch.dict("os.environ", GITHUB_TOKEN="x"):
            with mock.patch.object(collect, "post", side_effect=[TimeoutError(), {"data": {"repository": {"a": 1}}}]):
                self.assertEqual(collect.ask("query", "a/b"), {"a": 1})
            with mock.patch.object(collect, "get", side_effect=[TimeoutError(), {"a": 2}]):
                self.assertEqual(collect.github("a/b"), {"a": 2})

    def test_what_sends_is_tried_once(self):
        with mock.patch.object(collect, "post", side_effect=TimeoutError()) as post, mock.patch.dict("os.environ", OTLP_ENDPOINT="http://otel"):
            with self.assertRaises(TimeoutError):
                collect.send("logs", {}, "rejectedLogRecords")
        self.assertEqual(post.call_count, 1)


class PlatformTest(unittest.TestCase):
    def test_the_updates_that_wait_and_the_catalog(self):
        waiting = [("renovate/a", NOW - 31 * 24 * HOUR), ("catalog/b", NOW - HOUR), ("claude/c", NOW - 99 * 24 * HOUR)]
        apps = {"a": {"catalog": True}, "b": {"catalog": False}, "c": {"catalog": True}}
        found = {(name, *labels.values()): value for name, labels, value in delivery.platform(waiting, apps, NOW)}
        self.assertEqual(found, {("open_updates", "over_30d"): 1, ("open_updates", "up_to_30d"): 1, ("apps", "catalog"): 2, ("apps", "own_manifests"): 1})

    def test_the_time_of_the_last_new_app(self):
        def app(created):
            return {"repo": "a/b", "created": created}

        born = delivery.NEW_APPS_SINCE + 24 * HOUR
        apps = {"old": app(born - 48 * HOUR), "first": app(born), "last": app(born + HOUR), "waiting": app(born)}
        file = "kubernetes/apps/catalog/{}.yaml".format
        pulls = [pull(1, born + 9 * HOUR, files=[file("old")]), pull(2, born + 5 * HOUR, files=[file("first")])]
        pulls += [pull(3, born + 7 * HOUR, files=[file("last")]), pull(4, born + 99 * HOUR, files=[file("last")])]
        self.assertEqual(delivery.newest_app(pulls, apps), [("new_app_time", {"app": "last"}, 6 * 3600)])
        self.assertEqual(delivery.newest_app(pulls, {"old": apps["old"]}), [])

    def test_the_last_drill_that_passed(self):
        lines = [["1798000000000000000", """{"MESSAGE":"    msg: 'restore drill passed: app=grocery-ops'","PRIORITY":"6"}"""], ["1797000000000000000", "restore drill passed: app=grocery-ops"]]
        answer = {"data": {"result": [{"stream": {}, "values": lines}]}}
        with mock.patch.object(collect, "get", return_value=answer), mock.patch.dict("os.environ", LOKI_URL="http://loki"):
            self.assertEqual(collect.restores(NOW), [("restore_passed_timestamp", {"app": "grocery-ops"}, 1798000000)])

    def test_the_last_use_says_only_when(self):
        def answer(_, query, **__):
            values = [["1798000000000000000", "someone GET /private"]] if "nextcloud" in query else []
            return {"data": {"result": [{"stream": {}, "values": values}] if values else []}}

        with mock.patch.object(collect, "get", side_effect=answer), mock.patch.dict("os.environ", LOKI_URL="http://loki"):
            self.assertEqual(collect.last_uses(NOW), [("last_use_timestamp", {"service": "files"}, 1798000000)])

    def test_opening_the_notes_is_a_use(self):
        pattern = re.search(r"\|~ `(.+)`", collect.USES["notes"]).group(1)
        for line, opened in (
            ("INFO:ws:Client ('192.0.2.1', 50000) connected (legacy, role controller, slot None).", True),  # Selkies 2.2
            ("INFO:ws:Client 192.0.2.1:50000 connected (legacy, role controller, slot null).", True),  # Selkies 2.3
            ("INFO:ws:Client for 'primary' disconnected (code 1001). Deferring display teardown by 3s for a possible reconnect.", False),
        ):
            self.assertEqual(bool(re.search(pattern, line)), opened, line)

    def test_nothing_waits_is_a_zero(self):
        self.assertEqual([value for name, _, value in delivery.platform([], {}, NOW) if name == "open_updates"], [0, 0])

    def test_reads_the_open_ones(self):
        node = {"headRefName": "renovate/a", "createdAt": "2025-01-01T00:00:00Z"}
        with mock.patch.object(collect, "ask", return_value={"page": {"nodes": [node], "pageInfo": {"hasNextPage": False, "endCursor": None}}}):
            self.assertEqual(collect.open_pulls_of("a/b"), [("renovate/a", datetime(2025, 1, 1, tzinfo=timezone.utc))])


if __name__ == "__main__":
    unittest.main()
