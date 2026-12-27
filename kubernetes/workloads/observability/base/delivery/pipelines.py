"""The runs of GitHub Actions as events for Loki and traces for Tempo (docs/adr/041). No network here.

A run and its jobs are the JSON of the REST API. One attempt of a run is the unit: it is sent whole, once, when it ends.
"""

import hashlib
from datetime import datetime

SERVICE = "github-actions"
# It only gathers the results of the other jobs: it fails with them, and would count each failure twice.
GATE = "ci-ok"
ERROR = 2


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def identifier(size: int, *parts) -> str:
    """The same for the same run, so that sending it again repeats nothing."""
    return hashlib.sha256("/".join(map(str, parts)).encode()).hexdigest()[: size * 2]


def ran(job: dict) -> bool:
    """False for a skipped job, and for the copy of an earlier attempt.

    "Re-run failed jobs" lists the ones that had passed again, with a new id and the times of the first attempt.
    """
    if job["conclusion"] == "skipped" or not job["started_at"] or not job["completed_at"]:
        return False
    return job["run_attempt"] == 1 or moment(job["started_at"]) >= moment(job["created_at"])


def attempts(repo: str, run: dict, jobs: list[dict], results: dict[int, str]) -> list[dict]:
    """Each attempt of a run that ended, with the jobs that ran in it. `results` is {attempt: its conclusion}."""
    found = []
    failed = set()
    for number in sorted({job["run_attempt"] for job in jobs}):
        own = [job for job in jobs if job["run_attempt"] == number and ran(job)]
        if own:
            found.append({
                "repo": repo, "run": run, "number": number, "result": results[number], "jobs": own,
                "start": min(moment(job["created_at"]) for job in own),
                "end": max(moment(job["completed_at"]) for job in own),
                # Failed, and then passed on the same commit with nothing changed.
                "flaky": {job["name"] for job in own if job["conclusion"] == "success"} & failed,
            })  # fmt: skip
        failed |= {job["name"] for job in own if job["conclusion"] in ("failure", "timed_out")}
    return found


def key(attempt: dict) -> tuple[str, str, str]:
    return attempt["repo"].split("/")[1], str(attempt["run"]["id"]), str(attempt["number"])


def seconds(start: datetime, end: datetime) -> float:
    # GitHub can write an end one second before the start.
    return max((end - start).total_seconds(), 0.0)


def nanos(when: datetime) -> str:
    return str(int(when.timestamp()) * 10**9)


def attributes(values: dict) -> list[dict]:
    kinds = {str: "stringValue", float: "doubleValue"}
    return [{"key": name, "value": {kinds[type(value)]: value}} for name, value in values.items()]


def resource(attempt: dict) -> dict:
    # Both become labels of Loki: each repository is a stream of its own.
    return {"attributes": attributes({"service.name": SERVICE, "service.namespace": key(attempt)[0]})}


def events(attempt: dict) -> list[dict]:
    """The log records of an attempt: one of each job, and at the end the one of the run, which marks it as sent.

    All have the time of its end. Loki refuses what is over an hour older than the newest line of the stream, and the
    first job of a long run would be.
    """
    run = attempt["run"]
    _, run_id, number = key(attempt)
    trace = identifier(16, attempt["repo"], run_id, number)
    common = {"workflow": run["name"], "run_id": run_id, "run_attempt": number, "run_result": attempt["result"], "run_event": run["event"], "branch": run["head_branch"] or ""}

    def record(text: str, result: str, span: str, values: dict) -> dict:
        return {
            "timeUnixNano": nanos(attempt["end"]), "severityText": "INFO" if result in ("success", "cancelled", "neutral") else "ERROR",
            "body": {"stringValue": text}, "traceId": trace, "spanId": span, "attributes": attributes({**common, "result": result, **values}),
        }  # fmt: skip

    found = []
    for job in attempt["jobs"]:
        if job["name"] == GATE:
            continue
        created, started, completed = (moment(job[field]) for field in ("created_at", "started_at", "completed_at"))
        duration = seconds(started, completed)
        values = {"event": "job", "job": job["name"], "duration_seconds": duration, "queue_seconds": seconds(created, started), "flaky": str(job["name"] in attempt["flaky"]).lower()}
        found.append(record(f"{run['name']} / {job['name']}: {job['conclusion']} in {duration:.0f}s", job["conclusion"], identifier(8, job["id"]), values))
    duration = seconds(attempt["start"], attempt["end"])
    values = {"event": "run", "duration_seconds": duration}
    found.append(record(f"{run['name']}: {attempt['result']} in {duration:.0f}s", attempt["result"], identifier(8, trace), values))
    return found


def spans(attempt: dict) -> list[dict]:
    """The trace of an attempt: the run, its jobs and their steps."""
    run = attempt["run"]
    _, run_id, number = key(attempt)
    trace = identifier(16, attempt["repo"], run_id, number)
    root = identifier(8, trace)

    def span(name: str, own: str, parent: str, start: datetime, end: datetime, result: str, values: dict) -> dict:
        found = {
            "traceId": trace, "spanId": own, "name": name, "kind": 1, "startTimeUnixNano": nanos(start), "endTimeUnixNano": nanos(max(start, end)),
            "attributes": attributes({"result": result, **values}),
        }  # fmt: skip
        if parent:
            found["parentSpanId"] = parent
        if result in ("failure", "timed_out"):
            found["status"] = {"code": ERROR}
        return found

    link = {"run_id": run_id, "run_attempt": number, "branch": run["head_branch"] or "", "url": f"{run['html_url']}/attempts/{number}"}
    found = [span(run["name"], root, "", attempt["start"], attempt["end"], attempt["result"], link)]
    for job in attempt["jobs"]:
        own = identifier(8, job["id"])
        found.append(span(job["name"], own, root, moment(job["started_at"]), moment(job["completed_at"]), job["conclusion"], {"url": job["html_url"]}))
        for step in job.get("steps") or []:
            if step["conclusion"] not in (None, "skipped") and step["started_at"] and step["completed_at"]:
                times = moment(step["started_at"]), moment(step["completed_at"])
                found.append(span(step["name"], identifier(8, job["id"], step["number"]), own, *times, step["conclusion"], {}))
    return found


def logs_body(sent: list[dict]) -> dict:
    """Oldest first: Loki takes the lines of a stream in this order."""
    ordered = sorted(sent, key=lambda attempt: attempt["end"])
    return {"resourceLogs": [{"resource": resource(ordered[0]), "scopeLogs": [{"scope": {"name": "delivery"}, "logRecords": [record for attempt in ordered for record in events(attempt)]}]}]}


def traces_body(sent: list[dict]) -> dict:
    return {"resourceSpans": [{"resource": resource(sent[0]), "scopeSpans": [{"scope": {"name": "delivery"}, "spans": [span for attempt in sent for span in spans(attempt)]}]}]}
