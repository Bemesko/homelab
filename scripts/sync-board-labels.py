#!/usr/bin/env python3
"""Mirror the Homelab Roadmap board onto issue and pull request labels (docs/adr/035).

The board (a user-owned GitHub Project) is the source of truth. For every issue or pull request on it:

- open: one `status:<column>` label (New, Later, Next, Now) and one `class:<class of service>` label;
- closed or merged: neither (Done is "closed").

Only labels starting with `status:` or `class:` are touched, and only on items that are on the board.
A label changed by hand is put back on the next run: move the item on the board instead.

Usage: sync-board-labels.py [--dry-run]. Needs `gh` and GH_TOKEN with `read:project` and `repo`.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.parse

OWNER = "Bemesko"
PROJECT = 2
MANAGED = ("status:", "class:")
STATUS = {"New": "status:new", "Later": "status:later", "Next": "status:next", "Now": "status:now"}
CLASS = {
    "Expedite": "class:expedite",
    "Fixed date": "class:fixed-date",
    "Standard": "class:standard",
    "Intangible": "class:intangible",
}

QUERY = """
query($owner: String!, $number: Int!, $after: String) {
  user(login: $owner) {
    projectV2(number: $number) {
      items(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          status: fieldValueByName(name: "Status") { ... on ProjectV2ItemFieldSingleSelectValue { name } }
          klass: fieldValueByName(name: "Class of service") { ... on ProjectV2ItemFieldSingleSelectValue { name } }
          content {
            __typename
            ... on Issue { number state repository { nameWithOwner } labels(first: 100) { nodes { name } } }
            ... on PullRequest { number state repository { nameWithOwner } labels(first: 100) { nodes { name } } }
          }
        }
      }
    }
  }
}
"""


def desired(state: str, status: str | None, klass: str | None) -> set[str]:
    """Managed labels an item should carry."""
    if state != "OPEN":
        return set()
    wanted = set()
    if status in STATUS:
        wanted.add(STATUS[status])
    if klass in CLASS:
        wanted.add(CLASS[klass])
    return wanted


def plan(node: dict) -> tuple[str, int, set[str], set[str]] | None:
    """(repo, number, labels to add, labels to remove) for a board item, or None if nothing changes."""
    content = node.get("content") or {}
    if content.get("__typename") not in ("Issue", "PullRequest"):
        return None  # draft issue or redacted item
    current = {label["name"] for label in content["labels"]["nodes"]}
    managed = {name for name in current if name.startswith(MANAGED)}
    wanted = desired(
        content["state"],
        (node.get("status") or {}).get("name"),
        (node.get("klass") or {}).get("name"),
    )
    add, remove = wanted - managed, managed - wanted
    if not add and not remove:
        return None
    return content["repository"]["nameWithOwner"], content["number"], add, remove


def gh(*args: str, payload: dict | None = None) -> str:
    result = subprocess.run(
        ["gh", *args],
        input=json.dumps(payload) if payload is not None else None,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def board_items() -> list[dict]:
    nodes, after = [], None
    while True:
        args = ["api", "graphql", "-f", f"query={QUERY}", "-f", f"owner={OWNER}", "-F", f"number={PROJECT}"]
        if after:
            args += ["-f", f"after={after}"]
        items = json.loads(gh(*args))["data"]["user"]["projectV2"]["items"]
        nodes += items["nodes"]
        if not items["pageInfo"]["hasNextPage"]:
            return nodes
        after = items["pageInfo"]["endCursor"]


def apply(repo: str, number: int, add: set[str], remove: set[str]) -> None:
    if add:
        gh("api", "-X", "POST", f"repos/{repo}/issues/{number}/labels", "--input", "-", payload={"labels": sorted(add)})
    for name in sorted(remove):
        gh("api", "-X", "DELETE", f"repos/{repo}/issues/{number}/labels/{urllib.parse.quote(name, safe='')}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="only print what would change")
    dry_run = parser.parse_args().dry_run

    items = board_items()
    changes = [change for change in map(plan, items) if change]
    failures = 0
    for repo, number, add, remove in changes:
        line = f"{repo}#{number}: +{sorted(add)} -{sorted(remove)}"
        if dry_run:
            print(f"would change {line}")
            continue
        try:
            apply(repo, number, add, remove)
            print(f"changed {line}")
        except RuntimeError as error:  # one bad item must not stop the others
            failures += 1
            print(f"::error::{line}: {error}", file=sys.stderr)
    print(f"{len(items)} board items, {len(changes)} {'to change' if dry_run else 'changed'}, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
