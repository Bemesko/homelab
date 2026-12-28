"""What the otel-gateway drops and which level it gives to each kind of log line (kubernetes/values/otel-gateway.yaml).

Runs the processors of the logs pipeline in the real collector: the one installed on the host or, without it, its image.
"""

import json
import pathlib
import shutil
import subprocess
import tempfile
import time
import unittest

import yaml

VALUES = yaml.safe_load((pathlib.Path(__file__).resolve().parents[2] / "kubernetes/values/otel-gateway.yaml").read_text(encoding="utf-8"))
DEBUG, INFO, WARN, ERROR, FATAL = 5, 9, 13, 17, 21
LOKI, DROPPED = 0, None  # LOKI: no level, Loki guesses it from the words of the line

COMBINED = '10.42.0.1 - - [28/Dec/2026:18:49:37 -0300] "{}" {} 1083 "-" "{}"'
PROXY = '10.42.0.34 - 0-1 - - [2026/12/28 21:27:49] app.example {} HTTP/1.1 "{}" {} 13 0.000'
TAILSCALE = "2026/12/28 21:48:57 "
VALKEY = "7:M 28 Dec 2026 21:46:23.157 {} message"


def container(name: str, line: str) -> tuple:
    return {"k8s.container.name": name}, {}, line


def journal(priority: str, message: str) -> tuple:
    return {"service.name": "homelab-host"}, {}, {"PRIORITY": priority, "MESSAGE": message}


def event(kind: str) -> tuple:
    return {}, {"event.domain": "k8s"}, {"object": {"type": kind, "note": "Error: image not found"}}


def rsync(name: str, message: str = "line") -> tuple:
    return {"service.name": "nas-rsync"}, {"rsync_event": name} if name else {}, f"2026/12/28 03:00:05 [42615] {message}"


CASES = [
    # Probes: dropped with the answer they expect, kept with any other, and so is a person on the same path.
    (container("nextcloud", COMBINED.format("GET /status.php HTTP/1.1", 200, "kube-probe/1.37")), DROPPED),
    (container("nextcloud", COMBINED.format("GET /login HTTP/1.1", 200, "Go-http-client/2.0")), DROPPED),
    (container("nextcloud", COMBINED.format("GET /status.php HTTP/1.1", 503, "kube-probe/1.37")), ERROR),
    (container("nextcloud", COMBINED.format("GET /login HTTP/1.1", 200, "Mozilla/5.0")), INFO),
    (container("oauth2-proxy", PROXY.format('GET - "/oauth2/auth"', "Go-http-client/2.0", 401)), DROPPED),
    (container("oauth2-proxy", PROXY.format('GET app "/readyz"', "Go-http-client/2.0", 200)), DROPPED),
    (container("oauth2-proxy", PROXY.format('GET - "/oauth2/auth"', "Go-http-client/2.0", 500)), ERROR),
    (container("oauth2-proxy", PROXY.format('GET app "/readyz"', "Go-http-client/2.0", 503)), ERROR),
    # Access logs.
    (container("oauth2-proxy", PROXY.format('GET - "/oauth2/auth"', "Mozilla/5.0", 401)), INFO),
    (container("oauth2-proxy", PROXY.format('GET app "/api"', "Mozilla/5.0", 401)), WARN),
    (container("oauth2-proxy", PROXY.format('GET app "/api"', "Mozilla/5.0", 200)), INFO),
    (container("any", COMBINED.format("GET /error HTTP/1.1", 304, "Mozilla/5.0")), INFO),
    (container("any", COMBINED.format("GET / HTTP/1.1", 404, "Mozilla/5.0")), WARN),
    # journald.
    (journal("0", "x"), FATAL),
    (journal("3", "Bluetooth: hci0: Opcode 0x200c failed: -112"), ERROR),
    (journal("4", "x"), WARN),
    (journal("4", "kauditd_printk_skb: 2 callbacks suppressed"), INFO),
    (journal("5", "x"), INFO),
    (journal("6", "Finished sysstat-collect.service"), INFO),
    (journal("7", "x"), DEBUG),
    # What a service prints is always priority 6: its own level counts.
    (journal("6", 'E1228 18:24:25.631470 3954531 x.go:202] "Unhandled Error"'), ERROR),
    (journal("6", "W1228 18:15:28.041348 3954531 x.go:421] watch chan error"), WARN),
    (journal("6", 'I1228 13:01:06.937549 3954531 x.go:56] "DeleteContainer returned error"'), INFO),
    (journal("6", 'time="2026-12-28T17:22:10" level=error msg="x"'), LOKI),
    (journal("6", "backup failed"), WARN),
    # The other formats.
    (event("Warning"), WARN),
    (event("Normal"), INFO),
    (rsync("transfer"), INFO),
    (rsync("warning"), WARN),
    (rsync("error"), ERROR),
    (rsync("", "cd+++++++++ photos/2026/"), INFO),
    (rsync("", 'rsync: [sender] send_files failed to open "x": Permission denied (13)'), ERROR),
    (rsync("", "something else"), LOKI),
    (container("any", 'I1228 21:46:22.819804       1 x.go:137] "Updated object"'), INFO),
    (container("any", VALKEY.format("*")), INFO),
    (container("any", VALKEY.format("#")), WARN),
    (container("any", VALKEY.format("-")), DEBUG),
    (container("main", "\x1b[32m[Nest] 6  - \x1b[39m12/28/2026, 8:30:08 PM \x1b[32m    LOG\x1b[39m \x1b[33m[Library]\x1b[39m done"), INFO),
    (container("main", "\x1b[31m[Nest] 6  - \x1b[39m12/28/2026, 8:30:08 PM \x1b[31m  ERROR\x1b[39m \x1b[33m[Library]\x1b[39m LOG"), LOKI),
    (container("any", "\x1b[90m2026-12-28T21:10:53.2Z\x1b[0m \x1b[33mWRN\x1b[0m \x1b[1merror getting ingress ip"), WARN),
    (container("any", "2026-12-28T21:30:49Z INF Testing certificate renew..."), INFO),
    (container("nextcloud", "[Mon Dec 28 07:38:13.693674 2026] [mpm_prefork:notice] [pid 1:tid 1] x"), INFO),
    (container("nextcloud", "[Mon Dec 28 07:38:13.693674 2026] [php:error] [pid 1:tid 1] x"), ERROR),
    # Programs without levels.
    (container("tailscale", TAILSCALE + "netcheck: DetectCaptivePortal(found=false)"), INFO),
    (container("tailscale", TAILSCALE + "logtail: upload succeeded after 1 failures and 37s"), INFO),
    (container("tailscale", TAILSCALE + "control: map response long-poll timed out!"), WARN),
    (container("tailscale", TAILSCALE + "health(warnable=mapresponse-timeout): ok"), INFO),
    (container("tailscale", TAILSCALE + "http: proxy error: context canceled"), LOKI),
    (container("nextcloud-cron", "crond: USER www-data pid 594 cmd php -f /var/www/html/cron.php"), INFO),
    # Any other line stays as it came.
    (container("any", "something happened"), LOKI),
    (container("any", "level=error msg=x"), LOKI),
]


def otlp(value) -> dict:
    if isinstance(value, dict):
        return {"kvlistValue": {"values": [{"key": key, "value": otlp(item)} for key, item in value.items()]}}
    return {"stringValue": value}


def attributes(values: dict) -> list:
    return [{"key": key, "value": otlp(value)} for key, value in values.items()]


def through_gateway(lines: list) -> dict[int, dict]:
    """The log records that leave the logs pipeline, by the position of the line."""
    logs = [
        {
            "resource": {"attributes": attributes(resource)},
            "scopeLogs": [{"logRecords": [{"timeUnixNano": "1", "body": otlp(body), "attributes": attributes(attrs | {"case": str(number)})}]}],
        }
        for number, (resource, attrs, body) in enumerate(lines)
    ]
    # The last line has no rule: once it is out, so is everything before it.
    end = str(len(lines))
    logs.append({"scopeLogs": [{"logRecords": [{"timeUnixNano": "1", "body": otlp("end"), "attributes": attributes({"case": end})}]}]})
    names = [name for name in VALUES["config"]["service"]["pipelines"]["logs"]["processors"] if name not in ("memory_limiter", "batch")]
    with tempfile.TemporaryDirectory() as directory:
        work = pathlib.Path(directory)
        config = {
            "receivers": {"otlp_json_file": {"include": [f"{work}/in.json"], "start_at": "beginning"}},
            "processors": {name: strict(VALUES["config"]["processors"][name]) for name in names},
            "exporters": {"file": {"path": f"{work}/out.json", "flush_interval": "100ms"}},
            "service": {
                "telemetry": {"metrics": {"level": "none"}},
                "pipelines": {"logs": {"receivers": ["otlp_json_file"], "processors": names, "exporters": ["file"]}},
            },
        }
        (work / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
        (work / "in.json").write_text(json.dumps({"resourceLogs": logs}) + "\n", encoding="utf-8")
        (work / "out.json").touch()
        with (work / "collector.log").open("w") as log:
            process = subprocess.Popen([*collector(work), f"--config={work}/config.yaml"], stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline and process.poll() is None:
                records = read_records(work / "out.json")
                if end in records:
                    return {int(case): record for case, record in records.items() if case != end}
                time.sleep(0.2)
            raise AssertionError((work / "collector.log").read_text(encoding="utf-8")[-4000:])
        finally:
            process.terminate()
            process.wait()


def strict(processor: dict) -> dict:
    """In the cluster a statement that fails is ignored, but logs a line each time: here it stops the test."""
    return processor | {"error_mode": "propagate"} if "error_mode" in processor else processor


def collector(work: pathlib.Path) -> list[str]:
    if shutil.which("otelcol-contrib"):
        return ["otelcol-contrib"]
    image = VALUES["image"]
    # Root in the container reads the directory with and without rootless Docker; through_gateway owns the output file.
    return ["docker", "run", "--rm", "--network=none", "--user=0", f"--volume={work}:{work}", f"{image['repository']}:{image['tag']}@{image['digest']}"]


def read_records(path: pathlib.Path) -> dict[str, dict]:
    records = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            batch = json.loads(line)
        except json.JSONDecodeError:  # still being written
            continue
        for resource in batch["resourceLogs"]:
            for scope in resource["scopeLogs"]:
                for record in scope["logRecords"]:
                    case = next(item["value"]["stringValue"] for item in record["attributes"] if item["key"] == "case")
                    records[case] = record
    return records


class LogLevelTest(unittest.TestCase):
    def test_levels(self):
        records = through_gateway([line for line, _ in CASES])
        for number, (line, expected) in enumerate(CASES):
            with self.subTest(line=line):
                record = records.get(number)
                self.assertEqual(expected, None if record is None else record.get("severityNumber", 0))
                if record is not None:
                    self.assertEqual(otlp(line[2]), record["body"], "the alerts search the body: it never changes")


if __name__ == "__main__":
    unittest.main()
