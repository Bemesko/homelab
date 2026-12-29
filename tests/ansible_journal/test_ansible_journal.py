"""What `make` writes to the journal of the control node, against the alert that reads it (control-node-apply-failed)."""

import os
import pathlib
import re
import subprocess
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
ALERTS = ROOT / "kubernetes/workloads/observability/base/alerts/hosts.yaml"
RECAP = r"\033[0;31mnotebook\033[0m : \033[0;32mok=123 \033[0m unreachable=0    \033[0;31mfailed=1   \033[0m skipped=26"


class AnsibleJournalTest(unittest.TestCase):
    def test_a_failed_run_is_found(self):
        with tempfile.TemporaryDirectory() as directory:
            home = pathlib.Path(directory)
            journal = home / "journal"
            # The Makefile looks in ~/.local/bin first.
            commands = home / ".local/bin"
            commands.mkdir(parents=True)
            for name, body in {
                "uname": "echo aarch64",
                "ansible-playbook": f"printf '{RECAP}\\n'",
                "systemd-cat": f"cat > {journal}.part && mv {journal}.part {journal}",
            }.items():
                (commands / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
                (commands / name).chmod(0o755)
            env = {key: value for key, value in os.environ.items() if key != "NO_COLOR" and not key.startswith("MAKE")}
            env |= {"HOME": str(home), "PATH": f"{commands}:{env['PATH']}"}
            run = subprocess.run(["make", "restore-drill", "APP=x"], cwd=ROOT, env=env, capture_output=True, text=True, check=True)
            deadline = time.monotonic() + 10
            while not journal.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            line = journal.read_text(encoding="utf-8")

        alert = re.search(r"`(\(failed\|unreachable\)=\S+)`", ALERTS.read_text(encoding="utf-8"))
        self.assertIsNotNone(alert, "the alert no longer reads the PLAY RECAP")
        self.assertRegex(line, alert.group(1))
        self.assertNotIn("\x1b", line, "journald would ship the line as a list of bytes")
        self.assertIn("\x1b", run.stdout, "the terminal keeps the colors")


if __name__ == "__main__":
    unittest.main()
