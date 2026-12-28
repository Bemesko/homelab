"""Which releases the cluster looked worse after, for someone to look at (docs/adr/041). No network here.

A suspect is not a failure: the rate of failed releases only counts what a pull request declares.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

# How much of the cluster's history is read around each merge.
BEFORE = timedelta(hours=1)
AFTER = timedelta(hours=2)
STEP = timedelta(minutes=1)
# A container in a crash loop runs for a moment between two waits: it is still the same problem.
GAP = timedelta(minutes=3)
# When the node stalls, everything goes bad within this. The syncs of other releases begin at any time.
AT_ONCE = timedelta(minutes=5)
# What `make apply` deploys changes the machine at another time, which nobody knows here.
KINDS = ("app", "dependency", "platform")

# From the closest relation of a release with what was bad to the farthest.
OWN, DEPENDS, UNRELATED = "own", "depends", "unrelated"
RELATIONS = (OWN, DEPENDS, UNRELATED)

OWN_FILE = re.compile(r"kubernetes/(?:apps/templates|apps/catalog|values|workloads/apps|workloads(?!/apps/))/([\w-]+)")
VERSIONS = "kubernetes/apps/values.yaml"
DISMISSED = re.compile(r"^[ \t]*release-ok:[ \t]*\S", re.IGNORECASE | re.MULTILINE)

# The Applications behind each journey whose SLO has another name than its Application (base/slos/specs).
JOURNEYS = {
    "data-protection": {"backup", "barman-cloud-plugin", "cloudnative-pg", "rustfs"},
    "files": {"nextcloud"},
    "notes": {"obsidian", "natsidian"},
    "observability": {"grafana", "prometheus", "otel-agent", "otel-gateway"},
    "photos": {"immich"},
    "secrets": {"keepass"},
    "sso": {"tsidp"},
}
# A change in one of these can break any other: network, sign-in, databases. Not what only deploys (argocd, reloader): the
# others go on without it.
SHARED = {"cloudnative-pg", "coredns-custom", "tailscale-operator", "tsidp"}
# What the platform gives to the apps of the catalog, which have an Application <name>-platform.
CATALOG_FILES = "kubernetes/platform/app/"
# These only break each other, and the journey of the same name.
OBSERVABILITY = {"grafana", "loki", "observability", "opencost", "otel-agent", "otel-gateway", "prometheus", "tempo"}


@dataclass(frozen=True)
class Signal:
    """Something that was bad in the two hours after a release."""

    source: str  # "application" (Degraded), "sync" (not deployed), "pod" (a container cannot run), "journey" (burns its error budget)
    name: str  # the Application, namespace/workload, or the service of the SLO
    relation: str  # of the release with it: "own" (changes it), "depends" (changes what it needs) or "unrelated"
    after: timedelta  # from the merge until it was first bad
    lasted: timedelta  # the longest time it was bad without a pause in the two hours
    before: timedelta  # how long it was bad in the hour before the merge
    together: int  # how many others of the same source, unrelated to the release, went bad at the same moment: many when the node stalls


# Less than this is a slow deploy. The same limits as the alerts argocd-app-unhealthy, argocd-app-outofsync and
# pod-container-waiting; of a journey, about what slo-fast-burn takes to fire.
LONG = {"application": timedelta(minutes=15), "sync": timedelta(minutes=30), "pod": timedelta(minutes=15), "journey": timedelta(minutes=10)}


def is_suspect(signal: Signal) -> bool:
    """Whether this signal alone makes its release a suspect."""
    if signal.relation == UNRELATED or signal.before or signal.lasted < LONG[signal.source]:
        return False
    # Almost anything depends on the shared parts: only what broke soon after them.
    if signal.relation == DEPENDS and signal.after > timedelta(minutes=30):
        return False
    return signal.together < 3


def words(name: str) -> str:
    """The same for argocd and argo-cd, and for plugin-barman-cloud and barman-cloud-plugin."""
    return "".join(sorted(name.lower().split("-")))


def is_or_part_of(name: str, application: str) -> bool:
    """immich-database is part of immich, and grocery-ops-platform of grocery-ops."""
    return name == application or name.startswith(f"{application}-")


def changed_by(pull: dict, known: set[str]) -> set[str]:
    """The Applications that the release changes: by its files, and by its title when it is a version. `known` are all their names."""
    changed = {match.group(1) for path in pull["files"] if (match := OWN_FILE.match(path))}
    if VERSIONS in pull["files"]:
        titled = {words(word) for word in re.findall(r"[\w-]+", pull["title"])}
        changed |= {name for name in known if words(name) in titled}
    return changed


def relation(pull: dict, source: str, name: str, known: set[str]) -> str:
    changed = changed_by(pull, known)
    # The namespace of a pod is its Application, except for the ones that share one: there its own name tells.
    names = set(name.split("/")) if source == "pod" else JOURNEYS.get(name, {name}) if source == "journey" else {name}
    if any(is_or_part_of(one, application) for one in names for application in changed):
        return OWN
    if changed & SHARED:
        return DEPENDS
    if any(path.startswith(CATALOG_FILES) for path in pull["files"]) and any(f"{one.removesuffix('-platform')}-platform" in known for one in names):
        return DEPENDS
    if changed & OBSERVABILITY and any(is_or_part_of(one, other) for one in names for other in OBSERVABILITY):
        return DEPENDS
    return UNRELATED


def longest(minutes: set[datetime]) -> timedelta:
    """The longest stretch. Not the sum: several short syncs of releases merged one after the other are not a long one."""
    ordered = sorted(minutes)
    best, start = STEP, ordered[0]
    for previous, current in zip(ordered, ordered[1:]):
        if current - previous > GAP:
            start = current
        best = max(best, current - start + STEP)
    return best


def signals(pull: dict, bad: dict[tuple[str, str], set[datetime]], known: set[str]) -> list[Signal]:
    """What was bad after the merge. `bad` is {(source, name): the minutes in which it was}."""
    merged = pull["merged"]
    later = {key: found for key, minutes in bad.items() if (found := {minute for minute in minutes if minute >= merged})}
    relations = {key: relation(pull, *key, known) for key in later}
    found = []
    for (source, name), minutes in later.items():
        others = [other for other in later if other[0] == source and other[1] != name and relations[other] == UNRELATED]
        found.append(Signal(
            source, name, relations[source, name],
            after=min(minutes) - merged,
            lasted=longest(minutes),
            before=len(bad[source, name] - minutes) * STEP,
            together=sum(1 for other in others if abs(min(later[other]) - min(minutes)) <= AT_ONCE),
        ))  # fmt: skip
    return sorted(found, key=lambda signal: (signal.after, signal.source, signal.name))


def closest(suspected: list[tuple[dict, Signal]]) -> list[tuple[dict, Signal]]:
    """Without the releases that have a better one for the same problem: merged later and still before it began, and at least as related."""

    def better(pull: dict, signal: Signal, other: dict, theirs: Signal) -> bool:
        return (
            (theirs.source, theirs.name) == (signal.source, signal.name)
            and pull["merged"] < other["merged"] <= pull["merged"] + signal.after
            and RELATIONS.index(theirs.relation) <= RELATIONS.index(signal.relation)
        )

    return [(pull, signal) for pull, signal in suspected if not any(better(pull, signal, *other) for other in suspected)]


def summary(found: list[Signal]) -> str:
    """What was bad, the closest to the release first."""
    ordered = sorted(found, key=lambda signal: (RELATIONS.index(signal.relation), signal.after))
    names = [f"{signal.name} ({signal.source})" for signal in ordered[:4]]
    return ", ".join(names) + (f" and {len(ordered) - 4} more" if len(ordered) > 4 else "")


def line(signal: Signal) -> str:
    """For --dry-run, in minutes."""
    after, lasted, before = (int(time.total_seconds() // 60) for time in (signal.after, signal.lasted, signal.before))
    return f"{signal.source} {signal.name} {signal.relation}: after {after} for {lasted}, before {before}, together {signal.together}"


def dismissed(pull: dict) -> bool:
    """Someone looked, and wrote `Release-ok: <why>` in the description of the release."""
    return bool(DISMISSED.search(pull["body"]))
