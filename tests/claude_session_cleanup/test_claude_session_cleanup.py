import importlib.util
import json
import signal
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "ansible/roles/claude_code/files/claude-session-cleanup.py"
spec = importlib.util.spec_from_file_location("cleanup", SCRIPT)
cleanup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cleanup)


class CleanupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.proc = Path(tmp.name) / "proc"
        self.sessions = Path(tmp.name) / "sessions"
        self.sessions.mkdir()
        self.killed = []

    def session(self, pid, status="idle", hours=100, start="500", running_start="500", args=("--sdk-url", "u")):
        data = {"pid": pid, "status": status, "procStart": start, "statusUpdatedAt": (time.time() - hours * 3600) * 1000}
        (self.sessions / f"{pid}.json").write_text(json.dumps(data))
        if running_start is not None:
            directory = self.proc / str(pid)
            directory.mkdir(parents=True)
            fields = ["S"] + ["0"] * 18 + [running_start]
            (directory / "stat").write_text(f"{pid} (a name) {' '.join(fields)} 0")
            (directory / "cmdline").write_bytes(b"\0".join(a.encode() for a in ("claude", *args)) + b"\0")

    def run_cleanup(self):
        cleanup.main(
            ["--max-idle-hours", "72", "--sessions", str(self.sessions)],
            proc=self.proc,
            kill=lambda pid, sig: self.killed.append((pid, sig)),
        )
        return self.killed

    def test_closes_sessions_waiting_too_long(self):
        self.session(1)
        self.session(2, status="waiting")
        self.assertEqual(self.run_cleanup(), [(1, signal.SIGINT), (2, signal.SIGINT)])

    def test_keeps_recent_busy_and_unknown_states(self):
        self.session(1, hours=71)
        self.session(2, status="busy")
        self.session(3, status="something-new")
        self.assertEqual(self.run_cleanup(), [])

    def test_keeps_dead_reused_and_not_remote_control_processes(self):
        self.session(1, running_start=None)
        self.session(2, running_start="900")
        self.session(3, args=("--rc",))
        self.assertEqual(self.run_cleanup(), [])

    def test_a_broken_file_does_not_stop_the_others(self):
        (self.sessions / "0.json").write_text("{")
        self.session(1)
        self.assertEqual(self.run_cleanup(), [(1, signal.SIGINT)])


if __name__ == "__main__":
    unittest.main()
