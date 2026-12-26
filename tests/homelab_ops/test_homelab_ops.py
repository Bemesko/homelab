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
CONFIG = {key: DEFAULTS[f"homelab_ops_{key}"] for key in ("host", "actions", "services", "disk_areas", "volumes_path")}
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
        self.assertEqual({name for name, *_ in expected} | {"volume-usage", "clean-snaps"}, set(ops.ACTIONS))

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
        self.assertLessEqual(set(CONFIG["actions"]), set(ops.ACTIONS))
        for service in CONFIG["services"]:
            self.assertFalse(any(word in service.lower() for word in WAY_IN), f"{service} is the way in to the host")
        self.assertIn("reboot", ops.usage(CONFIG))


if __name__ == "__main__":
    unittest.main()
