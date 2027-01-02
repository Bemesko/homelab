import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "ansible/roles/pending_updates/files/homelab-pending-updates"
loader = SourceFileLoader("pending", str(SCRIPT))
pending = module_from_spec(spec_from_loader("pending", loader))
loader.exec_module(pending)

DAY = 86400
START = 1_800_000_000
LISTING = """Listing...
linux-generic/noble-updates,noble-security 7.0.0-44.44 amd64 [upgradable from: 7.0.0-43.43]
libc6/noble-updates 2.43-1 amd64 [upgradable from: 2.43-0]
"""


class PendingUpdatesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.state = Path(tmp.name) / "root", Path(tmp.name) / "state"
        for directory in ("boot", "run", "proc/sys/kernel/random"):
            (self.root / directory).mkdir(parents=True)
        self.state.mkdir()
        self.boot("one")
        self.kernel("7.0.0-9-generic")

    def boot(self, name):
        (self.root / "proc/sys/kernel/random/boot_id").write_text(name + "\n")
        (self.root / "run/reboot-required").unlink(missing_ok=True)

    def kernel(self, release):
        (self.root / "boot" / f"vmlinuz-{release}").touch()

    def lines(self, day=0, listing="", running="7.0.0-9-generic"):
        return pending.report(listing, running, self.root, self.state, START + day * DAY)

    def test_nothing_waits(self):
        self.assertEqual(self.lines(), ["update pending: kind=kernel days=0 what=none", "update pending: kind=reboot days=0 what=none"])

    def test_kernel_is_counted_from_the_first_sight_and_forgotten_when_installed(self):
        self.assertIn("kind=kernel days=0 what=linux-generic", self.lines(0, LISTING)[0])
        self.assertIn("kind=kernel days=31", self.lines(31, LISTING)[0])
        self.assertIn("days=0 what=none", self.lines(32)[0])
        self.assertIn("days=0 what=linux-generic", self.lines(33, LISTING)[0])

    def test_reboot_keeps_its_age_when_apt_rewrites_the_file(self):
        for day in (0, 20):
            (self.root / "run/reboot-required").write_text("*** System restart required ***")
            self.assertIn(f"kind=reboot days={day} what=packages", self.lines(day)[1])

    def test_a_boot_starts_the_count_again(self):
        (self.root / "run/reboot-required").touch()
        self.lines(0)
        self.boot("two")
        (self.root / "run/reboot-required").touch()
        self.assertIn("kind=reboot days=0 what=packages", self.lines(40)[1])

    def test_newer_kernel_of_the_same_flavour(self):
        self.kernel("7.0.0-10-generic")
        self.assertIn("what=7.0.0-10-generic", self.lines()[1])
        self.assertIn("what=none", self.lines(running="7.0.0-10-generic")[1])

    def test_the_other_flavour_of_the_raspberry_pi_does_not_count(self):
        self.kernel("6.12.47+rpt-rpi-v8")
        self.kernel("6.12.62+rpt-rpi-2712")
        self.assertIn("what=none", self.lines(running="6.12.47+rpt-rpi-v8")[1])


if __name__ == "__main__":
    unittest.main()
