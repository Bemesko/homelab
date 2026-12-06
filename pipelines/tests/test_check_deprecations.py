"""Unit tests of the deprecation warning (pipelines/scripts/check-deprecations.py)."""

import datetime
import importlib.util
import pathlib
import unittest

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("check_deprecations", HERE.parent / "scripts" / "check-deprecations.py")
deprecations = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deprecations)

DATA = {"deprecated": {"v1": {"use": "v2", "until": datetime.date(2027, 6, 30), "notes": "inputs renamed"}}}
TODAY = datetime.date(2026, 12, 6)


class DeprecationsTest(unittest.TestCase):
    def test_nothing_listed(self):
        self.assertEqual(deprecations.warnings("v1", {"deprecated": {}}, TODAY), [])
        self.assertEqual(deprecations.warnings("v1", {}, TODAY), [])

    def test_listed_major_warns(self):
        (line,) = deprecations.warnings("v1", DATA, TODAY)
        self.assertTrue(line.startswith("::warning"))
        for text in ("v2", "2027-06-30", "inputs renamed", "stops working after"):
            self.assertIn(text, line)

    def test_a_full_version_counts_as_its_major(self):
        self.assertEqual(len(deprecations.warnings("v1.4.2", DATA, TODAY)), 1)

    def test_after_the_date(self):
        (line,) = deprecations.warnings("v1", DATA, datetime.date(2027, 7, 1))
        self.assertIn("may have stopped working on", line)

    def test_other_majors_and_refs_are_not_checked(self):
        for ref in ("v2", "main", "0123456789abcdef0123456789abcdef01234567", "v10"):
            self.assertEqual(deprecations.warnings(ref, DATA, TODAY), [], ref)

    def test_date_as_string(self):
        data = {"deprecated": {"v1": {"use": "v2", "until": "2027-06-30"}}}
        self.assertEqual(len(deprecations.warnings("v1", data, TODAY)), 1)


if __name__ == "__main__":
    unittest.main()
