"""Tests for the rest list F3 of the command ``score`` (package K, L9): one read of the assignments file, the field
named for an int beyond the digit limit, the sums over the arms."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from modelledger import casebuild, pipeline, report
from modelledger.matching import load_assignments
from modelledger.tests.test_integration import REFS, demo_tree, prepare, write_text
from modelledger.tests.test_main import run_cli
from modelledger.tests.test_scoring import F1, F2, decision, defect

NAME = "assignments.json"


class CountedReads:
    """Counts the reads of files of one name through ``Path.read_text`` and ``Path.read_bytes``."""

    def __init__(self, name):
        self.name, self.count = name, 0

    def __enter__(self):
        self._text, self._bytes = Path.read_text, Path.read_bytes
        counter = self

        def read_text(path, *args, **kwargs):
            counter.count += path.name == counter.name
            return counter._text(path, *args, **kwargs)

        def read_bytes(path, *args, **kwargs):
            counter.count += path.name == counter.name
            return counter._bytes(path, *args, **kwargs)

        Path.read_text, Path.read_bytes = read_text, read_bytes
        return self

    def __exit__(self, *exc):
        Path.read_text, Path.read_bytes = self._text, self._bytes


class WriteAssessmentsReadsOnceTests(unittest.TestCase):
    def test_f3_01_the_assignments_file_is_read_once(self):
        """Integration: `score --write-assessments` reads the assignment file of the experiment exactly once; the rows
        are written."""
        with tempfile.TemporaryDirectory() as tmp:
            root = demo_tree(Path(tmp) / "project")
            prepare(root, "demo")
            with CountedReads(NAME) as reads:
                code, out, err = run_cli(
                    "score",
                    *("--project", str(root), "--experiment", "demo", "--references", str(REFS)),
                    "--write-assessments",
                )
            self.assertEqual(code, 0, err)
            self.assertEqual(reads.count, 1, "the assignments file is read once, not once per use")
            self.assertNotIn(" 0 written", out)

    def test_f3_01_counter_case_score_without_the_option_reads_once(self):
        """Integration (counter case): `score` without `--write-assessments` reads the file once and writes no row."""
        with tempfile.TemporaryDirectory() as tmp:
            root = demo_tree(Path(tmp) / "project")
            prepare(root, "demo")
            with CountedReads(NAME) as reads:
                code, out, err = run_cli(
                    "score", *("--project", str(root), "--experiment", "demo", "--references", str(REFS))
                )
            self.assertEqual((code, reads.count), (0, 1), err)
            self.assertNotIn("assessments:", out)


class ReevaluateOneReadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = demo_tree(self.tmp / "project")
        base = [decision(F1, "confirmed", "D1"), decision(F2, "unclear")]
        self.exp = prepare(self.root, "e0", arms=["l4_diff_only"], assignments=base)
        pipeline.score_all(self.root, "e0", REFS)
        self.refs2 = self.tmp / "refs-v2"
        batch = self.tmp / "batch.json"
        write_text(
            batch,
            json.dumps(
                [
                    {"case_id": "demo-01", "defect": defect("D1", "clean case had one after all")},
                    {"case_id": "demo-02", "defect": defect("D2", "raise None with attempts=1")},
                ]
            ),
        )
        casebuild.add_defects(REFS, self.refs2, batch, self.root / "cases")
        self.a2 = self.tmp / "a2.json"
        write_text(self.a2, json.dumps([decision(F1, "confirmed", "D1"), decision(F2, "confirmed", "D2")]))

    def evaluate(self, eval_id):
        return run_cli(
            "score",
            *("--project", str(self.root), "--experiment", "e0", "--references", str(self.refs2)),
            *("--assignments", str(self.a2), "--reevaluate", "--eval", eval_id),
        )

    def test_f3_12_assignments_and_hash_come_from_the_same_bytes(self):
        """Integration: `score --reevaluate` reads the assignment file once; the checksum in the package is that of the
        bytes that were scored."""
        with CountedReads("a2.json") as reads:
            code, _, err = self.evaluate("e1")
        self.assertEqual(code, 0, err)
        self.assertEqual(reads.count, 1, "assignments and hash from two reads")
        package = json.loads((self.exp / "evaluations" / "e1.json").read_text(encoding="utf-8"))
        wanted = hashlib.sha256(self.a2.read_bytes()).hexdigest()
        self.assertIn(wanted, json.dumps(package))

    def test_f3_12_counter_case_a_second_package_reads_its_own_file_once(self):
        """Integration (counter case): a second package with another id again reads exactly once."""
        self.assertEqual(self.evaluate("e1")[0], 0)
        with CountedReads("a2.json") as reads:
            code, _, err = self.evaluate("e2")
        self.assertEqual((code, reads.count), (0, 1), err)


class DigitLimitFieldTests(unittest.TestCase):
    def entry(self, **change):
        base = {"finding_id": '"f"', "defect_id": "null", "assessment": '"unclear"', "duplicate_of": "null"}
        base |= {"decided_by": '"x"', "reason": '"r"'} | change
        return "{" + ", ".join(f'"{k}": {v}' for k, v in base.items()) + "}"

    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.json"
            path.write_text(text, encoding="utf-8", newline="\n")
            with self.assertRaises(ValueError) as caught:
                load_assignments(path)
            return str(caught.exception)

    def test_f3_11_an_int_beyond_the_digit_limit_names_the_field(self):
        """Unit: a whole number of 5000 digits in a text field is rejected, the message names file, entry and exactly
        this field."""
        big = "9" * 5000
        fields = ("finding_id", "defect_id", "decided_by", "reason")
        for field in fields:
            with self.subTest(field=field):
                message = self.load("[" + self.entry(**{field: big}) + "]")
                self.assertIn("a.json", message)
                self.assertIn("entry 0", message)
                self.assertEqual([name for name in fields if name in message], [field])

    def test_f3_11_counter_case_a_small_int_names_the_field_as_before(self):
        """Unit (counter case): a small whole number in `finding_id` names the field as well."""
        message = self.load("[" + self.entry(finding_id="7") + "]")
        self.assertIn("entry 0", message)
        self.assertIn("finding_id must be text, not int", message)

    def test_f3_11_counter_case_broken_json_is_still_a_read_error(self):
        """Unit (counter case): no JSON stays `cannot read JSON`."""
        self.assertIn("cannot read JSON", self.load("[{"))


class CheckedSumTests(unittest.TestCase):
    def test_checked_sum_refuses_what_a_float_cannot_hold(self):
        """Unit (existing behavior, green before): `_checked_sum` names the quantity for sums beyond the floating point
        range; an ordinary sum passes."""
        self.assertEqual(report._checked_sum([1, 2, 0.5], "cost"), 3.5)
        for values in ([10**308, 10**308], [10**308, 10**308, 0.5], [1.7e308, 1.7e308]):
            with self.subTest(values=values):
                with self.assertRaises(ValueError) as caught:
                    report._checked_sum(values, "cost")
                self.assertIn("cost", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
