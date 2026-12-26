"""The exceptions file itself (docs/adr/037)."""

import unittest

import yaml
from arch import EXCEPTIONS_FILE, RuleTest, Violation, apply_exceptions


class ExceptionsTest(RuleTest):
    def test_every_exception_has_a_subject_and_a_reason(self):
        data = yaml.safe_load(EXCEPTIONS_FILE.read_text(encoding="utf-8"))
        self.assertTrue(data)
        for rule, entries in data.items():
            subjects = [entry.get("subject") for entry in entries]
            self.assertEqual(len(subjects), len(set(subjects)), f"{rule}: repeated subject")
            for entry in entries:
                self.assertEqual(set(entry), {"subject", "reason"}, f"{rule}: {entry}")
                self.assertTrue(all(isinstance(value, str) and value.strip() for value in entry.values()), f"{rule}: {entry}")

    def test_an_exception_only_covers_its_subject(self):
        left = apply_exceptions([Violation("a", "bad"), Violation("b", "bad")], {"a": "why"})
        self.assertBreaks(left, "b")

    def test_a_stale_exception_fails(self):
        self.assertBreaks(apply_exceptions([], {"gone": "why"}), "gone")

    def test_nothing_to_check_fails(self):
        with self.assertRaises(AssertionError):
            self.check("H0", [], [], "")


if __name__ == "__main__":
    unittest.main()
