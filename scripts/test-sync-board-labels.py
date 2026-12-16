#!/usr/bin/env python3
"""Unit tests of scripts/sync-board-labels.py (no network)."""

import importlib.util
import pathlib
import unittest

_spec = importlib.util.spec_from_file_location(
    "sync_board_labels", pathlib.Path(__file__).with_name("sync-board-labels.py")
)
sync = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sync)


def node(state="OPEN", status="Next", klass=None, labels=(), kind="Issue"):
    return {
        "status": {"name": status} if status else None,
        "klass": {"name": klass} if klass else None,
        "content": {
            "__typename": kind,
            "number": 7,
            "state": state,
            "repository": {"nameWithOwner": "Bemesko/grocery-ops"},
            "labels": {"nodes": [{"name": name} for name in labels]},
        },
    }


class Desired(unittest.TestCase):
    def test_open_item_gets_status_and_class(self):
        self.assertEqual(sync.desired("OPEN", "Now", "Fixed date"), {"status:now", "class:fixed-date"})

    def test_closed_or_merged_gets_nothing(self):
        self.assertEqual(sync.desired("CLOSED", "Later", "Standard"), set())
        self.assertEqual(sync.desired("MERGED", "Now", None), set())

    def test_done_or_unknown_column_gets_no_status(self):
        self.assertEqual(sync.desired("OPEN", "Done", None), set())
        self.assertEqual(sync.desired("OPEN", None, None), set())


class Plan(unittest.TestCase):
    def test_moves_status_and_keeps_other_labels(self):
        change = sync.plan(node(status="Now", labels=("bug", "status:next")))
        self.assertEqual(change, ("Bemesko/grocery-ops", 7, {"status:now"}, {"status:next"}))

    def test_no_change_when_in_sync(self):
        self.assertIsNone(sync.plan(node(status="Later", labels=("status:later", "enhancement"))))

    def test_class_cleared_on_board_is_removed(self):
        change = sync.plan(node(status="Later", labels=("status:later", "class:standard")))
        self.assertEqual(change, ("Bemesko/grocery-ops", 7, set(), {"class:standard"}))

    def test_closed_item_loses_managed_labels(self):
        change = sync.plan(node(state="CLOSED", status="Done", labels=("status:now", "class:expedite", "bug")))
        self.assertEqual(change, ("Bemesko/grocery-ops", 7, set(), {"status:now", "class:expedite"}))

    def test_pull_requests_are_synced(self):
        change = sync.plan(node(kind="PullRequest", status="Now", klass="Intangible"))
        self.assertEqual(change, ("Bemesko/grocery-ops", 7, {"status:now", "class:intangible"}, set()))

    def test_draft_and_redacted_items_are_skipped(self):
        self.assertIsNone(sync.plan({"status": {"name": "Now"}, "content": {"__typename": "DraftIssue"}}))
        self.assertIsNone(sync.plan({"status": {"name": "Now"}, "content": None}))


if __name__ == "__main__":
    unittest.main()
