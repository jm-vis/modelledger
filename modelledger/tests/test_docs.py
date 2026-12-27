"""Tests for the documentation of modelledger (P3d): the settings reference in README.md and the template.

The reference is a table between ``<!-- settings-reference -->`` and ``<!-- /settings-reference -->`` (first column the
key in backticks); the nested keys stand in a second table between ``<!-- nested-reference -->`` and
``<!-- /nested-reference -->``. The test compares both with the code in both directions. Nothing here starts a model.
"""

import json
import re
import tempfile
import unittest
from pathlib import Path

from modelledger import settings

PACKAGE = Path(settings.__file__).resolve().parent
README = PACKAGE / "README.md"
TEMPLATE = PACKAGE / "templates" / "review-metrics.json"
ROW_KEY = re.compile(r"^\|\s*`([^`]+)`\s*\|")


def table_keys(text: str, name: str) -> list:
    """First-column keys (in backticks) of the table between ``<!-- name -->`` and ``<!-- /name -->``."""
    start, end = f"<!-- {name} -->", f"<!-- /{name} -->"
    if text.count(start) != 1 or text.count(end) != 1:
        raise AssertionError(f"README.md: the markers {start} and {end} must each stand exactly once")
    body = text.split(start, 1)[1].split(end, 1)[0]
    return [m.group(1) for line in body.splitlines() if (m := ROW_KEY.match(line.strip()))]


def nested_expected() -> set:
    """The nested setting keys of the code, named ``session_link.<key>``, ``reviewer.kind`` and
    ``reviewer.<kind>.<key>``."""
    return (
        {f"session_link.{k}" for k in settings.session_link.DEFAULTS}
        | {"reviewer.kind"}
        | {"reviewer.replay.replay_dir"}
        | {f"reviewer.modelquorum.{k}" for k in ("command", *settings.MODELQUORUM_DEFAULTS)}
    )


def differences(documented: list, expected: set, what: str) -> str:
    """Empty when the sets are equal and no key stands twice, else the differences in both directions."""
    seen = set(documented)
    parts = []
    if len(seen) != len(documented):
        parts.append(f"twice in the reference: {sorted(k for k in seen if documented.count(k) > 1)}")
    if expected - seen:
        parts.append(f"in the code, missing in the reference: {sorted(expected - seen)}")
    if seen - expected:
        parts.append(f"in the reference, not in the code: {sorted(seen - expected)}")
    return f"{what}: " + "; ".join(parts) if parts else ""


class SettingsReferenceTests(unittest.TestCase):
    def setUp(self):
        self.text = README.read_text(encoding="utf-8")

    def test_top_level_keys_equal_defaults(self):
        """Required case 11: the key set of the reference equals that of ``settings.DEFAULTS`` (both directions)."""
        problem = differences(
            table_keys(self.text, "settings-reference"),
            set(settings.DEFAULTS),
            "settings reference vs. settings.DEFAULTS",
        )
        self.assertEqual(problem, "", problem)

    def test_nested_keys_equal_code(self):
        """The nested keys (session record, reviewer kinds) stand completely in the second table."""
        problem = differences(
            table_keys(self.text, "nested-reference"),
            nested_expected(),
            "nested reference vs. reviewer and session_link settings",
        )
        self.assertEqual(problem, "", problem)

    def test_difference_is_named(self):
        """The comparison names a missing, a surplus and a duplicate key."""
        message = differences(["a", "b", "b", "z"], {"a", "b", "c"}, "x")
        self.assertIn("['c']", message)
        self.assertIn("['z']", message)
        self.assertIn("twice in the reference: ['b']", message)


CONTRACTS = PACKAGE / "CONTRACTS.md"
PROMISE_HEADER = ("way", "scope", "channel", "output place", "result")
# a refused check: ``no`` or ``not applicable``, then the reason, which must hold more than spaces
REFUSED = re.compile(r"(no|not applicable)\b")
WITH_REASON = re.compile(r"^(no|not applicable), because .*\S")


def promise_table(text: str) -> list:
    """The rows of the table between ``<!-- promise-table -->`` and ``<!-- /promise-table -->`` in CONTRACTS.md, each
    a tuple of its cells (header and separator line included as the first two rows)."""
    start, end = "<!-- promise-table -->", "<!-- /promise-table -->"
    if text.count(start) != 1 or text.count(end) != 1:
        raise AssertionError(f"CONTRACTS.md: the markers {start} and {end} must each stand exactly once")
    body = text.split(start, 1)[1].split(end, 1)[0]
    return [
        tuple(cell.strip() for cell in line.strip().strip("|").split("|"))
        for line in body.splitlines()
        if line.strip().startswith("|")
    ]


class PromiseTableTests(unittest.TestCase):
    def test_the_table_in_the_contract_is_the_promise_of_the_series(self):
        """Unit: the table “Scope of the promise” in CONTRACTS.md is, row by row and cell by cell, malformed.PROMISE
        (through malformed.table_rows), in the same order; no row more, no row less."""
        from modelledger.tests import malformed

        rows = promise_table(CONTRACTS.read_text(encoding="utf-8"))
        self.assertEqual(rows[0], PROMISE_HEADER)
        self.assertTrue(rows[1] and all(set(cell) <= set("-: ") for cell in rows[1]), rows[1])
        documented, expected = rows[2:], malformed.table_rows()
        missing = [r[0] for r in expected if r not in documented]
        extra = [r[0] for r in documented if r not in expected]
        self.assertEqual((missing, extra), ([], []), "rows that differ between CONTRACTS.md and PROMISE")
        self.assertEqual(documented, expected)

    def test_every_row_that_leaves_a_check_out_gives_its_reason(self):
        """Unit: every “not applicable” and every “no” at the file name stands with a reason (“, because …”); the reason
        is not empty and does not consist of spaces only."""
        from modelledger.tests import malformed

        for key, row in malformed.PROMISE.items():
            for name in ("file", "place", "result"):
                value = row[name]
                if isinstance(value, str) and REFUSED.match(value):
                    self.assertRegex(value, WITH_REASON, f"{key}: {name}: no reason given")
            self.assertTrue(
                row["file"] is True
                or row["file"] == malformed.PACKAGE_SPEC
                or str(row["file"]).startswith("no, because "),
                key,
            )


class TemplateTests(unittest.TestCase):
    def test_template_is_plain_json_without_bom(self):
        raw = TEMPLATE.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "the template must be UTF-8 without BOM")
        self.assertIsInstance(json.loads(raw.decode("utf-8")), dict)

    def test_template_has_every_top_level_key_with_the_default_reviewer(self):
        data = json.loads(TEMPLATE.read_text(encoding="utf-8"))
        problem = differences(list(data), set(settings.DEFAULTS), "template vs. settings.DEFAULTS")
        self.assertEqual(problem, "", problem)
        self.assertEqual(data["reviewer"]["kind"], "replay")
        self.assertIsNone(data["session_link"]["workdir"])

    def test_template_passes_load_settings(self):
        """As ``load_settings`` expects the file: ``review-metrics.json`` in the root folder of the project."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "review-metrics.json").write_bytes(TEMPLATE.read_bytes())
            loaded = settings.load_settings(root)
            self.assertEqual(loaded["reviewer"]["kind"], "replay")
            self.assertEqual(loaded["arms"], settings.default_arms())
            self.assertEqual(loaded["session_link"], settings.session_link.normalize(None))
            self.assertEqual(loaded["counting_modes"], ["course", "contract"])
            self.assertEqual(loaded["case_dir"], root / "review-metrics" / "cases")


if __name__ == "__main__":
    unittest.main()
