#!/usr/bin/env python3
"""What changed in the homelab since a moment, in a few lines. Read-only; for the Claude session on the laptop (docs/adr/040).

  homelab-health.py              the last 24 hours (the daily check)
  homelab-health.py --hours 6    another window
  homelab-health.py --pr 342     since that pull request was merged

It compares the window with the 7 days before it, so it also finds what no alert has a threshold for. All the reading
and the arithmetic happen here: a small model only has to read the result. Run it inside a clone, after a `git fetch`.
The first line is `OK` or `ATTENTION`; the exit code is 0 in both cases, and 1 when it could not look.
"""

import argparse
import json
import re
import subprocess
import sys
import time
import urllib.parse

PROMETHEUS = "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1"
BASELINE = "7d"
STEP = 300
MIB = 1024 * 1024
# A growth counts when it is large both in proportion and in absolute terms: a small container doubles easily.
MEMORY_RATIO, MEMORY_MIN = 1.5, 100 * MIB
CPU_RATIO, CPU_MIN = 2.0, 0.1
DISK_POINTS = 5
# This many containers restarting within 10 minutes is one event of the host or of k3s, not many problems.
BURST = 5
# Alerts of severity info that ended sooner than this, in minutes, are only counted.
SHORT = 30
STATES = ("NEW", "ONGOING", "ENDED")
MAX_LINES, MAX_SUBJECTS = 12, 5


def run(*command: str) -> str:
    return subprocess.run(command, check=True, capture_output=True, text=True, timeout=60).stdout


def prometheus(path: str, **parameters) -> list[dict]:
    query = urllib.parse.urlencode(parameters, quote_via=urllib.parse.quote)
    return json.loads(run("kubectl", "get", "--raw", f"{PROMETHEUS}/{path}?{query}"))["data"]["result"]


def values(query: str) -> dict[tuple, float]:
    """The result of an instant query, by its labels."""
    found = {}
    for series in prometheus("query", query=query):
        labels = {name: value for name, value in series["metric"].items() if name != "__name__"}
        found[tuple(sorted(labels.items()))] = float(series["value"][1])
    return found


def clock(moment: float) -> str:
    return time.strftime("%m-%d %H:%MZ", time.gmtime(moment))


def duration(minutes: float) -> str:
    return f"{minutes / 60:.0f}h" if minutes >= 120 else f"{minutes:.0f}m"


# The labels that identify the alert to Grafana, not to a person.
NOISE = {"alertname", "alertstate", "grafana_alertstate", "grafana_folder", "grafana_rule_uid", "severity"}


def alerts(window: int) -> list[str]:
    """Every alert that fired in the window, also the ones of severity `info`, which notify nobody."""
    # Without what tells two states of one alert apart, or it would count twice.
    selector = 'max without (alertstate, grafana_alertstate) (GRAFANA_ALERTS{alertstate="firing",heartbeat=""%s}%s)'
    fired = values(f"count_over_time({selector % ('', '')}[{window}s:{STEP}s])")
    now = values(selector % ("", ""))
    before = values(selector % ("", f" offset {window}s"))
    groups, short = {}, 0
    for key, samples in fired.items():
        labels, minutes = dict(key), samples * STEP / 60
        state = "ENDED" if key not in now else "ONGOING" if key in before else "NEW"
        severity, name = labels.get("severity", ""), labels.get("alertname")
        if source := labels.get("datasource_uid"):
            # Not the problem in the title of the rule: Grafana could not run its query.
            severity, name, labels = "info", f"Grafana could not query {source}, for these rules", {"rule": name}
        if state == "ENDED" and severity == "info" and minutes < SHORT:
            short += 1
            continue
        about = "/".join(value for name, value in labels.items() if name not in NOISE)
        groups.setdefault((state, severity, name), []).append((minutes, about))
    lines = []
    for (state, severity, name), found in sorted(
        groups.items(), key=lambda item: (STATES.index(item[0][0]), item[0][1] == "info", item[0][1], -max(item[1])[0])
    ):
        found.sort(reverse=True)
        subjects = ", ".join(about for _, about in found[:MAX_SUBJECTS]) + (f" +{len(found) - MAX_SUBJECTS}" if len(found) > MAX_SUBJECTS else "")
        lines.append(f"{state} [{severity}] {name}: {subjects} (it fired for {duration(found[0][0])} in total)")
    # Only a count, and only next to something else: on its own it is not worth a message.
    return [*lines, f"and {short} of severity info that ended in less than {SHORT} minutes"] if lines and short else lines


def restarts(start: int, now: int) -> list[str]:
    """Containers that restarted, with the ones that did it together as one line."""
    step = max(600, (now - start) // 500)
    query = f"sum(increase(kube_pod_container_status_restarts_total[{step}s]))"
    series = prometheus("query_range", query=query, start=start + step, end=now, step=step)
    points = [(float(moment), float(count)) for moment, count in (series[0]["values"] if series else [])]
    lines = [f"BURST: about {count:.0f} container restarts near {clock(moment)}" for moment, count in points if count >= BURST]
    each = values(f"sum by (namespace, container) (increase(kube_pod_container_status_restarts_total[{now - start}s])) > 0.5")
    # Outside a burst, or more than the bursts explain.
    limit = len(lines) + 0.5
    for key, count in sorted(each.items(), key=lambda item: -item[1]):
        if count > limit:
            labels = dict(key)
            lines.append(f"{labels.get('namespace')}/{labels.get('container')}: {count:.0f} restarts")
    return lines


def growth(window: int, query: str, ratio: float, minimum: float, show) -> list[str]:
    now = values(query % (f"{window}s", ""))
    before = values(query % (BASELINE, f" offset {window}s"))
    lines = []
    for key, value in now.items():
        old = before.get(key)
        if old and value > old * ratio and value - old > minimum:
            lines.append((old - value, f"{'/'.join(dict(key).values())}: {show(old)} -> {show(value)}"))
    return [text for _, text in sorted(lines)]


def memory(window: int) -> list[str]:
    query = 'max by (namespace, container) (avg_over_time(container_memory_rss{container!=""}[%s]%s))'
    return growth(window, query, MEMORY_RATIO, MEMORY_MIN, lambda value: f"{value / MIB:.0f}Mi")


def cpu(window: int) -> list[str]:
    query = 'sum by (namespace) (rate(container_cpu_usage_seconds_total{container!=""}[%s]%s))'
    return growth(window, query, CPU_RATIO, CPU_MIN, lambda value: f"{value:.2f} cores")


def disks(window: int) -> list[str]:
    select = 'system_filesystem_usage_bytes{mountpoint=~"/|/var/lib/homelab/disks/.+"%s}%s'
    by = "sum by (job, mountpoint)"
    query = f"100 * {by} ({select % (',state=\"used\"', '%s')}) / {by} ({select % ('', '%s')})"
    now, before = values(query % ("", "")), values(query % ((f" offset {window}s",) * 2))
    return [
        f"{'/'.join(dict(key).values())}: {before[key]:.0f}% -> {value:.0f}%"
        for key, value in now.items()
        if key in before and value - before[key] >= DISK_POINTS
    ]


def without_host_names(text: str) -> str:
    """The real names of the machines never go to a pull request or an issue: the `job` label is their public name."""
    for key in values("max by (host_name, job) (max_over_time(system_cpu_load_average_1m[1d]))"):
        labels = dict(key)
        if labels.get("host_name") and labels.get("job"):
            text = text.replace(labels["host_name"], labels["job"])
    return text


def applications(sha: str | None) -> list[str]:
    """Applications that are not fine now and, after a merge, the ones that do not have it yet."""
    lines = []
    for app in json.loads(run("kubectl", "-n", "argocd", "get", "applications", "-o", "json"))["items"]:
        status = app.get("status", {})
        sync, health = status.get("sync", {}), status.get("health", {}).get("status")
        problems = [state for state in (sync.get("status"), health) if state not in ("Synced", "Healthy")]
        if sha:
            revisions = [text for text in [sync.get("revision"), *(sync.get("revisions") or [])] if re.fullmatch(r"[0-9a-f]{40}", text or "")]
            # Exit 1 means "not an ancestor"; another code is a commit of another repository.
            if any(subprocess.run(["git", "merge-base", "--is-ancestor", sha, text], capture_output=True, check=False).returncode == 1 for text in revisions):
                problems.append("does not have the merge yet")
        if problems:
            lines.append(f"{app['metadata']['name']}: {', '.join(str(problem) for problem in problems)}")
    return lines


def merges(*options: str) -> list[tuple[str, int, str]]:
    """(commit, time, title) of what entered `main`."""
    log = run("git", "log", "origin/main", "--first-parent", "--format=%H%x09%ct%x09%s%x09%b%x00", *options)
    found = []
    for entry in filter(None, (text.strip() for text in log.split("\0"))):
        sha, moment, subject, body = (entry.split("\t", 3) + [""])[:4]
        merge = re.match(r"Merge pull request (#\d+)", subject)
        title = f"{merge[1]} {body.strip().splitlines()[0] if body.strip() else ''}" if merge else subject
        found.append((sha, int(moment), title.strip()))
    return found


def merged(number: int) -> tuple[str, int, str]:
    for commit in merges("-n", "500"):
        if re.search(rf"^#{number}\b|\(#{number}\)$", commit[2]):
            return commit
    raise SystemExit(f"#{number} is not in the last 500 merges of origin/main (run `git fetch origin main`)")


def main() -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--hours", type=int, default=24)
    group.add_argument("--pr", type=int)
    arguments = parser.parse_args()
    now = int(time.time())
    sha, start = None, now - arguments.hours * 3600
    if arguments.pr:
        sha, start, title = merged(arguments.pr)
    window = now - start
    if window < 900:
        raise SystemExit("Less than 15 minutes since the merge: too early to compare")
    sections = {
        "alerts": lambda: alerts(window),
        "restarts": lambda: restarts(start, now),
        "applications": lambda: applications(sha),
        "memory": lambda: memory(window),
        "cpu": lambda: cpu(window),
        "disk": lambda: disks(window),
    }
    report, failed = [], False
    for name, look in sections.items():
        try:
            lines = look()
        except (subprocess.SubprocessError, OSError, ValueError, KeyError) as error:
            # A check that did not run is not a check that passed.
            reason = (getattr(error, "stderr", None) or str(error)).strip().splitlines()
            lines, failed = [f"COULD NOT CHECK: {reason[-1][:200] if reason else type(error).__name__}"], True
        if lines:
            more = [f"  ... and {len(lines) - MAX_LINES} more"] if len(lines) > MAX_LINES else []
            report += [f"{name}:", *(f"  {line}" for line in lines[:MAX_LINES]), *more]
    try:
        report = without_host_names("\n".join(report)).splitlines()
    except (subprocess.SubprocessError, OSError, ValueError, KeyError):
        report, failed = ["COULD NOT CHECK: Prometheus did not give the names of the hosts, so the report is hidden"], True
    print(f"{'ATTENTION' if report else 'OK'} since {clock(start)}, now {clock(now)}" + (f", merge of {title}" if sha else ""))
    print("\n".join(report), end="\n" if report else "")
    recent = [(commit, moment, text) for commit, moment, text in merges(f"--since=@{start}") if commit != sha]
    if report and recent:
        print("merged in the window (a hint about the cause, not a proof):")
        print("\n".join(f"  {clock(moment)} {text}" for _, moment, text in recent[:MAX_LINES]))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
