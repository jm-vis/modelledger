"""Tests for modelledger.report (Markdown report from REPORT_INPUT_FORM, RFC 0029 phase 1, P1d)."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from modelledger import contracts as c
from modelledger import ledger, operation, pipeline, report, scoring
from modelledger import settings as cfg
from modelledger.matching import load_assignments
from modelledger.metrics import spread
from modelledger.tests.fixtures import add_line_break_row
from modelledger.tests.opfix import OperationBase
from modelledger.tests.test_integration import DEMO, REFS, demo_tree, prepare, stdout_of


def make_arm(variant, recall=2 / 3):
    return {
        "variant": variant,
        "reviewer": {"provider": "replay", "model": "m1", "effort": "high"},
        "course": {"hits": 2, "findings_total": 3, "expected": 3, "precision": 2 / 3, "recall": recall, "f1": 2 / 3},
        "contract": {
            "tp": 2,
            "fp": 1,
            "fn": 1,
            "duplicates": 0,
            "unclear": 1,
            "precision": 2 / 3,
            "recall": None,
            "f1": 1.0,
        },
        "operative": {
            "planned": 3,
            "completed": 2,
            "failed": 1,
            "aborted": 0,
            "invalid": 0,
            "expected": 4,
            "hits": 2,
            "missed": 2,
            "recall": 0.5,
            "failed_runs": ["run-003"],
            "partial_runs": [],
            "clean_completed": 1,
        },
        "cases": [
            {
                "case_id": "demo-01",
                "run_status": "completed",
                "course": {"hits": 1, "findings_total": 2, "expected": 2},
                "contract": {"tp": 1, "fp": 1, "fn": 1, "duplicates": 0, "unclear": 0},
            },
            {
                "case_id": "demo-02",
                "run_status": "failed",
                "course": {"hits": 0, "findings_total": 0, "expected": 1},
                "contract": {"tp": 0, "fp": 0, "fn": 1, "duplicates": 0, "unclear": 0},
            },
        ],
    }


def make_input():
    return {
        "experiment": {
            "experiment_id": "exp-001",
            "comparison_kind": "course",
            "metric": "review_quality",
            "ignored": "x",
        },
        "arms": [make_arm("l4_diff_only"), make_arm("l4_context")],
        "coverage": {"first_output_at": {"observed": 3, "total": 4}, "cost": {"observed": 4, "total": 4}},
    }


def blocks(*values):
    """Spread over repetition blocks from (hits, findings_total, expected) triples."""
    return spread(
        [
            {
                "repetition": n,
                "course": {"hits": h, "findings_total": t, "expected": e},
                "contract": {"tp": h, "fp": t - h, "fn": e - h, "duplicates": 0, "unclear": 0},
            }
            for n, (h, t, e) in enumerate(values, 1)
        ]
    )


PROBES_OK = {
    "applicable": True,
    "passed": True,
    "isolation_hash": "a1b2c3d4" + "0" * 56,
    "isolation": {"passed": True, "reason": None},
    "bait": {"passed": True, "reason": None},
}
GAPS = [
    {
        "case_id": "demo-02",
        "arm": "l4_context",
        "repetition": 2,
        "run_id": "demo-02__l4_context__r2",
        "status": "failed",
        "reason": "timeout after 300s",
    }
]


def make_full_input(**experiment):
    """The report input of a repeated experiment: spread, retries, start context, probes, coverage."""
    data = make_input()
    data["experiment"] |= {
        "repetitions": 3,
        "case_count": 10,
        "complete": True,
        "gaps": [],
        "probes": copy.deepcopy(PROBES_OK),
        "session_coverage": {"expected": 20, "linked": 20, "missing": 0, "ambiguous": 0, "skipped": 0},
    } | experiment
    for arm in data["arms"]:
        arm["spread"] = blocks((1, 2, 2), (2, 2, 2), (0, 0, 2))
        arm["retries"] = {"first_failures": 2, "retried": 2, "recovered": 1}
        arm["start_context"] = None
        for case in arm["cases"]:
            case["repetition"] = 1
    return data


class ReportP2cTests(unittest.TestCase):
    def test_statement_limit_names_blocks_and_cases(self):
        """Unit: the limit of the statement names the number of blocks and cases and that the rows are not comparable
        with the course rows."""
        text = report.render_report(make_full_input())
        line = next(x for x in text.splitlines() if x.startswith("Limit of the statement"))
        for needle in (
            "3 repetitions over",
            "10 cases",
            "house cases instead of course cases",
            "not comparable with the course rows",
        ):
            self.assertIn(needle, line)

    def provisional_input(self, unclear, total):
        data = make_full_input()
        for arm in data["arms"]:
            arm["contract"]["unclear"], arm["course"]["findings_total"] = unclear, total
        return data

    def test_unclear_share_over_the_limit_marks_the_result_provisional(self):
        """Unit: above the threshold (10 %) of unclear findings the provisional line stands below the limit of the
        statement; at exactly the threshold or below it does not."""
        self.assertEqual(report.UNCLEAR_LIMIT, 0.10)
        for unclear in (0, 1):  # 0 % and exactly 10 % of 10 findings per arm
            with self.subTest(unclear=unclear):
                self.assertNotIn("Provisional", report.render_report(self.provisional_input(unclear, 10)))
        text = report.render_report(self.provisional_input(2, 10))
        line = (
            "Provisional: 4 of 20 findings (20.00 %) unclear; until they are settled, the contract "
            "metrics count as a provisional development baseline"
        )
        self.assertIn(line, text)
        self.assertLess(text.index("Limit of the statement"), text.index("Provisional:"))
        self.assertLess(text.index("Provisional:"), text.index("Probes:"))
        self.assertNotIn("Provisional", report.render_report(self.provisional_input(0, 0)))  # no findings at all

    def test_probe_line_per_experiment(self):
        """Unit: one probe line names both probes and the isolation hash; failed probe with its reason; replay: not
        applicable."""
        text = report.render_report(make_full_input())
        self.assertIn("Probes: isolation probe passed, bait probe passed (isolation hash a1b2c3d4)", text)
        failed = {**PROBES_OK, "passed": False, "bait": {"passed": False, "reason": "bait found in answer"}}
        self.assertIn(
            "bait probe NOT passed (bait found in answer)", report.render_report(make_full_input(probes=failed))
        )
        replay = {"applicable": False, "passed": None, "reason": "replay reviewer"}
        self.assertIn("Probes: not applicable (replay reviewer)", report.render_report(make_full_input(probes=replay)))

    def test_spread_line_and_table(self):
        """Unit: per arm one spread table with mean, minimum, maximum and valid blocks in both counting modes."""
        text = report.render_report(make_full_input())
        self.assertIn("Spread over 3 repetitions", text)
        self.assertIn("| course | Precision | 75.00 % | 50.00 % | 100.00 % | 2 of 3 |", text)
        self.assertIn("| contract | Recall | 50.00 % | 0.00 % | 100.00 % | 3 of 3 |", text)
        self.assertEqual(text.count("Spread over 3 repetitions"), 2)

    def test_single_repetition_says_so(self):
        """Unit: with one repetition it says 'one repetition, no spread' and there is no spread table."""
        data = make_full_input(repetitions=1)
        for arm in data["arms"]:
            arm["spread"] = blocks((1, 2, 2))
        text = report.render_report(data)
        self.assertIn("Spread: one repetition, no spread", text)
        self.assertNotIn("Spread over", text)
        self.assertIn("1 repetition ", next(x for x in text.splitlines() if x.startswith("Limit of the statement")))

    def test_arm_label_names_a_measured_start_context(self):
        """Unit: with a start context above zero the arm is called 'plus measured start context (<n> characters)', with
        zero it is not."""
        data = make_full_input()
        data["arms"][0]["start_context"] = {
            "chars_min": 120,
            "chars_max": 120,
            "calls_measured": 30,
            "calls_unmeasured": 0,
        }
        data["arms"][1]["start_context"] = {"chars_min": 0, "chars_max": 0, "calls_measured": 30, "calls_unmeasured": 0}
        text = report.render_report(data)
        self.assertIn("## Arm l4_diff_only plus measured start context (120 characters)", text)
        self.assertIn("## Arm l4_context\n", text)
        data["arms"][0]["start_context"] = {
            "chars_min": 100,
            "chars_max": 140,
            "calls_measured": 28,
            "calls_unmeasured": 2,
        }
        text = report.render_report(data)
        self.assertIn("plus measured start context (140 characters)", text)
        self.assertIn("range 100 to 140 characters", text)
        self.assertIn("without evidence: 2", text)

    def test_first_failures_and_retries_per_arm(self):
        """Unit: per arm the first failures and the retries stand with their result."""
        text = report.render_report(make_full_input())
        self.assertEqual(text.count("Non-completed first attempts: 2, retries: 2 (of these completed: 1)"), 2)

    def test_completeness_and_gap_list(self):
        """Unit: complete: one line; incomplete: no, with the list of gaps (case, arm, repetition, status, reason)."""
        self.assertIn("Completeness: yes", report.render_report(make_full_input()))
        text = report.render_report(make_full_input(complete=False, gaps=GAPS))
        self.assertIn("Completeness: NO, 1 gap", text)
        self.assertIn("| demo-02 | l4_context | 2 | failed | timeout after 300s |", text)

    def test_session_coverage(self):
        """Unit: coverage of the session link, found of expected; the gap is named; without an expectation 'not
        applicable'."""
        self.assertIn("Session coverage: 20 of 20 calls found", report.render_report(make_full_input()))
        partial = {"expected": 20, "linked": 16, "missing": 2, "ambiguous": 0, "skipped": 1, "unlinked": 1}
        text = report.render_report(make_full_input(session_coverage=partial))
        self.assertIn(
            "Session coverage: 16 of 20 calls found (gap: missing 2, ambiguous 0, skipped 1, unlinked 1)", text
        )
        none = {"expected": 0, "linked": 0, "missing": 0, "ambiguous": 0, "skipped": 0}
        lines = report.render_report(make_full_input(session_coverage=none)).splitlines()
        self.assertIn("Session coverage: not applicable (no calls with a start record)", lines)

    def test_case_table_names_the_repetition(self):
        """Unit: the case table carries a column for the repetition."""
        data = make_full_input()
        data["arms"][0]["cases"][1]["repetition"] = 2
        self.assertIn("| demo-02 | 2 | failed |", report.render_report(data))

    def test_full_input_tables_stay_consistent(self):
        """Unit: with all new sections every table row has as many cells as its header row."""
        header = None
        for line in report.render_report(make_full_input(complete=False, gaps=GAPS)).splitlines():
            if not line.startswith("|"):
                header = None
                continue
            cells = len(line.strip().strip("|").split("|"))
            header = cells if header is None else header
            self.assertEqual(cells, header, line)

    def test_old_input_without_the_new_parts_still_renders(self):
        """Unit: without the new keys the new sections do not appear and nothing breaks."""
        text = report.render_report(make_input())
        for needle in (
            "Limit of the statement",
            "Probes:",
            "Completeness",
            "Session coverage",
            "Spread",
        ):
            self.assertNotIn(needle, text)

    def test_old_metrics_with_a_german_note_give_an_english_report(self):
        """Unit: the report prints the fixed sentence on the spread and never the stored ``note``, exactly when
        ``single`` is true or ``summary`` is null."""
        old = "eine Wiederholung, keine Streuung"  # what metrics.spread wrote before the change of language
        one, three = blocks((1, 2, 2)), blocks((1, 2, 2), (2, 2, 2), (0, 0, 2))
        for name, spread_of_arm, fixed in (
            ("single, no summary", one, True),
            ("single, summary", three | {"single": True}, True),
            ("not single, no summary", three | {"summary": None}, True),
            ("not single, summary", three, False),
        ):
            with self.subTest(name):
                data = make_full_input()
                for arm in data["arms"]:
                    arm["spread"] = spread_of_arm | {"note": old}
                text = report.render_report(data)
                self.assertEqual(text.splitlines().count("Spread: one repetition, no spread"), 2 if fixed else 0)
                self.assertEqual(text.count("Spread over 3 repetitions"), 0 if fixed else 2)
                self.assertNotIn(old, text)

    def test_a_missing_note_or_summary_stops_the_report(self):
        """Unit: ``note`` and ``summary`` stay required keys, also where the report prints the fixed sentence."""
        for repetitions in (((1, 2, 2),), ((1, 2, 2), (2, 2, 2))):
            for key in ("note", "summary"):
                with self.subTest(key=key, repetitions=len(repetitions)):
                    data = make_full_input()
                    for arm in data["arms"]:
                        arm["spread"] = blocks(*repetitions)
                    del data["arms"][0]["spread"][key]
                    with self.assertRaises(ValueError) as caught:
                        report.render_report(data)
                    self.assertEqual(str(caught.exception), f"arms[0].spread.{key}: required key missing")

    def test_probes_without_a_stored_reason(self):
        """Unit: probes that do not apply and carry no reason: the whole line says that no reason was recorded."""
        probes = {"applicable": False, "passed": None, "reason": None}
        lines = report.render_report(make_full_input(probes=probes)).splitlines()
        self.assertIn("Probes: not applicable (no reason recorded)", lines)

    def test_new_parts_are_validated(self):
        """Unit: an incomplete new section raises ValueError with the path."""
        data = make_full_input()
        del data["experiment"]["probes"]["passed"]
        with self.assertRaises(ValueError) as caught:
            report.render_report(data)
        self.assertIn("experiment.probes.passed", str(caught.exception))
        data = make_full_input()
        del data["arms"][0]["spread"]["blocks"]
        with self.assertRaises(ValueError) as caught:
            report.render_report(data)
        self.assertIn("arms[0].spread.blocks", str(caught.exception))


class ReportTests(unittest.TestCase):
    def test_input_form_matches_contract(self):
        """Unit: the test input has exactly the keys of REPORT_INPUT_FORM."""
        self.assertEqual(tuple(make_input()), c.REPORT_INPUT_FORM)

    def test_sections_in_order(self):
        """Unit: all sections appear in the fixed order."""
        text = report.render_report(make_input())
        order = [
            "# Report exp-001",
            "Comparison kind: course · Metric: review_quality",
            "## Arm l4_diff_only",
            "Reviewer: replay / m1 / high",
            "| course |",
            "| contract |",
            "| demo-01 |",
            "| demo-02 |",
            "Operative (all planned runs): planned 3",
            "## Arm l4_context",
            "## Coverage by field",
            "| first_output_at |",
        ]
        position = -1
        for needle in order:
            found = text.find(needle, position + 1)
            self.assertGreater(found, position, needle)
            position = found
        self.assertEqual(text.count("## Arm "), 2)
        self.assertNotIn("ignored", text)
        self.assertIn("non-completed 1 (failed 1, aborted 0, invalid 0)", text)
        self.assertIn("non-completed runs: run-003; partial results: none", text)

    def test_percent_formatting(self):
        """Unit: None as n/a, 2/3 as 66.67 %, 1.0 as 100.00 %."""
        text = report.render_report(make_input())
        self.assertIn("n/a", text)
        self.assertIn("66.67 %", text)
        self.assertIn("100.00 %", text)
        self.assertIn("50.00 %", text)

    def test_empty_run_lists_say_none(self):
        """Unit: empty failed_runs and partial_runs appear as none."""
        data = make_input()
        data["arms"][0]["operative"]["failed_runs"] = []
        self.assertIn("non-completed runs: none; partial results: none", report.render_report(data))

    def test_missing_key_names_path(self):
        """Unit: a missing required key raises ValueError with the path."""
        data = make_input()
        del data["arms"][0]["course"]["f1"]
        with self.assertRaises(ValueError) as ctx:
            report.render_report(data)
        self.assertIn("arms[0].course.f1", str(ctx.exception))
        data = make_input()
        del data["coverage"]
        with self.assertRaises(ValueError) as ctx:
            report.render_report(data)
        self.assertIn("coverage", str(ctx.exception))

    def test_input_not_modified_and_order_kept(self):
        """Unit: the input stays unchanged, the order of the arms stays."""
        data = make_input()
        snapshot = copy.deepcopy(data)
        text = report.render_report(data)
        self.assertEqual(data, snapshot)
        self.assertLess(text.index("l4_diff_only"), text.index("## Arm l4_context"))

    def test_tables_are_consistent(self):
        """Unit: every table row has as many cells as the header row of its table."""
        text = report.render_report(make_input())
        header = None
        tables = 0
        for line in text.splitlines():
            if not line.startswith("|"):
                header = None
                continue
            cells = len(line.strip().strip("|").split("|"))
            if header is None:
                header = cells
                tables += 1
            self.assertEqual(cells, header, line)
        self.assertEqual(tables, 2 * 2 + 1)


class CompareLabelTests(unittest.TestCase):
    """``report --compare`` prints the label a package was written with, also one in German."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = demo_tree(Path(tmp.name) / "project")
        for name in ("old", "new"):
            exp_dir = prepare(self.root, name, ["l4_diff_only"])
            scoring.evaluate(self.root, name, REFS, exp_dir / "assignments.json", "e1")

    def package(self, name):
        path = self.root / "out" / name / "evaluations" / "e1.json"
        return path, json.loads(path.read_text(encoding="utf-8"))

    def test_a_german_and_an_english_label_are_compared_and_printed_as_stored(self):
        """E2E: two packages of the same assignment rule, one with the label of the former program: exit 0, both labels
        unchanged in the output, the package file untouched."""
        path, old = self.package("old")
        new = self.package("new")[1]
        self.assertEqual(old["assignment_rule"], new["assignment_rule"])
        digest = old["assignments_hash"][:8]
        german = f"old, Auswertung e1: Referenz 1, Zuordnung {digest}, Parser 1.0"
        self.assertEqual(old["label"], f"old, evaluation e1: reference 1, assignments {digest}, parser 1.0")
        path.write_text(json.dumps(old | {"label": german}), encoding="utf-8")
        before = path.read_bytes()
        code, out, err = stdout_of("report", "--project", str(self.root), "--compare", "old/e1", "new/e1")
        self.assertEqual((code, err), (0, ""))
        labels = [line for line in out.splitlines() if line.startswith("- ")]
        self.assertEqual(labels, [f"- old/e1: {german}", f"- new/e1: {new['label']}"])
        self.assertEqual(new["label"], f"new, evaluation e1: reference 1, assignments {digest}, parser 1.0")
        self.assertEqual(path.read_bytes(), before)


THREE = (
    "MUSS | pkg/a.py:1 | boundary | one\nSOLL | - | - | two\nHINWEIS | pkg/c.py:1 | style | three\n\n"
    "Reasoning.\nVERDICT: REVISE\n"
)


def asg(fid, kind, reason, defect=None, dup=None, by="main session"):
    return {
        "finding_id": fid,
        "defect_id": defect,
        "assessment": kind,
        "duplicate_of": dup,
        "decided_by": by,
        "reason": reason,
    }


class AssessTests(OperationBase):
    """Required case 7: assessment of an operation run as new rows, latest row shown by report and counting."""

    def setUp(self):
        super().setUp()
        self.s = cfg.load_settings(self.project)
        done = self.stage(text=THREE)
        self.op = done["experiment_id"]
        self.exp = self.project / "out" / self.op
        self.ids = [f"{done['run_id']}__general__t1-f00{n}" for n in (1, 2, 3)]

    def write(self, entries, name="a.json"):
        path = self.tmp / name
        path.write_text(json.dumps(entries), encoding="utf-8")
        return path

    def good(self):
        return [
            asg(self.ids[0], "confirmed", f"Fix {self.c2[:10]}"),
            asg(self.ids[1], "rejected", "only style"),
            asg(self.ids[2], "unclear", "not decidable"),
        ]

    def rows(self):
        return scoring.ledger_rows(self.ledger_path, self.exp)

    def test_assess_adds_a_new_row_per_finding_and_keeps_the_old_ones(self):
        """Integration (required case 7): one new row per finding, old ones stay, fields that must not change are equal,
        verify-ledger green, acceptance rate 1 of 2 with one unclear in the report, assignments.json beside the
        evidence."""
        old = [r for r in self.rows() if r["record_type"] == "finding"]
        before = len(self.rows())
        code, out, err = stdout_of(
            "assess",
            "--project",
            str(self.project),
            "--experiment",
            self.op,
            "--assignments",
            str(self.write(self.good())),
        )
        self.assertEqual((code, err), (0, ""))
        rows = self.rows()
        self.assertEqual(len(rows), before + 3)
        self.assertEqual(
            [r["assessment"] for r in rows if r["record_type"] == "finding"],
            [None] * 3 + ["confirmed", "rejected", "unclear"],
        )
        new = [r for r in rows if r["record_type"] == "finding"][3:]
        for was, now in zip(old, new, strict=True):
            self.assertEqual(
                {k: was[k] for k in scoring.IMMUTABLE_FINDING_FIELDS},
                {k: now[k] for k in scoring.IMMUTABLE_FINDING_FIELDS},
            )
            self.assertEqual((now["assessed_by"], now["defect_id"]), ("main session", None))
        self.assertEqual(ledger.verify(self.ledger_path), [])
        self.assertTrue((self.exp / "assignments.json").is_file())
        row = operation.package_row(self.s, self.exp)
        self.assertEqual(row["assessment"], {"total": 3, "confirmed": 1, "rejected": 1, "unclear": 1, "open": 0})
        text = report.render_package(row)
        self.assertRegex(text, r"acceptance rate 50\.00\s%\s\(1 of 2\), unclear 1")
        self.assertEqual(stdout_of("report", "--project", str(self.project), "--experiment", self.op)[0], 0)
        self.assertEqual(pipeline.coverage(self.ledger_path, self.exp)["assessment"]["total"], 3)  # the latest row each
        self.assertEqual(
            operation.write_assessments(self.s, self.exp, load_assignments(self.exp / "assignments.json"))["written"], 0
        )

    def test_assess_and_the_package_report_read_a_ledger_with_unicode_line_breaks(self):
        """Integration (required case 2): a record with U+0085, U+2028, U+2029 in the ledger: assess, the package report
        and --operations run through."""
        add_line_break_row(self.ledger_path)
        code, out, err = stdout_of(
            "assess",
            "--project",
            str(self.project),
            "--experiment",
            self.op,
            "--assignments",
            str(self.write(self.good())),
        )
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(stdout_of("report", "--project", str(self.project), "--experiment", self.op)[0], 0)
        self.assertEqual(stdout_of("report", "--project", str(self.project), "--operations")[0], 0)
        self.assertEqual(ledger.verify(self.ledger_path), [])

    def test_a_package_report_before_the_assessment_says_so(self):
        """Functional (required case 7): without an assessment it says `not assessed`; usage, verdict, findings per
        severity and the required columns are there, not_observed is named."""
        text = report.render_package(operation.package_row(self.s, self.exp))
        for name in (
            "Package: P3c",
            "Round: 1",
            "Recipe:",
            "Area: pkg-area",
            "run_status: completed",
            "Abort reason: –",
            "Start:",
            "End:",
            "Findings: high 1, medium 1, low 1",
            "Verdict: REVISE",
            "Assessment state: not assessed",
            "cost not_observed",
            "Tool calls / read calls:",
            "Session link:",
        ):
            self.assertIn(name, text)

    def test_a_wrong_assignments_file_is_refused_and_writes_nothing(self):
        """Integration (required case 7): confirmed without an existing commit, missing or duplicate finding, foreign
        finding, defect_id set: rejected, nothing written."""
        good = self.good()
        cases = {
            "no commit": [asg(self.ids[0], "confirmed", "f" * 40)] + good[1:],
            "no commit word": [asg(self.ids[0], "confirmed", "looks fine")] + good[1:],
            "missing": good[:2],
            "twice": good + [good[1]],
            "foreign": good + [asg("other-f001", "rejected", "x")],
            "defect id": [asg(self.ids[0], "confirmed", f"Fix {self.c2[:10]}", defect="D1")] + good[1:],
        }
        before = len(self.rows())
        for name, entries in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                operation.assess(self.project, self.op, self.write(entries))
        self.assertEqual(len(self.rows()), before)
        self.assertFalse((self.exp / "assignments.json").exists())

    def test_a_second_assessment_replaces_the_first_in_ledger_order(self):
        """Integration (required case 7): a later assessment replaces the earlier one (the latest row counts); the same
        file twice writes nothing new; the second file is stored as assignments.1.json."""
        path = self.write(self.good())
        operation.assess(self.project, self.op, path)
        self.assertEqual(operation.assess(self.project, self.op, path)["written"], 0)
        again = self.good()
        again[2] = asg(self.ids[2], "rejected", "decided later")
        self.assertEqual(operation.assess(self.project, self.op, self.write(again, "b.json"))["written"], 1)
        row = operation.package_row(self.s, self.exp)["assessment"]
        self.assertEqual((row["confirmed"], row["rejected"], row["unclear"]), (1, 2, 0))
        self.assertTrue((self.exp / "assignments.1.json").is_file() and (self.exp / "assignments.2.json").is_file())

    def test_the_same_finding_id_in_two_experiments_stays_apart(self):
        """Integration (required case 7): two experiments with an identical finding_id: the assessment of the one leaves
        the other untouched."""
        lines = {}
        for name in ("one", "two"):
            folder = self.project / "out" / f"x-{name}"
            lines[name] = [
                ledger.append(
                    self.ledger_path,
                    c.new_record(
                        "experiment", experiment_id=f"x-{name}", comparison_kind="operation", metric="review_quality"
                    ),
                ),
                ledger.append(
                    self.ledger_path,
                    c.new_record(
                        "finding",
                        finding_id="same-f001",
                        run_id=f"r-{name}",
                        raw_ref="runs/r.json",
                        cause="t",
                        location="a.py:1",
                        severity="high",
                    ),
                ),
            ]
            scoring.write_json(folder / "ledger-lines.json", lines[name])
        entry = asg("same-f001", "rejected", "style")
        self.assertEqual(operation.write_assessments(self.s, self.project / "out" / "x-one", [entry])["written"], 1)
        latest = {
            n: scoring.latest_findings(scoring.ledger_rows(self.ledger_path, self.project / "out" / f"x-{n}"))[
                "same-f001"
            ]
            for n in ("one", "two")
        }
        self.assertEqual((latest["one"]["assessment"], latest["two"]["assessment"]), ("rejected", None))

    def test_operations_list_has_a_line_per_run_and_no_trend(self):
        """Functional: --operations shows one row per operation experiment, aborted ones too; no mean values."""
        text = report.render_operations(
            [operation.package_row(self.s, self.exp)]
            + [dict(operation.package_row(self.s, self.exp), experiment_id="op-x", run_status="aborted")]
        )
        self.assertEqual(text.count("| op-"), 2)
        self.assertIn("aborted", text)
        self.assertEqual(
            len([x for x in text.splitlines() if x.startswith("|")]), 4
        )  # header, rule, two runs: no sum row


class CompareProjectsTests(unittest.TestCase):
    """Required case 8: ``report --compare`` over two project folders."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.a, self.b = demo_tree(self.tmp / "a"), demo_tree(self.tmp / "b")
        for root, name in ((self.a, "expa"), (self.b, "expb")):
            exp = prepare(root, name, ["l4_diff_only"])
            scoring.evaluate(root, name, REFS, exp / "assignments.json", "e1")

    def compare(self, first="expa/e1", second=None):
        return stdout_of("report", "--project", str(self.a), "--compare", first, second or f"{self.b}::expb/e1")

    def edit(self, root, name, change, file="plan.json"):
        path = root / "out" / name / file
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8", newline="\n")

    def drop_case_version(self, root, name):
        def change(plan):
            for job in plan["jobs"]:
                del job["case_version"], job["area"]

        self.edit(root, name, change)

    def test_two_project_folders_give_the_table(self):
        """Functional (required case 8): packages from two project folders: PROJECT::EXPERIMENT/EVALUATION delivers the
        table with both packages; without a project in the spec --project applies."""
        code, out, err = self.compare()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.count("| l4_diff_only |"), 2)
        self.assertIn("| expa/e1 |", out)
        self.assertIn(f"| {self.b}::expb/e1 |", out)

    def test_a_plan_without_case_version_is_completed_from_the_case_row_of_its_own_project(self):
        """Functional (required case 8): plans without case_version (and area) per run: the table is built from the case
        row in the ledger of the respective project (the rows of b stand only there); without a case row ValueError with
        the run id."""
        self.drop_case_version(self.a, "expa")
        self.drop_case_version(self.b, "expb")
        code, out, err = self.compare()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.count("| l4_diff_only |"), 2)
        self.edit(self.b, "expb", lambda lines: lines.clear(), "ledger-lines.json")  # no case row left for b
        code, out, err = self.compare()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("demo-01__l4_diff_only__r1", err)

    def test_the_differences_stop_the_comparison_across_two_projects(self):
        """Functional (required case 8): different reference hash, different assignment rule, different parser version:
        it stops with the reason, also across two project folders."""
        for key, value in (("reference_hash", "0" * 64), ("assignment_rule", "v1"), ("parser", "1.1")):
            with self.subTest(key=key):
                path = self.b / "out" / "expb" / "evaluations" / "e1.json"
                original = path.read_text(encoding="utf-8")
                self.edit(self.b, "expb", lambda d, key=key, value=value: d.update({key: value}), "evaluations/e1.json")
                code, out, err = self.compare()
                path.write_text(original, encoding="utf-8", newline="\n")
                self.assertEqual((code, out), (1, ""))
                self.assertIn(key, err)

    def test_a_missing_id_or_project_is_refused(self):
        """Functional (required case 8): a missing package id and an empty project in the spec stop with the reason."""
        for specs, word in ((("expa", f"{self.b}::expb/e1"), "both ids"), (("expa/e1", "::expb/e1"), "empty")):
            with self.subTest(specs=specs):
                code, out, err = self.compare(*specs)
                self.assertEqual((code, out), (1, ""))
                self.assertIn(word, err)


class Phase2AssessmentTests(unittest.TestCase):
    def test_score_write_assessments_on_the_demo_and_a_second_call_writes_nothing(self):
        """Integration (required case 7): `score --write-assessments` writes the assignments of the demo experiment as
        new rows; the second call writes nothing new; ledger valid, report runs."""
        with tempfile.TemporaryDirectory() as tmp:
            root = demo_tree(Path(tmp) / "project")
            prepare(root, "demo")
            ledger_file = root / "out" / "metrics-ledger.jsonl"
            args = (
                "score",
                "--project",
                str(root),
                "--experiment",
                "demo",
                "--references",
                str(REFS),
                "--write-assessments",
            )
            wanted = len(json.loads((DEMO / "assignments.json").read_text(encoding="utf-8")))
            before = len(ledger_file.read_text(encoding="utf-8").splitlines())
            code, out, err = stdout_of(*args)
            self.assertEqual(code, 0, err)
            added = len(ledger_file.read_text(encoding="utf-8").splitlines()) - before
            self.assertTrue(0 < added <= wanted)
            self.assertIn(f"{added} written", out)
            code, out, err = stdout_of(*args)
            self.assertEqual(len(ledger_file.read_text(encoding="utf-8").splitlines()) - before, added)
            self.assertIn("0 written", out)
            self.assertEqual(ledger.verify(ledger_file), [])
            self.assertTrue(pipeline.report_all(root, "demo").is_file())


if __name__ == "__main__":
    unittest.main()
