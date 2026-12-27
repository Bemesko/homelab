"""Rules of the documentation: H1 and H2 (format), H8 (which files exist), H9 (ADRs name their checks) and H10 (links
work)."""

import datetime
import pathlib
import posixpath
import re
import unittest

from arch import ROOT, RuleTest, Violation, read, tracked_files

ADR_DIR = "docs/adr/"
POST_MORTEM_DIR = "docs/post-mortem/"
RUNBOOK = re.compile(r"docs/runbooks/[a-z0-9-]+\.md")
MARKDOWN = (".md", ".mdx", ".markdown")
# First ADR that has to name what enforces it: the older ones predate the rule.
FIRST_ENFORCED_ADR = 37
# The whole value of the Status line. What changed later goes in an "Amended by" line, and progress in an issue.
ADR_STATUS = re.compile(r"proposed|accepted|rejected|superseded by \[(\d{3})\]\(\1-[a-z0-9-]+\.md\)")
# Where a check can live. A document is not one.
CHECK_PATH = re.compile(
    r"\.pre-commit-config\.yaml|\.github/workflows/[^/]+\.yaml|scripts/.+|(.+/)?tests/.+|.+/values\.schema\.json|infra/.+\.tf"
)
# Lower a limit when text leaves the file; never raise it to fit new prose.
MAX_WORDS = {"AGENTS.md": 350, "README.md": 150}
# A runbook is for an emergency; what can be a command or a message of the tool that fails is not one.
MAX_WORDS_RUNBOOK = 500
# What scripts/generate-docs.py writes does not count: nobody has to keep it up to date.
GENERATED = re.compile(r"<!-- generated:.*?<!-- /generated -->", re.DOTALL)


def is_date(text: str) -> bool:
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        return False
    return re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) is not None


def header_of(text: str) -> str:
    """What comes before the first section."""
    return re.split(r"^## ", text, maxsplit=1, flags=re.MULTILINE)[0]


def adr_format(documents: dict[str, str]) -> list[Violation]:
    violations, numbers = [], {}
    for path, text in documents.items():
        name = re.fullmatch(r"(\d{3})-[a-z0-9-]+\.md", path.removeprefix(ADR_DIR))
        if not name:
            violations.append(Violation(path, "the file name is not NNN-slug.md"))
            continue
        number = name.group(1)
        if number in numbers:
            violations.append(Violation(path, f"repeats the number of {numbers[number]}"))
        numbers.setdefault(number, path)
        header = header_of(text)
        if not re.match(rf"# {number} — \S", text):
            violations.append(Violation(path, f"the first line is not '# {number} — Title'"))
        status = re.search(r"^- \*\*Status:\*\* (.*)$", header, re.MULTILINE)
        if not status:
            violations.append(Violation(path, "has no '- **Status:** ...' line in the header"))
        elif not ADR_STATUS.fullmatch(status.group(1)):
            allowed = "'proposed', 'accepted', 'rejected' or 'superseded by [NNN](NNN-slug.md)'"
            violations.append(Violation(path, f"has the status '{status.group(1)}', which is not {allowed}"))
        date = re.search(r"^- \*\*Date:\*\* (.*)$", header, re.MULTILINE)
        if not date or not is_date(date.group(1)):
            violations.append(Violation(path, "has no '- **Date:** YYYY-MM-DD' line in the header"))
    return violations


def post_mortem_format(documents: dict[str, str]) -> list[Violation]:
    violations = []
    for path, text in documents.items():
        name = re.fullmatch(r"(\d{4}-\d{2}-\d{2})-[a-z0-9-]+\.md", path.removeprefix(POST_MORTEM_DIR))
        if not name or not is_date(name.group(1)):
            violations.append(Violation(path, "the file name is not YYYY-MM-DD-slug.md"))
        if not re.match(r"(---\n.*?\n---\n)?\s*# \S", text, re.DOTALL):
            violations.append(Violation(path, "does not start with a '# Title' (after the front matter, if any)"))
    return violations


def markdown_places(paths: list[str]) -> list[Violation]:
    """ADRs and post mortems have their own format rules; the rest of the repository needs a reason to hold a document."""
    return [
        Violation(path, "is a document outside docs/adr, docs/post-mortem and docs/runbooks")
        for path in paths
        if not path.startswith((ADR_DIR, POST_MORTEM_DIR)) and not RUNBOOK.fullmatch(path)
    ]


def written_words(text: str) -> int:
    return len(GENERATED.sub("", text).split())


def word_limits(words: dict[str, int], limits: dict[str, int]) -> list[Violation]:
    return [
        Violation(path, f"has {words[path]} words, over the limit of {limit}")
        for path, limit in limits.items()
        if words[path] > limit
    ]


def adr_enforcement(documents: dict[str, str], exists) -> list[Violation]:
    violations = []
    for path, text in documents.items():
        number = re.match(r"\d{3}", path.removeprefix(ADR_DIR))
        if not number or int(number.group()) < FIRST_ENFORCED_ADR:
            continue
        line = re.search(r"^- \*\*Enforced by:\*\* (.*)$", header_of(text), re.MULTILINE)
        if not line:
            violations.append(Violation(path, "has no '- **Enforced by:** ...' line in the header"))
            continue
        value = line.group(1)
        if value.startswith("none"):
            if not re.fullmatch(r"none \(.*\w.*\)", value):
                violations.append(Violation(path, "says 'none' without a reason: 'none (reason)'"))
            continue
        checks = re.findall(r"`([^`]+)`", value)
        if not checks:
            violations.append(Violation(path, "names no check between backticks"))
        for check in checks:
            if not CHECK_PATH.fullmatch(check) or not exists(check):
                violations.append(Violation(path, f"names '{check}', which is not the path of a check that exists"))
    return violations


def prose(text: str) -> str:
    """Without the code blocks and the code between backticks, whose brackets and `#` are not links or headings."""
    text = re.sub(r"^ *```.*?^ *```", "", text, flags=re.MULTILINE | re.DOTALL)
    return re.sub(r"(`+)(?!`).*?(?<!`)\1(?!`)", "", text)


def link_targets(path: str, text: str) -> list[tuple[str, str]]:
    """(file, anchor) of each relative link. The file is a path of the repository."""
    found = []
    for link in re.findall(r"\]\(([^)\s]+)\)", prose(text)):
        if re.match(r"[a-z]+:", link):
            continue
        target, _, anchor = link.partition("#")
        found.append((posixpath.normpath(posixpath.join(posixpath.dirname(path), target)) if target else path, anchor))
    return found


def anchors(text: str) -> set[str]:
    """The anchors GitHub gives to the headings."""
    found, times = set(), {}
    text = re.sub(r"^ *```.*?^ *```", "", text, flags=re.MULTILINE | re.DOTALL)
    for heading in re.findall(r"^#+ (.+)$", text, re.MULTILINE):
        heading = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).strip().lower()
        anchor = re.sub(r"[^\w\- ]", "", heading).replace(" ", "-")
        repeated = times.get(anchor, 0)
        times[anchor] = repeated + 1
        found.add(f"{anchor}-{repeated}" if repeated else anchor)
    return found


def broken_links(documents: dict[str, str], exists) -> list[Violation]:
    known = {path: anchors(text) for path, text in documents.items()}
    violations = []
    for path, text in documents.items():
        for target, anchor in link_targets(path, text):
            if not exists(target):
                violations.append(Violation(path, f"links to '{target}', which does not exist"))
            elif anchor and target in known and anchor not in known[target]:
                violations.append(Violation(path, f"links to '#{anchor}', which is not a heading of {target}"))
    return violations


def documents_in(directory: str) -> dict[str, str]:
    return {path: read(path) for path in tracked_files() if path.startswith(directory) and path.endswith(MARKDOWN)}


ADR = "# 040 — Title\n\n- **Status:** accepted\n- **Date:** 2026-12-26\n{extra}\n## Context\n"


class FormatTest(RuleTest):
    FIX = "the portfolio site builds from these files and its deploy fails on another format (docs/adr/028)"

    def test_h1_adrs(self):
        adrs = documents_in(ADR_DIR)
        self.check("H1", adrs, adr_format(adrs), self.FIX)

    def test_h1_bad_cases(self):
        good = ADR.format(extra="")
        for status in ("proposed", "accepted", "rejected", "superseded by [041](041-b.md)"):
            with self.subTest(status):
                self.assertBreaks(adr_format({"docs/adr/040-a.md": good.replace("accepted", status)}))
        for status in ("Accepted", "accepted; to do", "done", "superseded", "superseded by 041", "superseded by [041](042-b.md)"):
            with self.subTest(status):
                self.assertBreaks(adr_format({"docs/adr/040-a.md": good.replace("accepted", status)}), "docs/adr/040-a.md")
        for path, text in {
            "docs/adr/40-a.md": good,
            "docs/adr/sub/040-a.md": good,
            "docs/adr/041-a.md": good,
            "docs/adr/040-b.md": good.replace("—", "-"),
            "docs/adr/040-c.md": good.replace("- **Status:** accepted\n", ""),
            "docs/adr/040-d.md": good.replace("2026-12-26", "26/12/2026"),
            "docs/adr/040-e.md": "# 040 — Title\n\n## Context\n\n- **Status:** accepted\n- **Date:** 2026-12-26\n",
        }.items():
            with self.subTest(path):
                self.assertBreaks(adr_format({path: text}), path)
        self.assertBreaks(adr_format({"docs/adr/040-a.md": good, "docs/adr/040-b.md": good}), "docs/adr/040-b.md")

    def test_h2_post_mortems(self):
        post_mortems = documents_in(POST_MORTEM_DIR)
        self.check("H2", post_mortems, post_mortem_format(post_mortems), self.FIX)

    def test_h2_bad_cases(self):
        self.assertBreaks(post_mortem_format({"docs/post-mortem/2026-12-26-a.md": "---\nstatus: draft\n---\n\n# Title\n"}))
        for path, text in {
            "docs/post-mortem/a.md": "# Title\n",
            "docs/post-mortem/2026-13-01-a.md": "# Title\n",
            "docs/post-mortem/2026-12-26-b.md": "Text without a title\n",
        }.items():
            with self.subTest(path):
                self.assertBreaks(post_mortem_format({path: text}), path)


class PlacesTest(RuleTest):
    def test_h8_places(self):
        paths = [path for path in tracked_files() if path.lower().endswith(MARKDOWN)]
        self.check(
            "H8",
            paths,
            markdown_places(paths),
            "put the text in a document that exists, or in an ADR, a post mortem or a runbook (docs/adr/037)",
        )

    def test_h8_places_bad_cases(self):
        paths = ["docs/runbooks/restore.md", "docs/adr/001-a.md", "docs/notes.md", "docs/runbooks/a/b.md", "PLAN.MD"]
        self.assertBreaks(markdown_places(paths), "docs/notes.md", "docs/runbooks/a/b.md", "PLAN.MD")

    def test_h8_size(self):
        limits = MAX_WORDS | {path: MAX_WORDS_RUNBOOK for path in tracked_files() if RUNBOOK.fullmatch(path)}
        words = {path: written_words(read(path)) for path in limits}
        self.check(
            "H8-size",
            words,
            word_limits(words, limits),
            "a rule belongs in a test, its explanation in an ADR, and a description of the code in scripts/generate-docs.py: "
            "shorten the file, do not raise the limit (docs/adr/037)",
        )

    def test_h8_size_bad_case(self):
        self.assertEqual(written_words("one\n<!-- generated:a -->\ntwo\n<!-- /generated -->\nthree <!-- generated:b -->\nfour\n<!-- /generated -->"), 2)
        self.assertBreaks(word_limits({"A.md": 11, "B.md": 10}, {"A.md": 10, "B.md": 10}), "A.md")


class LinksTest(RuleTest):
    def test_h10_links(self):
        documents = {path: read(path) for path in tracked_files() if path.endswith(MARKDOWN)}
        self.check(
            "H10",
            documents,
            broken_links(documents, lambda target: (ROOT / target).exists()),
            "point the link to where the file or the heading is now",
        )

    def test_h10_bad_cases(self):
        def broken(text: str) -> bool:
            documents = {"docs/a.md": text, "docs/b.md": "# B\n\n## The `x`: *one*, two\n\n```\n# not a heading\n```\n## Same\n## Same\n"}
            return bool(broken_links(documents, lambda target: target in (*documents, "Makefile")))

        for text in (
            "[b](b.md#the-x-one-two) [b](b.md#same-1) [m](../Makefile) [site](https://example.com/x#y)",
            "# Here\n[here](#here)",
            "`[code](gone.md)`\n```\n[code](gone.md)\n```\n",
        ):
            with self.subTest(text):
                self.assertFalse(broken(text))
        for text in ("[b](gone.md)", "[b](Makefile)", "[b](b.md#gone)", "[b](b.md#not-a-heading)", "[here](#gone)"):
            with self.subTest(text):
                self.assertTrue(broken(text))


class EnforcedByTest(RuleTest):
    def test_h9_adrs_name_their_checks(self):
        adrs = documents_in(ADR_DIR)
        self.check(
            "H9",
            adrs,
            adr_enforcement(adrs, lambda check: (ROOT / pathlib.PurePosixPath(check)).is_file()),
            "write the check in the same pull request and name its path between backticks, or 'none (reason)' when the "
            "decision sets no rule (docs/adr/037)",
        )

    def test_h9_bad_cases(self):
        def broken(extra: str, number: str = "040") -> bool:
            documents = {f"docs/adr/{number}-a.md": ADR.format(extra=extra)}
            return bool(adr_enforcement(documents, lambda check: check in ("scripts/a.sh", "README.md")))

        self.assertFalse(broken("- **Enforced by:** `scripts/a.sh`\n"))
        self.assertFalse(broken("- **Enforced by:** none (it only records a choice)\n"))
        self.assertFalse(broken("", number="036"))
        for extra in (
            "",
            "- **Enforced by:** none\n",
            "- **Enforced by:** none ()\n",
            "- **Enforced by:** review\n",
            "- **Enforced by:** `scripts/gone.sh`\n",
            "- **Enforced by:** `README.md`\n",
        ):
            with self.subTest(extra):
                self.assertTrue(broken(extra))


if __name__ == "__main__":
    unittest.main()
