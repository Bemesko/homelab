#!/usr/bin/env python3
"""A pull request that repairs a release says which one, or the failure rate would count nothing (docs/adr/041).

  check-fixes-release.py <number>   reads the pull request with `gh` as it is now, so that after an edit of its
                                    description a new run of the job is enough
"""

import json
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "kubernetes/workloads/observability/base/delivery"))
import delivery  # noqa: E402

HELP = """Add one of these lines to the description of the pull request, then run this job again:
  Fixes-release: #123    the merged pull request that caused the problem (several: `#123, #124`)
  Fixes-release: none    no release caused it (it never worked, or something outside broke)"""


def read(path: str) -> list | dict:
    return json.loads(subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout)


def main() -> int:
    address = f"repos/{os.environ.get('GITHUB_REPOSITORY', 'Bemesko/homelab')}/pulls/{int(sys.argv[1])}"
    pull = read(address)
    files = []
    for page in range(1, 31):
        found = read(f"{address}/files?per_page=100&page={page}")
        files += [file["filename"] for file in found]
        if len(found) < 100:
            break
    problem = delivery.problem_with(pull["title"], pull["head"]["ref"], pull["body"] or "", files)
    if problem:
        print(f"::error::This pull request {problem} (docs/adr/041)\n{HELP}")
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
