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
# What `make apply` deploys changes the machine at another time, which nobody knows here.
KINDS = ("app", "dependency", "platform")

OWN_FILE = re.compile(r"kubernetes/(?:apps/templates|apps/catalog|values|workloads)/([\w-]+)")
VERSIONS = "kubernetes/apps/values.yaml"
DISMISSED = re.compile(r"^[ \t]*release-ok:[ \t]*\S", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class Signal:
    """Something that was bad in the two hours after a release."""

    source: str  # "application" (ArgoCD says Degraded) or "journey" (burns its error budget at 14.4x or more)
    name: str  # the Application, or the service of the SLO
    touched: bool  # the release changes this Application. A journey counts only when it has the name of one
    after: timedelta  # from the merge until it was first bad
    lasted: timedelta  # how long it was bad in the two hours, up to 5 minutes too long
    before: timedelta  # how long it was bad in the hour before the merge
    together: int  # how many others of the same source were bad at the same time: many when the whole node stalls


def is_suspect(signal: Signal) -> bool:
    """Whether this signal alone makes its release a suspect."""
    # TODO(owner): the rule, in 5 to 10 lines.
    return False


def words(name: str) -> str:
    """The same for argocd and argo-cd, and for plugin-barman-cloud and barman-cloud-plugin."""
    return "".join(sorted(name.lower().split("-")))


def touches(pull: dict, name: str) -> bool:
    """Whether the release changes the Application, by the names of the files, and by the title when it is a version."""
    changed = {match.group(1) for path in pull["files"] if (match := OWN_FILE.match(path))}
    # kubernetes/workloads/immich has immich-database too.
    if any(name == own or name.startswith(f"{own}-") for own in changed):
        return True
    return VERSIONS in pull["files"] and words(name) in {words(word) for word in re.findall(r"[\w-]+", pull["title"])}


def signals(pull: dict, bad: dict[tuple[str, str], set[datetime]]) -> list[Signal]:
    """What was bad after the merge. `bad` is {(source, name): the minutes in which it was}."""
    merged = pull["merged"]
    later = {key: {minute for minute in minutes if minute >= merged} for key, minutes in bad.items()}
    found = []
    for (source, name), minutes in later.items():
        if not minutes:
            continue
        found.append(Signal(
            source, name, touches(pull, name),
            after=min(minutes) - merged,
            lasted=len(minutes) * STEP,
            before=len(bad[source, name] - minutes) * STEP,
            together=sum(1 for other, others in later.items() if other[0] == source and other[1] != name and others & minutes),
        ))  # fmt: skip
    return sorted(found, key=lambda signal: (signal.after, signal.name))


def dismissed(pull: dict) -> bool:
    """Someone looked, and wrote `Release-ok: <why>` in the description of the release."""
    return bool(DISMISSED.search(pull["body"]))
