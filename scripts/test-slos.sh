#!/usr/bin/env bash
# Checks the generated SLO rules and runs their unit tests with promtool (docs/adr/024).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly DIR="${ROOT}/kubernetes/workloads/observability/base/slos"

promtool check rules "${DIR}"/rules/*.yaml

work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT
cp -r "${DIR}/rules" "${DIR}/tests" "${work}/"
# The promtool test engine stops at far fewer samples than a real Prometheus, which the day-long
# subqueries exceed. The windows from 1d on are the same query as the short ones: leave them out.
python3 - "${work}/rules" <<'PY'
import pathlib, sys, yaml

LONG = {f"slo:sli_error:ratio_rate{w}" for w in ("1d", "3d", "30d")}
for path in pathlib.Path(sys.argv[1]).glob("*.yaml"):
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    for group in doc["groups"]:
        group["rules"] = [r for r in group["rules"] if r.get("record") not in LONG]
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
PY
cd "${work}/tests"
promtool test rules ./*.test.yaml
