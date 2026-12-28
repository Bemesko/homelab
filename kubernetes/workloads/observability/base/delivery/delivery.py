"""What counts as a release of the homelab, and what the numbers about them mean (docs/adr/041). No network here.

A pull request is a dict: number, title, body, branch, first_commit, merged (both datetimes), oid (the merge commit)
and files.
"""

import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

KINDS = ("app", "dependency", "platform", "host")
QUANTILES = (0.5, 0.9)
WINDOW = timedelta(days=30)
# Until the day before, the version of an app came with a push to `main`, which no pull request shows: an older release
# would seem to wait for days until the first pull request.
APPS_SINCE = datetime(2026, 11, 24, tzinfo=timezone.utc)

# Under these the files are deployed: by ArgoCD, or by `make apply`.
DEPLOYED = {"kubernetes/": "platform", "ansible/": "host"}
NOT_DEPLOYED = re.compile(r"\.md$|/(tests|ci)/|^ansible/inventory/")
VERSION = re.compile(r"\bv(\d+(?:\.\d+){0,2})\b")

# An app is new when its repository is newer than this. The others came before the catalog, or tested it.
NEW_APPS_SINCE = datetime(2026, 12, 28, tzinfo=timezone.utc)
CATALOG = "kubernetes/apps/catalog"

COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
# \r: a description edited in the browser has the line ends of Windows.
DECLARED = re.compile(r"^[ \t]*fixes-release:[ \t]*(.*?)[ \t\r]*$", re.IGNORECASE | re.MULTILINE)
REFERENCE = re.compile(r"(?:[\w.-]+/([\w.-]+))?#(\d+)")
# What GitHub writes when someone presses "Revert", and what `git revert` does.
REVERTS = re.compile(r"^Reverts (?:[\w.-]+/([\w.-]+))?#(\d+)\s*$", re.IGNORECASE | re.MULTILINE)
REVERTS_COMMIT = re.compile(r"This reverts commit ([0-9a-f]{7,40})")

LOOKS_LIKE_FIX = re.compile(r"(fix|hotfix|revert|roll\s?back|roll \S+ back)\b", re.IGNORECASE)
FIX_BRANCH = re.compile(r"(fix|hotfix|revert)[/-]")
AUTOMATIC_BRANCH = re.compile(r"(renovate|catalog)/")


def version_of(text: str) -> tuple[int, int, int] | None:
    """The last version in the text. Renovate writes a major one as `v2`, which is v2.0.0."""
    found = VERSION.findall(text)
    if not found:
        return None
    parts = [int(part) for part in found[-1].split(".")]
    return tuple(parts + [0] * (3 - len(parts)))


def app_of(title: str, apps: dict[str, str]) -> str | None:
    """The app of ours whose version the pull request changes. `apps` is {name: owner/repo}."""
    if version_of(title) is None:
        return None
    words = set(re.findall(r"[\w./-]+", title.lower()))
    return next((name for name, repo in apps.items() if {name.lower(), repo.lower()} & words), None)


def kind_of(title: str, branch: str, files: list[str], apps: dict[str, str]) -> str | None:
    """None when nothing deployed changes: it is not a release."""
    touched = {kind for path in files for prefix, kind in DEPLOYED.items() if path.startswith(prefix) and not NOT_DEPLOYED.search(path)}
    if not touched:
        return None
    if app_of(title, apps):
        return "app"
    if branch.startswith("renovate/"):
        return "dependency"
    return "platform" if "platform" in touched else "host"


def repo_is(name: str, repo: str) -> bool:
    """A reference with no repository (`#12`) is to the one it is written in."""
    return name.lower() in ("", repo.lower())


def declaration(body: str, repo: str = "homelab") -> tuple[set[int], list[str]] | None:
    """What the `Fixes-release:` lines say: (pull requests of `repo`, lines that name none). None without a line."""
    lines = DECLARED.findall(COMMENT.sub("", body))
    if not lines:
        return None
    fixed, unreadable = set(), []
    for line in lines:
        numbers = {int(number) for name, number in REFERENCE.findall(line) if repo_is(name, repo)}
        if numbers:
            fixed |= numbers
        elif line.lower() != "none":
            unreadable.append(line)
    return fixed, unreadable


def fixed_by(pull: dict, commits: dict[str, int], repo: str = "homelab") -> set[int]:
    """The releases that this pull request repairs. What it declares wins over what a revert implies."""
    if declared := declaration(pull["body"], repo):
        return declared[0]
    numbers = {int(number) for name, number in REVERTS.findall(pull["body"]) if repo_is(name, repo)}
    for sha in REVERTS_COMMIT.findall(pull["body"]):
        numbers |= {number for oid, number in commits.items() if oid.startswith(sha)}
    return numbers


def failures(pulls: list[dict]) -> dict[int, datetime]:
    """{release that failed: when its last fix was merged}."""
    merged = {pull["number"]: pull["merged"] for pull in pulls}
    commits = {pull["oid"]: pull["number"] for pull in pulls if pull["oid"]}
    repaired = {}
    for pull in pulls:
        for number in fixed_by(pull, commits):
            if number in merged and merged[number] < pull["merged"]:
                repaired[number] = max(pull["merged"], repaired.get(number, pull["merged"]))
    return repaired


def problem_with(title: str, branch: str, body: str, files: list[str]) -> str | None:
    """Why the CI refuses the pull request, or None (scripts/check-fixes-release.py)."""
    declared = declaration(body)
    if declared and declared[1]:
        return f"cannot read 'Fixes-release: {declared[1][0]}'"
    if declared or AUTOMATIC_BRANCH.match(branch) or kind_of(title, branch, files, {}) is None:
        return None
    if LOOKS_LIKE_FIX.match(title) or FIX_BRANCH.match(branch):
        return "looks like a fix of something deployed, and does not say which release it fixes"
    return None


def quantile(values: list[float], q: float) -> float:
    """As Prometheus does it: linear between the two closest values."""
    values = sorted(values)
    place = q * (len(values) - 1)
    low = int(place)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (place - low)


def periods(moment: datetime, now: datetime) -> list[str]:
    return [f"{moment:%Y-%m}"] + (["30d"] if now - moment <= WINDOW else [])


def in_production(released: list[tuple[tuple, datetime]], deployed: list[tuple[tuple, datetime]]) -> list[tuple[datetime, datetime]]:
    """(release of the app, when the homelab got it or a later one), oldest first. The ones still waiting are left out."""
    found = []
    for version, moment in sorted(released, key=lambda item: item[1]):
        if arrivals := [merged for other, merged in deployed if other >= version and merged >= moment]:
            found.append((moment, min(arrivals)))
    return found


def arrival_of(change: datetime, arrivals: list[tuple[datetime, datetime]]) -> tuple[datetime, datetime] | tuple[None, None]:
    """The (release, arrival in the homelab) that brought what was merged in the app at that moment."""
    return next((arrival for arrival in arrivals if arrival[0] >= change), (None, None))


def failures_of_app(app: dict, arrivals: list[tuple[datetime, datetime]]) -> dict[datetime, datetime]:
    """{when the homelab got a version that failed: when it got the last fix}, from what the app's own fixes say.

    They name a pull request of the app (#12) or a version (v1.3.0). A mistake whose fix came in the same version, or
    in the same update of the homelab, never failed here.
    """
    repo = app["repo"].split("/")[1]
    merged = {pull["number"]: pull["merged"] for pull in app["pulls"]}
    commits = {pull["oid"]: pull["number"] for pull in app["pulls"] if pull["oid"]}
    published, arrived = dict(app["releases"]), dict(arrivals)
    repaired = {}
    for pull in app["pulls"]:
        fixed = arrival_of(pull["merged"], arrivals)[1]
        if fixed is None:
            continue
        bad = {arrival_of(merged[number], arrivals)[0] for number in fixed_by(pull, commits, repo) if number in merged}
        for line in (declaration(pull["body"], repo) or (set(), []))[1]:
            bad |= {published.get(version_of(version)) for version in re.findall(r"\bv[\d.]*\d", line)}
        for release in bad:
            if release and release >= APPS_SINCE and release in arrived and arrived[release] < fixed:
                repaired[arrived[release]] = max(fixed, repaired.get(arrived[release], fixed))
    return repaired


def outcome(pulls: list[dict], apps: dict[str, dict]) -> tuple[dict[int, datetime], dict[str, list[tuple[datetime, datetime]]]]:
    """({release that failed: when its last fix got here}, {app: its arrivals}), with the fixes made in the apps."""
    repos = {name: app["repo"] for name, app in apps.items()}
    broken = failures(pulls)
    deployed, updates = defaultdict(list), {}
    for pull in pulls:
        if kind_of(pull["title"], pull["branch"], pull["files"], repos) == "app":
            name = app_of(pull["title"], repos)
            deployed[name].append((version_of(pull["title"]), pull["merged"]))
            updates[name, pull["merged"]] = pull["number"]
    arrivals = {name: in_production(app["releases"], deployed[name]) for name, app in apps.items()}
    for name, app in apps.items():
        for arrived, fixed in failures_of_app(app, arrivals[name]).items():
            number = updates[name, arrived]
            broken[number] = max(fixed, broken.get(number, fixed))
    return broken, arrivals


def measure(pulls: list[dict], apps: dict[str, dict], now: datetime) -> list[tuple[str, dict, float]]:
    """(metric, labels, value) of everything. `apps` is {name: {repo, pulls, releases: [(version, published)]}}."""
    repos = {name: app["repo"] for name, app in apps.items()}
    broken, arrivals = outcome(pulls, apps)
    counts, failed = defaultdict(int), defaultdict(int)
    lead, recovery, promotion = defaultdict(list), defaultdict(list), defaultdict(list)
    seen = {"30d", f"{now:%Y-%m}"}
    for pull in pulls:
        kind = kind_of(pull["title"], pull["branch"], pull["files"], repos)
        if kind is None:
            continue
        for period in periods(pull["merged"], now):
            seen.add(period)
            counts[kind, period] += 1
            if pull["number"] in broken:
                failed[kind, period] += 1
                recovery[period].append((broken[pull["number"]] - pull["merged"]).total_seconds())
            if kind != "app":
                lead[kind, period].append((pull["merged"] - pull["first_commit"]).total_seconds())
    for name, app in apps.items():
        for published, arrived in arrivals[name]:
            if published < APPS_SINCE:
                continue
            for period in periods(arrived, now):
                promotion[name, period].append((arrived - published).total_seconds())
        # The work on an app is done in its repository: the version bump here is only the end of it.
        for pull in app["pulls"]:
            published, arrived = arrival_of(pull["merged"], arrivals[name])
            if published and published >= APPS_SINCE:
                for period in periods(arrived, now):
                    lead["app", period].append((arrived - pull["first_commit"]).total_seconds())

    points = []
    for period in sorted(seen):
        for kind in KINDS:
            # Zeros too: without them a month with no failure would have no series, and no success rate.
            points.append(("releases", {"kind": kind, "period": period}, counts[kind, period]))
            points.append(("failed_releases", {"kind": kind, "period": period}, failed[kind, period]))
    for name, label, groups in (("lead_time", "kind", lead), ("promotion_time", "app", promotion)):
        for (value, period), seconds in sorted(groups.items()):
            points += [(name, {label: value, "period": period, "quantile": str(q)}, quantile(seconds, q)) for q in QUANTILES]
    for period, seconds in sorted(recovery.items()):
        points += [("recovery_time", {"period": period, "quantile": str(q)}, quantile(seconds, q)) for q in QUANTILES]
    return points


def platform(open_pulls: list[tuple[str, datetime]], apps: dict[str, dict], now: datetime) -> list[tuple[str, dict, float]]:
    """For the key results (docs/adr/042): the updates that wait, and how many of our apps are on the catalog."""
    waits = [now - opened > WINDOW for branch, opened in open_pulls if AUTOMATIC_BRANCH.match(branch)]
    on_catalog = [app["catalog"] for app in apps.values()]
    # A zero is sent too: without it, "none" and "nobody looked" would be the same.
    return [
        ("open_updates", {"age": "over_30d"}, waits.count(True)),
        ("open_updates", {"age": "up_to_30d"}, waits.count(False)),
        ("apps", {"source": "catalog"}, on_catalog.count(True)),
        ("apps", {"source": "own_manifests"}, on_catalog.count(False)),
    ]


def newest_app(pulls: list[dict], apps: dict[str, dict]) -> list[tuple[str, dict, float]]:
    """From the repository of the last new app to the merge that put it on the catalog. Nothing before there is one."""
    found = []
    for name, app in apps.items():
        merges = [pull["merged"] for pull in pulls if f"{CATALOG}/{name}.yaml" in pull["files"]]
        if app["created"] >= NEW_APPS_SINCE and merges:
            found.append((min(merges), name, app["created"]))
    if not found:
        return []
    merged, name, created = max(found)
    return [("new_app_time", {"app": name}, (merged - created).total_seconds())]
