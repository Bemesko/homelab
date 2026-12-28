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
    facts = {"source": "application", "name": "obsidian", "relation": "own", "after": 5, "lasted": 40, "before": 0, "together": 0, **changes}
    return suspects.Signal(**{key: timedelta(minutes=value) if key in ("after", "lasted", "before") else value for key, value in facts.items()})


class RuleTest(unittest.TestCase):
    def test_suspects(self):
        for changes in ({}, {"after": 100, "lasted": 15}, {"together": 2}, {"relation": "depends", "after": 30}, {"source": "journey", "lasted": 10}):
            self.assertTrue(suspects.is_suspect(signal(**changes)), changes)

    def test_not_suspects(self):
        for why, changes in {
            "nothing to do with it": {"relation": "unrelated"},
            "a slow deploy": {"lasted": 14},
            "a slow sync": {"source": "sync", "lasted": 29},
            "a short failure of a journey": {"source": "journey", "lasted": 9},
            "already bad": {"after": 0, "before": 60},
            "a stall of the node": {"together": 3},
            "too late to be the shared part": {"relation": "depends", "after": 31},
        }.items():
            self.assertFalse(suspects.is_suspect(signal(**changes)), why)


class RelationTest(unittest.TestCase):
    KNOWN = {"argocd", "barman-cloud-plugin", "bernats-finances", "grocery-ops", "grocery-ops-platform", "immich", "loki"}

    def relation(self, files, source, name, title="Change it"):
        return suspects.relation(release(files, title), source, name, self.KNOWN)

    def test_its_own(self):
        for path, source, name in (
            (OBSIDIAN, "application", "obsidian"),
            (OBSIDIAN, "journey", "notes"),
            (OBSIDIAN, "pod", "obsidian/obsidian"),
            ("kubernetes/workloads/immich/database/base/cluster.yaml", "sync", "immich-database"),
            ("kubernetes/values/loki.yaml", "pod", "observability/loki"),
            ("kubernetes/values/cloudnative-pg.yaml", "pod", "cnpg-system/cloudnative-pg"),
            ("kubernetes/apps/catalog/grocery-ops.yaml", "application", "grocery-ops-platform"),
            ("kubernetes/workloads/apps/grocery-ops/kustomization.yaml", "journey", "grocery-ops"),
        ):
            self.assertEqual(self.relation([path], source, name), "own", (path, source, name))

    def test_by_the_title_of_a_version(self):
        for title, name in (
            ("chore(deps): update helm release argo-cd to v10.20.4", "argocd"),
            ("chore(deps): update helm release plugin-barman-cloud to v0.9.0", "barman-cloud-plugin"),
            ("chore(bernats-finances): update to v2.8.0", "bernats-finances"),
        ):
            self.assertEqual(self.relation([VERSIONS], "application", name, title), "own", title)
        self.assertEqual(self.relation([OBSIDIAN], "application", "immich", "Move immich"), "unrelated")

    def test_what_it_needs(self):
        self.assertEqual(self.relation(["kubernetes/values/tailscale-operator.yaml"], "journey", "photos"), "depends")
        for name in ("grocery-ops", "grocery-ops-platform"):
            self.assertEqual(self.relation(["kubernetes/platform/app/templates/ingress.yaml"], "application", name), "depends")
        self.assertEqual(self.relation(["kubernetes/values/loki.yaml"], "pod", "observability/grafana"), "depends")

    def test_unrelated(self):
        for path, source, name in (
            (OBSIDIAN, "application", "immich"),
            (OBSIDIAN, "journey", "photos"),
            ("kubernetes/values/loki.yaml", "journey", "photos"),
            ("docs/adr/001-immich.md", "application", "immich"),
            # They deploy the others, which go on without them.
            ("kubernetes/values/argocd.yaml", "journey", "photos"),
            ("kubernetes/apps/templates/reloader.yaml", "journey", "photos"),
            # Only of the apps of the catalog.
            ("kubernetes/platform/app/templates/ingress.yaml", "journey", "photos"),
        ):
            self.assertEqual(self.relation([path], source, name), "unrelated", (path, source, name))

    def test_the_names_are_of_this_repository(self):
        """A new journey or a renamed Application has to change the tables too, or its problems find no release."""
        root = pathlib.Path(__file__).parents[2] / "kubernetes"
        applications = {path.stem for path in [*root.glob("apps/templates/*.yaml"), *root.glob("apps/catalog/*.yaml")]}
        applications |= set(collect.apps_in((root / "apps/values.yaml").read_text(), {}))
        named = set.union(suspects.SHARED, suspects.OBSERVABILITY, *suspects.JOURNEYS.values())
        self.assertEqual(named - applications, set())
        specs = [path for path in root.glob("workloads/observability/base/slos/specs/*.yaml") if 'tier: "journey"' in path.read_text()]
        self.assertTrue(specs)
        self.assertEqual({path.stem for path in specs} - applications - set(suspects.JOURNEYS), set())


class SignalsTest(unittest.TestCase):
    def test_the_facts(self):
        bad = {
            ("application", "obsidian"): minutes(-10, -5) | minutes(5, 45),
            ("application", "obsidian-extra"): minutes(5, 45),
            ("application", "immich"): minutes(10, 50),
            # Bad at the same time, but it began later: another problem.
            ("application", "nextcloud"): minutes(11, 45),
            ("application", "loki"): minutes(-30, -20),
            ("journey", "notes"): minutes(6, 50),
        }
        found = {item.name: item for item in suspects.signals(release(), bad, set())}
        # Its own other half does not look like a stall of the node.
        self.assertEqual(found["obsidian"], signal(before=5, together=1))
        self.assertEqual((found["notes"].relation, found["notes"].together), ("own", 0))
        self.assertNotIn("loki", found)

    def test_the_longest_stretch(self):
        self.assertEqual(suspects.longest(minutes(1, 5) | minutes(10, 14)), timedelta(minutes=4))
        # A crash loop: two of every three minutes waiting.
        self.assertEqual(suspects.longest({MERGED + timedelta(minutes=at) for at in range(30) if at % 3}), timedelta(minutes=29))

    def test_the_summary(self):
        found = [signal(name=f"x{at}", relation="depends", after=at) for at in range(4)] + [signal()]
        self.assertEqual(suspects.summary(found), "obsidian (application), x0 (application), x1 (application), x2 (application) and 1 more")

    def test_the_line_of_a_dry_run(self):
        self.assertEqual(suspects.line(signal()), "application obsidian own: after 5 for 40, before 0, together 0")

    def test_the_closest_release(self):
        first, second = release(number=1), release(number=2, merged=MERGED + timedelta(minutes=10))
        third = release(number=3, merged=MERGED + timedelta(minutes=30))

        def left(*suspected):
            return [pull["number"] for pull, _ in suspects.closest(list(suspected))]

        # The problem began 20 minutes after the first: before the third.
        self.assertEqual(left((first, signal(after=20)), (second, signal(after=10)), (third, signal(after=0))), [2, 3])
        self.assertEqual(left((first, signal(after=20)), (second, signal(after=10, relation="depends"))), [1, 2])
        self.assertEqual(left((first, signal(after=20)), (second, signal(after=10, name="immich"))), [1, 2])


class SuspectedTest(unittest.TestCase):
    def suspected(self, *pulls, rule=True):
        with (
            mock.patch.object(collect, "bad_around", return_value={("application", "obsidian"): minutes(5, 45)}),
            mock.patch.object(collect, "prometheus", return_value=[{"metric": {"name": "obsidian"}}]),
            mock.patch.object(suspects, "is_suspect", return_value=rule),
        ):
            return collect.suspected(list(pulls), {}, NOW)

    def test_a_suspect(self):
        ((name, labels, value),) = self.suspected(release())
        self.assertEqual((name, labels["release"], labels["what"], labels["relation"], value), ("suspect", "221", "obsidian (application)", "own", 2400))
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
        def answer(*series):
            return {"data": {"result": [{"metric": labels, "values": [[(MERGED + timedelta(minutes=at)).timestamp(), "1"]]} for labels, at in series]}}

        pods = [({"namespace": "immich", "pod": f"immich-server-{suffix}"}, at) for at, suffix in enumerate(("7d9f8b6c5d-x2x4z", "84c6bbd9f7-abcde"))]
        answers = [answer(({"name": "obsidian"}, 0)), answer(), answer(*pods, ({"namespace": "observability", "pod": "loki-0"}, 0)), answer(({"sloth_service": "notes"}, 0))]
        with mock.patch.object(collect, "get", side_effect=answers), mock.patch.dict("os.environ", PROMETHEUS_URL="http://x"):
            found = collect.bad_around(MERGED)
        self.assertEqual({key: len(value) for key, value in found.items()}, {("application", "obsidian"): 1, ("pod", "immich/immich-server"): 2, ("pod", "observability/loki"): 1, ("journey", "notes"): 1})


if __name__ == "__main__":
    unittest.main()
