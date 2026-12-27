"""The runs of GitHub Actions as events and traces (docs/adr/041). The runs are real ones, shortened."""

import pathlib
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "kubernetes/workloads/observability/base/delivery"))
import collect  # noqa: E402
import pipelines  # noqa: E402

REPO = "Bemesko/homelab"
NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
RUN = {"id": 52032434236, "name": "ci", "event": "pull_request", "head_branch": "claude/x", "run_attempt": 2, "conclusion": "success", "status": "completed", "html_url": "https://github.com/x", "updated_at": "2026-12-27T01:02:40Z"}
END = datetime(2026, 12, 27, 1, 2, 40, tzinfo=timezone.utc)


def job(number: int, attempt: int, name: str, conclusion: str, created: str, started: str, completed: str, steps=()) -> dict:
    times = {field: f"2026-12-27T{value}Z" for field, value in (("created_at", created), ("started_at", started), ("completed_at", completed))}
    return {"id": number, "run_attempt": attempt, "name": name, "conclusion": conclusion, "status": "completed", "html_url": "https://github.com/x/job", "steps": list(steps), **times}


# "Re-run failed jobs": only the e2e and ci-ok ran again, and GitHub lists the lint as a job of the second attempt too.
JOBS = [
    job(1, 1, "lint", "success", "00:36:20", "00:36:41", "00:38:07"),
    job(2, 1, "e2e / apps", "failure", "00:36:30", "00:36:36", "00:52:46"),
    job(3, 1, "pipelines", "skipped", "00:36:30", "00:36:30", "00:36:30"),
    job(4, 1, "ci-ok", "failure", "00:52:46", "00:53:08", "00:53:12"),
    job(5, 2, "e2e / apps", "success", "00:53:19", "00:53:24", "01:02:31"),
    job(6, 2, "lint", "success", "00:53:19", "00:36:41", "00:38:07"),
    job(7, 2, "pipelines", "skipped", "00:53:19", "00:53:19", "00:53:18"),
    job(8, 2, "ci-ok", "success", "01:02:31", "01:02:37", "01:02:40"),
]


def values(record: dict) -> dict:
    return {item["key"]: next(iter(item["value"].values())) for item in record["attributes"]}


class PipelinesTest(unittest.TestCase):
    def setUp(self):
        self.first, self.second = pipelines.attempts(REPO, RUN, JOBS, {1: "failure", 2: "success"})

    def test_a_job_counts_once(self):
        self.assertEqual([found["id"] for found in self.first["jobs"]], [1, 2, 4])
        self.assertEqual([found["id"] for found in self.second["jobs"]], [5, 8])

    def test_the_events_of_an_attempt(self):
        events = pipelines.events(self.first)
        self.assertEqual([(values(event)["event"], values(event).get("job"), values(event)["result"]) for event in events], [("job", "lint", "success"), ("job", "e2e / apps", "failure"), ("run", None, "failure")])
        self.assertEqual({event["timeUnixNano"] for event in events}, {pipelines.nanos(pipelines.moment("2026-12-27T00:53:12Z"))})
        lint = values(events[0])
        self.assertEqual((lint["duration_seconds"], lint["queue_seconds"], lint["flaky"], lint["run_result"]), (86, 21, "false", "failure"))

    def test_flaky_is_failed_and_then_passed(self):
        self.assertEqual([values(event).get("flaky") for event in pipelines.events(self.second)], ["true", None])

    def test_a_run_with_nothing_but_skipped_jobs_is_left_out(self):
        self.assertEqual(pipelines.attempts(REPO, RUN, [JOBS[2]], {1: "skipped"}), [])

    def test_the_trace(self):
        step = {"name": "Set up job", "number": 1, "conclusion": "success", "started_at": "2026-12-27T00:36:36Z", "completed_at": "2026-12-27T00:36:38Z"}
        first = {**self.first, "jobs": [{**JOBS[1], "steps": [step, {**step, "number": 2, "conclusion": "skipped"}]}]}
        run, e2e, setup = pipelines.spans(first)
        self.assertNotIn("parentSpanId", run)
        self.assertEqual((e2e["parentSpanId"], setup["parentSpanId"]), (run["spanId"], e2e["spanId"]))
        self.assertEqual((run["status"], e2e["status"], setup.get("status")), ({"code": 2}, {"code": 2}, None))
        self.assertEqual((len(run["traceId"]), len(run["spanId"])), (32, 16))
        # The event opens this trace, and sending the run again makes the same one. Another attempt has its own.
        self.assertEqual(pipelines.events(first)[0]["traceId"], run["traceId"])
        self.assertEqual(pipelines.spans(first)[0], run)
        self.assertNotEqual(pipelines.spans(self.second)[0]["traceId"], run["traceId"])


class SendTest(unittest.TestCase):
    def sent(self, known, run=RUN):
        found = []
        with (
            mock.patch.object(collect, "known_runs", return_value=known),
            mock.patch.object(collect, "runs_of", return_value=[run]),
            mock.patch.object(collect, "listed", return_value=JOBS),
            mock.patch.object(collect, "github", return_value={"conclusion": "failure"}),
            mock.patch.object(collect, "send", side_effect=lambda signal, body, refused: found.append((signal, body))),
            mock.patch("sys.stderr"),
        ):
            collect.send_pipelines([REPO], NOW, dry_run=False)
        return found

    def test_sends_the_traces_first_and_the_events_in_order(self):
        (first, _), (second, logs) = self.sent({})
        self.assertEqual((first, second), ("traces", "logs"))
        records = logs["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
        times = [int(record["timeUnixNano"]) for record in records]
        self.assertEqual(times, sorted(times))
        self.assertEqual([values(record)["run_attempt"] for record in records], ["1", "1", "1", "2", "2"])

    def test_sends_only_what_is_missing(self):
        run = str(RUN["id"])
        self.assertEqual(self.sent({("homelab", run, "1"): END, ("homelab", run, "2"): END}), [])
        records = self.sent({("homelab", run, "1"): END})[-1][1]["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
        self.assertEqual({values(record)["run_attempt"] for record in records}, {"2"})

    def test_sends_nothing_that_loki_would_refuse(self):
        later = END + timedelta(hours=2)
        self.assertEqual(self.sent({("homelab", "1", "1"): later}), [])
        self.assertTrue(self.sent({("grocery-ops", "1", "1"): later}))


if __name__ == "__main__":
    unittest.main()
