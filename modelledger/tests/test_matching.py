"""Tests for modelledger.matching (assignments, validation, counts)."""

import json
import tempfile
import unittest
from pathlib import Path

from modelledger import contracts as c
from modelledger import matching as m


def fnd(n):
    return {
        "finding_id": f"r-f{n:03d}",
        "run_id": "r",
        "text": "t",
        "severity": "high",
        "location": None,
        "defect_class": None,
    }


def asg(n, assessment="confirmed", defect_id="D1", duplicate_of=None, by="maintainer", reason="why"):
    return {
        "finding_id": f"r-f{n:03d}",
        "defect_id": defect_id,
        "assessment": assessment,
        "duplicate_of": duplicate_of,
        "decided_by": by,
        "reason": reason,
    }


def ref(*ids):
    return {
        "reference_version": "1",
        "case_status": "confirmed",
        "defects": [
            {"defect_id": i, "cause": "x", "location": "a:1", "impact": "y", "severity": "high", "critical": False}
            for i in ids
        ],
    }


def rej(n):
    return asg(n, "rejected", None)


def unc(n):
    return asg(n, "unclear", None)


class LoadAssignmentsTests(unittest.TestCase):
    def write(self, tmp, data):
        p = Path(tmp) / "a.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        return p

    def test_valid(self):
        """Functional: a valid list is loaded."""
        with tempfile.TemporaryDirectory() as tmp:
            p = self.write(tmp, [c.EXAMPLE_ASSIGNMENT])
            self.assertEqual(m.load_assignments(p), [c.EXAMPLE_ASSIGNMENT])

    def test_invalid(self):
        """Functional: missing key and unknown assessment name path and index."""
        bad = {k: v for k, v in c.EXAMPLE_ASSIGNMENT.items() if k != "reason"}
        for entry in (bad, {**c.EXAMPLE_ASSIGNMENT, "assessment": "maybe"}):
            with tempfile.TemporaryDirectory() as tmp:
                p = self.write(tmp, [c.EXAMPLE_ASSIGNMENT, entry])
                with self.assertRaises(ValueError) as ctx:
                    m.load_assignments(p)
                self.assertIn(str(p), str(ctx.exception))
                self.assertIn("1", str(ctx.exception))

    def test_not_a_list(self):
        """Functional: a non-list file is rejected."""
        with tempfile.TemporaryDirectory() as tmp:
            p = self.write(tmp, {"a": 1})
            with self.assertRaises(ValueError):
                m.load_assignments(p)


class ValidateTests(unittest.TestCase):
    def check(self, findings, assignments, defects=("D1",)):
        return m.validate_assignments(findings, ref(*defects), assignments)

    def test_valid(self):
        """Unit: a consistent set has no errors."""
        self.assertEqual(self.check([fnd(1), fnd(2)], [asg(1), asg(2, duplicate_of="r-f001")]), [])

    def test_missing_double_unknown(self):
        """Unit: missing, double and unknown assignments name the finding."""
        errs = self.check([fnd(1), fnd(2)], [asg(1)])
        self.assertTrue(any("r-f002" in e for e in errs))
        errs = self.check([fnd(1)], [asg(1), rej(1)])
        self.assertTrue(any("r-f001" in e for e in errs))
        errs = self.check([fnd(1)], [asg(1), rej(9)])
        self.assertTrue(any("r-f009" in e for e in errs))

    def test_confirmed_needs_known_defect(self):
        """Unit: confirmed needs a defect_id from the reference."""
        for d in (None, "D9"):
            errs = self.check([fnd(1)], [asg(1, defect_id=d)])
            self.assertTrue(any("r-f001" in e for e in errs))

    def test_rejected_unclear_rules(self):
        """Unit: rejected/unclear carry neither defect_id nor duplicate_of."""
        for make in (rej, unc):
            for over in ({"defect_id": "D1"}, {"duplicate_of": "r-f002"}):
                errs = self.check([fnd(1), fnd(2)], [{**make(1), **over}, asg(2)])
                self.assertTrue(any("r-f001" in e for e in errs), (make, over))

    def test_duplicate_rules(self):
        """Unit: duplicate_of must point to an original confirmed finding of the same defect."""
        two = [fnd(1), fnd(2)]
        self.assertTrue(self.check(two, [asg(1), asg(2, duplicate_of="r-f009")]))
        self.assertTrue(self.check(two, [asg(1), asg(2, duplicate_of="r-f002")]))
        self.assertTrue(self.check(two, [rej(1), asg(2, duplicate_of="r-f001")]))
        self.assertTrue(self.check(two, [asg(1, defect_id="D2"), asg(2, duplicate_of="r-f001")], defects=("D1", "D2")))
        three = [fnd(1), fnd(2), fnd(3)]
        self.assertTrue(self.check(three, [asg(1), asg(2, duplicate_of="r-f001"), asg(3, duplicate_of="r-f002")]))

    def test_same_defect_without_link(self):
        """Unit: two confirmed on one defect need a duplicate link."""
        errs = self.check([fnd(1), fnd(2)], [asg(1), asg(2)])
        self.assertTrue(any("D1" in e for e in errs))

    def test_duplicate_finding_ids(self):
        """Unit: colliding finding_ids are an error; counts raises."""
        fs = [fnd(1), fnd(1)]
        errs = self.check(fs, [rej(1)])
        self.assertTrue(any("r-f001: finding_id not unique" in e for e in errs))
        with self.assertRaises(ValueError):
            m.counts(fs, ref("D1"), [rej(1)], "contract")

    def test_none_fields_and_unknown_assessment(self):
        """Unit: None decided_by/reason and unknown assessment are errors."""
        self.assertTrue(self.check([fnd(1)], [asg(1, by=None)]))
        self.assertTrue(self.check([fnd(1)], [asg(1, reason=None)]))
        errs = self.check([fnd(1)], [{**rej(1), "assessment": "maybe"}])
        self.assertTrue(any("r-f001" in e and "assessment" in e for e in errs))

    def test_load_rejects_none_reason(self):
        """Functional: load_assignments rejects reason None."""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a.json"
            p.write_text(json.dumps([{**c.EXAMPLE_ASSIGNMENT, "reason": None}]), encoding="utf-8")
            with self.assertRaises(ValueError):
                m.load_assignments(p)

    def test_empty_fields(self):
        """Unit: decided_by and reason must not be empty."""
        self.assertTrue(self.check([fnd(1)], [asg(1, by="")]))
        self.assertTrue(self.check([fnd(1)], [asg(1, reason=" ")]))


class WrongTypeTests(unittest.TestCase):
    """Required case 4: identifiers of the wrong type are an error text, never an exception."""

    BAD = ([], ["r-f001"], {}, {"a": 1}, 3, True)

    def test_validate_gives_a_text_per_field_and_no_exception(self):
        """Unit (required case 4): finding_id, defect_id, duplicate_of as list, object, number: one error text each, no
        exception."""
        for field in ("finding_id", "defect_id", "duplicate_of"):
            for bad in self.BAD:
                with self.subTest(field=field, bad=bad):
                    errs = m.validate_assignments([fnd(1)], ref("D1"), [asg(1) | {field: bad}])
                    self.assertTrue(any(field in e for e in errs), errs)

    def test_counts_raises_value_error_not_type_error(self):
        """Unit (required case 4): counts reports the same errors as ValueError."""
        with self.assertRaises(ValueError):
            m.counts([fnd(1)], ref("D1"), [asg(1) | {"duplicate_of": ["r-f001"]}], "course")

    def test_load_rejects_the_same_values_with_file_and_entry(self):
        """Functional (required case 4): load_assignments rejects them with file name and entry number; valid files are
        still accepted (null allowed for defect_id and duplicate_of)."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.json"
            for field in ("finding_id", "defect_id", "duplicate_of"):
                for bad in ([], {}, 3):
                    with self.subTest(field=field, bad=bad):
                        path.write_text(json.dumps([asg(1), asg(2) | {field: bad}]), encoding="utf-8")
                        with self.assertRaises(ValueError) as caught:
                            m.load_assignments(path)
                        self.assertIn(str(path), str(caught.exception))
                        self.assertIn("entry 1", str(caught.exception))
            good = [asg(1), asg(2, duplicate_of="r-f001"), rej(3), unc(4)]
            path.write_text(json.dumps(good), encoding="utf-8")
            self.assertEqual(m.load_assignments(path), good)
            self.assertEqual(m.validate_assignments([fnd(n) for n in (1, 2, 3, 4)], ref("D1"), good), [])


class CountsTests(unittest.TestCase):
    def test_duplicate_example(self):
        """Unit: contract 13.4, two findings on one defect."""
        fs, a = [fnd(1), fnd(2)], [asg(1), asg(2, duplicate_of="r-f001")]
        course = m.counts(fs, ref("D1"), a, "course")
        self.assertEqual(course, {"hits": 1, "findings_total": 2, "expected": 1})
        contract = m.counts(fs, ref("D1"), a, "contract")
        self.assertEqual(contract, {"tp": 1, "fp": 0, "fn": 0, "duplicates": 1, "unclear": 0})

    def test_mixed_case(self):
        """Unit: one hit, one rejected, one unclear against two defects."""
        fs, a = [fnd(1), fnd(2), fnd(3)], [asg(1), rej(2), unc(3)]
        self.assertEqual(m.counts(fs, ref("D1", "D2"), a, "course"), {"hits": 1, "findings_total": 3, "expected": 2})
        self.assertEqual(
            m.counts(fs, ref("D1", "D2"), a, "contract"), {"tp": 1, "fp": 1, "fn": 1, "duplicates": 0, "unclear": 1}
        )

    def test_clean_case(self):
        """Unit: no defects and no findings give zeros."""
        self.assertEqual(m.counts([], ref(), [], "course"), {"hits": 0, "findings_total": 0, "expected": 0})
        self.assertEqual(
            m.counts([], ref(), [], "contract"), {"tp": 0, "fp": 0, "fn": 0, "duplicates": 0, "unclear": 0}
        )

    def test_key_sets(self):
        """Unit: result keys equal the contract tuples."""
        self.assertEqual(tuple(m.counts([], ref(), [], "course")), c.COUNTS_COURSE)
        self.assertEqual(tuple(m.counts([], ref(), [], "contract")), c.COUNTS_CONTRACT)

    def test_errors(self):
        """Unit: unknown mode and invalid assignments raise ValueError."""
        with self.assertRaises(ValueError):
            m.counts([], ref(), [], "other")
        with self.assertRaises(ValueError) as ctx:
            m.counts([fnd(1)], ref("D1"), [], "course")
        self.assertIn("r-f001", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
