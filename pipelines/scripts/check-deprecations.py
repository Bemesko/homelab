#!/usr/bin/env python3
"""Prints a GitHub Actions `::warning::` when the pipelines a caller uses are on a deprecated major (pipelines/deprecations.yaml).

    check-deprecations.py --ref v1 [--today 2026-12-06] deprecations.yaml

The reusable workflows call it with the ref the caller uses (`@v1`) and the file as it is on main, so a retirement is
announced in the logs of every caller before it happens. Refs that are not a major (`main`, a commit) are not checked.
Always exits 0: a warning never fails a run.
"""

from __future__ import annotations

import argparse
import datetime
import re
import sys

import yaml


def warnings(ref: str, data: dict, today: datetime.date) -> list[str]:
    match = re.fullmatch(r"(v[0-9]+)(\.[0-9]+\.[0-9]+)?", ref)
    if not match:
        return []
    entry = (data.get("deprecated") or {}).get(match.group(1))
    if not isinstance(entry, dict):
        return []
    until = entry.get("until")
    if isinstance(until, str):
        until = datetime.date.fromisoformat(until)
    state = "stops working after" if until and until >= today else "may have stopped working on"
    return [
        f"::warning title=Shared pipelines {match.group(1)} are deprecated::"
        f"Move to {entry.get('use', 'the next major')}; {match.group(1)} {state} {until}. {entry.get('notes', '')}".rstrip()
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ref", required=True, help="the ref the caller uses, for example v1")
    parser.add_argument("--today", default=None, help="today (YYYY-MM-DD); for tests")
    parser.add_argument("file", help="deprecations.yaml")
    args = parser.parse_args()
    today = datetime.date.fromisoformat(args.today) if args.today else datetime.date.today()
    try:
        with open(args.file, encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
        for line in warnings(args.ref, data, today):
            print(line)
    except (OSError, yaml.YAMLError, ValueError) as error:
        print(f"::notice::could not read the deprecation list: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
