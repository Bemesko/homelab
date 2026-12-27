#!/usr/bin/env python3
"""Reads the releases of the homelab and of its apps from GitHub and sends the numbers to the collector (docs/adr/041).

It keeps nothing: every run computes the last 12 months again, so a day without a run loses nothing.

  collect.py             sends the metrics to OTLP_ENDPOINT
  collect.py --dry-run   prints them

Environment: GITHUB_TOKEN (read-only), HOMELAB_REPO (owner/name), OTLP_ENDPOINT (http://host:4318).
Its output reaches Loki: names and counts only, nothing from inside a repository.
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import delivery

GRAPHQL = "https://api.github.com/graphql"
HISTORY = timedelta(days=365)
PAGE = 50
SECONDS = {"lead_time", "promotion_time", "recovery_time"}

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


def ask(query: str, repo: str, **variables) -> dict:
    owner, name = repo.split("/")
    headers = {"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "User-Agent": "homelab-delivery"}
    answer = post(GRAPHQL, {"query": query, "variables": {"owner": owner, "name": name, **variables}}, headers)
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


def releases_of(repo: str, since: datetime) -> list[tuple]:
    nodes = [node for node in pages(RELEASES_QUERY, repo, "createdAt", since) if not node["isDraft"] and not node["isPrerelease"]]
    return [(version, moment(node["publishedAt"])) for node in nodes if (version := delivery.version_of(node["tagName"]))]


def collect(repo: str, now: datetime) -> list[tuple[str, dict, float]]:
    # From the first day of a month: a month cut in the middle would show a wrong total.
    since = (now - HISTORY).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    files = ask(APPS_QUERY, repo)
    catalog = {entry["name"]: (entry["object"] or {}).get("text") or "" for entry in files["catalog"]["entries"]}
    apps = {
        name: {"repo": source, "pulls": pulls_of(source, since), "releases": releases_of(source, since)}
        for name, source in apps_in(files["values"]["text"], catalog).items()
    }
    pulls = pulls_of(repo, since)
    print(f"read {len(pulls)} pull requests of the homelab and {len(apps)} apps", file=sys.stderr)
    return delivery.measure(pulls, apps, now)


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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="print the metrics instead of sending them")
    dry_run = parser.parse_args().dry_run
    if not os.environ.get("GITHUB_TOKEN"):
        print("GITHUB_TOKEN is empty: the Secret github-delivery is missing (docs/adr/041)", file=sys.stderr)
        return 1
    points = collect(os.environ.get("HOMELAB_REPO", "Bemesko/homelab"), datetime.now(timezone.utc))
    if dry_run:
        for name, labels, value in points:
            print(f"{name}{json.dumps(labels)} {value:.0f}")
        return 0
    answer = post(f"{os.environ['OTLP_ENDPOINT']}/v1/metrics", otlp(points, time.time_ns()))
    # The collector answers 200 also when it refuses a part.
    if refused := int((answer.get("partialSuccess") or {}).get("rejectedDataPoints", 0)):
        print(f"the collector refused {refused} points", file=sys.stderr)
        return 1
    print(f"sent {len(points)} points", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
