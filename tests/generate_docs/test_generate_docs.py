"""generate-docs.py writes the documentation from the code (docs/adr/037): what it refuses to write, and what it finds."""

import importlib.util
import pathlib
import unittest
from unittest import mock

SCRIPT = pathlib.Path(__file__).parents[2] / "scripts/generate-docs.py"
spec = importlib.util.spec_from_file_location("generate_docs", SCRIPT)
docs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(docs)


def application(name: str, namespace: str, info=None, values=None) -> dict:
    source = {"chart": name, "helm": {"valuesObject": values}} if values else {"chart": name}
    return {"metadata": {"name": name}, "spec": {"destination": {"namespace": namespace}, "source": source, "info": info or []}}


def adr(topic: str, status: str = "accepted") -> str:
    return f"# 001 — Title\n\n- **Status:** {status}\n- **Date:** 2026-12-27\n{topic}\n## Context\n"


class BlocksTest(unittest.TestCase):
    def test_only_what_is_inside_the_block_changes(self):
        text = "before\n<!-- generated:a -->\nold\n<!-- /generated -->\nafter\n"
        self.assertEqual(docs.rewrite(text, {"a": lambda: "new"}), text.replace("old", "new"))

    def test_an_empty_block_is_filled(self):
        text = "<!-- generated:a -->\n<!-- /generated -->\n"
        self.assertIn("\nnew\n", docs.rewrite(text, {"a": lambda: "new"}))

    def test_an_unknown_block_is_refused(self):
        with self.assertRaises(docs.SourceError):
            docs.rewrite("<!-- generated:b -->\n<!-- /generated -->\n", {"a": lambda: "new"})

    def test_cells_do_not_break_the_table(self):
        self.assertIn(r"| a \| b &lt;APP> |", docs.table(("Header",), [("a | b <APP>",)]))


class SourcesTest(unittest.TestCase):
    def test_a_field_without_a_description_is_refused(self):
        inner = {"properties": {"size": {"description": "Size"}}, "description": "Postgres"}
        self.assertEqual(
            docs.fields({"required": ["db"], "properties": {"db": inner}}),
            [("`db`", "Postgres", "yes"), ("`db.size`", "Size", "")],
        )
        with self.assertRaises(docs.SourceError):
            docs.fields({"properties": {"host": {"type": "string"}}})

    def test_the_interface_of_a_workflow_and_of_an_action(self):
        inputs = "inputs:\n  name: {description: Name, required: true}\n"
        workflow = "on:\n  workflow_call:\n    inputs:\n      name: {description: Name, required: true}\n"
        for text in (inputs, workflow):
            with mock.patch.object(docs.arch, "read", return_value=text):
                self.assertIn("| `name` | input | Name | yes |", docs.interface("file"))

    def inventory(self, *applications: dict):
        docs.inventory.cache_clear()
        self.addCleanup(docs.inventory.cache_clear)
        with mock.patch.object(docs.arch, "applications", return_value=list(applications)):
            return docs.inventory()

    def test_a_service_without_a_description_is_refused(self):
        values = {"ingress": {"hosts": [{"host": "x"}]}}
        with self.assertRaisesRegex(docs.SourceError, "x-app"):
            self.inventory(application("x-app", "x", values=values))
        services, _ = self.inventory(application("x-app", "x", [{"name": "Description", "value": "An app"}], values))
        self.assertIn(("x-app", "An app", "x"), [(item["name"], item["description"], item["host"]) for item in services])

    def test_the_parts_of_a_service_are_not_the_platform(self):
        info = [{"name": "Description", "value": "An app"}]
        applications = [application("x", "x", info, {"hostname": "x"}), application("x-database", "x"), application("other", "other")]
        self.assertEqual(self.inventory(*applications)[1], ["other"])

    def test_every_directory_is_described(self):
        described = {"a": "", "b/one": ""}
        self.assertEqual(docs.layout_problems({"a", "a/any", "b", "b/one"}, described), [])
        self.assertEqual(len(docs.layout_problems({"a", "b", "b/one", "b/two", "c"}, described)), 2)
        self.assertEqual(len(docs.layout_problems({"a", "b"}, described)), 1)

    def test_an_adr_needs_a_topic(self):
        start = "- **Topic:** Observability (start here)\n"
        self.assertIn("**[001](adr/001-a.md) Title**", docs.decisions_index({"001-a.md": adr(start)}))
        self.assertIn("(proposed)", docs.decisions_index({"001-a.md": adr(start, "proposed")}))
        for topic in ("", "- **Topic:** Nothing we know\n", "- **Topic:** Observability\n"):
            with self.subTest(topic), self.assertRaises(docs.SourceError):
                docs.decisions_index({"001-a.md": adr(topic)})
        with self.assertRaises(docs.SourceError):
            docs.decisions_index({"001-a.md": adr(start), "002-b.md": adr(start)})


if __name__ == "__main__":
    unittest.main()
