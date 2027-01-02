#!/usr/bin/env python3
"""Reads the releases and the pipelines of the homelab and of its apps from GitHub, for the collector (docs/adr/041).

It keeps nothing. The numbers of the releases are the last 12 months, computed again on every run. Of the pipelines it
sends what Loki does not have yet, up to 6 days back: a day without a run loses nothing. The suspects are the releases
of the last 30 days after which the cluster looked worse, by what Prometheus still has.

  collect.py             sends to OTLP_ENDPOINT
  collect.py --dry-run   prints the metrics, how many runs it would send, and what was bad after each release

Environment: GITHUB_TOKEN (read-only), HOMELAB_REPO (owner/name), OTLP_ENDPOINT (http://host:4318),
LOKI_URL (http://host:3100; only asked), PROMETHEUS_URL (http://host; only asked).
Its output reaches Loki: names and counts only, nothing from inside a repository.
"""

import argparse
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import delivery
import pipelines
import suspects

REST = "https://api.github.com/repos"
GRAPHQL = "https://api.github.com/graphql"
HISTORY = timedelta(days=365)
PAGE = 50
# Before each new try of a reading of GitHub, in seconds.
RETRY_WAITS = (2, 8)
# The answers of GitHub that pass by themselves.
PASSING = {502, 503, 504}
# Loki refuses lines older than 7 days (reject_old_samples_max_age).
RUNS_DAYS = 6
# Loki refuses a line that is older than the newest of its stream by more than this (half of max_chunk_age).
LATE = timedelta(hours=1)
# Of runs, in one request with their traces.
BATCH = 20
SECONDS = {"last_use_timestamp", "lead_time", "new_app_time", "promotion_time", "recovery_time", "restore_passed_timestamp", "suspect"}

# What was bad, minute by minute. The names of the series come from the alerts of the same things (base/alerts).
# [90s]: a sample comes every 60s, and without a range Prometheus repeats the last one for 5 minutes.
# Not `root`: it is only as good as the Applications it creates, which are here too.
BAD = {
    "application": 'count by (name) (last_over_time(argocd_app_info{health_status="Degraded",name!="root"}[90s]))',
    # A paused Application is out of sync because someone wants it so.
    "sync": 'count by (name) (last_over_time(argocd_app_info{sync_status!="Synced",name!="root"}[90s])) unless on (name) (max by (name) (homelab_argocd_app_paused) == 1)',
    # The other reasons (ContainerCreating, PodInitializing) are of any pod that starts.
    "pod": 'max by (namespace, pod) (last_over_time(kube_pod_container_status_waiting_reason{reason=~"CrashLoopBackOff|.*Err.*|ImagePullBackOff|InvalidImageName"}[90s])) > 0',
    # While the laptop or the NAS does not answer (tier="platform"), the journeys fail with it: no release did that.
    "journey": """
        max by (sloth_service) (slo:sli_error:ratio_rate5m{tier="journey"} / on(sloth_id) group_left slo:error_budget:ratio) > 14.4
        unless on() (max(slo:sli_error:ratio_rate5m{tier="platform"} / on(sloth_id) group_left slo:error_budget:ratio) > 14.4)
    """,
}
APPLICATIONS = "count by (name) (last_over_time(argocd_app_info[30d]))"
# What a Deployment, a StatefulSet or a Job adds to its name: another at each release.
POD_SUFFIX = re.compile(r"-[0-9a-f]{6,10}-[a-z0-9]{5}$|-[0-9]+(-[a-z0-9]{5})?$|-[a-z0-9]{5}$")

APPS_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    values: object(expression: "HEAD:kubernetes/apps/values.yaml") { ... on Blob { text } }
    catalog: object(expression: "HEAD:kubernetes/apps/catalog") {
      ... on Tree { entries { name object { ... on Blob { text } } } }
    }
  }
}"""

# At most 100 files of each pull request: enough to tell its kind.
PULLS_QUERY = """
query($owner: String!, $name: String!, $size: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    page: pullRequests(states: MERGED, baseRefName: "main", first: $size, after: $after,
                       orderBy: {field: UPDATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title body headRefName mergedAt updatedAt
        mergeCommit { oid }
        commits(first: 1) { nodes { commit { authoredDate } } }
        files(first: 100) { nodes { path } }
      }
    }
  }
}"""

OPEN_QUERY = """
query($owner: String!, $name: String!, $size: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    page: pullRequests(states: OPEN, first: $size, after: $after, orderBy: {field: CREATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes { headRefName createdAt }
    }
  }
}"""

CREATED_QUERY = "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { createdAt } }"

# Printed by the role postgres_restore at the end of a drill that passed (docs/adr/035). Loki keeps 14 days.
DRILLS = '{service_name="control-node"} |= `restore drill passed: app=`'
DRILL = re.compile(r"restore drill passed: app=([\w-]+)")
LOKI_BACK = timedelta(days=13)

# What only a person does, for the key result of the household (docs/adr/042). The apps on the phones also sync alone, so
# an upload or a listing of files is not here. Only the time of the last line leaves this file, never who or what.
USES = {
    "files": r"""{service_name="nextcloud",k8s_container_name="nextcloud"}
        |~ `"GET /ocs/v2.php/apps/(recommendations|user_status)/|"GET /index.php/(core/preview|apps/)|"(DELETE|MOVE|MKCOL) /remote.php/`
        != `kube-probe` != `Go-http-client` != `curl/`""",
    # Someone opened the desktop in the browser. The space keeps `disconnected (` out.
    "notes": '{service_name="obsidian",service_namespace=~"obsidian|natsidian"} |~ `INFO:ws:Client .* connected \\(`',
    # Written by the automation household_use (kubernetes/workloads/home-assistant/base/configuration.yaml).
    "home": '{service_name="home-assistant"} |= `a person used Home Assistant`',
}

RELEASES_QUERY = """
query($owner: String!, $name: String!, $size: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    page: releases(first: $size, after: $after, orderBy: {field: CREATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes { tagName isDraft isPrerelease publishedAt createdAt }
    }
  }
}"""


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def post(url: str, body: dict, headers: dict | None = None) -> dict:
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read() or b"{}")


def get(url: str, headers: dict | None = None, **parameters) -> dict:
    request = urllib.request.Request(f"{url}?{urllib.parse.urlencode(parameters)}", headers=headers or {})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def retried(read: Callable[[], dict]) -> dict:
    """Tries a reading again when the network or GitHub failed for a moment. Never for what sends: it could arrive twice."""
    for wait in RETRY_WAITS:
        try:
            return read()
        # OSError: timeouts, connections that drop, and urllib's errors. IncompleteRead: an answer cut in the middle.
        except (OSError, http.client.IncompleteRead) as error:
            if isinstance(error, urllib.error.HTTPError) and error.code not in PASSING:
                raise
            print(f"GitHub: {type(error).__name__}, again in {wait}s", file=sys.stderr)
            time.sleep(wait)
    return read()


def github(path: str, **parameters) -> dict:
    headers = {"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "User-Agent": "homelab-delivery"}
    return retried(lambda: get(f"{REST}/{path}", headers, **parameters))


def listed(path: str, field: str, **parameters) -> list[dict]:
    found = []
    for page in range(1, 11):  # GitHub gives at most 1000
        items = github(path, per_page=100, page=page, **parameters)[field]
        found += items
        if len(items) < 100:
            break
    return found


def ask(query: str, repo: str, **variables) -> dict:
    owner, name = repo.split("/")
    headers = {"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "User-Agent": "homelab-delivery"}
    body = {"query": query, "variables": {"owner": owner, "name": name, **variables}}
    answer = retried(lambda: post(GRAPHQL, body, headers))
    # GraphQL answers 200 with the errors inside, and the part of the data that it could read.
    if answer.get("errors") or not (answer.get("data") or {}).get("repository"):
        kinds = {error.get("type", "unknown") for error in answer.get("errors", [])}
        raise RuntimeError(f"GitHub did not answer about {repo}: {', '.join(sorted(kinds)) or 'no data'}")
    return answer["data"]["repository"]


def pages(query: str, repo: str, until: str, since: datetime):
    """Every node whose date in the field `until` is after `since`; the query brings the newest first."""
    after = None
    while True:
        page = ask(query, repo, size=PAGE, after=after)["page"]
        for node in page["nodes"]:
            if moment(node[until]) < since:
                return
            yield node
        if not page["pageInfo"]["hasNextPage"]:
            return
        after = page["pageInfo"]["endCursor"]


def apps_in(values: str, catalog: dict[str, str]) -> dict[str, str]:
    """{app: owner/repo}, from the catalog and from `apps:` of values.yaml: a new app needs no change here."""
    address = r"repoURL: https://github\.com/(\S+)"
    found = {name.removesuffix(".yaml"): re.search(rf"^{address}", text, re.MULTILINE) for name, text in catalog.items() if name.endswith(".yaml")}
    block = re.search(r"^apps:[^\n]*\n((?:[ #][^\n]*\n|\n)*)", values, re.MULTILINE)
    entries = re.findall(rf"^  ([\w-]+):[^\n]*\n(?:    [^\n]*\n)*?    {address}", block.group(1) if block else "", re.MULTILINE)
    return {name: match.group(1) for name, match in found.items() if match} | dict(entries)


def pull(node: dict) -> dict:
    commits = node["commits"]["nodes"]
    merged = moment(node["mergedAt"])
    return {
        "number": node["number"],
        "title": node["title"],
        "body": node["body"] or "",
        "branch": node["headRefName"],
        "merged": merged,
        # A rebase can leave the first commit with a date after the merge.
        "first_commit": min(moment(commits[0]["commit"]["authoredDate"]), merged) if commits else merged,
        "oid": (node["mergeCommit"] or {}).get("oid", ""),
        "files": [file["path"] for file in (node["files"] or {"nodes": []})["nodes"]],
    }


def pulls_of(repo: str, since: datetime) -> list[dict]:
    return [found for found in map(pull, pages(PULLS_QUERY, repo, "updatedAt", since)) if found["merged"] >= since]


def open_pulls_of(repo: str) -> list[tuple[str, datetime]]:
    """(branch, when it was opened) of each pull request that waits."""
    ever = datetime.min.replace(tzinfo=timezone.utc)
    return [(node["headRefName"], moment(node["createdAt"])) for node in pages(OPEN_QUERY, repo, "createdAt", ever)]


def releases_of(repo: str, since: datetime) -> list[tuple]:
    nodes = [node for node in pages(RELEASES_QUERY, repo, "createdAt", since) if not node["isDraft"] and not node["isPrerelease"]]
    return [(version, moment(node["publishedAt"])) for node in nodes if (version := delivery.version_of(node["tagName"]))]


def runs_of(repo: str, now: datetime) -> list[dict]:
    """The runs that ended, asked day by day: a week of them is over the 1000 of one search."""
    days = [f"{now - timedelta(days=back):%Y-%m-%d}" for back in range(RUNS_DAYS + 1)]
    found = [run for day in days for run in listed(f"{repo}/actions/runs", "workflow_runs", created=day)]
    return [run for run in found if run["status"] == "completed"]


def known_runs(now: datetime) -> dict[tuple[str, str, str], datetime]:
    """{(repository, run, attempt): its end} of what Loki has."""
    query = f'{{service_name="{pipelines.SERVICE}"}} | event="run"'
    found = {}
    for back in range(RUNS_DAYS + 2):
        end = now - timedelta(days=back)
        window = {"start": int((end - timedelta(days=1)).timestamp()) * 10**9, "end": int(end.timestamp()) * 10**9}
        answer = get(f"{os.environ['LOKI_URL']}/loki/api/v1/query_range", query=query, limit=5000, **window)
        for stream in answer["data"]["result"]:
            labels = stream["stream"]
            end = datetime.fromtimestamp(int(stream["values"][0][0]) // 10**9, timezone.utc)
            found[labels["service_namespace"], labels["run_id"], labels["run_attempt"]] = end
    return found


def lines(query: str, now: datetime, limit: int) -> list[tuple[int, str]]:
    """(seconds, line) of what Loki has, the newest first when the limit cuts."""
    window = {"start": int((now - LOKI_BACK).timestamp()) * 10**9, "end": int(now.timestamp()) * 10**9}
    answer = get(f"{os.environ['LOKI_URL']}/loki/api/v1/query_range", query=query, limit=limit, direction="backward", **window)
    return [(int(at) // 10**9, line) for stream in answer["data"]["result"] for at, line in stream["values"]]


def last_uses(now: datetime) -> list[tuple[str, dict, float]]:
    """When a person last used each service."""
    found = {service: lines(query, now, 1) for service, query in USES.items()}
    return [("last_use_timestamp", {"service": service}, max(at for at, _ in used)) for service, used in found.items() if used]


def restores(now: datetime) -> list[tuple[str, dict, float]]:
    """When the last drill of each database passed."""
    last = {}
    for at, line in lines(DRILLS, now, 1000):
        for app in DRILL.findall(line):
            last[app] = max(at, last.get(app, 0))
    return [("restore_passed_timestamp", {"app": app}, at) for app, at in sorted(last.items())]


def attempts_of(repo: str, run: dict) -> list[dict]:
    jobs = [job for job in listed(f"{repo}/actions/runs/{run['id']}/jobs", "jobs", filter="all") if job["status"] == "completed"]
    last = run["run_attempt"]
    # The run has the result of its last attempt only.
    results = {number: github(f"{repo}/actions/runs/{run['id']}/attempts/{number}")["conclusion"] for number in range(1, last)}
    return pipelines.attempts(repo, run, jobs, {**results, last: run["conclusion"]})


def send_pipelines(repos: list[str], now: datetime, dry_run: bool) -> None:
    known = known_runs(now)
    for repo in repos:
        name = repo.split("/")[1]
        # What is older than the newest line would be refused. It is also there already, even if the answer does not
        # have it: Loki shows an old line only after writing it to disk, half an hour later.
        ends = [end - LATE for (known_repo, _, _), end in known.items() if known_repo == name]
        oldest = max([now - timedelta(days=RUNS_DAYS), *ends])
        missing = [run for run in runs_of(repo, now) if pipelines.moment(run["updated_at"]) > oldest and (name, str(run["id"]), str(run["run_attempt"])) not in known]
        # Up to 6 jobs at a time: the first time there are a thousand runs to ask about.
        with ThreadPoolExecutor(6) as pool:
            found = [attempt for attempts in pool.map(lambda run: attempts_of(repo, run), missing) for attempt in attempts]
        new = [attempt for attempt in found if attempt["end"] > oldest and pipelines.key(attempt) not in known]
        print(f"{name}: {len(new)} new runs", file=sys.stderr)
        if new and not dry_run:
            # The events last, and in one request: they are what says that the run was sent, and Loki wants them in order.
            for start in range(0, len(new), BATCH):
                send("traces", pipelines.traces_body(new[start : start + BATCH]), "rejectedSpans")
            send("logs", pipelines.logs_body(new), "rejectedLogRecords")


def prometheus(path: str, **parameters) -> list[dict]:
    return get(f"{os.environ['PROMETHEUS_URL']}/api/v1/{path}", **parameters)["data"]["result"]


def name_in(labels: dict[str, str]) -> str:
    if "pod" in labels:
        return f"{labels['namespace']}/{POD_SUFFIX.sub('', labels['pod'])}"
    return labels.get("name") or labels["sloth_service"]


def bad_around(merged: datetime) -> dict[tuple[str, str], set[datetime]]:
    """{(source, name): the minutes in which it was bad}, from an hour before a merge until two hours after it."""
    window = {"start": int((merged - suspects.BEFORE).timestamp()), "end": int((merged + suspects.AFTER).timestamp()), "step": int(suspects.STEP.total_seconds())}
    found = {}
    for source, query in BAD.items():
        for series in prometheus("query_range", query=query, **window):
            # The old pod and the new one are the same workload.
            minutes = found.setdefault((source, name_in(series["metric"])), set())
            minutes |= {datetime.fromtimestamp(float(at), timezone.utc) for at, _ in series["values"]}
    return found


def suspected(pulls: list[dict], apps: dict[str, dict], now: datetime, show=lambda *_: None) -> list[tuple[str, dict, float]]:
    """One point for each suspect that nobody declared as failed, or as fine. Its value is the longest time something was bad."""
    repos = {name: app["repo"] for name, app in apps.items()}
    broken, _ = delivery.outcome(pulls, apps)
    known = {series["metric"]["name"] for series in prometheus("query", query=APPLICATIONS)}
    kinds, candidates = {}, []
    for release in pulls:
        kind = delivery.kind_of(release["title"], release["branch"], release["files"], repos)
        # Only when the two hours are over, and as far back as Prometheus goes.
        if kind not in suspects.KINDS or not suspects.AFTER <= now - release["merged"] <= delivery.WINDOW - suspects.BEFORE:
            continue
        kinds[release["number"]] = kind
        for signal in suspects.signals(release, bad_around(release["merged"]), known):
            suspect = suspects.is_suspect(signal)
            show(release["number"], release["number"] in broken, signal, suspect)
            if suspect:
                candidates.append((release, signal))
    # The ones already judged leave only after this: they explain a problem better than their neighbours.
    reasons = defaultdict(list)
    for release, signal in suspects.closest(candidates):
        reasons[release["number"]].append(signal)
    points = []
    for release in pulls:
        number = release["number"]
        if number in reasons and number not in broken and not suspects.dismissed(release):
            found = reasons[number]
            labels = {
                "release": str(number), "title": release["title"], "kind": kinds[number], "merged": f"{release['merged']:%Y-%m-%d %H:%M}",
                "what": suspects.summary(found), "relation": min((signal.relation for signal in found), key=suspects.RELATIONS.index),
            }  # fmt: skip
            points.append(("suspect", labels, max(signal.lasted for signal in found).total_seconds()))
    return points


def collect(repo: str, now: datetime) -> tuple[list[dict], dict[str, dict]]:
    """The pull requests of the homelab, and its apps with theirs."""
    # From the first day of a month: a month cut in the middle would show a wrong total.
    since = (now - HISTORY).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    files = ask(APPS_QUERY, repo)
    catalog = {entry["name"]: (entry["object"] or {}).get("text") or "" for entry in files["catalog"]["entries"]}
    apps = {
        name: {"repo": source, "created": moment(ask(CREATED_QUERY, source)["createdAt"]), "catalog": f"{name}.yaml" in catalog, "pulls": pulls_of(source, since), "releases": releases_of(source, since)}
        for name, source in apps_in(files["values"]["text"], catalog).items()
    }
    pulls = pulls_of(repo, since)
    print(f"read {len(pulls)} pull requests of the homelab and {len(apps)} apps", file=sys.stderr)
    return pulls, apps


def otlp(points: list[tuple[str, dict, float]], now_ns: int) -> dict:
    """The body of an OTLP/HTTP request, in JSON."""
    metrics = {}
    for name, labels, value in points:
        metric = metrics.setdefault(name, {"name": f"homelab.delivery.{name}", "gauge": {"dataPoints": []}})
        if name in SECONDS:
            metric["unit"] = "s"  # Prometheus adds it to the name
        attributes = [{"key": key, "value": {"stringValue": text}} for key, text in labels.items()]
        metric["gauge"]["dataPoints"].append({"attributes": attributes, "timeUnixNano": str(now_ns), "asDouble": float(value)})
    resource = {"attributes": [{"key": "service.name", "value": {"stringValue": "delivery"}}]}
    return {"resourceMetrics": [{"resource": resource, "scopeMetrics": [{"scope": {"name": "delivery"}, "metrics": list(metrics.values())}]}]}


def send(signal: str, body: dict, refused: str) -> None:
    answer = post(f"{os.environ['OTLP_ENDPOINT']}/v1/{signal}", body)
    # The collector answers 200 also when it refuses a part.
    if count := int((answer.get("partialSuccess") or {}).get(refused, 0)):
        raise RuntimeError(f"the collector refused {count} of the {signal}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="print the metrics instead of sending them")
    dry_run = parser.parse_args().dry_run
    if not os.environ.get("GITHUB_TOKEN"):
        print("GITHUB_TOKEN is empty: the Secret github-delivery is missing (docs/adr/041)", file=sys.stderr)
        return 1
    now = datetime.now(timezone.utc)
    repo = os.environ.get("HOMELAB_REPO", "Bemesko/homelab")
    pulls, apps = collect(repo, now)
    points = delivery.measure(pulls, apps, now) + delivery.platform(open_pulls_of(repo), apps, now) + delivery.newest_app(pulls, apps)
    if dry_run:
        for name, labels, value in points:
            print(f"{name}{json.dumps(labels)} {value:.0f}")
    else:
        send("metrics", otlp(points, time.time_ns()), "rejectedDataPoints")
        print(f"sent {len(points)} points", file=sys.stderr)
    # After the releases: a problem in one of these does not stop them.
    points = restores(now) + last_uses(now)
    if dry_run:
        for name, labels, value in points:
            print(f"{name}{json.dumps(labels)} {value:.0f}")
    elif points:
        send("metrics", otlp(points, time.time_ns()), "rejectedDataPoints")
    send_pipelines([repo, *(app["repo"] for app in apps.values())], now, dry_run)
    if dry_run:
        def show(number: int, failed: bool, signal: suspects.Signal, suspect: bool) -> None:
            if signal.relation != suspects.UNRELATED:
                print(f"#{number} {'failed' if failed else 'worked'} {'SUSPECT' if suspect else 'fine'} {suspects.line(signal)}")

        for _, labels, _ in suspected(pulls, apps, now, show):
            print(f"listed: #{labels['release']} {labels['what']}")
    else:
        points = suspected(pulls, apps, now)
        if points:
            send("metrics", otlp(points, time.time_ns()), "rejectedDataPoints")
        print(f"{len(points)} suspects", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
