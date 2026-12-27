"""The releases that the cluster looked worse after (docs/adr/041)."""

import pathlib
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "kubernetes/workloads/observability/base/delivery"))
import collect  # noqa: E402
import suspects  # noqa: E402

MERGED = datetime(2026, 12, 20, 12, 0, 7, tzinfo=timezone.utc)
NOW = MERGED + timedelta(days=1)
OBSIDIAN = "kubernetes/workloads/obsidian/base/deployment.yaml"
VERSIONS = "kubernetes/apps/values.yaml"


def release(files=(OBSIDIAN,), title="Change it", body="", number=221, merged=MERGED) -> dict:
    return {"number": number, "title": title, "body": body, "branch": "claude/x", "merged": merged, "first_commit": merged, "oid": "", "files": list(files)}


def minutes(first: int, last: int) -> set[datetime]:
    return {MERGED + timedelta(minutes=minute) for minute in range(first, last)}


def signal(**changes) -> suspects.Signal:
    """An Application that the release changes, fine until 5 minutes after the merge, and then bad for 40."""
    facts = {"source": "application", "name": "obsidian", "touched": True, "after": 5, "lasted": 40, "before": 0, "together": 0, **changes}
    return suspects.Signal(**{key: timedelta(minutes=value) if key in ("after", "lasted", "before") else value for key, value in facts.items()})


class RuleTest(unittest.TestCase):
    """Only the cases that any rule has to get right: the limits are the owner's."""

    def test_a_release_that_broke_its_application(self):
        self.assertTrue(suspects.is_suspect(signal()))

    def test_a_stall_of_the_whole_node(self):
        self.assertFalse(suspects.is_suspect(signal(name="immich", touched=False, together=12)))

    def test_what_was_already_bad(self):
        self.assertFalse(suspects.is_suspect(signal(after=0, lasted=120, before=60)))


class TouchesTest(unittest.TestCase):
    def test_by_the_files(self):
        for path, name in (
            (OBSIDIAN, "obsidian"),
            ("kubernetes/workloads/immich/database/base/cluster.yaml", "immich-database"),
            ("kubernetes/values/loki.yaml", "loki"),
            ("kubernetes/apps/catalog/grocery-ops.yaml", "grocery-ops"),
        ):
            self.assertTrue(suspects.touches(release([path]), name), path)
        self.assertFalse(suspects.touches(release(), "immich"))
        self.assertFalse(suspects.touches(release([VERSIONS, "docs/adr/001-immich.md"]), "immich"))

    def test_by_the_title_of_a_version(self):
        for title, name in (
            ("chore(deps): update helm release argo-cd to v10.20.4", "argocd"),
            ("chore(deps): update helm release plugin-barman-cloud to v0.9.0", "barman-cloud-plugin"),
            ("chore(bernats-finances): update to v2.8.0", "bernats-finances"),
        ):
            self.assertTrue(suspects.touches(release([VERSIONS], title), name), title)
        self.assertFalse(suspects.touches(release(title="Move immich"), "immich"))


class SignalsTest(unittest.TestCase):
    def test_the_facts(self):
        bad = {
            ("application", "obsidian"): minutes(-10, -5) | minutes(5, 45),
            ("application", "immich"): minutes(44, 50),
            ("application", "loki"): minutes(-30, -20),
            ("journey", "notes"): minutes(6, 50),
        }
        found = {item.name: item for item in suspects.signals(release(), bad)}
        self.assertEqual(found["obsidian"], signal(before=5, together=1))
        self.assertEqual(found["notes"].together, 0)
        self.assertNotIn("loki", found)


class SuspectedTest(unittest.TestCase):
    def suspected(self, *pulls, rule=True):
        with (
            mock.patch.object(collect, "bad_around", return_value={("application", "obsidian"): minutes(5, 45)}),
            mock.patch.object(suspects, "is_suspect", return_value=rule),
        ):
            return collect.suspected(list(pulls), {}, NOW)

    def test_a_suspect(self):
        ((name, labels, value),) = self.suspected(release())
        self.assertEqual((name, labels["release"], labels["name"], value), ("suspect", "221", "obsidian", 2400))
        self.assertEqual(self.suspected(release(), rule=False), [])

    def test_not_what_someone_already_judged(self):
        fix = release(["README.md"], body="Fixes-release: #221", number=226, merged=MERGED + timedelta(hours=1))
        self.assertEqual(self.suspected(release(), fix), [])
        self.assertEqual(self.suspected(release(body="Why.\r\n\r\nRelease-ok: the node was restarting\r\n")), [])
        self.assertEqual(len(self.suspected(release(body="Release-ok:"))), 1)

    def test_not_what_the_cluster_cannot_tell(self):
        for pull in (release(["ansible/site.yaml"]), release(["README.md"]), release(merged=NOW - timedelta(hours=1)), release(merged=NOW - timedelta(days=30))):
            self.assertEqual(self.suspected(pull), [])

    def test_reads_prometheus(self):
        answers = [
            {"data": {"result": [{"metric": {"name": "obsidian"}, "values": [[MERGED.timestamp(), "1"]]}]}},
            {"data": {"result": [{"metric": {"sloth_service": "notes"}, "values": []}]}},
        ]
        with mock.patch.object(collect, "get", side_effect=answers), mock.patch.dict("os.environ", PROMETHEUS_URL="http://x"):
            found = collect.bad_around(MERGED)
        self.assertEqual(found, {("application", "obsidian"): {MERGED.replace(microsecond=0)}, ("journey", "notes"): set()})


if __name__ == "__main__":
    unittest.main()
