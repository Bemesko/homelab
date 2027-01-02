#!/usr/bin/env python3
"""Close the Remote Control sessions that have waited too long for the owner (docs/adr/026).

A session process stays alive after its turn ends and holds one of the --capacity slots. Claude Code keeps
~/.claude/sessions/<pid>.json for each process, with its state and when that state last changed.
"""

import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path

# The states in which Claude waits for a person. A session in any other state, known or not, is left alone.
WAITING_STATES = ("idle", "waiting")


def is_remote_control_session(proc, pid, proc_start):
    """True if `pid` is still the process that wrote the file, and Remote Control started it.

    The files of dead processes stay behind and PIDs are reused, so the start time has to match. The owner's
    terminal sessions and `claude -p` runs have no --sdk-url.
    """
    try:
        stat = (proc / str(pid) / "stat").read_text()
        cmdline = (proc / str(pid) / "cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    # Field 22 is the start time. The name (field 2) may hold spaces, so count from after it.
    return stat.rsplit(")", 1)[1].split()[19] == str(proc_start) and b"--sdk-url" in cmdline


def expired_sessions(sessions, proc, max_idle_seconds, now):
    """Yield (pid, session id, idle seconds) of each session to close."""
    for path in sorted(sessions.glob("*.json")):
        try:
            data = json.loads(path.read_text())
            pid = int(data["pid"])
            idle = now - data["statusUpdatedAt"] / 1000
            if data["status"] not in WAITING_STATES or idle < max_idle_seconds:
                continue
            if is_remote_control_session(proc, pid, data["procStart"]):
                yield pid, data.get("bridgeSessionId", "?"), idle
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"skipped {path.name}: {error!r}", file=sys.stderr)


def main(argv=None, proc=Path("/proc"), kill=os.kill):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--max-idle-hours", type=int, required=True)
    parser.add_argument("--sessions", type=Path, default=Path.home() / ".claude/sessions")
    args = parser.parse_args(argv)
    if args.max_idle_hours < 1:
        parser.error("--max-idle-hours must be at least 1")
    for pid, session, idle in expired_sessions(args.sessions, proc, args.max_idle_hours * 3600, time.time()):
        try:
            # SIGINT, not SIGTERM: a terminated session is reported as failed.
            kill(pid, signal.SIGINT)
        except ProcessLookupError:
            continue
        print(f"closed {session} (pid {pid}): waiting for {idle / 3600:.0f} h")


if __name__ == "__main__":
    main()
