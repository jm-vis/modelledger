"""Tests for several defects per finding (measurement contract addendum 1.3): ``further_defect_ids`` in an
assignment, the counts it changes, the rule ``v3`` of an evaluation package, ``further_units`` in the scores and the
units in the report. Nothing here starts a model."""

import contextlib
import copy
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from modelledger import __main__ as cli
from modelledger import ledger, matching, operation, pipeline, report, scoring
from modelledger.metrics import contract_metrics, course_metrics
from modelledger.tests import test_integration as ti
from modelledger.tests import test_report as tr
from modelledger.tests.opfix import OperationBase
from modelledger.tests.test_matching import asg, fnd, ref, rej, unc

FURTHER = "further_defect_ids"


def run_cli(*args):
    """(exit code, standard output, standard error) of one command line, run in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(args))
    return code, out.getvalue(), err.getvalue()


def behind(text, marker):
    """The part of an error text behind the last ``marker`` (the end of a file name that the message carries with its
    absolute path), so that a search for a field or counter name cannot hit the temporary folder; the empty text if the
    marker does not occur (a search in it then fails, instead of passing on the path)."""
    return text.rpartition(marker)[2] if marker in text else ""


def decide(finding, defect="D1", further=None, kind="confirmed", duplicate_of=None):
    """An assignment of the demo experiment; ``further`` is set as ``further_defect_ids`` unless it is None."""
    entry = {
        "finding_id": finding,
        "defect_id": defect,
        "assessment": kind,
        "duplicate_of": duplicate_of,
        "decided_by": "test",
        "reason": "by hand",
    }
    return entry | ({FURTHER: further} if further is not None else {})


def finding_id(repetition=1, n=1, attempt=1):
    return f"demo-02__l4_diff_only__r{repetition}__general__t{attempt}-f00{n}"


def two_defect_references(folder: Path) -> Path:
    """A copy of the demo references whose case ``demo-02`` has a second defect ``D2`` (same reference version)."""
    refs = folder / "refs"
    shutil.copytree(ti.REFS, refs)
    path = refs / "demo-02.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["defects"].append({**data["defects"][0], "defect_id": "D2", "cause": "attempts=1 raises None"})
    ti.write_text(path, json.dumps(data))
    return refs


class TempCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)


# --- the form of further_defect_ids (addendum 1.3 no. 1) -------------------------------------------------------------

# (name, value of the key) pairs that are always wrong, for a confirmed assignment of D1 against D1, D2 and D3
BAD_VALUES = (
    ("null", None),
    ("text", "D2"),
    ("number", 3),
    ("true", True),
    ("object", {"D2": 1}),
    ("entry null", [None]),
    ("entry number", [3]),
    ("entry true", [True]),
    ("entry list", [[]]),
    ("entry object", [{}]),
    ("two unhashable entries", [[], []]),
    ("one text, one null", ["D2", None]),
    ("entry big int", [10**400]),
    ("entry empty", [""]),
    ("entry blank", ["  "]),
    ("entry twice", ["D2", "D2"]),
    ("entry equals defect_id", ["D1"]),
    ("equals defect_id among others", ["D2", "D1"]),
)


class FormTests(TempCase):
    """The forms of ``further_defect_ids``: every test covers one kind of form (several values by ``subTest``);
    ``validate_assignments`` and ``load_assignments`` never end in another exception than their promised channel (a
    list of texts, a ``ValueError`` naming file, entry and field)."""

    def validate(self, *entries, defects=("D1", "D2", "D3")):
        findings = [fnd(n) for n in range(1, len(entries) + 1)]
        return matching.validate_assignments(findings, ref(*defects), list(entries))

    def load(self, *entries):
        path = self.tmp / "a.json"
        path.write_text(json.dumps(list(entries)), encoding="utf-8")
        return path, matching.load_assignments(path)

    def assert_refused_by_both(self, entry, what):
        errors = self.validate(entry)
        self.assertTrue(any(FURTHER in text for text in errors), (what, errors))
        with self.assertRaises(ValueError) as caught:
            self.load(entry)
        message = str(caught.exception)
        self.assertIn(str(self.tmp / "a.json"), message)
        rest = behind(message, "a.json: ")  # the message behind the file path: entry and field
        self.assertTrue("entry 0" in rest and FURTHER in rest, message)
        with self.assertRaises(ValueError):
            matching.counts([fnd(1)], ref("D1", "D2", "D3"), [entry], "course")

    def test_the_key_missing_or_an_empty_list_is_valid_for_every_assessment(self):
        """Unit: key missing, empty list with confirmed, rejected and unclear: both functions accept it; the file reader
        returns the entries unchanged."""
        for entries in (
            [asg(1)],
            [rej(1)],
            [unc(1)],
            [asg(1) | {FURTHER: []}],
            [rej(1) | {FURTHER: []}],
            [unc(1) | {FURTHER: []}],
        ):
            with self.subTest(entries=entries):
                self.assertEqual(self.validate(*entries), [])
                self.assertEqual(self.load(*entries)[1], entries)

    def test_a_valid_list_is_accepted_and_returned_unchanged(self):
        """Unit: one or two ids from the reference with confirmed (also with duplicate_of): both functions accept it."""
        two = [asg(1) | {FURTHER: ["D2", "D3"]}, asg(2, duplicate_of="r-f001") | {FURTHER: ["D2", "D3"]}]
        self.assertEqual(self.validate(asg(1) | {FURTHER: ["D2"]}), [])
        self.assertEqual(self.validate(*two), [])
        self.assertEqual(self.load(*two)[1], two)

    def test_a_wrong_form_is_refused_by_both_functions(self):
        """Unit: null, string, number, boolean value, object instead of a list; entry null, number, boolean value, [] ,
        {} (not hashable), two unhashable entries; entry empty or whitespace; duplicate; equal to defect_id: error text
        of validate_assignments and ValueError of load_assignments (with file, entry and field name), no other
        exception."""
        for name, value in BAD_VALUES:
            with self.subTest(name):
                self.assert_refused_by_both(asg(1) | {FURTHER: value}, name)

    def test_a_deeply_nested_entry_is_refused_without_an_exception(self):
        """Unit: a very deeply nested entry is rejected as a type, never hashed or displayed."""
        deep = []
        for _ in range(100000):
            deep = [deep]
        errors = self.validate(asg(1) | {FURTHER: [deep]})
        self.assertTrue(any(FURTHER in text for text in errors), errors)

    def test_a_defect_that_is_not_in_the_reference_is_an_error_text_only_with_the_reference(self):
        """Unit: validate_assignments names the id and the field; counts reports ValueError; the file reader knows no
        reference and accepts the file."""
        entry = asg(1) | {FURTHER: ["D9"]}
        errors = self.validate(entry)
        self.assertTrue(any(FURTHER in text and "D9" in text for text in errors), errors)
        with self.assertRaises(ValueError):
            matching.counts([fnd(1)], ref("D1", "D2", "D3"), [entry], "contract")
        self.assertEqual(self.load(entry)[1], [entry])

    def test_a_non_empty_list_needs_a_confirmed_assessment(self):
        """Unit: list that is not empty with rejected and unclear: error text and ValueError with the field name."""
        for make in (rej, unc):
            with self.subTest(make.__name__):
                self.assert_refused_by_both(make(1) | {FURTHER: ["D2"]}, make.__name__)

    def test_an_unknown_key_is_refused_by_both_functions(self):
        """Unit: the file reader rejects it, validate_assignments names it in the error text; the key set with or
        without further_defect_ids is allowed."""
        for extra in ({"extra": 1}, {"extra": 1, FURTHER: ["D2"]}):
            with self.subTest(extra=extra):
                entry = asg(1) | extra
                errors = self.validate(entry)
                self.assertTrue(any("extra" in text for text in errors), errors)
                with self.assertRaises(ValueError) as caught:
                    self.load(entry)
                self.assertIn("entry 0", behind(str(caught.exception), "a.json: "))
        self.assertEqual(self.validate(asg(1) | {FURTHER: ["D2"]}), [])

    def test_the_key_set_constants(self):
        """Unit: ASSIGNMENT_FORM stays the required set, the optional key stands in ASSIGNMENT_OPTIONAL."""
        from modelledger import contracts as c

        self.assertEqual(c.ASSIGNMENT_OPTIONAL, (FURTHER, "defect_class"))
        self.assertNotIn(FURTHER, c.ASSIGNMENT_FORM)


# --- the counts (addendum 1.3 no. 2 to 5) -----------------------------------------------------------------------------


class CountsTests(unittest.TestCase):
    def counts(self, findings, defects, assignments):
        reference = ref(*defects)
        return (
            matching.counts(findings, reference, assignments, "course"),
            matching.counts(findings, reference, assignments, "contract"),
        )

    def test_one_finding_with_two_defects_is_two_hits_of_two_units(self):
        """Unit (required case 14): one finding that hits D1 and D2: hits 2 of 2 units, course_metrics does not raise,
        F1 100 %; contract: tp 2, no duplicates."""
        course, contract = self.counts([fnd(1)], ("D1", "D2"), [asg(1) | {FURTHER: ["D2"]}])
        self.assertEqual(course, {"hits": 2, "findings_total": 2, "expected": 2})
        self.assertEqual(contract, {"tp": 2, "fp": 0, "fn": 0, "duplicates": 0, "unclear": 0})
        rates = course_metrics(course)
        self.assertEqual((rates["precision"], rates["recall"], rates["f1"]), (1.0, 1.0, 1.0))
        self.assertEqual(contract_metrics(contract)["f1"], 1.0)
        self.assertEqual(matching.further_units([asg(1) | {FURTHER: ["D2"]}]), 1)

    def test_the_total_grows_by_one_per_entry(self):
        """Unit (required case 14): findings_total is the number of findings plus the number of further ids; false
        alarms and unclear findings count per finding."""
        findings = [fnd(1), fnd(2), fnd(3)]
        course, contract = self.counts(
            findings, ("D1", "D2", "D3", "D4"), [asg(1) | {FURTHER: ["D2", "D3"]}, rej(2), unc(3)]
        )
        self.assertEqual(course, {"hits": 3, "findings_total": 5, "expected": 4})
        self.assertEqual(contract, {"tp": 3, "fp": 1, "fn": 1, "duplicates": 0, "unclear": 1})

    def test_an_overlap_counts_two_hits_one_duplicate_and_one_further_unit(self):
        """Unit (required case 14): finding A hits D1 and also D2, finding B hits D2: hits 2, duplicates 1,
        findings_total 3, further_units 1."""
        assignments = [asg(1) | {FURTHER: ["D2"]}, asg(2, defect_id="D2")]
        course, contract = self.counts([fnd(1), fnd(2)], ("D1", "D2"), assignments)
        self.assertEqual(course, {"hits": 2, "findings_total": 3, "expected": 2})
        self.assertEqual(contract["duplicates"], 1)
        self.assertEqual((contract["tp"], contract["fn"]), (2, 0))
        self.assertEqual(matching.further_units(assignments), 1)

    def test_a_hit_and_a_defect_nobody_names_make_no_duplicate(self):
        """Unit (required case 14): one defect of the reference hit and one not named: duplicates 0; one defect that two
        findings name and one not named: duplicates 1."""
        self.assertEqual(self.counts([fnd(1)], ("D1", "D2"), [asg(1)])[1]["duplicates"], 0)
        two = self.counts([fnd(1), fnd(2)], ("D1", "D2"), [asg(1), asg(2, duplicate_of="r-f001")])
        self.assertEqual(two[1]["duplicates"], 1)

    def test_a_duplicate_with_a_further_entry_adds_to_both_defects(self):
        """Unit (required case 14): an original and its duplicate both name D1 and D2: duplicates 2, hits 2,
        findings_total 4."""
        assignments = [asg(1) | {FURTHER: ["D2"]}, asg(2, duplicate_of="r-f001") | {FURTHER: ["D2"]}]
        course, contract = self.counts([fnd(1), fnd(2)], ("D1", "D2"), assignments)
        self.assertEqual(course, {"hits": 2, "findings_total": 4, "expected": 2})
        self.assertEqual(contract["duplicates"], 2)

    def test_assignments_without_the_key_give_the_numbers_of_rule_v2(self):
        """Unit (required case 14, compatibility): assignments without the key and with an empty list give the same
        numbers as before, number of duplicates included; further_units is 0."""
        findings = [fnd(1), fnd(2), fnd(3), fnd(4)]
        plain = [asg(1), asg(2, duplicate_of="r-f001"), rej(3), unc(4)]
        empty = [a | {FURTHER: []} for a in plain]
        for assignments in (plain, empty):
            course, contract = self.counts(findings, ("D1", "D2"), assignments)
            self.assertEqual(course, {"hits": 1, "findings_total": 4, "expected": 2})
            self.assertEqual(contract, {"tp": 1, "fp": 1, "fn": 1, "duplicates": 1, "unclear": 1})
            self.assertEqual(matching.further_units(assignments), 0)

    def test_the_key_sets_of_the_counts_are_unchanged(self):
        """Unit: for course, counts still delivers exactly hits, findings_total, expected."""
        from modelledger import contracts as c

        course, contract = self.counts([fnd(1)], ("D1", "D2"), [asg(1) | {FURTHER: ["D2"]}])
        self.assertEqual((tuple(course), tuple(contract)), (c.COUNTS_COURSE, c.COUNTS_CONTRACT))


# --- the report (addendum 1.3 no. 3) ----------------------------------------------------------------------------------


def provisional_arm(further_units=None):
    """An arm of the case 'one confirmed finding for D1 and D2 and one unclear finding'."""
    return arm_of([fnd(1), fnd(2)], [asg(1) | {FURTHER: ["D2"]}, unc(2)], further_units)


def arm_of(findings, assignments, further_units=None):
    """An arm with the counts of ``findings`` and ``assignments`` against a reference of D1 and D2."""
    course = matching.counts(findings, ref("D1", "D2"), assignments, "course")
    contract = matching.counts(findings, ref("D1", "D2"), assignments, "contract")
    arm = tr.make_arm("l4_diff_only")
    arm["course"], arm["contract"] = course_metrics(course), contract_metrics(contract)
    arm["cases"] = [{"case_id": "demo-02", "run_status": "completed", "course": course, "contract": contract}]
    if further_units is not None:
        arm["further_units"] = further_units
    return arm


def render(arm):
    data = tr.make_input()
    data["arms"] = [arm]
    return report.render_report(data)


class ReportTests(unittest.TestCase):
    def test_the_provisional_line_counts_reported_findings_not_units(self):
        """Unit (required case 14): one confirmed finding for D1 and D2 and one unclear finding: the provisional line
        names 1 of 2 findings (50.00 %); without further_units in the arm (old counting data) it computes with 3 as
        before."""
        self.assertIn("Provisional: 1 of 2 findings (50.00 %) unclear", render(provisional_arm(1)))
        self.assertIn("Provisional: 1 of 3 findings (33.33 %) unclear", render(provisional_arm()))

    def test_the_tables_name_the_units(self):
        """Unit: the tables of arms and cases call findings_total assessed units, the arm names its further units;
        without the key there is no such line."""
        text = render(provisional_arm(1))
        self.assertIn("Assessed units or false alarms", text)
        self.assertIn("course hits/assessed units/expected", text)
        self.assertNotIn("Findings or false alarms", text)
        self.assertIn("Further units (further defects per finding): 1", text)
        self.assertNotIn("Further units", render(provisional_arm()))

    def test_the_tables_stay_consistent_with_the_extra_line(self):
        """Unit: every table row has as many cells as its header row."""
        header = None
        for line in render(provisional_arm(1)).splitlines():
            if not line.startswith("|"):
                header = None
                continue
            cells = len(line.strip().strip("|").split("|"))
            header = header or cells
            self.assertEqual(cells, header, line)

    def test_further_units_that_are_no_finite_number_are_refused(self):
        """Unit: further_units as string, null, list, infinity, 10**400: ValueError with the field name."""
        for value in ("x", None, [], float("inf"), 10**400):
            with self.subTest(value=str(value)[:20]):
                arm = provisional_arm()
                arm["further_units"] = value
                with self.assertRaises(ValueError) as caught:
                    render(arm)
                self.assertIn("further_units", str(caught.exception))

    def test_further_units_outside_the_range_of_the_counts_are_refused(self):
        """Unit: further_units is 0 or a whole number from 1 to findings_total minus unclear minus 1 of the arm (at
        least one confirmed finding carries the further defects): the limit reached exactly is valid; too large,
        negative, decimal number, boolean value: ValueError with the field name."""
        # provisional_arm: course.findings_total = 2 findings + 1 further unit = 3 and contract.unclear = 1, so
        # room = 3 - 1 = 2 findings that are not unclear (units included) and the upper limit is room - 1 = 1.
        # 0 is valid (1 unclear of 3 findings), 1 is the limit (3 - 1 = 2 reported findings, one of them confirmed).
        for value, line in ((0, "1 of 3 findings (33.33 %)"), (1, "1 of 2 findings (50.00 %)")):
            with self.subTest(valid=value):
                self.assertIn(
                    f"Provisional: {line.replace(' %', chr(0xA0) + '%')} unclear", render(provisional_arm(value))
                )
        # 2 would leave 3 - 2 = 1 reported finding, the unclear one: none is left to be confirmed; 3 is more than the
        # units; -1 and 0.5 are below 1 (0.5 is no whole number either); 1.0 is within 0..1 and is refused only for its
        # type; 1.5 and 2.0 are floats above the limit; True is a bool
        for value in (2, 3, -1, 0.5, 1.0, 1.5, 2.0, True):
            with self.subTest(refused=value):
                arm = provisional_arm()
                arm["further_units"] = value
                with self.assertRaises(ValueError) as caught:
                    render(arm)
                self.assertIn("further_units", str(caught.exception))
        with self.assertRaises(ValueError) as caught:  # the message names the limit: room 2, limit 2 - 1 = 1
            render(provisional_arm(2))
        self.assertIn("must be 0, or a positive whole number of at most 1 ", str(caught.exception))

    def test_an_arm_of_unclear_findings_only_and_an_empty_arm_are_valid(self):
        """Unit: an arm with unclear findings only and further_units 0 is valid (3 of 3 unclear), with further_units 1
        or -1 it is not, and the message names no range above 0; an empty arm is valid and has no provisional line."""
        # three unclear findings: course.findings_total = 3, contract.unclear = 3, room = 0, so only 0 is allowed
        text = render(arm_of([fnd(n) for n in (1, 2, 3)], [unc(n) for n in (1, 2, 3)], 0))
        self.assertIn(f"Provisional: 3 of 3 findings (100.00{chr(0xA0)}%) unclear", text)
        for value in (1, -1):
            with self.subTest(refused=value):
                with self.assertRaises(ValueError) as caught:
                    render(arm_of([fnd(n) for n in (1, 2, 3)], [unc(n) for n in (1, 2, 3)], value))
                self.assertTrue(
                    str(caught.exception).endswith(f"further_units {value} must be 0"), str(caught.exception)
                )
        # no finding: course.findings_total = 0 and contract.unclear = 0, the share has no denominator, no line
        self.assertNotIn("Provisional", render(arm_of([], [], 0)))

    def test_more_unclear_findings_than_units_are_refused_even_for_zero(self):
        """Unit: findings_total 0 with unclear 1 and further_units 0 is a ValueError with the field name."""
        # findings_total = 0 and unclear = 1: room = 0 - 1 = -1 < 0
        arm = arm_of([], [], 0)
        arm["contract"]["unclear"] = 1
        with self.assertRaises(ValueError) as caught:
            render(arm)
        self.assertIn("further_units 0: contract.unclear exceeds course.findings_total", str(caught.exception))

    def test_counts_as_floats_are_refused_with_the_key_and_read_as_before_without_it(self):
        """Unit: with further_units in the arm a count as a decimal number (findings_total 3.0 and 9007199254740996.0,
        unclear 1.0) is a ValueError that names further_units and the count; without the key the arm computes with the
        same decimal numbers as it did before the key existed."""
        # without the key nothing changes: findings_total 3.0 and unclear 1.0 give "1 of 3.0" (33.33 %), as before
        for total, unclear in ((3.0, 1), (3, 1.0), (9007199254740996.0, 1)):
            with self.subTest(total=total, unclear=unclear):
                arm = provisional_arm()
                arm["course"]["findings_total"], arm["contract"]["unclear"] = total, unclear
                counter = "course.findings_total" if isinstance(total, float) else "contract.unclear"
                render(arm)  # no key: no refusal
                arm["further_units"] = 0
                with self.assertRaises(ValueError) as caught:
                    render(arm)
                self.assertTrue(
                    "further_units" in str(caught.exception) and counter in str(caught.exception), str(caught.exception)
                )

    def test_a_large_deduction_is_made_per_arm_in_whole_numbers(self):
        """Unit: two arms, the first with whole numbers and a large deduction, the second without the key and with a
        decimal number, give the provisional line with exactly 19.0 reported findings."""
        # arm A: findings_total 9007199254740996, unclear 2, further_units 9007199254740993 = room - 1 (room =
        # 9007199254740994): 3 reported findings. Arm B without the key: findings_total 16.0 (a float), unclear 0.
        # Deduction per arm: 3 + 16.0 = 19.0 reported findings, 2 unclear: 2 / 19.0 = 10.53 % is over 10 %, the line
        # must stand. Summing in one go (the earlier way) rounds: 9007199254740996 + 16.0 = 9007199254741012.0, and
        # less the int 9007199254740993 (converted to 9007199254740992.0) gives 20.0; 2 / 20.0 = 10 % shows no line.
        self.assertEqual(sum([9007199254740996, 16.0, -9007199254740993]), 20.0)
        first = provisional_arm(9007199254740993)
        first["course"]["findings_total"], first["contract"]["unclear"] = 9007199254740996, 2
        second = provisional_arm()
        second["course"]["findings_total"], second["contract"]["unclear"] = 16.0, 0
        data = tr.make_input()
        data["arms"] = [first, second]
        self.assertIn(f"Provisional: 2 of 19.0 findings (10.53{chr(0xA0)}%) unclear", report.render_report(data))

    def test_a_counter_of_the_wrong_type_names_further_units_in_the_report(self):
        """Unit: with further_units 0 and findings_total True or unclear False the single report names further_units and
        the count."""
        # every case builds a fresh valid arm (findings_total 3, unclear 1, further_units 0) and falsifies exactly one
        # counter; the name of the other counter must not appear in the message
        for counter, other, section, key in (
            ("course.findings_total", "contract.unclear", "course", "findings_total"),
            ("contract.unclear", "course.findings_total", "contract", "unclear"),
        ):
            with self.subTest(counter):
                arm = provisional_arm(0)
                arm[section][key] = section == "course"
                with self.assertRaises(ValueError) as caught:
                    render(arm)
                self.assertTrue(
                    "further_units" in str(caught.exception) and counter in str(caught.exception), str(caught.exception)
                )
                self.assertNotIn(other, str(caught.exception))

    def test_every_case_of_further_units_against_the_room(self):
        """Unit: further_units against the room = findings_total - unclear: missing key 0; 0 with room -1 (rejected), 0,
        1, 5 (valid); 1 with room 1 (rejected) and 2 (valid); room - 1 valid and room rejected with room 5; True, 1.0,
        -1 never; a count as decimal number or bool with the key present: rejected with the name of the count, without
        the key 0."""

        def call(room, unclear=0, **key):
            arm = {"course": {"findings_total": room + unclear}, "contract": {"unclear": unclear}} | key
            return report._further_units(arm, "")

        self.assertEqual(call(5), 0)  # key missing
        self.assertEqual(call(-1, unclear=1), 0)  # key missing, findings_total 0, unclear 1: no refusal, as before
        for room in (0, 1, 5):
            self.assertEqual(call(room, further_units=0), 0)
        with self.assertRaises(ValueError):
            call(-1, unclear=1, further_units=0)  # findings_total 0, unclear 1: room -1
        self.assertEqual(call(2, further_units=1), 1)
        with self.assertRaises(ValueError):
            call(1, further_units=1)
        self.assertEqual(call(5, further_units=4), 4)  # room - 1, the limit
        with self.assertRaises(ValueError):
            call(5, further_units=5)  # room
        for value in (True, 1.0, -1):
            with self.subTest(refused=value), self.assertRaises(ValueError):
                call(5, further_units=value)
        # counters that are no int, with the key present: the message names the key and the counter; without the key
        # the same arm is read as before (0)
        for name, arm, plain in (
            (
                "float findings_total 3.0",
                {"course": {"findings_total": 3.0}, "contract": {"unclear": 1}},
                "course.findings_total",
            ),
            (
                "float findings_total 9007199254740996.0",
                {"course": {"findings_total": 9007199254740996.0}, "contract": {"unclear": 0}},
                "course.findings_total",
            ),
            ("float unclear 1.0", {"course": {"findings_total": 3}, "contract": {"unclear": 1.0}}, "contract.unclear"),
            (
                "bool findings_total",
                {"course": {"findings_total": True}, "contract": {"unclear": 0}},
                "course.findings_total",
            ),
            ("bool unclear", {"course": {"findings_total": 3}, "contract": {"unclear": False}}, "contract.unclear"),
        ):
            with self.subTest(name):
                self.assertEqual(report._further_units(arm, ""), 0)
                with self.assertRaises(ValueError) as caught:
                    report._further_units(arm | {"further_units": 0}, "")
                self.assertTrue("further_units" in str(caught.exception) and plain in str(caught.exception))

    def test_the_input_is_not_modified(self):
        """Unit: the input of the report stays unchanged."""
        data = tr.make_input()
        data["arms"] = [provisional_arm(1)]
        snapshot = copy.deepcopy(data)
        report.render_report(data)
        self.assertEqual(data, snapshot)


# --- the evaluation through the pipeline (required cases 14 and 15) ---------------------------------------------------


class ScoreTests(TempCase):
    """The demo with a second defect in ``demo-02``: both findings of ``l4_diff_only`` per repetition, the first one
    for D1 and D2, the second one for D2 only."""

    def setUp(self):
        super().setUp()
        self.root = ti.demo_tree(self.tmp / "project")
        self.refs = two_defect_references(self.tmp)
        pipeline.run_all(self.root, arms=["l4_diff_only"], references=self.refs, experiment="x", repetitions=2)
        self.exp = self.root / "out" / "x"

    def overlapping(self, repetition):
        return [decide(finding_id(repetition, 1), "D1", ["D2"]), decide(finding_id(repetition, 2), "D2")]

    def score(self, assignments):
        ti.write_text(self.exp / "assignments.json", json.dumps(assignments))
        return pipeline.score_all(self.root, "x", references=self.refs)

    def test_units_are_summed_per_case_arm_and_repetition_block(self):
        """Integration (required case 14): arm sum and repetition blocks of an experiment with further units compute
        without an error; further_units stands per case and per arm (also in scores.json), course stays at three
        keys."""
        scores = self.score(self.overlapping(1) + self.overlapping(2))
        arm = scores["arms"][0]
        mine = [k for k in arm["cases"] if k["case_id"] == "demo-02"]
        self.assertEqual(len(mine), 2)
        for case in mine:
            self.assertEqual(case["course"], {"hits": 2, "findings_total": 3, "expected": 2})
            self.assertEqual((case["further_units"], case["contract"]["duplicates"]), (1, 1))
        self.assertEqual([k["further_units"] for k in arm["cases"] if k["case_id"] != "demo-02"], [0] * 4)
        self.assertEqual((arm["further_units"], arm["course"]["hits"], arm["course"]["findings_total"]), (2, 4, 6))
        self.assertNotIn("further_units", arm["course"])
        self.assertEqual([b["course"]["findings_total"] for b in arm["spread"]["blocks"]], [3, 3])
        stored = json.loads((self.exp / "scores.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["arms"][0]["further_units"], 2)

    def test_the_report_names_the_units_and_reads_old_counts(self):
        """Integration (required case 14): the report of the experiment names assessed units and the further units per
        arm; the provisional line computes with the reported findings (2 of 4); counting data without the key (old
        scores.json) are read with 0, the line then computes with all units (2 of 6)."""
        unclear = [decide(finding_id(r, 2), None, kind="unclear") for r in (1, 2)]
        self.score([decide(finding_id(r, 1), "D1", ["D2"]) for r in (1, 2)] + unclear)
        text = pipeline.report_all(self.root, "x").read_text(encoding="utf-8")
        self.assertIn("Further units (further defects per finding): 2", text)
        self.assertIn("course hits/assessed units/expected", text)
        self.assertIn("Provisional: 2 of 4 findings (50.00 %) unclear", text)
        old = json.loads((self.exp / "scores.json").read_text(encoding="utf-8"))
        for arm in old["arms"]:
            del arm["further_units"]
            for case in arm["cases"]:
                del case["further_units"]
        text = report.render_report({**old, "coverage": {}})
        self.assertNotIn("Further units", text)
        self.assertIn("Assessed units or false alarms", text)
        self.assertIn("Provisional: 2 of 6 findings (33.33 %) unclear", text)

    def test_report_reads_summed_further_units_across_repetitions(self):
        """Integration: an arm with two repetitions, each with one further unit, one unclear and one rejected finding:
        scores.json and report are written without an exception, the further units stand summed (2) in the report."""
        # repetition 1: f001 confirmed D1 + D2, f002 unclear; repetition 2: f001 confirmed D1 + D2, f002 rejected.
        # Arm: course.findings_total = 3 + 3 = 6, contract.unclear = 1, further_units = 1 + 1 = 2; the limit is
        # 6 - 1 - 1 = 4. The limit is reached only when exactly one reported finding that is not unclear carries all
        # units (PackageTests: 3 - 1 - 1 = 1 with one unit).
        self.score(
            [
                decide(finding_id(1, 1), "D1", ["D2"]),
                decide(finding_id(1, 2), None, kind="unclear"),
                decide(finding_id(2, 1), "D1", ["D2"]),
                decide(finding_id(2, 2), None, kind="rejected"),
            ]
        )
        text = pipeline.report_all(self.root, "x").read_text(encoding="utf-8")
        self.assertIn("Further units (further defects per finding): 2", text)
        self.assertIn(f"Provisional: 1 of 4 findings (25.00{chr(0xA0)}%) unclear", text)

    def test_a_bad_further_id_is_refused_before_any_count(self):
        """Integration: a further id outside the reference at a scored finding is a ValueError with file name, finding
        id, field name and id, before a run is counted."""
        # The assignments cover no finding of repetition 1, which the counting of that run would refuse first with
        # "no assignment" (a message without D9 and without the field name). Only the check before the counting names
        # the finding of repetition 2 with the field and D9.
        with self.assertRaises(ValueError) as caught:
            self.score([decide(finding_id(2, 1), "D1", ["D9"])])
        message = str(caught.exception)
        self.assertTrue(all(part in message for part in ("assignments.json", finding_id(2, 1), FURTHER, "D9")), message)
        self.assertNotIn("no assignment", message)

    def test_a_case_without_a_reference_cannot_check_a_further_id(self):
        """Integration: if the plan lacks reference_version and the reference store lacks the reference of the case, a
        further id is a ValueError with file name, finding id, field name and case, not a skip."""
        # demo-02 is the only case whose reference_version is removed from the plan and whose reference file is removed,
        # so check_reference_versions compares None with None and passes; the other two cases keep their references.
        plan = json.loads((self.exp / "plan.json").read_text(encoding="utf-8"))
        for job in plan["jobs"]:
            if job["case_id"] == "demo-02":
                del job["reference_version"]
        ti.write_text(self.exp / "plan.json", json.dumps(plan))
        (self.refs / "demo-02.json").unlink()
        with self.assertRaises(ValueError) as caught:
            self.score([decide(finding_id(1, 1), "D1", ["D2"])])
        message = str(caught.exception)
        self.assertTrue(
            all(part in message for part in ("assignments.json", finding_id(1, 1), FURTHER, "demo-02")), message
        )
        self.assertIn("without a reference", message)

    def test_a_non_empty_list_on_a_rejected_finding_is_refused_by_the_file_reader(self):
        """Integration: a list that is not empty with rejected is already at the reading of the file a ValueError with
        file name, entry 0 and field name."""
        with self.assertRaises(ValueError) as caught:
            self.score([decide(finding_id(1, 1), None, ["D2"], kind="rejected")])
        message = str(caught.exception)
        rest = behind(message, "assignments.json: ")  # behind the file path: entry and field
        self.assertTrue("assignments.json" in message and "entry 0" in rest and FURTHER in rest, message)


class DemoNumbersTests(TempCase):
    def test_the_demo_without_the_key_gives_the_numbers_of_rule_v2(self):
        """Integration (required case 14, compatibility): the demo assignments without the key give hits 1 of 2 units,
        one duplicate and further_units 0; with an empty list per entry all arms are equal."""
        root = ti.demo_tree(self.tmp / "project")
        exp = ti.prepare(root, "demo")
        scores = pipeline.score_all(root, "demo", references=ti.REFS)
        arm = next(a for a in scores["arms"] if a["variant"] == "l4_diff_only")
        case = next(k for k in arm["cases"] if k["case_id"] == "demo-02")
        self.assertEqual(case["course"], {"hits": 1, "findings_total": 2, "expected": 1})
        self.assertEqual(case["contract"], {"tp": 1, "fp": 0, "fn": 0, "duplicates": 1, "unclear": 0})
        self.assertEqual((case["further_units"], arm["further_units"]), (0, 0))
        self.assertTrue(all(a["further_units"] == 0 for a in scores["arms"]))
        entries = json.loads((exp / "assignments.json").read_text(encoding="utf-8"))
        ti.write_text(exp / "assignments.json", json.dumps([e | {FURTHER: []} for e in entries]))
        self.assertEqual(pipeline.score_all(root, "demo", references=ti.REFS)["arms"], scores["arms"])


class AfterARetryTests(ti.ClaudeProject):
    """A further defect on a finding of the replaced first attempt is checked against the reference, but not counted
    (addendum 1.3 no. 1)."""

    def setUp(self):
        super().setUp()
        path = self.refs / "demo-02.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["defects"].append({**data["defects"][0], "defect_id": "D2", "cause": "attempts=1 raises None"})
        ti.write_text(path, json.dumps(data))
        self.run_exp(ti.RetryTests.flaky)
        pipeline.retry_failed(
            self.root, "exp", references=self.refs, reviewer=ti.scripted(), session_link=self.link_spec()
        )

    def assignments(self, first_attempt):
        return ti.assignments_for(["l4_diff_only"], attempt=2) + [first_attempt]

    def test_a_further_id_outside_the_reference_at_a_replaced_finding_is_refused(self):
        """Integration: a further id outside the reference at a finding of the replaced first attempt is a ValueError
        with file name, field name and id; the id of a defect of the reference is accepted and not counted."""
        with self.assertRaises(ValueError) as caught:
            self.score(assignments=self.assignments(decide(finding_id(1, 1, 1), "D1", ["D9"])))
        self.assertTrue(
            all(part in str(caught.exception) for part in ("assignments.json", finding_id(1, 1, 1), FURTHER, "D9"))
        )
        base = self.score(assignments=ti.assignments_for(["l4_diff_only"], attempt=2))["arms"][0]
        scores = self.score(assignments=self.assignments(decide(finding_id(1, 1, 1), "D1", ["D2"])))["arms"][0]
        self.assertEqual((scores["course"], scores["further_units"]), (base["course"], 0))
        self.assertEqual(scores["contract"], base["contract"])


# --- the writers of assessments and the package (required case 15) ----------------------------------------------------


class WriteAssessmentsTests(TempCase):
    def test_the_ledger_row_keeps_its_field_set_and_the_count_is_named(self):
        """Integration (required case 15): score --write-assessments with a list that is not empty writes the finding
        row with an unchanged field set and only defect_id, verify-ledger stays green, the output names the number of
        ids not taken over."""
        root = ti.demo_tree(self.tmp / "project")
        refs = two_defect_references(self.tmp)
        pipeline.run_all(root, arms=["l4_diff_only"], references=refs, experiment="x")
        exp, ledger_file = root / "out" / "x", root / "out" / "metrics-ledger.jsonl"
        ti.write_text(
            exp / "assignments.json",
            json.dumps([decide(finding_id(1, 1), "D1", ["D2"]), decide(finding_id(1, 2), "D2")]),
        )
        before = scoring.latest_findings(scoring.ledger_rows(ledger_file, exp))[finding_id(1, 1)]
        code, out, err = run_cli(
            "score", "--project", str(root), "--experiment", "x", "--references", str(refs), "--write-assessments"
        )
        self.assertEqual((code, err), (0, ""))
        self.assertIn("2 written", out)
        self.assertIn("1 further defect ids not written", out)
        after = scoring.latest_findings(scoring.ledger_rows(ledger_file, exp))[finding_id(1, 1)]
        self.assertEqual(set(after), set(before))
        self.assertNotIn(FURTHER, after)  # the ledger has no field for it, whatever the writer does
        self.assertEqual((after["defect_id"], after["assessment"]), ("D1", "confirmed"))
        self.assertEqual(ledger.verify(ledger_file), [])
        code, out, err = run_cli("verify-ledger", str(ledger_file))
        self.assertEqual(code, 0, err)
        self.assertIn(
            "0 written",
            run_cli(
                "score", "--project", str(root), "--experiment", "x", "--references", str(refs), "--write-assessments"
            )[1],
        )


class AssessTests(OperationBase):
    """``assess`` has no reference: a non-empty list is an error text, a missing key or an empty list works as
    before."""

    def setUp(self):
        super().setUp()
        done = self.stage(text=tr.THREE)
        self.op = done["experiment_id"]
        self.exp = self.project / "out" / self.op
        self.ids = [f"{done['run_id']}__general__t1-f00{n}" for n in (1, 2, 3)]

    def entries(self, **extra):
        first = tr.asg(self.ids[0], "confirmed", f"Fix {self.c2[:10]}") | extra
        return [first, tr.asg(self.ids[1], "rejected", "only style"), tr.asg(self.ids[2], "unclear", "not decidable")]

    def assess(self, entries):
        path = self.tmp / "a.json"
        path.write_text(json.dumps(entries), encoding="utf-8")
        return operation.assess(self.project, self.op, path)

    def test_a_non_empty_list_is_refused_and_nothing_is_written(self):
        """Integration (required case 15): assess with a list that is not empty: ValueError with field name and finding,
        no ledger record, no assignments.json."""
        rows = len(scoring.ledger_rows(self.ledger_path, self.exp))
        with self.assertRaises(ValueError) as caught:
            self.assess(self.entries(**{FURTHER: ["D2"]}))
        self.assertTrue(all(part in str(caught.exception) for part in (FURTHER, self.ids[0])))
        self.assertEqual(len(scoring.ledger_rows(self.ledger_path, self.exp)), rows)
        self.assertFalse((self.exp / "assignments.json").exists())

    def test_the_key_missing_or_an_empty_list_works_as_before(self):
        """Integration (required case 15): missing key and empty list: three finding rows as before."""
        self.assertEqual(self.assess(self.entries())["written"], 3)
        self.assertEqual(self.assess(self.entries(**{FURTHER: []}))["written"], 0)


class PackageTests(TempCase):
    """Two evaluation packages of one project, ``xa/e1`` and ``xb/e1``, made by ``score --reevaluate``."""

    def setUp(self):
        super().setUp()
        self.root = ti.demo_tree(self.tmp / "project")
        self.refs = two_defect_references(self.tmp)
        for name in ("xa", "xb"):
            pipeline.run_all(self.root, arms=["l4_diff_only"], references=self.refs, experiment=name)
            exp = self.root / "out" / name
            ti.write_text(
                exp / "assignments.json",
                json.dumps([decide(finding_id(1, 1), "D1", ["D2"]), decide(finding_id(1, 2), None, kind="unclear")]),
            )
            scoring.evaluate(self.root, name, self.refs, exp / "assignments.json", "e1")

    def compare(self):
        return run_cli("report", "--project", str(self.root), "--compare", "xa/e1", "xb/e1")

    @staticmethod
    def message_of(err):
        """The error line of ``report --compare`` behind the path of the counts file: ``(xa/e1): scores.arms[0]...``.
        The package name and the field stand in it; the absolute path (and with it the temporary folder) does not."""
        return behind(err, "e1.scores.json ")

    def edit(self, name, file, change):
        path = self.root / "out" / name / "evaluations" / file
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        ti.write_text(path, json.dumps(data))

    def test_a_package_names_rule_v3_and_the_comparison_names_the_units(self):
        """Integration (required case 15): the evaluation package names v3; the comparison of two packages calls
        findings_total assessed units."""
        package = json.loads((self.root / "out" / "xa" / "evaluations" / "e1.json").read_text(encoding="utf-8"))
        self.assertEqual((package["assignment_rule"], scoring.ASSIGNMENT_RULE), ("v3", "v3"))
        code, out, err = self.compare()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("course hits/assessed units/expected", out)
        self.assertIn("| xa/e1 | 2/3/", out)
        self.assertIn("xa/e1: Provisional: 1 of 2 findings (50.00 %) unclear", out)

    def test_packages_of_different_rules_are_never_compared(self):
        """Integration (required case 15): a package of rule v3 against a package of rule v2: it stops with the reason,
        no output."""
        self.edit("xb", "e1.json", lambda data: data.update(assignment_rule="v2"))
        code, out, err = self.compare()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("assignment_rule", err)

    def test_a_package_of_rule_v2_with_counts_without_further_units_is_read(self):
        """Integration (required case 15, compatibility): two packages of rule v2 with the numbers of rule v2 (one
        confirmed, one unclear finding, no further_units) are compared; the missing key counts as 0, the provisional
        line names 1 of 2 findings."""

        # v2 numbers of demo-02: two findings, one confirmed for D1 (hit) and one unclear: course.findings_total = 2,
        # hits = 1, contract.unclear = 1; no further unit exists, so the reported findings are 2 and 1 / 2 = 50 %.
        def drop(data):
            for arm in data["arms"]:
                del arm["further_units"]
                for case in arm["cases"]:
                    del case["further_units"]

        for name in ("xc", "xd"):
            pipeline.run_all(self.root, arms=["l4_diff_only"], references=self.refs, experiment=name)
            exp = self.root / "out" / name
            ti.write_text(
                exp / "assignments.json",
                json.dumps([decide(finding_id(1, 1), "D1"), decide(finding_id(1, 2), None, kind="unclear")]),
            )
            scoring.evaluate(self.root, name, self.refs, exp / "assignments.json", "e1")
            self.edit(name, "e1.scores.json", drop)
            self.edit(name, "e1.json", lambda data: data.update(assignment_rule="v2"))
        code, out, err = run_cli("report", "--project", str(self.root), "--compare", "xc/e1", "xd/e1")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("course hits/assessed units/expected", out)
        self.assertIn("| xc/e1 | 1/2/", out)
        self.assertIn("xc/e1: Provisional: 1 of 2 findings (50.00 %) unclear", out)

    def test_further_units_outside_the_range_of_the_counts_are_refused_by_the_comparison(self):
        """Integration: further_units above findings_total minus unclear minus 1, negative or a decimal number in the
        counting data of a package: report --compare ends with exit 1 and names package and field; the limit itself is
        valid."""
        # arm of xa: course.findings_total = 3 (2 findings + 1 further unit), contract.unclear = 1, room = 3 - 1 = 2,
        # upper limit room - 1 = 1: 1 is the limit (and the true value), 2 would leave only the unclear finding;
        # 1.0 is within the limit and is refused for its type alone (it is written to the file as 1.0)
        self.edit("xa", "e1.scores.json", lambda data: data["arms"][0].update(further_units=1))
        self.assertEqual(self.compare()[0], 0)
        for value in (2, 3, -1, 1.0, 1.5):
            with self.subTest(value=value):
                self.edit("xa", "e1.scores.json", lambda data, value=value: data["arms"][0].update(further_units=value))
                code, out, err = self.compare()
                self.assertEqual((code, out), (1, ""))
                message = self.message_of(err)
                self.assertTrue("xa/e1" in message and "further_units" in message, err)

    def test_counts_as_floats_are_refused_by_the_comparison_only_with_the_key(self):
        """Integration: findings_total 3.0 (and 9007199254740996.0) with further_units present in the counting data of a
        package: report --compare ends with exit 1 and names package, field and count; without the key (rule v2) the
        same arm is read."""
        # arm of xa: course.findings_total 3 (written as 3.0), contract.unclear 1, further_units 1 (the true value):
        # a float counter with the key is refused. Without the key the arm reads as before: 1 of 3.0 reported.
        for total in (3.0, 9007199254740996.0):
            with self.subTest(total=total):
                self.edit(
                    "xa",
                    "e1.scores.json",
                    lambda data, total=total: data["arms"][0]["course"].update(findings_total=total),
                )
                code, out, err = self.compare()
                self.assertEqual((code, out), (1, ""))
                message = self.message_of(err)
                self.assertTrue(
                    all(part in message for part in ("xa/e1", "further_units", "course.findings_total")), err
                )

        def drop(data):
            del data["arms"][0]["further_units"]

        self.edit("xa", "e1.scores.json", lambda data: data["arms"][0]["course"].update(findings_total=3.0))
        self.edit("xa", "e1.scores.json", drop)
        self.assertEqual(self.compare()[0], 0)

    def test_a_counter_of_the_wrong_type_names_further_units_in_the_comparison(self):
        """Integration: further_units 0, findings_total 3 and unclear false in the counting data of a package: report
        --compare ends with exit 1, the message names package, further_units and contract.unclear (not only the general
        check of numbers); likewise findings_total true."""
        # arm of xa: course.findings_total 3 and contract.unclear 1 are written by the tool; here one counter is a bool
        # (no int) with the key present, so the common check of the key runs first and names that counter. Every case
        # starts from the valid values (findings_total 3, unclear 1, further_units 0) and falsifies exactly one counter,
        # so the other counter is valid and its name must not appear in the message.
        for section, key, bad, counter, other in (
            ("contract", "unclear", False, "contract.unclear", "course.findings_total"),
            ("course", "findings_total", True, "course.findings_total", "contract.unclear"),
        ):
            with self.subTest(counter):

                def change(data, section=section, key=key, bad=bad):
                    arm = data["arms"][0]
                    arm["further_units"], arm["course"]["findings_total"], arm["contract"]["unclear"] = 0, 3, 1
                    arm[section][key] = bad

                self.edit("xa", "e1.scores.json", change)
                code, out, err = self.compare()
                self.assertEqual((code, out), (1, ""))
                message = self.message_of(err)
                self.assertTrue(all(part in message for part in ("xa/e1", "further_units", counter)), err)
                self.assertNotIn(other, message)

    def test_a_missing_counter_with_the_key_ends_in_the_general_refusal(self):
        """Integration: further_units present, but course without findings_total or contract no object: report --compare
        ends with exit 1 and the general message (no KeyError, no TypeError)."""

        def no_total(data):
            data["arms"][0]["further_units"] = 0
            del data["arms"][0]["course"]["findings_total"]

        def contract_list(data):
            data["arms"][0]["further_units"] = 0
            data["arms"][0]["contract"] = []

        path = self.root / "out" / "xa" / "evaluations" / "e1.scores.json"
        original = path.read_text(encoding="utf-8")
        for change, word in (
            (no_total, ".course needs finite numbers"),
            (contract_list, ".contract needs a finite number"),
        ):
            with self.subTest(word):
                self.edit("xa", "e1.scores.json", change)
                code, out, err = self.compare()
                ti.write_text(path, original)  # the next case starts from the written file
                self.assertEqual((code, out), (1, ""))
                message = self.message_of(err)
                self.assertTrue("xa/e1" in message and word in message, err)

    def test_further_units_that_are_no_number_in_the_counts_are_refused_with_the_file(self):
        """Integration: further_units as a string in the counting data of a package: report --compare ends with exit 1
        and names the file of counting data."""
        self.edit("xa", "e1.scores.json", lambda data: data["arms"][0].update(further_units="many"))
        code, out, err = self.compare()
        self.assertEqual((code, out), (1, ""))
        self.assertTrue("e1.scores.json" in err and "further_units" in self.message_of(err), err)


if __name__ == "__main__":
    unittest.main()
