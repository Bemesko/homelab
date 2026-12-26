"""homelab-ops runs as root for a user without root (docs/adr/040): what it runs, and what it refuses."""

import importlib.machinery
import importlib.util
import pathlib
import tempfile
import unittest
from unittest import mock

import yaml

ROLE = pathlib.Path(__file__).parents[2] / "ansible/roles/homelab_ops"
loader = importlib.machinery.SourceFileLoader("homelab_ops", str(ROLE / "files/homelab-ops"))
ops = importlib.util.module_from_spec(importlib.util.spec_from_loader("homelab_ops", loader))
loader.exec_module(ops)

DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yaml").read_text())
CONFIG = {key: DEFAULTS[f"homelab_ops_{key}"] for key in ("host", "actions", "services", "disk_areas", "volumes_path", "journal_keep")}
CONFIG["remotes"] = {"pi": "pi.example"}


def called(name: str) -> dict:
    """The configuration of a host that takes calls."""
    variables = yaml.safe_load((ROLE.parents[1] / f"group_vars/{name}.yaml").read_text())
    keys = ("host", "actions", "services", "disk_areas", "journal_keep", "remotes")
    return CONFIG | {key: variables[f"homelab_ops_{key}"] for key in keys if f"homelab_ops_{key}" in variables}


PI = called("control_node")
NAS = called("nas")
UNITS = "".join(f"{name}.service loaded active running A service\n" for name in ("ssh", "getty@tty1"))
HOST = CONFIG["host"]
WAY_IN = ("tailscale", "ssh", "network", "netplan", "resolve")


class HomelabOpsTest(unittest.TestCase):
    def setUp(self):
        self.commands = []
        patcher = mock.patch.object(ops, "run", side_effect=lambda command: self.commands.append(command) or 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def refuses(self, *arguments, config=CONFIG):
        with self.subTest(arguments), self.assertRaises(ops.Refused):
            ops.dispatch(config, list(arguments))
        self.assertEqual(self.commands, [], f"{arguments} ran something")

    def test_every_action_runs_one_fixed_command(self):
        expected = {
            ("images",): ["k3s", "crictl", "images"],
            ("clean-images",): ["k3s", "crictl", "rmi", "--prune"],
            ("clean-journal",): ["journalctl", "--vacuum-size=200M"],
            ("clean-apt",): ["apt-get", "clean"],
            ("trim",): ["fstrim", "--all", "--verbose"],
            ("reboot",): ["systemctl", "reboot"],
            ("restart", "k3s"): ["systemctl", "restart", "--", "k3s.service"],
            ("disk-usage", "logs"): [*ops.IDLE, "du", "--one-file-system", "--human-readable", "--max-depth=1", "--", "/var/log"],
        }
        for arguments, command in expected.items():
            with self.subTest(arguments):
                self.commands.clear()
                self.assertEqual(ops.dispatch(CONFIG, [HOST, *arguments]), 0)
                self.assertEqual(self.commands, [command])
        # A new action needs its case, here or in a test of its own.
        self.assertEqual(
            {name for name, *_ in expected} | {name for name, *_ in self.PI_COMMANDS} | {"volume-usage", "clean-snaps", "smart"}, set(ops.ACTIONS)
        )

    PI_COMMANDS = {
        ("disk-free",): ["df", "--human-readable", "--local"],
        ("units",): ["systemctl", "list-units", "--type=service", "--all", "--no-pager"],
        ("journal",): ["journalctl", "--no-pager", "--lines=300"],
        ("clean-journal",): ["journalctl", "--vacuum-size=16M"],
        ("status", "ssh"): ["systemctl", "status", "--no-pager", "--lines=0", "--", "ssh.service"],
        ("logs", "getty@tty1"): ["journalctl", "--no-pager", "--lines=300", "--unit=" + "getty@tty1" + ".service"],
    }

    def test_the_actions_of_the_pi(self):
        with mock.patch.object(ops, "output", return_value=UNITS):
            for arguments, command in self.PI_COMMANDS.items():
                with self.subTest(arguments):
                    self.commands.clear()
                    self.assertEqual(ops.dispatch(PI, ["pi", *arguments]), 0)
                    self.assertEqual(self.commands, [command])
            self.commands.clear()
            for value in ("sshd", "ssh.service", "*", "--all", "/etc/shadow"):
                self.refuses("pi", "logs", value, config=PI)
        self.refuses("pi", "restart", "ssh", config=PI)
        self.refuses("notebook", "disk-free", config=PI)

    def test_the_nas_shows_its_disks_and_deletes_nothing(self):
        listing = "/dev/sda -d scsi # /dev/sda, SCSI device\n/dev/nvme0 -d nvme # /dev/nvme0, NVMe device\n--x -d sat # odd\n"
        with mock.patch.object(ops, "output", return_value=listing), mock.patch("builtins.print"):
            ops.dispatch(NAS, ["nas", "smart"])
        self.assertEqual([command[-1] for command in self.commands], ["/dev/sda", "/dev/nvme0"])
        self.assertTrue(all("--nocheck=standby" in command for command in self.commands))
        self.assertFalse([action for action in NAS["actions"] if action.startswith("clean") or action == "trim"])

    def test_a_call_for_another_host_goes_over_ssh(self):
        ops.dispatch(CONFIG, ["pi", "logs", "otelcol-contrib"])
        command = self.commands.pop()
        self.assertEqual(command[0], "systemd-run")
        self.assertIn("--slice=system.slice", command)
        self.assertIn("-oStrictHostKeyChecking=yes", command)
        self.assertEqual(command[-5:], ["homelab-ops@pi.example", "--", "pi", "logs", "otelcol-contrib"])
        for value in ("a b", "-x", "a;id", "$(id)", "a\nb", "'a'", ""):
            self.refuses("pi", "logs", value)

    def test_the_forced_command_goes_through_sudo(self):
        with mock.patch.dict(ops.os.environ, {"SSH_ORIGINAL_COMMAND": "pi logs x; id"}), mock.patch.object(ops.os, "execve") as execve:
            ops.from_ssh()
        self.assertEqual(execve.call_args.args[1], ["sudo", "-n", ops.SELF, "--", "pi", "logs", "x;", "id"])

    def test_refuses_what_is_not_in_the_lists(self):
        self.refuses()
        self.refuses(HOST)
        self.refuses("other", "images")
        self.refuses(HOST, "shell")
        self.refuses(HOST, "images", "extra")
        self.refuses(HOST, "disk-usage")
        self.refuses(HOST, "restart", "k3s", "extra")
        for value in ("tailscaled", "ssh", "k3s.service", "k3s; id", "--all", "", "k3s\n"):
            self.refuses(HOST, "restart", value)
        for value in ("/", "/root", "../etc", "logs/..", "--files0-from=/etc/shadow", ""):
            self.refuses(HOST, "disk-usage", value)

    def test_refuses_an_action_that_this_host_does_not_allow(self):
        self.refuses(HOST, "reboot", config={**CONFIG, "actions": ["images"]})

    def test_volumes_are_real_directories_of_the_storage(self):
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root)
            (path / "pvc-1_ns_data").mkdir()
            (path / "file").touch()
            (path / "link").symlink_to("/etc")
            config = {**CONFIG, "volumes_path": root}
            for value in ("link", "file", ".", "..", "../etc", "/etc", "pvc-1_ns_data/.."):
                self.refuses(HOST, "volume-usage", value, config=config)
            ops.dispatch(config, [HOST, "volume-usage", "pvc-1_ns_data"])
            self.assertEqual(self.commands[0][-2:], ["--", f"{root}/pvc-1_ns_data"])

    def test_only_disabled_snaps_go(self):
        listing = (
            "Name    Version  Rev    Tracking       Publisher   Notes\n"
            "core22  2025     1748   latest/stable  canonical✓  base,disabled\n"
            "core22  2026     1802   latest/stable  canonical✓  base\n"
            "lxd     5.21     x3     latest/stable  -           disabled\n"
            "disabled 1.0     7      latest/stable  someone     -\n"
            "--purge 1.0      8      latest/stable  someone     disabled\n"
        )
        with mock.patch.object(ops, "output", return_value=listing):
            ops.dispatch(CONFIG, [HOST, "clean-snaps"])
        self.assertEqual(self.commands, [["snap", "remove", "core22", "--revision=1748"], ["snap", "remove", "lxd", "--revision=x3"]])

    def test_defaults(self):
        self.assertLessEqual(set(CONFIG["actions"] + PI["actions"] + NAS["actions"]), set(ops.ACTIONS))
        for service in CONFIG["services"] + PI["services"] + NAS["services"]:
            self.assertFalse(any(word in service.lower() for word in WAY_IN), f"{service} is the way in to the host")
        self.assertIn("reboot", ops.usage(CONFIG))


if __name__ == "__main__":
    unittest.main()
