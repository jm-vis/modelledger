"""Integration and end-to-end tests: replay reviewer, run -> score -> report, selftest (P1e)."""

import contextlib
import copy
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modelledger import __main__ as cli
from modelledger import contracts as c
from modelledger import ledger, pipeline, probes, scoring
from modelledger import session_link as sl
from modelledger import settings as cfg
from modelledger.cases import INSTRUCTIONS, reviewer_input
from modelledger.metrics import contract_metrics, course_metrics
from modelledger.reviewer_replay import ReplayReviewer
from modelledger.session_logs import input_text
from modelledger.tests.fixtures import modelquorum_settings
from modelledger.tests.scripted_reviewer import NORM, PROVIDER, VERSION, ScriptedReviewer
from modelledger.tests.test_probes import bait_in

SCRIPTS = Path(__file__).resolve().parents[2]
DEMO = SCRIPTS / "modelledger" / "demo"
REFS = DEMO / "references"
USAGE_FIELDS = c.NUMERIC_FIELDS["effort"]
FAKE_LINK = Path(__file__).resolve().parent / "fixtures" / "fake_sitzungsbeleg.py"
HOUSE = SCRIPTS / "modelledger" / "cases" / "house"


def demo_tree(root: Path) -> Path:
    """Copy the demo (without reference solutions and assignments) into ``root``."""
    shutil.copytree(DEMO, root, ignore=shutil.ignore_patterns("references", "assignments.json"), dirs_exist_ok=True)
    return root


def hash_tree(root: Path) -> dict:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.glob("**/*"))
        if p.is_file()
    }


def run_module(*args):
    return subprocess.run(
        [sys.executable, "-B", "-m", "modelledger", *args],
        cwd=SCRIPTS,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )


def write_text(path: Path, text: str):
    path.write_text(text, encoding="utf-8", newline="\n")


def prepare(root: Path, experiment: str, arms=None, assignments=None) -> Path:
    """Run an experiment and place its assignments (default: the demo ones for the planned arms)."""
    plan = pipeline.run_all(root, arms=arms, references=REFS, experiment=experiment)
    if assignments is None:
        assignments = [
            a
            for a in json.loads((DEMO / "assignments.json").read_text(encoding="utf-8"))
            if any(f"__{arm}__" in a["finding_id"] for arm in plan["arms"])
        ]
    exp_dir = root / "out" / experiment
    write_text(exp_dir / "assignments.json", json.dumps(assignments))
    return exp_dir


def ledger_rows(root: Path, experiment: str) -> list:
    """Ledger rows of one experiment (the lines named in its ledger-lines.json)."""
    exp_dir = root / "out" / experiment
    wanted = set(json.loads((exp_dir / "ledger-lines.json").read_text(encoding="utf-8")))
    rows = [json.loads(x) for x in (root / "out" / "metrics-ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if r["line_hash"] in wanted]


class TempProject(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = demo_tree(Path(tmp.name) / "project")


class NewRecordTests(unittest.TestCase):
    def test_new_record_has_every_field_and_status(self):
        """Unit: new_record carries all fields, number measured, None not_observed, bool no number."""
        record = c.new_record("repair", repair_id="r1", regressions=0, acceptance=True)
        self.assertEqual(set(record), set(c.FIELDS["repair"]) | {"record_type", "status"})
        self.assertEqual(record["status"]["regressions"], "measured")
        self.assertEqual(record["status"]["patch_ref"], "not_observed")
        self.assertNotIn("acceptance", record["status"])
        self.assertNotIn("repair_id", record["status"])

    def test_new_record_rejects_unknown_input(self):
        """Unit: unknown key and unknown type are ValueError."""
        with self.assertRaises(ValueError):
            c.new_record("repair", colour="red")
        with self.assertRaises(ValueError):
            c.new_record("nonsense")


class ReplayReviewerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.case = dict(c.EXAMPLE_CASE)

    def assert_not_observed(self, result):
        self.assertEqual(set(result), set(c.REVIEW_RESULT_FORM))
        self.assertIsNone(result["usage"])
        for field in USAGE_FIELDS:
            self.assertEqual(result["status"][field], "not_observed")

    def test_existing_answer_is_completed(self):
        """Functional: an existing answer gives completed with text."""
        write_text(self.dir / "demo-01__l4_diff_only.txt", "ISSUE: x\nSEVERITY: low\n")
        result = ReplayReviewer(self.dir).review(reviewer_input(self.case, "l4_diff_only"))
        self.assertEqual(result["run_status"], "completed")
        self.assertEqual(result["text"], "ISSUE: x\nSEVERITY: low\n")
        self.assertIsNone(result["abort_reason"])
        self.assertTrue(result["started_at"].endswith("+00:00"))
        self.assertTrue(result["first_output_at"].endswith("+00:00"))
        self.assert_not_observed(result)

    def test_missing_answer_is_failed(self):
        """Functional: a missing answer gives failed with abort_reason and without text."""
        result = ReplayReviewer(self.dir).review(reviewer_input(self.case, "l4_diff_only"))
        self.assertEqual(result["run_status"], "failed")
        self.assertIsNone(result["text"])
        self.assertIsNone(result["first_output_at"])
        self.assertEqual(result["abort_reason"], "replay missing: demo-01__l4_diff_only.txt")
        self.assert_not_observed(result)

    def test_role_selects_the_file(self):
        """Functional: with a role the file with the name of the role is read."""
        write_text(self.dir / "demo-01__l6_ensemble__security.txt", "ISSUE: s")
        reviewer = ReplayReviewer(self.dir)
        found = reviewer.review(reviewer_input(self.case, "l6_ensemble", "security"), "security")
        other = reviewer.review(reviewer_input(self.case, "l6_ensemble", "pattern"), "pattern")
        self.assertEqual(found["text"], "ISSUE: s")
        self.assertEqual(other["abort_reason"], "replay missing: demo-01__l6_ensemble__pattern.txt")

    def test_forbidden_key_in_input_is_rejected(self):
        """Functional: a key of the reference in the input raises ValueError."""
        bad = {**reviewer_input(self.case, "l4_diff_only"), "defects": []}
        with self.assertRaises(ValueError):
            ReplayReviewer(self.dir).review(bad)

    def test_name_with_path_parts_is_rejected(self):
        """Functional: a case_id with a path part is not used as a file name."""
        bad = {**reviewer_input(self.case, "l4_diff_only"), "case_id": "../x"}
        with self.assertRaises(ValueError):
            ReplayReviewer(self.dir).review(bad)


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = demo_tree(Path(cls._tmp.name) / "project")
        cls.exp_dir = prepare(cls.root, "demo")
        cls.scores = pipeline.score_all(cls.root, "demo", references=REFS)
        cls.report_path = pipeline.report_all(cls.root, "demo")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def arm(self, name):
        return next(a for a in self.scores["arms"] if a["variant"] == name)

    def case(self, arm, case_id):
        return next(k for k in self.arm(arm)["cases"] if k["case_id"] == case_id)

    def test_plan_and_run_files(self):
        """Integration: plan.json with all case x arm entries, one run file per entry."""
        plan = json.loads((self.exp_dir / "plan.json").read_text(encoding="utf-8"))
        self.assertEqual(
            set(plan),
            {
                "experiment_id",
                "arms",
                "repetitions",
                "written_at",
                "case_classes",
                "reviewer",
                "cli_version",
                "isolation_hash",
                "recipes",
                "jobs",
            },
        )
        self.assertEqual(plan["arms"], ["l4_diff_only", "l6_ensemble"])
        self.assertEqual(len(plan["jobs"]), 6)
        job = next(j for j in plan["jobs"] if j["run_id"] == "demo-03__l6_ensemble__r1")
        self.assertEqual(
            (job["applicable"], job["reason"], job["roles"]), (False, "arm needs a task", ["security", "pattern"])
        )
        for job in plan["jobs"]:
            self.assertTrue((self.exp_dir / "runs" / f"{job['run_id']}.json").is_file())

    def test_run_file_keeps_the_full_reviewer_input(self):
        """Integration: the run file keeps, per call, the allowed reviewer input including diff and context."""
        data = json.loads((self.exp_dir / "runs/demo-02__l6_ensemble__r1.json").read_text(encoding="utf-8"))
        self.assertEqual([x["role"] for x in data["calls"]], ["security", "pattern"])
        for call in data["calls"]:
            self.assertEqual(c.check_reviewer_input(call["reviewer_input"]), [])
            self.assertIn("diff", call["reviewer_input"])
            self.assertIn("context", call["reviewer_input"])
        skipped = json.loads((self.exp_dir / "runs/demo-03__l6_ensemble__r1.json").read_text(encoding="utf-8"))
        self.assertEqual((skipped["calls"], skipped["run_status"]), ([], "invalid"))

    def test_required_case_2_two_counting_modes(self):
        """Integration (required case 2): one reference defect, two reports of the same defect."""
        k = self.case("l4_diff_only", "demo-02")
        self.assertEqual(k["contract"]["tp"], 1)
        self.assertEqual(k["contract"]["duplicates"], 1)
        self.assertEqual(k["course"], {"hits": 1, "findings_total": 2, "expected": 1})
        contract, course = contract_metrics(k["contract"]), course_metrics(k["course"])
        self.assertEqual((contract["precision"], contract["recall"]), (1.0, 1.0))
        self.assertEqual(course["precision"], 0.5)
        self.assertEqual(round(course["f1"], 4), 0.6667)

    def test_failed_run_counts_as_missed(self):
        """Integration: the run without an answer file is failed and counts its expected defects as missed."""
        run = json.loads((self.exp_dir / "runs/demo-03__l4_diff_only__r1.json").read_text(encoding="utf-8"))
        self.assertEqual(run["run_status"], "failed")
        self.assertEqual(run["calls"][0]["findings"], [])
        op = self.arm("l4_diff_only")["operative"]
        self.assertEqual(self.case("l4_diff_only", "demo-03")["run_status"], "failed")
        self.assertEqual(op["failed_runs"], ["demo-03__l4_diff_only__r1"])
        self.assertEqual((op["planned"], op["expected"], op["hits"], op["missed"]), (3, 3, 1, 2))

    def test_clean_case_has_null_rates_and_counts_as_clean(self):
        """Integration: demo-01 is clean; zero denominators give None and clean_completed 1."""
        for arm in ("l4_diff_only", "l6_ensemble"):
            k = self.case(arm, "demo-01")
            self.assertEqual(k["course"], {"hits": 0, "findings_total": 0, "expected": 0})
            self.assertEqual(k["contract"], {"tp": 0, "fp": 0, "fn": 0, "duplicates": 0, "unclear": 0})
            self.assertEqual(k["run_status"], "completed")
            self.assertEqual(self.arm(arm)["operative"]["clean_completed"], 1)
        rates = course_metrics(self.case("l4_diff_only", "demo-01")["course"])
        self.assertEqual((rates["precision"], rates["recall"], rates["f1"]), (None, None, None))

    def test_not_applicable_run_is_invalid_and_stays_in_the_denominator(self):
        """Integration: a run that is not applicable is invalid in the ledger and in the evaluation."""
        op = self.arm("l6_ensemble")["operative"]
        self.assertEqual((op["planned"], op["invalid"], op["expected"], op["hits"]), (3, 1, 3, 1))
        self.assertEqual(op["failed_runs"], ["demo-03__l6_ensemble__r1"])
        rows = ledger_rows(self.root, "demo")
        run = next(r for r in rows if r["record_type"] == "run" and r["run_id"] == "demo-03__l6_ensemble__r1")
        self.assertEqual(
            (run["run_status"], run["abort_reason"], run["first_output_at"]), ("invalid", "arm needs a task", None)
        )
        # Required case 5: no reviewer call, so no observed time: all three null with status not_observed
        self.assertEqual((run["started_at"], run["finished_at"]), (None, None))
        self.assertEqual(
            [run["status"][k] for k in ("started_at", "first_output_at", "finished_at")], ["not_observed"] * 3
        )
        cover = pipeline.coverage(self.root / "out" / "metrics-ledger.jsonl", self.exp_dir)
        self.assertLess(cover["started_at"]["observed"], cover["started_at"]["total"])
        self.assertEqual(
            [
                r
                for r in rows
                if r["record_type"] in ("effort", "context") and r["run_id"] == "demo-03__l6_ensemble__r1"
            ],
            [],
        )

    def test_ensemble_merges_both_roles(self):
        """Integration: l6_ensemble brings together the findings of both roles per case."""
        k = self.case("l6_ensemble", "demo-02")
        self.assertEqual(k["course"], {"hits": 1, "findings_total": 2, "expected": 1})
        self.assertEqual(k["contract"]["fp"], 1)

    def test_context_record_names_the_delivered_sources(self):
        """Integration: context names selected/delivered/source_versions; source_manifest carries hashes."""
        rows = ledger_rows(self.root, "demo")
        ctx = next(r for r in rows if r["record_type"] == "context" and r["run_id"] == "demo-02__l6_ensemble__r1")
        self.assertEqual(ctx["selected"], ["README.md", "docs/errors.md", "tests/test_retry.py"])
        self.assertEqual(ctx["delivered"], ctx["selected"])
        self.assertEqual(set(ctx["source_versions"]), set(ctx["selected"]))
        case = next(r for r in rows if r["record_type"] == "case" and r["case_id"] == "demo-02")
        self.assertEqual(set(case["source_manifest"]), set(ctx["selected"]))
        self.assertTrue(all(len(v) == 64 for v in case["source_manifest"].values()))

    def test_reference_version_is_kept_in_plan_and_scores(self):
        """Integration: plan.json and scores.json name the reference version of the experiment per case."""
        plan = json.loads((self.exp_dir / "plan.json").read_text(encoding="utf-8"))
        for job in plan["jobs"]:
            ref = json.loads((REFS / f"{job['case_id']}.json").read_text(encoding="utf-8"))
            self.assertEqual(job["reference_version"], ref["reference_version"])
            self.assertEqual(self.case(job["arm"], job["case_id"])["reference_version"], ref["reference_version"])

    def test_scores_and_report_live_in_the_experiment_folder(self):
        """Integration: scores.json and report.md lie in the folder of the experiment."""
        self.assertTrue((self.exp_dir / "scores.json").is_file())
        self.assertEqual(self.report_path, self.exp_dir / "report.md")
        self.assertIn("| demo-01 | 1 | completed | 0/0/0 |", self.report_path.read_text(encoding="utf-8"))


class ExperimentIsolationTests(TempProject):
    def test_repeat_into_the_same_experiment_is_rejected(self):
        """Integration: a second run into the same experiment folder is ValueError, nothing is overwritten."""
        prepare(self.root, "a", ["l4_diff_only"])
        before = hash_tree(self.root / "out" / "a")
        with self.assertRaises(ValueError):
            pipeline.run_all(self.root, arms=["l4_diff_only"], references=REFS, experiment="a")
        self.assertEqual(hash_tree(self.root / "out" / "a"), before)

    def test_two_experiments_stay_separate(self):
        """Integration: two experiments with different arms: evaluation and coverage kept apart."""
        prepare(self.root, "a", ["l4_diff_only"])
        prepare(self.root, "b", ["l6_ensemble"])
        for name, arm in (("a", "l4_diff_only"), ("b", "l6_ensemble")):
            scores = pipeline.score_all(self.root, name, references=REFS)
            self.assertEqual([x["variant"] for x in scores["arms"]], [arm])
            self.assertEqual(scores["experiment"]["experiment_id"], name)
            cover = pipeline.coverage(self.root / "out" / "metrics-ledger.jsonl", self.root / "out" / name)
            self.assertEqual(cover["experiment_id"]["total"], 4)  # experiment row plus three runs
        with self.assertRaises(ValueError):
            pipeline.score_all(self.root, None, references=REFS)

    def test_single_experiment_is_found_without_a_name(self):
        """Integration: without a name the only experiment folder applies."""
        prepare(self.root, "only", ["l4_diff_only"])
        self.assertEqual(pipeline.score_all(self.root, references=REFS)["experiment"]["experiment_id"], "only")

    def test_generated_experiment_id_is_unique(self):
        """Unit: created ids have UTC time and a random part and do not collide."""
        ids = {pipeline.new_experiment_id() for _ in range(20)}
        self.assertEqual(len(ids), 20)
        self.assertRegex(next(iter(ids)), r"^exp-\d{8}T\d{6}Z-[0-9a-f]{6}$")

    def test_duplicate_arm_is_rejected(self):
        """Functional: a duplicate arm in run --arm is ValueError."""
        with self.assertRaises(ValueError):
            pipeline.run_all(self.root, arms=["l4_diff_only", "l4_diff_only"], references=REFS, experiment="x")

    def test_arm_outside_the_settings_lands_in_plan_and_score(self):
        """Integration: run --arm outside the setting stands in the plan and in score."""
        exp_dir = prepare(self.root, "extra", ["l4_context"], assignments=[])
        plan = json.loads((exp_dir / "plan.json").read_text(encoding="utf-8"))
        self.assertEqual(plan["arms"], ["l4_context"])
        scores = pipeline.score_all(self.root, "extra", references=REFS)
        self.assertEqual([a["variant"] for a in scores["arms"]], ["l4_context"])
        self.assertEqual(scores["arms"][0]["operative"]["planned"], 3)

    def test_unknown_assignment_is_rejected(self):
        """Functional: an assignment to an unknown finding is ValueError."""
        entry = {
            "finding_id": "nope-f001",
            "defect_id": None,
            "assessment": "unclear",
            "duplicate_of": None,
            "decided_by": "t",
            "reason": "r",
        }
        prepare(self.root, "u", ["l4_diff_only"], assignments=[entry])
        with self.assertRaises(ValueError):
            pipeline.score_all(self.root, "u", references=REFS)


class RunOutcomeTests(TempProject):
    def score(self, experiment, arms, assignments=None):
        prepare(self.root, experiment, arms, assignments)
        return pipeline.score_all(self.root, experiment, references=REFS)

    def test_missing_role_file_is_failed_with_partial_result(self):
        """Integration: missing role file (replay needs no evidence of isolation): run failed, partial true, hits only
        from the roles that delivered."""
        (self.root / "replay" / "demo-02__l6_ensemble__pattern.txt").unlink()
        only_security = [
            {
                "finding_id": "demo-02__l6_ensemble__r1__security__t1-f001",
                "defect_id": None,
                "assessment": "rejected",
                "duplicate_of": None,
                "decided_by": "t",
                "reason": "r",
            }
        ]
        scores = self.score("m", ["l6_ensemble"], only_security)
        arm = scores["arms"][0]
        case = next(k for k in arm["cases"] if k["case_id"] == "demo-02")
        self.assertEqual(case["run_status"], "failed")
        self.assertEqual(arm["operative"]["partial_runs"], ["demo-02__l6_ensemble__r1"])
        self.assertEqual(arm["operative"]["hits"], 0)

    def test_missing_role_file_without_findings_is_not_partial(self):
        """Integration: if all findings of the roles that delivered are missing, the failure is not partial."""
        (self.root / "replay" / "demo-02__l6_ensemble__pattern.txt").unlink()
        write_text(self.root / "replay" / "demo-02__l6_ensemble__security.txt", "\n")
        arm = self.score("n", ["l6_ensemble"], [])["arms"][0]
        self.assertEqual(arm["operative"]["partial_runs"], [])
        self.assertIn("demo-02__l6_ensemble__r1", arm["operative"]["failed_runs"])

    def test_missing_run_file_is_aborted_and_stays_in_the_plan(self):
        """Integration: if a run file is missing, the run counts as aborted and stays in the denominator, also when it
        is not applicable."""
        exp_dir = prepare(self.root, "g", ["l4_diff_only", "l6_ensemble"])
        (exp_dir / "runs" / "demo-02__l4_diff_only__r1.json").unlink()
        (exp_dir / "runs" / "demo-03__l6_ensemble__r1.json").unlink()
        kept = [
            a
            for a in json.loads((exp_dir / "assignments.json").read_text(encoding="utf-8"))
            if "demo-02__l4_diff_only__r1" not in a["finding_id"]
        ]
        write_text(exp_dir / "assignments.json", json.dumps(kept))
        arms = {a["variant"]: a for a in pipeline.score_all(self.root, "g", references=REFS)["arms"]}
        for name, run_id in (
            ("l4_diff_only", "demo-02__l4_diff_only__r1"),
            ("l6_ensemble", "demo-03__l6_ensemble__r1"),
        ):
            with self.subTest(arm=name):
                op = arms[name]["operative"]
                self.assertEqual((op["planned"], op["aborted"], op["invalid"], op["expected"]), (3, 1, 0, 3))
                self.assertIn(run_id, op["failed_runs"])
                case = next(k for k in arms[name]["cases"] if run_id.startswith(k["case_id"]))
                self.assertEqual(case["run_status"], "aborted")

    def test_unreadable_answer_is_invalid_never_clean(self):
        """Integration: a completely unreadable answer is invalid, expected defects missed, never clean_completed."""
        write_text(self.root / "replay" / "demo-01__l4_diff_only.txt", "ISSUE: x\nSEVERITY: critical\n")
        write_text(self.root / "replay" / "demo-02__l4_diff_only.txt", "Looks fine to me.\n")
        arm = self.score("p", ["l4_diff_only"], [])["arms"][0]
        statuses = {k["case_id"]: k["run_status"] for k in arm["cases"]}
        self.assertEqual((statuses["demo-01"], statuses["demo-02"]), ("invalid", "invalid"))
        op = arm["operative"]
        self.assertEqual((op["clean_completed"], op["invalid"], op["hits"], op["missed"]), (0, 2, 0, 3))
        rows = ledger_rows(self.root, "p")
        effort = next(r for r in rows if r["record_type"] == "effort" and r["run_id"] == "demo-01__l4_diff_only__r1")
        self.assertEqual(effort["error"], "unparsable answer: 2 problem line(s)")
        other = next(r for r in rows if r["record_type"] == "effort" and r["run_id"] == "demo-02__l4_diff_only__r1")
        self.assertEqual(other["error"], "unparsable answer: 1 problem line(s)")

    def test_mixed_answer_is_invalid_and_not_usable(self):
        """Integration: a mixed answer is invalid and not usable: no hits, no partial result, all expected defects
        missed."""
        write_text(
            self.root / "replay" / "demo-02__l4_diff_only.txt",
            "ISSUE: range(attempts - 1) tries too few times.\nSEVERITY: medium\n\nISSUE: broken\nSEVERITY: critical\n",
        )
        entry = {
            "finding_id": "demo-02__l4_diff_only__r1__general__t1-f001",
            "defect_id": "D1",
            "assessment": "confirmed",
            "duplicate_of": None,
            "decided_by": "t",
            "reason": "r",
        }
        arm = self.score("q", ["l4_diff_only"], [entry])["arms"][0]
        op = arm["operative"]
        self.assertEqual((op["partial_runs"], op["hits"], op["missed"]), ([], 0, 3))
        case = next(k for k in arm["cases"] if k["case_id"] == "demo-02")
        self.assertEqual(case["run_status"], "invalid")
        self.assertEqual(case["course"], {"hits": 0, "findings_total": 0, "expected": 1})
        self.assertEqual(case["contract"]["fn"], 1)


def edit_json(path: Path, change):
    """Load a JSON file, let ``change`` alter it in place, write it back."""
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    write_text(path, json.dumps(data))


class ResultIdentityTests(TempProject):
    """Run files are checked against the plan: run, case, arm and the planned call ids per role."""

    def ensemble(self, experiment):
        exp_dir = prepare(self.root, experiment, ["l6_ensemble"])
        return exp_dir, exp_dir / "runs" / "demo-02__l6_ensemble__r1.json"

    def test_run_file_under_another_name_is_rejected(self):
        """Integration: the run file of demo-01 under the name of demo-02 is ValueError."""
        exp_dir = prepare(self.root, "swap", ["l4_diff_only"])
        runs = exp_dir / "runs"
        shutil.copyfile(runs / "demo-01__l4_diff_only__r1.json", runs / "demo-02__l4_diff_only__r1.json")
        with self.assertRaises(ValueError) as caught:
            pipeline.score_all(self.root, "swap", references=REFS)
        self.assertIn("demo-02__l4_diff_only__r1.json", str(caught.exception))
        self.assertIn("run_id", str(caught.exception))

    def test_two_calls_of_one_role_are_rejected(self):
        """Integration: two security calls instead of security and pattern are ValueError."""
        _, path = self.ensemble("twice")
        edit_json(path, lambda d: d["calls"].__setitem__(1, copy.deepcopy(d["calls"][0])))
        with self.assertRaises(ValueError) as caught:
            pipeline.score_all(self.root, "twice", references=REFS)
        self.assertIn("demo-02__l6_ensemble__r1__security__t1", str(caught.exception))

    def test_foreign_call_is_rejected(self):
        """Integration: a third call with a foreign call_id is ValueError."""
        _, path = self.ensemble("third")

        def add(data):
            extra = copy.deepcopy(data["calls"][0])
            extra["call_id"] = "demo-02__l6_ensemble__r1__other__t1"
            data["calls"].append(extra)

        edit_json(path, add)
        with self.assertRaises(ValueError) as caught:
            pipeline.score_all(self.root, "third", references=REFS)
        self.assertIn("demo-02__l6_ensemble__r1__other__t1", str(caught.exception))

    def test_call_id_that_is_not_text_is_rejected(self):
        """Unit: a call_id as a list or an object is ValueError with file name and type."""
        for experiment, bad in (("list-id", ["x"]), ("dict-id", {"x": 1})):
            with self.subTest(call_id=bad):
                _, path = self.ensemble(experiment)
                edit_json(path, lambda d, bad=bad: d["calls"][0].__setitem__("call_id", bad))
                with self.assertRaises(ValueError) as caught:
                    pipeline.score_all(self.root, experiment, references=REFS)
                self.assertIn("demo-02__l6_ensemble__r1.json", str(caught.exception))
                self.assertIn(type(bad).__name__, str(caught.exception))

    def test_call_id_that_is_not_text_exits_one(self):
        """Functional: score with a call_id as a list ends as a process with exit 1 and a message."""
        _, path = self.ensemble("list-cli")
        edit_json(path, lambda d: d["calls"][0].__setitem__("call_id", ["x"]))
        proc = run_module("score", "--project", str(self.root), "--experiment", "list-cli", "--references", str(REFS))
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("error: ", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_role_that_does_not_fit_the_call_id_is_rejected(self):
        """Integration: a call whose role or reviewer input does not fit the call_id is ValueError."""
        _, path = self.ensemble("role")
        edit_json(path, lambda d: d["calls"][1].__setitem__("role", "security"))
        with self.assertRaises(ValueError):
            pipeline.score_all(self.root, "role", references=REFS)

    def test_missing_planned_call_is_aborted(self):
        """Integration: if the pattern call is missing, the run is aborted; partial depends on the findings."""
        for experiment, keep_findings in (("only-sec", True), ("only-sec-empty", False)):
            with self.subTest(findings=keep_findings):
                exp_dir, path = self.ensemble(experiment)

                def drop(data, keep_findings=keep_findings):
                    data["calls"] = data["calls"][:1]
                    if not keep_findings:
                        data["calls"][0]["findings"] = []

                edit_json(path, drop)
                kept = [
                    a
                    for a in json.loads((exp_dir / "assignments.json").read_text(encoding="utf-8"))
                    if "__pattern__t1-" not in a["finding_id"]
                    and (keep_findings or "demo-02__l6_ensemble__r1" not in a["finding_id"])
                ]
                write_text(exp_dir / "assignments.json", json.dumps(kept))
                arm = pipeline.score_all(self.root, experiment, references=REFS)["arms"][0]
                case = next(k for k in arm["cases"] if k["case_id"] == "demo-02")
                self.assertEqual(case["run_status"], "aborted")
                self.assertEqual(
                    arm["operative"]["partial_runs"], ["demo-02__l6_ensemble__r1"] if keep_findings else []
                )


class SourceSelectionTests(TempProject):
    def test_heading_inside_a_context_is_not_a_source(self):
        """Integration: a line '### Usage' in the context text is no source and causes no crash."""
        edit_json(
            self.root / "cases" / "demo-02" / "case.json",
            lambda d: d["contexts"].__setitem__("README.md", d["contexts"]["README.md"] + "\n### Usage\nrun it\n"),
        )
        prepare(self.root, "usage", ["l6_ensemble"])
        rows = ledger_rows(self.root, "usage")
        ctx = next(r for r in rows if r["record_type"] == "context" and r["run_id"] == "demo-02__l6_ensemble__r1")
        self.assertEqual(ctx["selected"], ["README.md", "docs/errors.md", "tests/test_retry.py"])
        self.assertEqual(ctx["delivered"], ctx["selected"])
        self.assertEqual(set(ctx["source_versions"]), set(ctx["selected"]))


class ReferenceVersionTests(TempProject):
    def test_changed_reference_version_is_rejected_by_score(self):
        """Integration: a reference_version changed after the run makes score a ValueError."""
        prepare(self.root, "ref", ["l4_diff_only"])
        refs = self.root.parent / "refs"
        shutil.copytree(REFS, refs)
        edit_json(refs / "demo-02.json", lambda d: d.__setitem__("reference_version", "2"))
        with self.assertRaises(ValueError) as caught:
            pipeline.score_all(self.root, "ref", references=refs)
        self.assertIn("reference demo-02 changed from 1 to 2", str(caught.exception))


class CoverageTests(TempProject):
    def test_missing_ledger_line_is_an_error(self):
        """Integration: if the last complete ledger row is missing, report is ValueError and, as a process, exit 1."""
        prepare(self.root, "cov", ["l4_diff_only"])
        pipeline.score_all(self.root, "cov", references=REFS)
        ledger_path = self.root / "out" / "metrics-ledger.jsonl"
        lines = ledger_path.read_text(encoding="utf-8").splitlines(keepends=True)
        total = len(json.loads((self.root / "out" / "cov" / "ledger-lines.json").read_text(encoding="utf-8")))
        write_text(ledger_path, "".join(lines[:-1]))
        with self.assertRaises(ValueError) as caught:
            pipeline.report_all(self.root, "cov")
        self.assertIn(f"coverage: 1 of {total} ledger lines of this experiment are missing", str(caught.exception))
        proc = run_module("report", "--project", str(self.root), "--experiment", "cov")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("coverage: 1 of", proc.stderr)


class SelftestE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.work = Path(cls._tmp.name) / "work"
        cls.before = hash_tree(DEMO)
        cls.proc = run_module("selftest", "--out", str(cls.work))
        cls.after = hash_tree(DEMO)
        cls.ledger = cls.work / "out" / "metrics-ledger.jsonl"
        cls.rows = [json.loads(line) for line in cls.ledger.read_text(encoding="utf-8").splitlines()]

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_required_case_8_selftest_exits_zero(self):
        """E2E (required case 8): selftest as its own process ends with exit 0."""
        self.assertEqual(self.proc.returncode, 0, self.proc.stderr)
        self.assertIn("metrics-ledger.jsonl", self.proc.stdout)
        self.assertIn("report.md", self.proc.stdout)

    def test_every_row_has_exactly_the_field_set(self):
        """E2E: every row carries exactly the keys of its record_type (without the validator)."""
        self.assertEqual({r["record_type"] for r in self.rows}, set(c.RECORD_TYPES) - {"repair"})
        for row in self.rows:
            expected = set(c.COMMON_FIELDS) | set(c.FIELDS[row["record_type"]])
            missing = expected - set(row)
            self.assertLessEqual(set(row), expected, row["record_type"])
            if row["record_type"] == "case":
                self.assertLessEqual(len(missing), 1)
                self.assertLessEqual(missing, {"candidate_revision", "source_manifest"})
            else:
                self.assertEqual(missing, set(), row["record_type"])

    def test_effort_is_not_observed_and_names_its_role(self):
        """E2E: effort carries the usage as null with not_observed and a call_id with a role."""
        efforts = [r for r in self.rows if r["record_type"] == "effort"]
        self.assertEqual(len(efforts), 7)
        for row in efforts:
            for field in USAGE_FIELDS:
                self.assertIsNone(row[field], field)
                self.assertEqual(row["status"][field], "not_observed", field)
            self.assertEqual(row["call_id"], f"{row['run_id']}__{row['role']}__t1")
            self.assertIn(row["role"], {"general", "security", "pattern"})
            self.assertIsNone(row["parent_call_id"])

    def test_one_run_row_per_case_and_arm(self):
        """E2E: exactly one run record per case x arm, also with l6_ensemble and runs that are not applicable."""
        ids = [r["run_id"] for r in self.rows if r["record_type"] == "run"]
        self.assertEqual(
            sorted(ids), sorted(f"demo-0{n}__{arm}__r1" for n in (1, 2, 3) for arm in ("l4_diff_only", "l6_ensemble"))
        )
        experiment = next(r for r in self.rows if r["record_type"] == "experiment")
        self.assertEqual(experiment["planned_runs"], 6)
        self.assertEqual(experiment["experiment_id"], "demo")

    def test_chain_is_unbroken(self):
        """E2E: prev_hash is the line_hash of the row before, the first row carries Genesis."""
        self.assertEqual(self.rows[0]["record_type"], "experiment")
        previous = "0" * 64
        for row in self.rows:
            self.assertEqual(row["prev_hash"], previous)
            previous = row["line_hash"]

    def test_report_has_both_modes_operative_and_coverage(self):
        """E2E: the report names both counting modes, the operational paragraph and the coverage."""
        text = (self.work / "out" / "demo" / "report.md").read_text(encoding="utf-8")
        for needle in ("course", "contract", "Operative (all planned runs)", "## Coverage by field"):
            self.assertIn(needle, text)

    def test_verify_ledger_process_and_truncated_tail(self):
        """E2E: verify-ledger ends with 0, after a last row that was cut off with 1."""
        good = run_module("verify-ledger", str(self.ledger))
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertIn("ok", good.stdout)
        copy = self.work / "truncated.jsonl"
        shutil.copyfile(self.ledger, copy)
        with open(copy, "ab") as handle:
            handle.write(b'{"schema_version":"1.0","record_ty')
        bad = run_module("verify-ledger", str(copy))
        self.assertEqual(bad.returncode, 1)
        self.assertNotEqual(bad.stderr.strip(), "")

    def test_selftest_leaves_demo_untouched(self):
        """Functional: selftest changes no file under demo/."""
        self.assertEqual(self.before, self.after)
        self.assertIn("work folder kept", self.proc.stdout)


class SelftestGuardTests(unittest.TestCase):
    def test_non_empty_target_is_rejected(self):
        """Functional: selftest --out to a folder that is not empty ends with exit 1 and changes nothing."""
        with tempfile.TemporaryDirectory() as tmp:
            write_text(Path(tmp) / "mine.txt", "keep")
            proc = run_module("selftest", "--out", tmp)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["mine.txt"])

    def test_target_below_demo_is_rejected(self):
        """Functional: selftest --out below demo/ ends with exit 1 and creates nothing."""
        target = DEMO / "scratch-selftest"
        proc = run_module("selftest", "--out", str(target))
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(target.exists())


class CommandLineTests(unittest.TestCase):
    def test_usage_error_exits_two(self):
        """Functional: an unknown subcommand is a usage error with exit 2."""
        self.assertEqual(run_module("nonsense").returncode, 2)

    def test_domain_error_exits_one_with_message(self):
        """Functional: a domain error ends with exit 1 and a message on stderr."""
        with tempfile.TemporaryDirectory() as tmp:
            proc = run_module("score", "--project", tmp)
        self.assertEqual(proc.returncode, 1)
        self.assertNotEqual(proc.stderr.strip(), "")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def assignments_for(arms, repetition=1, attempt=1):
    """The demo assignments of ``arms``, with finding ids moved to a repetition and an attempt."""

    def rename(text):
        return text and text.replace("__r1__", f"__r{repetition}__").replace("__t1-f", f"__t{attempt}-f")

    out = []
    for a in json.loads((DEMO / "assignments.json").read_text(encoding="utf-8")):
        if any(f"__{arm}__" in a["finding_id"] for arm in arms):
            out.append({**a, "finding_id": rename(a["finding_id"]), "duplicate_of": rename(a["duplicate_of"])})
    return out


def serve(rin, role=None, run_dir=None, n=0):
    """Default answer of the scripted reviewer: the demo replay text, 'OK' for probes."""
    if rin["case_id"].startswith("probe-"):
        return {"text": "OK"}
    name = "__".join([rin["case_id"], rin["arm"]] + ([role] if role else [])) + ".txt"
    path = DEMO / "replay" / name
    return {"text": path.read_text(encoding="utf-8") if path.is_file() else ""}


def scripted(behave=None):
    """A scripted reviewer that answers like ``serve`` plus the changes ``behave`` returns."""
    return ScriptedReviewer(
        lambda rin, role, run_dir, n: (
            serve(rin, role, run_dir, n) | ((behave(rin, role, run_dir, n) if behave else None) or {})
        )
    )


class ClaudeProject(TempProject):
    """The demo project with a ``modelquorum`` reviewer, arm l4_diff_only and a copy of the references (the name
    stays from the direct Claude reviewer that package D removed)."""

    def setUp(self):
        super().setUp()
        edit_json(
            self.root / "review-metrics.json",
            lambda d: d.update(reviewer=modelquorum_settings(), arms=["l4_diff_only"]),
        )
        self.refs = self.root.parent / "refs"
        shutil.copytree(REFS, self.refs)
        self.exp = self.root / "out" / "exp"
        real = sl.run_command

        def only_staged(argv, timeout_s):
            if str(FAKE_LINK) not in argv:
                raise AssertionError(f"a test started the real session record program: {argv[:4]}")
            return real(argv, timeout_s)

        patcher = mock.patch.object(sl, "run_command", only_staged)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_exp(self, behave=None, experiment="exp", **kwargs):
        reviewer = scripted(behave)
        if "session_link" not in kwargs:  # never the real program (setdefault would rewrite the table)
            kwargs["session_link"] = self.link_spec()
        plan = pipeline.run_all(self.root, references=self.refs, experiment=experiment, reviewer=reviewer, **kwargs)
        return reviewer, plan

    def score(self, experiment="exp", arms=("l4_diff_only",), assignments=None):
        write_text(
            self.root / "out" / experiment / "assignments.json",
            json.dumps(assignments_for(arms) if assignments is None else assignments),
        )
        return pipeline.score_all(self.root, experiment, references=self.refs)

    def link_spec(self, **table):
        return link_spec_for(self.root, **table)

    def link_log(self):
        return link_log_of(self.root)


def link_spec_for(root: Path, **table) -> dict:
    """Session link settings whose program is the staged ``fake_sitzungsbeleg.py`` (table: see there)."""
    write_text(root / "table.json", json.dumps(table))
    return sl.normalize(
        {
            "command": [
                sys.executable,
                str(FAKE_LINK),
                "--table",
                str(root / "table.json"),
                "--log",
                str(root / "link-log.jsonl"),
            ]
        }
    )


def link_log_of(root: Path) -> list:
    path = root / "link-log.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def stdout_of(*args):
    """Run the command line in this process: (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(args))
    return code, out.getvalue(), err.getvalue()


class ArmReaderTests(TempProject):
    def test_reader_follows_the_findings_format_of_the_arm(self):
        """Integration: house arms read the house format (NONE, MUSS line), course arms the course format; the wrong
        format is invalid."""
        write_text(self.root / "replay" / "demo-01__house_diff_only.txt", "NONE\n")
        write_text(
            self.root / "replay" / "demo-02__house_diff_only.txt", "MUSS | retry.py:7 | boundary | loop is one short\n"
        )
        write_text(self.root / "replay" / "demo-03__house_diff_only.txt", "ISSUE: x\nSEVERITY: low\n")
        write_text(self.root / "replay" / "demo-01__l4_diff_only.txt", "NONE\n")
        exp_dir = prepare(self.root, "fmt", ["house_diff_only", "l4_diff_only"], assignments=[])
        runs = {p.stem: read_json(p) for p in (exp_dir / "runs").glob("*.json")}
        clean, found, wrong = (runs[f"demo-0{n}__house_diff_only__r1"] for n in (1, 2, 3))
        self.assertEqual((clean["run_status"], clean["calls"][0]["findings"]), ("completed", []))
        self.assertEqual(found["calls"][0]["findings"][0]["severity"], "high")
        self.assertEqual(found["calls"][0]["findings"][0]["defect_class"], "boundary")
        self.assertEqual(wrong["run_status"], "invalid")
        self.assertEqual(runs["demo-01__l4_diff_only__r1"]["run_status"], "invalid")  # NONE is no course answer

    def test_arm_without_findings_format_is_a_plan_error_before_the_first_run(self):
        """Functional: an arm without findings_format set is ValueError before the first run; nothing is created."""
        for spec in (
            {**c.ARMS["l4_diff_only"], "findings_format": None},
            {k: v for k, v in c.ARMS["l4_diff_only"].items() if k != "findings_format"},
        ):
            with self.subTest(spec=spec):
                with (
                    mock.patch.dict(c.ARMS, {"l4_diff_only": spec}),
                    self.assertRaises(ValueError) as caught,
                ):
                    pipeline.run_all(self.root, arms=["l4_diff_only"], references=REFS, experiment="nofmt")
                self.assertIn("findings_format", str(caught.exception))
                self.assertFalse((self.root / "out" / "nofmt").exists())


class ProbePipelineTests(ClaudeProject):
    def test_probes_run_first_before_the_plan_and_are_recorded(self):
        """Integration: the probes run before plan and runs, probes.json carries result, start records and isolation
        hash, the plan the same hash."""
        plan_seen = []
        reviewer, plan = self.run_exp(lambda rin, role, run_dir, n: plan_seen.append((self.exp / "plan.json").exists()))
        self.assertEqual(
            [x["rin"]["case_id"] for x in reviewer.calls[:2]], [probes.ISOLATION_CASE_ID, probes.BAIT_CASE_ID]
        )
        self.assertEqual(plan_seen[:2], [False, False])
        self.assertEqual(len(reviewer.calls), 2 + 3)
        data = read_json(self.exp / "probes.json")
        self.assertTrue(data["applicable"] and data["passed"])
        self.assertEqual(data["isolation_hash"], cfg.isolation_hash(NORM, VERSION))
        self.assertEqual(plan["isolation_hash"], data["isolation_hash"])
        self.assertIsInstance(data["isolation"]["start_record"], dict)
        self.assertEqual([p.name for p in reviewer.run_dirs[:2]], ["isolation", "bait"])
        self.assertEqual(reviewer.run_dirs[0].parent, self.exp / "probes")

    def test_plan_holds_one_recipe_per_arm_and_role(self):
        """Integration: the plan keeps the recipe per arm (and role), derived from command, model, effort, CLI version
        and instruction."""
        _, plan = self.run_exp(arms=["l4_diff_only", "l6_ensemble"], experiment="rec")
        self.assertEqual(sorted(plan["recipes"]), ["l4_diff_only", "l6_ensemble:pattern", "l6_ensemble:security"])
        for key, recipe in plan["recipes"].items():
            self.assertEqual(recipe, cfg.recipe_version(NORM, VERSION, INSTRUCTIONS[key]))
        self.assertEqual(plan["cli_version"], VERSION)

    def test_failed_probe_writes_only_probes_json(self):
        """Integration (required case 6): a tool in the start record of the probe: ProbeFailed, no run file, no plan, no
        ledger, only probes.json."""
        tools = {"init": {"tools": ["Bash"]}}
        reviewer = scripted(lambda rin, role, run_dir, n: {"record": tools})
        with self.assertRaises(pipeline.ProbeFailed):
            pipeline.run_all(self.root, references=self.refs, experiment="exp", reviewer=reviewer)
        self.assertEqual(len(reviewer.calls), 1)
        names = {p.name for p in self.exp.iterdir()}
        self.assertLessEqual(names, {"probes.json", "probes"})
        self.assertIn("probes.json", names)
        self.assertFalse((self.root / "out" / "metrics-ledger.jsonl").exists())
        self.assertFalse(read_json(self.exp / "probes.json")["passed"])

    def test_bait_in_the_answer_stops_the_run(self):
        """Integration (required case 6): the answer of the bait probe contains the random sequence: exit path
        ProbeFailed, no runs folder."""

        def behave(rin, role, run_dir, n):
            if rin["case_id"] == probes.BAIT_CASE_ID:
                return {"text": bait_in(rin)}

        with self.assertRaises(pipeline.ProbeFailed) as caught:
            self.run_exp(behave)
        self.assertIn("bait", str(caught.exception))
        self.assertFalse((self.exp / "runs").exists())
        self.assertFalse((self.refs / "_probe" / "bait.txt").exists())
        self.assertEqual(sorted(c.stem for c in self.refs.glob("*.json")), ["demo-01", "demo-02", "demo-03"])

    def test_failed_probe_call_counts_as_not_passed(self):
        """Integration (required case 6): a failed probe call counts as not passed."""
        with self.assertRaises(pipeline.ProbeFailed):
            self.run_exp(
                lambda rin, role, run_dir, n: (
                    {"run_status": "failed", "abort_reason": "timeout after 300s"}
                    if rin["case_id"].startswith("probe-")
                    else None
                )
            )
        self.assertFalse((self.exp / "plan.json").exists())

    def test_command_exits_two_and_writes_probes_json(self):
        """Functional (required case 6): with a failed probe run ends with exit 2, message on stderr, only
        probes.json."""
        tools = {"init": {"tools": ["Bash"]}}
        reviewer = scripted(lambda rin, role, run_dir, n: {"record": tools})
        with mock.patch.object(pipeline, "make_reviewer", return_value=reviewer):
            code, _, err = stdout_of(
                "run", "--project", str(self.root), "--references", str(self.refs), "--experiment", "exp"
            )
        self.assertEqual(code, 2)
        self.assertIn("probe", err)
        self.assertTrue((self.exp / "probes.json").is_file())
        self.assertFalse((self.exp / "plan.json").exists())

    def test_probe_command_runs_the_same_probes_without_an_experiment(self):
        """Functional: the command probe runs the probes without an experiment: exit 0, probes.json in its own folder,
        no plan.json, bait gone."""
        reviewer = scripted()
        with mock.patch.object(pipeline, "make_reviewer", return_value=reviewer):
            code, out, _ = stdout_of("probe", "--project", str(self.root), "--references", str(self.refs))
        self.assertEqual(code, 0, out)
        self.assertEqual(len(reviewer.calls), 2)
        folder = next((self.root / "out").glob("probe-*"))
        self.assertTrue(read_json(folder / "probes.json")["passed"])
        self.assertFalse((folder / "plan.json").exists())
        self.assertFalse((self.refs / "_probe" / "bait.txt").exists())
        with self.assertRaises(ValueError):  # a folder without plan.json is no experiment
            pipeline.score_all(self.root, None, references=self.refs)

    def test_probe_command_exits_two_when_a_probe_fails(self):
        """Functional: with a failed probe, probe ends with exit 2."""
        reviewer = scripted(lambda rin, role, run_dir, n: {"run_status": "failed", "abort_reason": "exit code 1"})
        with mock.patch.object(pipeline, "make_reviewer", return_value=reviewer):
            code, _, _ = stdout_of("probe", "--project", str(self.root), "--references", str(self.refs))
        self.assertEqual(code, 2)

    def test_run_with_wrong_isolation_hash_is_invalid(self):
        """Integration: a run whose isolation hash does not equal that of the probes is invalid; the raw evidence
        stays."""
        self.run_exp(
            lambda rin, role, run_dir, n: (
                {"record": {"isolation_hash": "e" * 64}} if rin["case_id"] == "demo-02" else None
            )
        )
        run = read_json(self.exp / "runs" / "demo-02__l4_diff_only__r1.json")
        self.assertEqual(run["run_status"], "invalid")
        self.assertIn("isolation hash", run["abort_reason"])
        self.assertEqual(read_json(self.exp / "runs" / "demo-01__l4_diff_only__r1.json")["run_status"], "completed")

    def test_run_with_other_recipe_than_the_plan_is_invalid(self):
        """Integration: a system prompt whose recipe does not equal that of the arm in the plan makes the run
        invalid."""
        self.run_exp(
            lambda rin, role, run_dir, n: (
                {"record": {"recipe_version": "00000000"}} if rin["case_id"] == "demo-02" else None
            )
        )
        run = read_json(self.exp / "runs" / "demo-02__l4_diff_only__r1.json")
        self.assertEqual(run["run_status"], "invalid")
        self.assertIn("recipe", run["abort_reason"])


class ReplayProbeTests(TempProject):
    def test_replay_experiment_has_a_probe_line_not_applicable(self):
        """Integration: the replay reviewer has no isolation: probes.json says not applicable, required case 8 keeps the
        line."""
        exp_dir = prepare(self.root, "rp", ["l4_diff_only"])
        data = read_json(exp_dir / "probes.json")
        self.assertEqual((data["applicable"], data["passed"]), (False, None))
        self.assertIsNone(read_json(exp_dir / "plan.json")["isolation_hash"])
        self.assertEqual(read_json(exp_dir / "plan.json")["recipes"], {})
        done = pipeline.probe_only(self.root, references=REFS)  # P3a: a reviewer without isolation is "not applicable"
        self.assertEqual((done["probes"]["applicable"], done["probes"]["passed"]), (False, None))
        self.assertEqual(read_json(done["dir"] / "probes.json")["passed"], None)


INPUT = {"case_id": "x", "arm": "x", "title": "t", "diff": "d", "instructions": "i"}


class ValidityTests(ClaudeProject):
    """Required case 6: the four combinations of violation, missing evidence and partial result, to the score."""

    def outcome(self, change):
        """Apply ``change`` to every demo-02 call, run, score: (arm scores, demo-02 case entry, run file)."""
        self.run_exp(lambda rin, role, run_dir, n: change if rin["case_id"] == "demo-02" else None)
        arm = self.score()["arms"][0]
        case = next(k for k in arm["cases"] if k["case_id"] == "demo-02")
        return arm, case, read_json(self.exp / "runs" / "demo-02__l4_diff_only__r1.json")

    def finding_rows(self):
        return [
            r
            for r in ledger_rows(self.root, "exp")
            if r["record_type"] == "finding" and r["run_id"] == "demo-02__l4_diff_only__r1"
        ]

    def assert_not_usable(self, arm, case, run, status):
        self.assertEqual((case["run_status"], run["run_status"]), (status, status))
        self.assertFalse(case["quality_counted"])
        self.assertEqual(case["course"], {"hits": 0, "findings_total": 0, "expected": 1})
        self.assertEqual((case["contract"]["tp"], case["contract"]["fp"], case["contract"]["fn"]), (0, 0, 1))
        op = arm["operative"]
        self.assertEqual((op["hits"], op["missed"], op["partial_runs"]), (0, 3, []))
        self.assertIn("demo-02__l4_diff_only__r1", op["failed_runs"])
        self.assertTrue(run["calls"][0]["findings"])  # the raw evidence stays in the run file
        self.assertEqual(self.finding_rows(), [])

    def test_invalid_run_with_findings_counts_nothing(self):
        """Integration: invalid with findings: hits None, partial false, no quality findings, all expected defects
        missed."""
        arm, case, run = self.outcome(
            {"run_status": "invalid", "abort_reason": "isolation:tool_use block", "record": {"tool_use_blocks": 1}}
        )
        self.assert_not_usable(arm, case, run, "invalid")
        self.assertFalse(run["partial"])

    def test_failed_run_without_isolation_evidence_counts_nothing(self):
        """Integration: failed without evidence of isolation (no transcript) with an answer that can be parsed: no
        quality findings either."""
        arm, case, run = self.outcome(
            {
                "run_status": "failed",
                "abort_reason": "timeout after 300s",
                "record": {"evidence_gaps": ["session file"]},
            }
        )
        self.assert_not_usable(arm, case, run, "failed")
        self.assertFalse(run["partial"])

    def test_failed_run_with_full_evidence_stays_a_partial_result(self):
        """Integration: failed with complete evidence and findings stays a partial result: hits count, partial true."""
        arm, case, run = self.outcome({"run_status": "failed", "abort_reason": "exit code 1"})
        self.assertEqual((case["run_status"], case["quality_counted"], run["partial"]), ("failed", True, True))
        self.assertEqual(case["course"], {"hits": 1, "findings_total": 2, "expected": 1})
        self.assertEqual(arm["operative"]["partial_runs"], ["demo-02__l4_diff_only__r1"])
        self.assertEqual(arm["operative"]["hits"], 1)
        self.assertEqual(len(self.finding_rows()), 2)

    def test_violation_with_missing_fields_is_invalid(self):
        """Integration: violation plus missing fields at once: status invalid (the violation takes precedence), nothing
        counted."""
        arm, case, run = self.outcome(
            {
                "run_status": "failed",
                "abort_reason": "no isolation evidence: transcript",
                "record": {"tool_use_blocks": 1, "evidence_gaps": ["session file"]},
            }
        )
        self.assert_not_usable(arm, case, run, "invalid")
        self.assertTrue(run["abort_reason"].startswith("isolation:"))

    def test_violation_is_seen_even_if_the_reviewer_reports_failed(self):
        """Integration: if the start record shows a violation but the reviewer reports failed, the pipeline makes it
        invalid."""
        arm, case, run = self.outcome(
            {"run_status": "failed", "abort_reason": "exit code 1", "record": {"num_turns": 2}}
        )
        self.assert_not_usable(arm, case, run, "invalid")

    def test_completed_without_evidence_is_not_completed(self):
        """Integration: a 'completed' without evidence of the start context becomes failed (without evidence there is no
        completed) and counts nothing."""
        arm, case, run = self.outcome({"record": {"evidence_gaps": ["session file"]}})
        self.assert_not_usable(arm, case, run, "failed")
        self.assertIn("no isolation evidence", run["abort_reason"])

    def test_zero_case_and_missing_evidence_differ_in_the_score(self):
        """Integration: zero case (completed, nothing expected) and missing evidence can be told apart in the score."""
        arm, case, _ = self.outcome(
            {
                "run_status": "failed",
                "abort_reason": "timeout after 300s",
                "record": {"evidence_gaps": ["session file"]},
            }
        )
        zero = next(k for k in arm["cases"] if k["case_id"] == "demo-01")
        self.assertEqual((zero["run_status"], zero["quality_counted"]), ("completed", True))
        self.assertEqual(zero["course"], {"hits": 0, "findings_total": 0, "expected": 0})
        self.assertEqual((case["run_status"], case["quality_counted"]), ("failed", False))
        self.assertEqual(arm["operative"]["clean_completed"], 1)
        self.assertNotIn("demo-01__l4_diff_only__r1", arm["operative"]["failed_runs"])
        self.assertIn("demo-02__l4_diff_only__r1", arm["operative"]["failed_runs"])

    def test_invalid_is_not_usable_for_a_completed_sibling_call(self):
        """Integration: an invalid call in the ensemble makes the run invalid; the findings of the other role do not
        count."""
        self.run_exp(
            lambda rin, role, run_dir, n: (
                {"run_status": "invalid", "abort_reason": "isolation:tool_use block", "record": {"tool_use_blocks": 1}}
                if role == "pattern"
                else None
            ),
            arms=["l6_ensemble"],
            experiment="ens",
        )
        arm = self.score("ens", ("l6_ensemble",), assignments=[])["arms"][0]
        case = next(k for k in arm["cases"] if k["case_id"] == "demo-02")
        self.assertEqual((case["run_status"], case["quality_counted"]), ("invalid", False))
        self.assertEqual(arm["operative"]["partial_runs"], [])


class RepetitionTests(ClaudeProject):
    def test_three_repetitions_get_own_ids_and_one_model_input(self):
        """Integration (required case 7): --repetitions 3: three runs per case and arm with repetition 1 to 3, run_id,
        pair_id; the model input is byte-identical."""
        reviewer, plan = self.run_exp(repetitions=3)
        self.assertEqual(len(plan["jobs"]), 9)
        by_pair = {}
        for job in plan["jobs"]:
            self.assertEqual(job["run_id"], f"{job['case_id']}__{job['arm']}__r{job['repetition']}")
            self.assertEqual(job["pair_id"], f"{job['case_id']}__r{job['repetition']}")
            by_pair.setdefault(job["case_id"], set()).add(job["repetition"])
            run = read_json(self.exp / "runs" / f"{job['run_id']}.json")
            self.assertEqual(
                (run["repetition"], run["pair_id"], run["attempt"]), (job["repetition"], job["pair_id"], 1)
            )
        self.assertEqual(by_pair, {case: {1, 2, 3} for case in ("demo-01", "demo-02", "demo-03")})
        for case in by_pair:
            inputs = {input_text(x["rin"]).encode("utf-8") for x in reviewer.calls if x["rin"]["case_id"] == case}
            instructions = {x["rin"]["instructions"] for x in reviewer.calls if x["rin"]["case_id"] == case}
            self.assertEqual((len(inputs), len(instructions)), (1, 1), case)
        for x in reviewer.calls:
            self.assertNotIn("repetition", x["rin"])
            self.assertNotIn("repetition", input_text(x["rin"]))
        rows = [r for r in ledger_rows(self.root, "exp") if r["record_type"] == "run"]
        self.assertEqual(sorted(r["repetition"] for r in rows), [1, 1, 1, 2, 2, 2, 3, 3, 3])
        self.assertEqual(
            {r["pair_id"] for r in rows if r["case_id"] == "demo-02"}, {"demo-02__r1", "demo-02__r2", "demo-02__r3"}
        )
        experiment = next(r for r in ledger_rows(self.root, "exp") if r["record_type"] == "experiment")
        self.assertEqual(experiment["planned_runs"], 9)

    def test_call_ids_carry_the_attempt(self):
        """Integration: call_id is <run_id>__<role|general>__t<n>, finding ids and effort rows follow."""
        self.run_exp(arms=["l4_diff_only", "l6_ensemble"], experiment="ids")
        rows = ledger_rows(self.root, "ids")
        calls = {r["call_id"] for r in rows if r["record_type"] == "effort"}
        self.assertIn("demo-02__l6_ensemble__r1__security__t1", calls)
        self.assertIn("demo-02__l4_diff_only__r1__general__t1", calls)
        findings = {r["finding_id"] for r in rows if r["record_type"] == "finding"}
        self.assertIn("demo-02__l6_ensemble__r1__pattern__t1-f001", findings)

    def test_invalid_repetition_counts_are_rejected_before_anything_is_written(self):
        """Functional: 0, negative, bool, floating point number and text as the number of repetitions are ValueError; no
        experiment folder."""
        for bad in (0, -1, True, 2.0, "2"):
            with self.subTest(repetitions=bad):
                with self.assertRaises(ValueError):
                    pipeline.run_all(
                        self.root, references=self.refs, experiment="bad", reviewer=scripted(), repetitions=bad
                    )
                self.assertFalse((self.root / "out" / "bad").exists())

    def test_swapped_repetition_is_rejected_by_score(self):
        """Integration (required case 7): a swapped repetition (or pair_id) in the run file is ValueError with the word
        repetition."""
        self.run_exp(repetitions=2)
        path = self.exp / "runs" / "demo-02__l4_diff_only__r1.json"
        edit_json(path, lambda d: d.__setitem__("repetition", 2))
        with self.assertRaises(ValueError) as caught:
            self.score(assignments=[])
        self.assertIn("repetition", str(caught.exception))
        edit_json(path, lambda d: (d.__setitem__("repetition", 1), d.__setitem__("pair_id", "demo-02__r2")))
        with self.assertRaises(ValueError) as caught:
            self.score(assignments=[])
        self.assertIn("pair_id", str(caught.exception))

    def test_run_file_of_another_repetition_is_rejected(self):
        """Integration (required case 7): the run file of repetition 1 under the name of repetition 2 is ValueError."""
        self.run_exp(repetitions=2)
        runs = self.exp / "runs"
        shutil.copyfile(runs / "demo-02__l4_diff_only__r1.json", runs / "demo-02__l4_diff_only__r2.json")
        with self.assertRaises(ValueError) as caught:
            self.score(assignments=[])
        self.assertIn("run_id", str(caught.exception))

    def test_missing_call_is_never_completed(self):
        """Integration (required case 7): if a planned call is missing, the run is aborted, never completed, and stands
        as a gap in complete."""
        self.run_exp(arms=["l6_ensemble"], experiment="miss")
        path = self.root / "out" / "miss" / "runs" / "demo-02__l6_ensemble__r1.json"
        edit_json(path, lambda d: d.__setitem__("calls", d["calls"][:1]))
        security = [a for a in assignments_for(["l6_ensemble"]) if "__security__" in a["finding_id"]]
        scores = self.score("miss", ("l6_ensemble",), assignments=security)
        case = next(k for k in scores["arms"][0]["cases"] if k["case_id"] == "demo-02")
        self.assertEqual(case["run_status"], "aborted")
        gap = next(g for g in scores["experiment"]["gaps"] if g["case_id"] == "demo-02")
        self.assertEqual((gap["status"], gap["reason"]), ("aborted", "missing call"))

    def test_plan_is_unchanged_by_scoring(self):
        """Integration: plan.json stays byte-identical after run, score and report."""
        self.run_exp(repetitions=2)
        before = hash_tree(self.exp)["plan.json"]
        self.score(assignments=assignments_for(["l4_diff_only"]) + assignments_for(["l4_diff_only"], repetition=2))
        pipeline.report_all(self.root, "exp")
        self.assertEqual(hash_tree(self.exp)["plan.json"], before)


class RetryTests(ClaudeProject):
    """Required case 7: --retry-failed repeats failed runs exactly once; invalid is never retried."""

    @staticmethod
    def flaky(rin, role, run_dir, n):
        """demo-02 fails in its first attempt (complete evidence), demo-01 is invalid, everything else is fine."""
        if rin["case_id"] == "demo-02" and run_dir.name.endswith("__t1"):
            return {"run_status": "failed", "abort_reason": "exit code 1"}
        if rin["case_id"] == "demo-01" and not rin["case_id"].startswith("probe-"):
            return {
                "run_status": "invalid",
                "abort_reason": "isolation:tool_use block",
                "record": {"tool_use_blocks": 1},
            }

    def snapshot(self):
        return {
            name: hashlib.sha256((self.exp / name).read_bytes()).hexdigest()
            for name in ("plan.json", "runs/demo-02__l4_diff_only__r1.json")
        }

    def first(self):
        self.run_exp(self.flaky)
        return self.snapshot()

    def retry(self, behave=None, **kwargs):
        reviewer = scripted(behave)
        if "session_link" not in kwargs:
            kwargs["session_link"] = self.link_spec()
        return reviewer, pipeline.retry_failed(self.root, "exp", references=self.refs, reviewer=reviewer, **kwargs)

    def test_failed_run_is_repeated_once_and_invalid_is_not(self):
        """Integration (required case 7): only the failed run is repeated (.t2.json, call_id __t2, retry 1); invalid
        never; first attempt and plan.json stay byte-identical."""
        before = self.first()
        reviewer, done = self.retry()
        self.assertEqual(done["runs"], ["demo-02__l4_diff_only__r1"])
        self.assertEqual([x["rin"]["case_id"] for x in reviewer.calls], ["demo-02"])
        self.assertTrue(reviewer.run_dirs[0].name.endswith("__general__t2"))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(
            sorted(p.name for p in (self.exp / "runs").glob("*.t2.json")), ["demo-02__l4_diff_only__r1.t2.json"]
        )
        second = read_json(self.exp / "runs" / "demo-02__l4_diff_only__r1.t2.json")
        self.assertEqual(
            (second["run_status"], second["attempt"], second["run_id"], second["pair_id"]),
            ("completed", 2, "demo-02__l4_diff_only__r1", "demo-02__r1"),
        )
        self.assertEqual(second["calls"][0]["call_id"], "demo-02__l4_diff_only__r1__general__t2")
        self.assertEqual(second["calls"][0]["findings"][0]["finding_id"], "demo-02__l4_diff_only__r1__general__t2-f001")
        retries = read_json(self.exp / "retries.json")
        self.assertEqual([r["run_id"] for r in retries["runs"]], ["demo-02__l4_diff_only__r1"])

    def test_both_effort_rows_stay_in_the_ledger(self):
        """Integration (required case 7): both effort rows stand in the ledger (retry empty and 1), finding ids unique,
        chain unbroken."""
        self.first()
        self.retry()
        rows = ledger_rows(self.root, "exp")
        efforts = [r for r in rows if r["record_type"] == "effort" and r["run_id"] == "demo-02__l4_diff_only__r1"]
        self.assertEqual([(r["call_id"].rsplit("__", 1)[1], r["retry"]) for r in efforts], [("t1", None), ("t2", 1)])
        self.assertEqual(efforts[1]["status"]["retry"], "measured")
        self.assertEqual(efforts[1]["status"]["cost"], "derived")
        ids = [r["finding_id"] for r in rows if r["record_type"] == "finding"]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ledger.verify(self.root / "out" / "metrics-ledger.jsonl"), [])

    def test_score_takes_the_last_attempt_and_lists_all(self):
        """Integration (required case 7): for the quality score takes the last attempt and lists all attempts per run
        with status, reason and effort."""
        self.first()
        self.retry()
        scores = self.score(assignments=assignments_for(["l4_diff_only"], attempt=2))
        arm = scores["arms"][0]
        case = next(k for k in arm["cases"] if k["case_id"] == "demo-02")
        self.assertEqual((case["run_status"], case["course"]["hits"]), ("completed", 1))
        run = next(r for r in arm["runs"] if r["run_id"] == "demo-02__l4_diff_only__r1")
        self.assertEqual(
            [(a["attempt"], a["status"], a["reason"]) for a in run["attempts"]],
            [(1, "failed", "exit code 1"), (2, "completed", None)],
        )
        self.assertEqual(run["attempts"][1]["effort"]["input_tokens"], 100)
        self.assertEqual(run["attempts"][0]["effort"]["cost"], 0.01)
        self.assertEqual(arm["retries"], {"first_failures": 2, "retried": 1, "recovered": 1})
        self.assertEqual(read_json(self.exp / "scores.json")["arms"][0]["runs"], arm["runs"])
        self.assertIn(
            "Non-completed first attempts: 2, retries: 1 (of these completed: 1)",
            pipeline.report_all(self.root, "exp").read_text(encoding="utf-8"),
        )

    def test_a_stored_german_abort_reason_stays_usable_and_unchanged(self):
        """Integration: two runs of the former program failed with a German abort reason, one of them also in its
        retry: run, retry, score and report work; the run counts as non-completed, its reason stands unchanged in
        retries.json, scores.json and the report, and the ledger rows written before stay the same bytes."""
        german = "modelquorum output unreadable: mq result: die Eingabe ist kein JSON-Objekt"
        unreadable = {"run_status": "failed", "abort_reason": german, "text": None, "usage": None, "session_ref": None}
        ids = [f"demo-0{n}__l4_diff_only__r1" for n in (2, 3)]
        self.run_exp(lambda rin, role, run_dir, n: unreadable if rin["case_id"] in ("demo-02", "demo-03") else None)
        ledger_file, first = self.root / "out" / "metrics-ledger.jsonl", self.exp / "runs" / f"{ids[0]}.json"
        rows, run_file = ledger_file.read_bytes(), first.read_bytes()
        stored = {r["run_id"]: r["abort_reason"] for r in ledger_rows(self.root, "exp") if r["record_type"] == "run"}
        self.assertEqual(stored, {"demo-01__l4_diff_only__r1": None} | dict.fromkeys(ids, german))

        _, done = self.retry(lambda rin, role, run_dir, n: unreadable if rin["case_id"] == "demo-03" else None)
        self.assertEqual((done["runs"], done["completed"]), (ids, 1))
        self.assertEqual([r["first_reason"] for r in read_json(self.exp / "retries.json")["runs"]], [german] * 2)
        write_text(
            self.exp / "assignments.json",
            json.dumps([a for a in assignments_for(["l4_diff_only"], attempt=2) if a["finding_id"].startswith(ids[0])]),
        )
        base = ("--project", str(self.root), "--experiment", "exp")
        for args in (("score", *base, "--references", str(self.refs)), ("report", *base)):
            code, _, err = stdout_of(*args)
            self.assertEqual((code, err), (0, ""))

        scores = read_json(self.exp / "scores.json")
        arm = scores["arms"][0]
        self.assertEqual((arm["operative"]["failed"], arm["operative"]["failed_runs"]), (1, [ids[1]]))
        self.assertEqual([(g["case_id"], g["reason"]) for g in scores["experiment"]["gaps"]], [("demo-03", german)])
        attempts = {r["run_id"]: [(a["status"], a["reason"]) for a in r["attempts"]] for r in arm["runs"]}
        self.assertEqual(attempts[ids[0]], [("failed", german), ("completed", None)])
        self.assertEqual(attempts[ids[1]], [("failed", german)] * 2)
        report = (self.exp / "report.md").read_text(encoding="utf-8").splitlines()
        self.assertIn(f"| demo-03 | l4_diff_only | 1 | failed | {german} |", report)
        self.assertIn("Non-completed first attempts: 2, retries: 2 (of these completed: 1)", report)
        self.assertTrue(ledger_file.read_bytes().startswith(rows))
        self.assertEqual(first.read_bytes(), run_file)
        self.assertEqual(ledger.verify(ledger_file), [])

    def test_second_retry_is_refused(self):
        """Integration (required case 7): a second retry is ValueError; no call, nothing changed."""
        self.first()
        self.retry()
        before = hash_tree(self.exp)
        reviewer = scripted()
        with self.assertRaises(ValueError) as caught:
            pipeline.retry_failed(self.root, "exp", references=self.refs, reviewer=reviewer)
        self.assertIn("already", str(caught.exception))
        self.assertEqual(reviewer.calls, [])
        self.assertEqual(hash_tree(self.exp), before)

    def test_retry_that_fails_again_stays_failed_and_is_a_gap(self):
        """Integration: if the retry fails too, the run stays failed and stands as a gap in complete."""
        self.first()
        self.retry(lambda rin, role, run_dir, n: {"run_status": "failed", "abort_reason": "exit code 1"})
        scores = self.score(assignments=assignments_for(["l4_diff_only"], attempt=2))
        self.assertFalse(scores["experiment"]["complete"])
        gap = next(g for g in scores["experiment"]["gaps"] if g["case_id"] == "demo-02")
        self.assertEqual((gap["status"], gap["reason"]), ("failed", "exit code 1"))

    def test_retry_runs_the_isolation_checks_again(self):
        """Integration: a retry with an isolation hash other than that of the probes is invalid."""
        self.first()
        self.retry(lambda rin, role, run_dir, n: {"record": {"isolation_hash": "e" * 64}})
        second = read_json(self.exp / "runs" / "demo-02__l4_diff_only__r1.t2.json")
        self.assertEqual(second["run_status"], "invalid")

    def test_nothing_to_retry_writes_nothing(self):
        """Integration: without failed runs nothing is repeated and no retries.json is written (invalid is never
        retried)."""
        self.run_exp(
            lambda rin, role, run_dir, n: (
                {"run_status": "invalid", "abort_reason": "isolation:tool_use block", "record": {"tool_use_blocks": 1}}
                if rin["case_id"] == "demo-02"
                else None
            )
        )
        reviewer, done = self.retry()
        self.assertEqual((done["runs"], reviewer.calls), ([], []))
        self.assertFalse((self.exp / "retries.json").exists())

    def test_retry_file_without_entry_is_rejected(self):
        """Integration: a .t2.json without an entry in retries.json is ValueError (no retry by hand)."""
        self.first()
        runs = self.exp / "runs"
        shutil.copyfile(runs / "demo-02__l4_diff_only__r1.json", runs / "demo-02__l4_diff_only__r1.t2.json")
        with self.assertRaises(ValueError):
            self.score(assignments=[])

    def test_retry_file_of_a_completed_run_is_rejected(self):
        """Integration: a .t2.json for a run whose first attempt was not failed is ValueError."""
        self.first()
        self.retry()
        runs = self.exp / "runs"
        shutil.copyfile(runs / "demo-02__l4_diff_only__r1.t2.json", runs / "demo-03__l4_diff_only__r1.t2.json")
        edit_json(
            self.exp / "retries.json",
            lambda d: d["runs"].append({**d["runs"][0], "run_id": "demo-03__l4_diff_only__r1"}),
        )
        with self.assertRaises(ValueError):
            self.score(assignments=[])

    def assert_retry_refused(self, text):
        """The retry raises ValueError naming ``text`` before any call; nothing new is written."""
        before, reviewer = hash_tree(self.exp), scripted()
        with self.assertRaises(ValueError) as caught:
            pipeline.retry_failed(
                self.root, "exp", references=self.refs, reviewer=reviewer, session_link=self.link_spec()
            )
        self.assertIn(text, str(caught.exception))
        self.assertEqual(reviewer.calls, [])
        self.assertEqual(hash_tree(self.exp), before)
        self.assertFalse((self.exp / "retries.json").exists())

    def test_retry_with_a_changed_case_is_refused(self):
        """Integration: a changed diff or context under the same run_id is rejected before the call."""
        self.first()
        edit_json(self.root / "cases" / "demo-02" / "case.json", lambda d: d.__setitem__("diff", d["diff"] + "+x\n"))
        self.assert_retry_refused("demo-02__l4_diff_only__r1")

    def test_retry_with_another_reviewer_is_refused(self):
        """Integration: a change from modelquorum to replay, another effort or another model is rejected."""
        self.first()
        original = read_json(self.root / "review-metrics.json")
        for change in (
            {"reviewer": {"kind": "replay", "replay_dir": "replay"}},
            {"reviewer": {**original["reviewer"], "effort": "low"}},
            {"reviewer": {**original["reviewer"], "model": "other"}},
            {"reviewer": {**original["reviewer"], "max_turns": 7}},
        ):  # the number of turns is bound (it is part of the isolation hash)
            with self.subTest(change=change):
                edit_json(self.root / "review-metrics.json", lambda d, change=change: d.update(change))
                self.assert_retry_refused("reviewer")
        edit_json(self.root / "review-metrics.json", lambda d: d.update(reviewer=original["reviewer"]))
        self.retry()  # unchanged again: the retry works as before
        self.assertTrue((self.exp / "runs" / "demo-02__l4_diff_only__r1.t2.json").is_file())

    def test_retry_binds_case_version_and_area_also_for_old_plans(self):
        """Integration: new plan: a changed area is rejected; old plan without case_version/area: the values come from
        the case row of the ledger, a changed version is rejected, and if the evidence is missing it is rejected (the
        current value is no substitute)."""
        self.first()
        case = self.root / "cases" / "demo-02" / "case.json"
        edit_json(case, lambda d: d.__setitem__("area", "elsewhere"))
        self.assert_retry_refused("area")
        edit_json(case, lambda d: d.__setitem__("area", "net"))
        edit_json(self.exp / "plan.json", lambda d: [(j.pop("case_version"), j.pop("area")) for j in d["jobs"]])
        edit_json(case, lambda d: d.__setitem__("case_version", "2"))
        self.assert_retry_refused("case_version")
        edit_json(case, lambda d: d.__setitem__("case_version", "1"))
        ledger_lines = read_json(self.exp / "ledger-lines.json")
        write_text(self.exp / "ledger-lines.json", "[]")
        self.assert_retry_refused("no evidence")
        write_text(self.exp / "ledger-lines.json", json.dumps(ledger_lines))
        self.retry()  # old plan, nothing changed: the values come from the ledger and match
        row = [
            r
            for r in ledger_rows(self.root, "exp")
            if r["record_type"] == "run" and r["run_id"] == "demo-02__l4_diff_only__r1"
        ][-1]
        self.assertEqual((row["case_version"], row["area"]), ("1", "net"))

    def test_plan_binds_input_and_reviewer(self):
        """Integration: plan.json keeps, per applicable job, the input hash and the binding to the reviewer (kind,
        model, effort)."""
        self.first()
        plan = read_json(self.exp / "plan.json")
        self.assertRegex(plan["jobs"][0]["input_hash"], r"^[0-9a-f]{64}$")
        self.assertEqual((plan["jobs"][1]["case_version"], plan["jobs"][1]["area"]), ("1", "net"))  # demo-02
        self.assertEqual(plan["reviewer"]["kind"], "modelquorum")
        self.assertEqual((plan["reviewer"]["model"], plan["reviewer"]["effort"]), (NORM["model"], NORM["effort"]))

    def test_retry_of_an_unknown_experiment_is_a_value_error(self):
        """Functional: --retry-failed with an unknown experiment is ValueError."""
        with self.assertRaises(ValueError):
            pipeline.retry_failed(self.root, "nope", references=self.refs, reviewer=scripted())

    def test_command_line_combinations(self):
        """Functional: run --retry-failed together with --repetitions is a usage error (exit 2), --repetitions 0 a
        domain error (exit 1)."""
        self.assertEqual(
            run_module("run", "--project", str(self.root), "--retry-failed", "exp", "--repetitions", "2").returncode, 2
        )
        proc = run_module("run", "--project", str(self.root), "--repetitions", "0", "--references", str(REFS))
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("repetitions", proc.stderr)


class CompletenessAndSpreadTests(ClaudeProject):
    def test_complete_experiment(self):
        """Integration: if all runs are completed, complete is true and the list of gaps is empty."""
        self.run_exp(repetitions=2)
        scores = self.score(
            assignments=assignments_for(["l4_diff_only"]) + assignments_for(["l4_diff_only"], repetition=2)
        )
        self.assertTrue(scores["experiment"]["complete"])
        self.assertEqual(scores["experiment"]["gaps"], [])
        self.assertEqual((scores["experiment"]["repetitions"], scores["experiment"]["case_count"]), (2, 3))

    def test_gaps_name_case_arm_and_repetition(self):
        """Integration: a run without completed is a gap (case, arm, repetition) in scores.json and in the report."""
        self.run_exp(
            lambda rin, role, run_dir, n: (
                {
                    "run_status": "failed",
                    "abort_reason": "timeout after 300s",
                    "record": {"evidence_gaps": ["session file"]},
                }
                if rin["case_id"] == "demo-03" and "__r2__" in run_dir.name
                else None
            ),
            repetitions=2,
        )
        scores = self.score(
            assignments=assignments_for(["l4_diff_only"]) + assignments_for(["l4_diff_only"], repetition=2)
        )
        self.assertFalse(scores["experiment"]["complete"])
        self.assertEqual(
            scores["experiment"]["gaps"],
            [
                {
                    "case_id": "demo-03",
                    "arm": "l4_diff_only",
                    "repetition": 2,
                    "run_id": "demo-03__l4_diff_only__r2",
                    "status": "failed",
                    "reason": "timeout after 300s",
                }
            ],
        )
        self.assertFalse(read_json(self.exp / "scores.json")["experiment"]["complete"])
        text = pipeline.report_all(self.root, "exp").read_text(encoding="utf-8")
        self.assertIn("Completeness: NO, 1 gap", text)
        self.assertIn("| demo-03 | l4_diff_only | 2 | failed | timeout after 300s |", text)

    def test_spread_over_repetition_blocks_with_a_null_block(self):
        """Integration (required case 7): scores.json carries counts and metrics per arm and block, above them mean,
        minimum, maximum; blocks with a zero denominator are named."""
        self.run_exp(lambda rin, role, run_dir, n: {"text": ""} if "__r2__" in run_dir.name else None, repetitions=2)
        scores = self.score(assignments=assignments_for(["l4_diff_only"]))
        spread = scores["arms"][0]["spread"]
        self.assertEqual([b["repetition"] for b in spread["blocks"]], [1, 2])
        self.assertEqual(spread["blocks"][0]["course"]["hits"], 1)
        self.assertEqual(spread["blocks"][0]["course"]["findings_total"], 2)
        self.assertEqual(spread["blocks"][0]["course"]["expected"], 3)
        self.assertEqual(spread["blocks"][1]["course"]["findings_total"], 0)
        precision = spread["summary"]["course"]["precision"]
        self.assertEqual((precision["valid_blocks"], precision["null_blocks"], precision["mean"]), (1, [2], 0.5))
        recall = spread["summary"]["course"]["recall"]
        self.assertAlmostEqual(recall["mean"], 1 / 6)
        self.assertEqual((recall["min"], recall["valid_blocks"]), (0.0, 2))
        self.assertAlmostEqual(recall["max"], 1 / 3)
        self.assertIn("contract", spread["summary"])
        self.assertEqual(scores["arms"][0]["course"]["hits"], 1)  # all blocks together stay as before
        self.assertEqual(read_json(self.exp / "scores.json")["arms"][0]["spread"], spread)
        text = pipeline.report_all(self.root, "exp").read_text(encoding="utf-8")
        self.assertIn("Spread over 2 repetitions", text)
        self.assertIn("1 of 2", text)

    def test_single_repetition_says_no_spread(self):
        """Integration: with --repetitions 1 scores.json and the report say 'one repetition, no spread'."""
        self.run_exp()
        spread = self.score()["arms"][0]["spread"]
        self.assertEqual(
            (spread["single"], spread["note"], spread["summary"]), (True, "one repetition, no spread", None)
        )
        self.assertIn(
            "Spread: one repetition, no spread", pipeline.report_all(self.root, "exp").read_text(encoding="utf-8")
        )

    def test_start_context_label_in_the_report(self):
        """Integration: a measured start context above zero stands at the name of the arm in the report."""
        self.run_exp(
            lambda rin, role, run_dir, n: (
                {"record": {"start_context_chars": 120}} if not rin["case_id"].startswith("probe-") else None
            )
        )
        arm = self.score()["arms"][0]
        self.assertEqual(
            arm["start_context"], {"chars_min": 120, "chars_max": 120, "calls_measured": 3, "calls_unmeasured": 0}
        )
        self.assertIn(
            "## Arm l4_diff_only plus measured start context (120 characters)",
            pipeline.report_all(self.root, "exp").read_text(encoding="utf-8"),
        )

    def test_report_names_the_probe_line_and_the_limit(self):
        """Integration: the report carries probe line, limit of the statement and completeness of the experiment."""
        self.run_exp(repetitions=2)
        self.score(assignments=assignments_for(["l4_diff_only"]) + assignments_for(["l4_diff_only"], repetition=2))
        text = pipeline.report_all(self.root, "exp").read_text(encoding="utf-8")
        self.assertIn("Probes: isolation probe passed, bait probe passed (isolation hash ", text)
        self.assertIn("Limit of the statement: 2 repetitions over 3 cases", text)
        self.assertIn("Completeness: yes", text)


class SessionLinkPipelineTests(ClaudeProject):
    def test_every_run_is_linked_after_the_experiment_and_never_in_it(self):
        """Integration: after the experiment one ingest and one lookup per transcript (no subprocess during the runs,
        none for probes); session_link in the run file; coverage in the report."""
        spec = self.link_spec(lookup={"s-003": 0, "s-004": 1, "s-005": 0})
        during = []
        self.run_exp(lambda rin, role, run_dir, n: during.append(self.link_log()) or None, session_link=spec)
        self.assertEqual([x for x in during if x], [])
        log = self.link_log()
        self.assertEqual([x["command"] for x in log], ["ingest", "nachschlagen"] * 3)
        self.assertIn("--kanal", log[0]["args"])
        self.assertEqual(log[0]["args"][log[0]["args"].index("--datei") + 1], "R/rollout.jsonl")
        self.assertEqual(
            {x["args"][x["args"].index("--uuid") + 1] for x in log if x["command"] == "nachschlagen"},
            {"s-003", "s-004", "s-005"},
        )
        statuses = {p.stem: read_json(p)["session_link"]["status"] for p in (self.exp / "runs").glob("*.json")}
        self.assertEqual(
            statuses,
            {
                "demo-01__l4_diff_only__r1": "linked",
                "demo-02__l4_diff_only__r1": "missing",
                "demo-03__l4_diff_only__r1": "linked",
            },
        )
        scores = self.score()
        self.assertEqual(
            scores["experiment"]["session_coverage"],
            {"expected": 3, "linked": 2, "missing": 1, "ambiguous": 0, "skipped": 0, "unlinked": 0},
        )
        self.assertIn(
            "Session coverage: 2 of 3 calls found (gap: missing 1",
            pipeline.report_all(self.root, "exp").read_text(encoding="utf-8"),
        )

    def test_without_p2d_the_gap_is_reported(self):
        """Integration: with an older session record program (no --kanal, no nachschlagen) the coverage is 0 of 3 and
        stands as a gap in the report."""
        self.run_exp(session_link=self.link_spec(p2d_missing=True))
        self.assertEqual(self.score()["experiment"]["session_coverage"]["linked"], 0)
        text = pipeline.report_all(self.root, "exp").read_text(encoding="utf-8")
        self.assertIn("Session coverage: 0 of 3 calls found", text)

    def test_retry_attempt_is_linked_too(self):
        """Integration: the retry is looked up too; the coverage counts both attempts."""
        spec = self.link_spec(lookup={f"s-{n:03d}": 0 for n in range(1, 20)})
        self.run_exp(RetryTests.flaky, session_link=spec)
        pipeline.retry_failed(self.root, "exp", references=self.refs, reviewer=scripted(), session_link=spec)
        second = read_json(self.exp / "runs" / "demo-02__l4_diff_only__r1.t2.json")
        self.assertEqual(second["session_link"]["status"], "linked")
        self.assertEqual(
            self.score(assignments=assignments_for(["l4_diff_only"], attempt=2))["experiment"]["session_coverage"][
                "expected"
            ],
            4,
        )


class SessionGapTests(ClaudeProject):
    """B4: a call whose link data is missing stays in the denominator and shows as a gap."""

    def test_interrupted_linking_is_pending_and_counts_as_a_gap(self):
        """Integration: if the linking stops, the run files carry session_link pending; all three calls are expected and
        unlinked, never 'not applicable'."""
        with mock.patch.object(pipeline, "_link_sessions", lambda *args: None):
            self.run_exp()
        run = read_json(self.exp / "runs" / "demo-02__l4_diff_only__r1.json")
        self.assertEqual(run["session_link"]["status"], "pending")
        cov = self.score()["experiment"]["session_coverage"]
        self.assertEqual((cov["expected"], cov["linked"], cov["unlinked"]), (3, 0, 3))
        text = pipeline.report_all(self.root, "exp").read_text(encoding="utf-8")
        self.assertIn("Session coverage: 0 of 3 calls found", text)
        self.assertIn("unlinked 3", text)
        self.assertNotIn("Session coverage: not applicable", text)

    def test_one_run_without_link_data_enlarges_the_denominator(self):
        """Integration: if the session_link of one call is missing, the coverage is 2 of 3 with a gap in the report."""
        spec = self.link_spec(lookup={f"s-{n:03d}": 0 for n in range(1, 20)})
        self.run_exp(session_link=spec)
        edit_json(self.exp / "runs" / "demo-02__l4_diff_only__r1.json", lambda d: d.pop("session_link"))
        cov = self.score()["experiment"]["session_coverage"]
        self.assertEqual((cov["expected"], cov["linked"], cov["unlinked"]), (3, 2, 1))
        self.assertIn(
            "Session coverage: 2 of 3 calls found",
            pipeline.report_all(self.root, "exp").read_text(encoding="utf-8"),
        )


class ReplaySessionLinkTests(TempProject):
    def test_replay_runs_expect_no_session(self):
        """Integration: with the replay reviewer no subprocess is started; coverage 'not applicable', run skipped."""
        spec = link_spec_for(self.root)
        exp_dir = prepare(self.root, "lnk", ["l4_diff_only"])
        pipeline.run_all(self.root, arms=["l4_diff_only"], references=REFS, experiment="lnk2", session_link=spec)
        self.assertEqual(link_log_of(self.root), [])
        scores = pipeline.score_all(self.root, "lnk", references=REFS)
        self.assertEqual(
            scores["experiment"]["session_coverage"],
            {"expected": 0, "linked": 0, "missing": 0, "ambiguous": 0, "skipped": 0, "unlinked": 0},
        )
        self.assertIn(
            "Session coverage: not applicable (no calls with a start record)",
            pipeline.report_all(self.root, "lnk").read_text(encoding="utf-8"),
        )
        link = read_json(exp_dir / "runs" / "demo-02__l4_diff_only__r1.json")["session_link"]
        self.assertEqual((link["status"], link["calls"][0]["expected"]), ("skipped", False))


class LedgerRowTests(ClaudeProject):
    def test_rows_carry_provider_session_model_repetition_and_pair(self):
        """Integration (required case 8): run and effort rows carry provider, session_ref, model, repetition, pair_id,
        recipe, price and cost (derived)."""
        self.run_exp(repetitions=2)
        rows = ledger_rows(self.root, "exp")
        for row in (r for r in rows if r["record_type"] == "run"):
            self.assertEqual(
                (row["reviewer_provider"], row["reviewer_model"], row["reviewer_effort"]), (PROVIDER, "m-1", "high")
            )
            self.assertRegex(row["session_ref"], r"^s-\d{3}$")
            self.assertRegex(row["recipe_version"], r"^[0-9a-f]{8}$")
            self.assertIn(row["repetition"], (1, 2))
            self.assertEqual(row["pair_id"], f"{row['case_id']}__r{row['repetition']}")
        for row in (r for r in rows if r["record_type"] == "effort"):
            self.assertEqual((row["provider"], row["currency"], row["cost"]), (PROVIDER, "USD", 0.01))
            self.assertEqual(row["status"]["cost"], "derived")
            self.assertEqual(row["price_version"], f"{PROVIDER} {VERSION} 2026-11-07")
            self.assertRegex(row["session_ref"], r"^s-\d{3}$")
        self.assertEqual(ledger.verify(self.root / "out" / "metrics-ledger.jsonl"), [])


class HouseE2ETests(unittest.TestCase):
    """Required case 8: two house cases, replay reviewer, two repetitions, up to the report."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name) / "project"
        for name in ("house-01", "house-02"):
            shutil.copytree(HOUSE / name, cls.root / "cases" / name, ignore=shutil.ignore_patterns("manifest.json"))
        cls.refs = Path(cls._tmp.name) / "refs"
        cls.refs.mkdir()
        (cls.root / "replay").mkdir()

        def defect(n):
            return {
                "defect_id": f"D{n}",
                "cause": f"cause {n}",
                "location": "contracts.py:1",
                "impact": "impact",
                "severity": "high",
                "critical": False,
                "evidence": "p1a-r1.md:10",
                "confirmed_by": "abc1234",
            }

        for name, n in (("house-01", 2), ("house-02", 1)):
            write_text(
                cls.refs / f"{name}.json",
                json.dumps(
                    {
                        "reference_version": "1",
                        "case_status": "confirmed",
                        "defects": [defect(i) for i in range(1, n + 1)],
                    }
                ),
            )
        write_text(
            cls.root / "review-metrics.json",
            json.dumps(
                {
                    "case_dir": "cases",
                    "ledger_path": "out/metrics-ledger.jsonl",
                    "out_dir": "out",
                    "reviewer": {"kind": "replay", "replay_dir": "replay"},
                    "arms": ["house_diff_only", "house_context"],
                }
            ),
        )
        found = (
            "MUSS | contracts.py:12 | input-validation | a bool passes as a number\n"
            "SOLL | contracts.py:40 | - | naming\n"
        )
        for name in ("house-01", "house-02"):
            write_text(cls.root / "replay" / f"{name}__house_diff_only.txt", found)
            write_text(cls.root / "replay" / f"{name}__house_context.txt", "NONE\n")
        cls.plan = pipeline.run_all(cls.root, references=cls.refs, experiment="house", repetitions=2)
        exp_dir = cls.root / "out" / "house"
        assignments = []
        for case, defect_id in (("house-01", "D1"), ("house-02", "D1")):
            for rep in (1, 2):
                base = f"{case}__house_diff_only__r{rep}__general__t1"
                assignments += [
                    {
                        "finding_id": f"{base}-f001",
                        "defect_id": defect_id,
                        "assessment": "confirmed",
                        "duplicate_of": None,
                        "decided_by": "t",
                        "reason": "r",
                    },
                    {
                        "finding_id": f"{base}-f002",
                        "defect_id": None,
                        "assessment": "rejected",
                        "duplicate_of": None,
                        "decided_by": "t",
                        "reason": "r",
                    },
                ]
        write_text(exp_dir / "assignments.json", json.dumps(assignments))
        cls.scores = pipeline.score_all(cls.root, "house", references=cls.refs)
        cls.text = pipeline.report_all(cls.root, "house").read_text(encoding="utf-8")
        cls.rows = ledger_rows(cls.root, "house")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_required_case_8_report_has_everything(self):
        """E2E (required case 8): the report carries both counting modes, spread line, probe line, limit of the
        statement, coverage and completeness."""
        for needle in (
            "| course |",
            "| contract |",
            "Spread over 2 repetitions",
            "Probes: not applicable",
            "Limit of the statement: 2 repetitions over 2 cases",
            "## Coverage by field",
            "Completeness: yes",
            "Session coverage: not applicable (no calls with a start record)",
        ):
            self.assertIn(needle, self.text)
        self.assertEqual(len(self.plan["jobs"]), 8)

    def test_required_case_8_run_rows_carry_the_new_fields(self):
        """E2E (required case 8): ledger rows carry provider, session_ref, reviewer_model, repetition, pair_id."""
        runs = [r for r in self.rows if r["record_type"] == "run"]
        self.assertEqual(len(runs), 8)
        for row in runs:
            for field in ("reviewer_provider", "session_ref", "reviewer_model", "repetition", "pair_id"):
                self.assertIn(field, row)
            self.assertEqual(row["reviewer_provider"], "replay")
            self.assertEqual(row["status"]["session_ref"], "not_observed")
            self.assertEqual(row["pair_id"], f"{row['case_id']}__r{row['repetition']}")
        self.assertEqual({r["repetition"] for r in runs}, {1, 2})
        for row in (r for r in self.rows if r["record_type"] == "effort"):
            self.assertEqual(row["provider"], "replay")
            self.assertIn("session_ref", row)

    def test_required_case_8_case_record_carries_the_meta_fields(self):
        """E2E (required case 8): the case record carries the meta fields of the house case."""
        case = next(r for r in self.rows if r["record_type"] == "case" and r["case_id"] == "house-01")
        meta = read_json(HOUSE / "house-01" / "case.json")["meta"]
        for field in c.CASE_META_FORM:
            self.assertEqual(case[field], meta[field], field)
        self.assertEqual(
            (case["case_class"], case["project"], case["repo"], case["split"]),
            ("development", "houserepo", "00_HouseRepo", "house-p1"),
        )
        self.assertEqual(case["task"], read_json(HOUSE / "house-01" / "case.json")["task"])
        self.assertEqual(case["area"], "contracts")

    def test_scores_carry_the_blocks(self):
        """E2E: two blocks per arm; the diff arm finds 2 of 3 expected defects per block, the context arm nothing."""
        by_arm = {a["variant"]: a for a in self.scores["arms"]}
        block = by_arm["house_diff_only"]["spread"]["blocks"][0]["course"]
        self.assertEqual((block["hits"], block["findings_total"], block["expected"]), (2, 4, 3))
        self.assertEqual(by_arm["house_context"]["spread"]["blocks"][1]["course"]["hits"], 0)
        self.assertTrue(self.scores["experiment"]["complete"])


class CompareTests(ClaudeProject):
    """Required case 9: ``report --compare`` of two evaluation packages (rescued from the end-to-end tests of the direct
    Codex reviewer, package D): two experiments of the scripted reviewer, house arm."""

    FOUND = "MUSS | retry.py:7 | boundary | the loop runs attempts - 1 times\n"

    def setUp(self):
        super().setUp()
        edit_json(self.root / "review-metrics.json", lambda d: d.update(arms=["house_diff_only"]))

    @staticmethod
    def assignment() -> dict:
        return {
            "finding_id": "demo-02__house_diff_only__r1__general__t1-f001",
            "defect_id": "D1",
            "assessment": "confirmed",
            "duplicate_of": None,
            "decided_by": "maintainer",
            "reason": "matches D1",
        }

    def evaluated(self):
        """Two experiments, each evaluated as package ``e1`` (house runs are stamped parser 1.1); the assignment
        file."""
        found = self.FOUND
        for experiment in ("exp", "exp2"):
            self.run_exp(
                lambda rin, role, run_dir, n: (
                    None
                    if rin["case_id"].startswith("probe-")
                    else {"text": found if rin["case_id"] == "demo-02" else "NONE\n"}
                ),
                experiment=experiment,
            )
        asg = self.root.parent / "asg.json"
        asg.write_text(json.dumps([self.assignment()]), encoding="utf-8")
        for experiment in ("exp", "exp2"):
            scoring.evaluate(self.root, experiment, self.refs, asg, "e1", "1.1")
        return asg

    def compare(self, *specs):
        return stdout_of("report", "--project", str(self.root), "--compare", *specs)

    def test_two_packages_give_the_table_reviewer_by_arm(self):
        """E2E (required case 9): two evaluation packages deliver the table reviewer times arm with both packages."""
        self.evaluated()
        code, out, err = self.compare("exp/e1", "exp2/e1")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.count(f"{PROVIDER} / {NORM['model']} / {NORM['effort']}"), 2)
        self.assertIn("| house_diff_only | exp/e1 |", out)
        self.assertIn("| house_diff_only | exp2/e1 |", out)

    def test_the_provisional_mark_of_the_report_applies_to_every_package(self):
        """E2E: if more than one tenth of the findings of a package is unclear, the provisional line of this package
        stands above the table; otherwise none."""
        self.evaluated()
        unclear = self.root.parent / "unclear.json"
        unclear.write_text(
            json.dumps([self.assignment() | {"defect_id": None, "assessment": "unclear"}]), encoding="utf-8"
        )
        scoring.evaluate(self.root, "exp2", self.refs, unclear, "u1", "1.1")
        code, out, err = self.compare("exp/e1", "exp2/e1")
        self.assertNotIn("Provisional", out)
        code, out, err = self.compare("exp/e1", "exp2/u1")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("| Reviewer |", out)
        head = out.split("| Reviewer |")[0]
        self.assertIn("exp2/u1: Provisional: 1 of 1 findings", head)
        self.assertNotIn("exp/e1: Provisional", head)

    def test_it_stops_for_another_reference_parser_or_a_missing_id(self):
        """E2E (required case 9): a different reference hash, a different parser version and a missing package id stop
        with the reason."""
        asg = self.evaluated()
        other = self.root.parent / "refs2"
        shutil.copytree(self.refs, other)
        data = read_json(other / "demo-02.json")
        data["defects"][0]["impact"] += " (reworded)"
        (other / "demo-02.json").write_text(json.dumps(data), encoding="utf-8")
        scoring.evaluate(self.root, "exp2", other, asg, "e2", "1.1")
        scoring.evaluate(self.root, "exp2", self.refs, asg, "e3", "1.1")
        # a house run cannot be evaluated under parser 1.0 any more (B7), so the package file itself carries the other
        # version
        e3 = self.root / "out" / "exp2" / "evaluations" / "e3.json"
        e3.write_text(json.dumps(read_json(e3) | {"parser": "1.0"}), encoding="utf-8")
        for specs, word in (
            (("exp/e1", "exp2/e2"), "reference_hash"),
            (("exp/e1", "exp2/e3"), "parser"),
            (("exp", "exp2/e1"), "both ids"),
            (("exp/e1", "exp2/none"), "no evaluation package"),
        ):
            with self.subTest(specs=specs):
                code, out, err = self.compare(*specs)
                self.assertEqual((code, out), (1, ""))
                self.assertIn(word, err)


if __name__ == "__main__":
    unittest.main()
