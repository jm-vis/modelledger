"""Tests for modelledger.scoring: what counts for quality, run state, sums (P2c)."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modelledger import casebuild, ledger, pipeline, scoring
from modelledger.tests.fixtures import add_line_break_row
from modelledger.tests.scripted_reviewer import make_result
from modelledger.tests.test_integration import DEMO, REFS, demo_tree, prepare, write_text
from modelledger.tests.test_main import run_cli

RIN = {"case_id": "x", "arm": "x", "title": "t", "diff": "d", "instructions": "i"}
JOB = {"run_id": "r", "applicable": True, "roles": [], "reason": None}


def call(status="completed", findings=1, call_id="r__general__t1", reason=None, replay=False, **record):
    """A stored call whose review result has a complete start record changed by ``record`` (or none)."""
    result = make_result(RIN, record=record) if not replay else make_result(RIN, start_record=None)
    return {
        "call_id": call_id,
        "status": status,
        "abort_reason": reason,
        "review_result": result,
        "findings": [{"finding_id": f"{call_id}-f{n}"} for n in range(findings)],
    }


class RunStateTests(unittest.TestCase):
    def test_run_state_cases(self):
        """Unit: precedence invalid > aborted > failed > completed, a missing planned call is aborted."""
        g, s, p, x = "r__general", "r__security", "r__pattern", "r__x"
        cases = [
            ({g: "completed"}, [g], ("completed", False)),
            ({s: "completed", p: "completed"}, [s, p], ("completed", False)),
            ({s: "completed"}, [s, p], ("aborted", True)),
            ({}, [g], ("aborted", True)),
            ({s: "completed", p: "failed"}, [s, p], ("failed", False)),
            ({s: "failed", p: "aborted"}, [s, p], ("aborted", False)),
            ({s: "completed", p: "invalid", x: "failed"}, [s, p, x], ("invalid", False)),
            ({s: "invalid"}, [s, p], ("invalid", True)),
            ({s: "completed", x: "completed"}, [s, p], ("aborted", True)),
        ]
        for statuses, planned, expected in cases:
            with self.subTest(statuses=statuses, planned=planned):
                self.assertEqual(scoring.run_state(statuses, planned), expected)


class AtomicWriteTests(unittest.TestCase):
    def test_a_write_that_stops_before_the_replace_leaves_the_target_as_it_was(self):
        """Unit: `write_json_atomic` writes to a side file and replaces only then; if it ends before the replacement,
        the target file stays complete in the old state, otherwise it carries the new one."""
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "runs" / "r.json"
            scoring.write_json_atomic(target, {"a": 1})
            with (
                mock.patch.object(scoring.os, "replace", side_effect=OSError("process ended")),
                self.assertRaises(OSError),
            ):
                scoring.write_json_atomic(target, {"a": 2, "text": "x" * 10000})
            self.assertEqual(scoring.read_json(target), {"a": 1})
            scoring.write_json_atomic(target, {"a": 3})
            self.assertEqual(scoring.read_json(target), {"a": 3})

    def test_a_link_under_the_temporary_name_is_never_followed(self):
        """Unit: if a file or a (hard) link to foreign data already lies under the temporary name, it is never opened or
        shortened: the side file is created exclusively (FileExistsError), the target of the link stays
        byte-identical."""
        with tempfile.TemporaryDirectory() as tmp:
            victim, target = Path(tmp) / "victim.txt", Path(tmp) / "r.json"
            victim.write_bytes(b"foreign data, keep me")
            planted = [Path(tmp) / "r.json.planted.tmp", Path(tmp) / f"r.json.{os.getpid()}.tmp"]
            for name in planted:  # the fixed name of the earlier writer as well
                os.link(victim, name)
            with (
                mock.patch.object(scoring, "_tmp_name", lambda path: planted[0], create=True),
                self.assertRaises(FileExistsError),
            ):
                scoring.write_json_atomic(target, {"a": 1})
            self.assertEqual((victim.read_bytes(), target.exists()), (b"foreign data, keep me", False))


class UsableTests(unittest.TestCase):
    def test_which_calls_count_for_quality(self):
        """Unit: completed counts; invalid never; failed only with complete evidence and without a violation; replay
        needs no evidence."""
        self.assertTrue(scoring.usable(call()))
        self.assertFalse(scoring.usable(call("invalid", reason="isolation:tool_use block")))
        self.assertTrue(scoring.usable(call("failed", reason="exit code 1")))
        self.assertFalse(scoring.usable(call("failed", evidence_gaps=["session file"])))
        self.assertFalse(scoring.usable(call("failed", tool_use_blocks=1)))
        self.assertTrue(scoring.usable(call("failed", replay=True)))
        # B1: the adapter's own word about missing evidence is binding
        self.assertFalse(scoring.usable(call("failed", reason="no isolation evidence: prompt snapshot")))
        self.assertFalse(scoring.usable(call("failed", reason="exit code 1", evidence_gaps=["prompt snapshot"])))

    def test_counted_findings(self):
        """Unit: the findings of usable calls are counted; an invalid run delivers none."""
        good, bad = call(findings=2), call("failed", findings=3, call_id="r__x__t1", evidence_gaps=["session file"])
        self.assertEqual(len(scoring.counted("completed", [good])), 2)
        self.assertEqual(len(scoring.counted("failed", [good, bad])), 2)
        self.assertEqual(scoring.counted("failed", [bad]), [])
        self.assertEqual(scoring.counted("invalid", [good]), [])


class JobStateTests(unittest.TestCase):
    def test_four_combinations(self):
        """Unit (required case 6): violation, missing evidence, partial result with evidence; only the partial result is
        partial."""
        violation = call("invalid", findings=2, reason="isolation:tool_use block", tool_use_blocks=1)
        no_proof = call("failed", findings=2, reason="timeout after 300s", evidence_gaps=["session file"])
        proof = call("failed", findings=2, reason="exit code 1")
        self.assertEqual(scoring.job_state(JOB, [violation]), ("invalid", "isolation:tool_use block", False))
        self.assertEqual(scoring.job_state(JOB, [no_proof]), ("failed", "timeout after 300s", False))
        self.assertEqual(scoring.job_state(JOB, [proof]), ("failed", "exit code 1", True))
        self.assertEqual(scoring.job_state(JOB, [call(findings=2)]), ("completed", None, False))

    def test_missing_call_and_not_applicable(self):
        """Unit: a missing call is aborted (missing call), an entry that is not applicable is invalid."""
        job = {**JOB, "roles": ["security", "pattern"]}
        only = call(call_id="r__security__t1")
        self.assertEqual(scoring.job_state(job, [only]), ("aborted", "missing call", True))
        idle = {**JOB, "applicable": False, "reason": "arm needs a task"}
        self.assertEqual(scoring.job_state(idle, []), ("invalid", "arm needs a task", False))

    def test_call_ids_carry_the_attempt(self):
        """Unit: call_id ends with __t<n>; an entry that is not applicable plans no call."""
        self.assertEqual(scoring.call_ids(JOB), {"r__general__t1": None})
        self.assertEqual(scoring.call_ids({**JOB, "roles": ["a"]}, 2), {"r__a__t2": "a"})
        self.assertEqual(scoring.call_ids({**JOB, "applicable": False}), {})


def attempt(*calls, link=None):
    return {"calls": list(calls), "session_link": link}


class SessionCoverageTests(unittest.TestCase):
    def test_expected_comes_from_the_calls_not_from_the_links(self):
        """Unit: every Claude call is expected; missing link data count as unlinked in the denominator."""
        linked = {"calls": [{"call_id": "a", "status": "linked"}, {"call_id": "b", "status": "missing"}]}
        results = {
            "r1": {
                "attempts": [
                    attempt(
                        call(call_id="a"),
                        call(call_id="b"),
                        call(call_id="c"),
                        call(replay=True, call_id="d"),
                        link=linked,
                    )
                ]
            },
            "r2": {"attempts": [attempt(call(call_id="e")), attempt(call(call_id="f"), link=None)]},
        }
        self.assertEqual(
            scoring.session_coverage(results),
            {"expected": 5, "linked": 1, "missing": 1, "ambiguous": 0, "skipped": 0, "unlinked": 3},
        )

    def test_no_claude_call_means_nothing_expected(self):
        """Unit: without a Claude call nothing is expected (only then 'not applicable')."""
        results = {"r": {"attempts": [attempt(call(replay=True))]}}
        self.assertEqual(scoring.session_coverage(results)["expected"], 0)


class SumsTests(unittest.TestCase):
    def test_effort_sum_leaves_unobserved_fields_none(self):
        """Unit: sums over calls; a field that none has observed stays None."""
        out = scoring.effort_sum([call(), call(call_id="r__b__t1")])
        self.assertEqual((out["calls"], out["input_tokens"], out["cost"]), (2, 200, 0.02))
        self.assertIsNone(out["reasoning_tokens"])
        self.assertEqual(scoring.effort_sum([])["cost"], None)

    def test_start_context_sizes(self):
        """Unit: range and number of measured and not measured calls; without Claude calls None."""
        results = {
            "r": {
                "attempts": [
                    {
                        "calls": [
                            call(start_context_chars=100),
                            call(start_context_chars=140),
                            call(start_context_chars=None),
                            call(replay=True),
                        ]
                    }
                ]
            }
        }
        jobs = [{"run_id": "r"}]
        self.assertEqual(
            scoring.start_context(results, jobs),
            {"chars_min": 100, "chars_max": 140, "calls_measured": 2, "calls_unmeasured": 1},
        )
        self.assertIsNone(scoring.start_context({"r": {"attempts": [{"calls": [call(replay=True)]}]}}, jobs))


F1 = "demo-02__l4_diff_only__r1__general__t1-f001"
F2 = "demo-02__l4_diff_only__r1__general__t1-f002"
RUN = "demo-02__l4_diff_only__r1"


def decision(finding, kind, defect_id=None, duplicate_of=None):
    return {
        "finding_id": finding,
        "defect_id": defect_id,
        "assessment": kind,
        "duplicate_of": duplicate_of,
        "decided_by": "test",
        "reason": f"{kind} by hand",
    }


def reference_hash(folder):
    digest = hashlib.sha256()
    for path in sorted(Path(folder).glob("*.json")):
        digest.update(path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def defect(defect_id, cause):
    return {
        "defect_id": defect_id,
        "cause": cause,
        "location": "retry.py:13",
        "impact": "TypeError",
        "severity": "high",
        "critical": False,
        "evidence": "run e0 finding 2",
        "confirmed_by": "abc1234",
    }


class EvaluationTests(unittest.TestCase):
    """The demo experiment re-evaluated against reference 2: an unclear finding becomes a hit, a clean case gets a
    denominator."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = demo_tree(self.tmp / "project")
        base = [decision(F1, "confirmed", "D1"), decision(F2, "unclear")]
        self.exp = prepare(self.root, "e0", arms=["l4_diff_only"], assignments=base)
        pipeline.score_all(self.root, "e0", REFS)
        pipeline.report_all(self.root, "e0")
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

    def evaluate(self, eval_id="e1", *extra, assignments=None, references=None):
        return run_cli(
            "score",
            "--project",
            str(self.root),
            "--experiment",
            "e0",
            "--references",
            str(references or self.refs2),
            "--assignments",
            str(assignments or self.a2),
            "--reevaluate",
            "--eval",
            eval_id,
            *extra,
        )

    def scores(self, name):
        return json.loads((self.exp / name).read_text(encoding="utf-8"))

    def case(self, scores, case_id):
        return next(k for k in scores["arms"][0]["cases"] if k["case_id"] == case_id)

    def test_package_with_hashes_and_new_counts(self):
        """Integration (required case 5): package e1.json with reference hash, assignment hash, rule, parser and
        selection of runs; unclear becomes a hit, the clean case gets the denominator; scores.json and report.md of the
        experiment unchanged."""
        before = {n: (self.exp / n).read_bytes() for n in ("scores.json", "report.md")}
        code, _, err = self.evaluate()
        self.assertEqual((code, err), (0, ""))
        folder = self.exp / "evaluations"
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["e1.json", "e1.report.md", "e1.scores.json"])
        package = self.scores("evaluations/e1.json")
        self.assertEqual(package["experiment_id"], "e0")
        self.assertEqual(
            (package["evaluation_id"], package["reference_version"], package["assignment_rule"], package["parser"]),
            ("e1", "2", "v3", "1.0"),
        )
        self.assertEqual(Path(package["reference_dir"]), self.refs2.resolve())
        self.assertEqual(package["reference_hash"], reference_hash(self.refs2))
        self.assertEqual(Path(package["assignments_file"]), self.a2.resolve())
        self.assertEqual(package["assignments_hash"], hashlib.sha256(self.a2.read_bytes()).hexdigest())
        plan = json.loads((self.exp / "plan.json").read_text(encoding="utf-8"))
        self.assertEqual({r["run_id"] for r in package["runs"]}, {j["run_id"] for j in plan["jobs"]})
        chosen = {r["run_id"]: r["file"] for r in package["runs"]}
        self.assertEqual(chosen[RUN], f"runs/{RUN}.json")
        old, new = self.scores("scores.json"), self.scores("evaluations/e1.scores.json")
        contract = lambda scores: {k: self.case(scores, "demo-02")["contract"][k] for k in ("tp", "unclear")}  # noqa: E731
        expected = lambda scores: self.case(scores, "demo-01")["course"]["expected"]  # noqa: E731
        self.assertEqual((contract(old), contract(new)), ({"tp": 1, "unclear": 1}, {"tp": 2, "unclear": 0}))
        self.assertEqual((expected(old), expected(new)), (0, 1))
        self.assertEqual(self.case(new, "demo-02")["reference_version"], "2")
        label = f"e0, evaluation e1: reference 2, assignments {package['assignments_hash'][:8]}, parser 1.0"
        self.assertIn(label, (folder / "e1.report.md").read_text(encoding="utf-8"))
        self.assertEqual(new["evaluation"]["label"], label)
        self.assertEqual({n: (self.exp / n).read_bytes() for n in before}, before)

    def test_a_ledger_row_with_unicode_line_breaks_stops_no_read_path(self):
        """Integration (required case 2): a record with U+0085, U+2028, U+2029 in the ledger (verify passes): score,
        report and score --reevaluate run through."""
        ledger_file = self.root / "out" / "metrics-ledger.jsonl"
        add_line_break_row(ledger_file)
        self.assertEqual(ledger.verify(ledger_file), [])
        base = ("--project", str(self.root), "--experiment", "e0")
        for args in (("score", *base, "--references", str(REFS)), ("report", *base)):
            with self.subTest(args=args[0]):
                code, _, err = run_cli(*args)
                self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.evaluate("eb", assignments=self.a2)[0], 0)

    def test_refusals_write_nothing(self):
        """Integration (required case 5): existing id, without --reevaluate, assignment without one finding, unusable
        id: it stops, nothing new."""
        self.assertEqual(self.evaluate()[0], 0)
        package = (self.exp / "evaluations" / "e1.json").read_bytes()
        code, _, err = self.evaluate()
        self.assertEqual(code, 1)
        self.assertIn("exists", err)
        self.assertEqual((self.exp / "evaluations" / "e1.json").read_bytes(), package)
        code, _, err = run_cli(
            "score", "--project", str(self.root), "--experiment", "e0", "--references", str(self.refs2)
        )
        self.assertEqual(code, 1)
        self.assertIn("changed from", err)
        short = self.tmp / "short.json"
        write_text(short, json.dumps([decision(F1, "confirmed", "D1")]))
        for name, eval_id, kwargs in (("missing finding", "e2", {"assignments": short}), ("unusable id", "../x", {})):
            with self.subTest(name):
                code, _, err = self.evaluate(eval_id, **kwargs)
                self.assertEqual(code, 1)
                self.assertTrue(err)
        self.assertEqual(
            sorted(p.name for p in (self.exp / "evaluations").iterdir()), ["e1.json", "e1.report.md", "e1.scores.json"]
        )

    def test_options_belong_together(self):
        """Functional: --eval, --assignments and --parser without --reevaluate, --reevaluate without
        --eval/--assignments: error (exit 1); parser 1.2: faulty call (exit 2)."""
        base = ("score", "--project", str(self.root), "--experiment", "e0")
        for args in (
            ("--eval", "e1"),
            ("--assignments", str(self.a2)),
            ("--parser", "1.1"),
            ("--reevaluate", "--assignments", str(self.a2)),
            ("--reevaluate", "--eval", "e1"),
        ):
            with self.subTest(args=args):
                self.assertEqual(run_cli(*base, *args)[0], 1)
        code = run_cli(*base, "--reevaluate", "--eval", "e1", "--assignments", str(self.a2), "--parser", "1.2")[0]
        self.assertEqual(code, 2)
        self.assertFalse((self.exp / "evaluations").exists())

    def test_parser_11_takes_the_reread_run_file(self):
        """Integration: parser 1.1 selects the .p11 version per run, otherwise the last attempt; parser 1.0 ignores it;
        the selection stands in the package."""
        data = json.loads((self.exp / "runs" / f"{RUN}.json").read_text(encoding="utf-8"))
        for call in data["calls"]:
            call["findings"] = [f for f in call["findings"] if f["finding_id"] != F2]
        write_text(self.exp / "runs" / f"{RUN}.p11.json", json.dumps(data))
        only_first = self.tmp / "first.json"
        write_text(only_first, json.dumps([decision(F1, "confirmed", "D1")]))
        self.assertEqual(self.evaluate("e10")[0], 0)
        chosen = {r["run_id"]: r["file"] for r in self.scores("evaluations/e10.json")["runs"]}
        self.assertEqual(chosen[RUN], f"runs/{RUN}.json")
        code, _, err = self.evaluate("e11", "--parser", "1.1")
        self.assertEqual(code, 1)
        self.assertIn(F2, err)
        self.assertEqual(self.evaluate("e12", "--parser", "1.1", assignments=only_first)[0], 0)
        package = self.scores("evaluations/e12.json")
        chosen = {r["run_id"]: r["file"] for r in package["runs"]}
        self.assertEqual((package["parser"], chosen[RUN]), ("1.1", f"runs/{RUN}.p11.json"))
        self.assertIn("parser 1.1", (self.exp / "evaluations" / "e12.report.md").read_text(encoding="utf-8"))
        self.assertTrue(all(f == f"runs/{r}.json" or f is None for r, f in chosen.items() if r != RUN))


class ResultCheckTests(unittest.TestCase):
    """Required case 6: a malformed run file or retries.json is a ValueError naming the file, before anything is counted
    (scores.json is not written)."""

    NAME = f"{RUN}.json"
    CALL = f"{RUN}__general__t1"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = demo_tree(self.tmp / "project")
        self.exp = prepare(self.root, "e", ["l4_diff_only"])
        self.path = self.exp / "runs" / self.NAME

    def change(self, mutate, path=None):
        path = path or self.path
        data = json.loads(path.read_text(encoding="utf-8"))
        result = mutate(data)
        write_text(path, json.dumps(result if isinstance(result, list) else data))  # a list result is the new root

    def assert_refused(self, name):
        with self.assertRaises(ValueError) as caught:
            pipeline.score_all(self.root, "e", references=REFS)
        self.assertIn(name, str(caught.exception))
        self.assertFalse((self.exp / "scores.json").exists())  # nothing counted

    def first(self, data):
        return data["calls"][0]["findings"]

    def test_a_malformed_run_file_is_refused_with_its_name(self):
        """Functional (required case 6): root list, findings null, finding as a list, finding without an id, foreign
        call_id prefix, prefix without the separator -f, foreign run_id, duplicate id: ValueError each, with the file
        name, before any counting."""
        cases = {
            "root list": lambda d: [],
            "findings null": lambda d: d["calls"][0].update(findings=None),
            "finding as list": lambda d: self.first(d).__setitem__(0, ["x"]),
            "no finding_id": lambda d: self.first(d)[0].pop("finding_id"),
            "finding_id not text": lambda d: self.first(d)[0].update(finding_id=["a"]),
            "foreign call prefix": lambda d: self.first(d)[0].update(finding_id="other__general__t1-f001"),
            "prefix without -f": lambda d: self.first(d)[0].update(finding_id=self.CALL + "-x001"),
            "foreign run_id": lambda d: self.first(d)[0].update(run_id="other"),
            "twice in the file": lambda d: self.first(d).append(dict(self.first(d)[0])),
        }
        original = self.path.read_text(encoding="utf-8")
        for name, mutate in cases.items():
            with self.subTest(name):
                self.path.write_text(original, encoding="utf-8", newline="\n")
                self.change(mutate)
                self.assert_refused(self.NAME)

    def test_a_finding_copied_into_another_run_file_is_refused(self):
        """Functional (required case 6): the same finding object in the run file of a second run: ValueError with the
        name of that file before any counting."""
        other = self.exp / "runs" / "demo-03__l4_diff_only__r1.json"
        finding = json.loads(self.path.read_text(encoding="utf-8"))["calls"][0]["findings"][0]
        self.change(lambda d: d["calls"][0]["findings"].append(finding), other)
        self.assert_refused(other.name)

    def test_the_same_finding_id_in_the_chosen_files_of_two_runs_is_refused(self):
        """Unit (required case 6): the check of ids across the runs also applies where both prefixes fit (runs `r` and
        `r__general__t1-fz`): ValueError with both files; first attempt and version of the same run stay exempt."""
        exp = self.tmp / "synthetic"
        runs = {"r": "r__general__t1", "r__general__t1-fz": "r__general__t1-fz__general__t1"}
        fid = "r__general__t1-fz__general__t1-f001"
        jobs = []
        for run_id, call_id in runs.items():
            jobs.append(
                {
                    "run_id": run_id,
                    "case_id": "c",
                    "arm": "a",
                    "repetition": 1,
                    "pair_id": "p",
                    "roles": [],
                    "applicable": True,
                    "reason": None,
                }
            )
            scoring.write_json(
                exp / "runs" / f"{run_id}.json",
                {
                    "experiment_id": "x",
                    "run_id": run_id,
                    "case_id": "c",
                    "arm": "a",
                    "repetition": 1,
                    "pair_id": "p",
                    "attempt": 1,
                    "calls": [
                        {
                            "role": None,
                            "call_id": call_id,
                            "reviewer_input": {"case_id": "c", "arm": "a"},
                            "status": "completed",
                            "abort_reason": None,
                            "findings": [
                                {
                                    "finding_id": fid,
                                    "run_id": run_id,
                                    "text": "t",
                                    "severity": "low",
                                    "location": None,
                                    "defect_class": None,
                                }
                            ],
                        }
                    ],
                },
            )
        plan = {"experiment_id": "x", "jobs": jobs}
        with self.assertRaises(ValueError) as caught:
            scoring.load_results(exp, plan)
        self.assertIn(fid, str(caught.exception))
        self.assertIn("runs/r.json", str(caught.exception))

    def test_a_bad_retries_file_is_refused_with_its_name(self):
        """Functional (required case 6): retries.json with an entry as a list and with run_id as a list: ValueError
        each, with the file name (no TypeError from the set lookup)."""
        for name, runs in (
            ("entry as list", [[RUN]]),
            ("run_id as list", [{"run_id": [RUN]}]),
            ("run_id object", [{"run_id": {}}]),
        ):
            with self.subTest(name):
                write_text(self.exp / "retries.json", json.dumps({"runs": runs}))
                self.assert_refused("retries.json")

    def test_compatibility_valid_files_still_load(self):
        """Functional (required case 6, compatibility): the unchanged demo experiment is scored; a finding with the
        suffix __p11 stays allowed."""
        self.assertEqual(len(pipeline.score_all(self.root, "e", references=REFS)["arms"]), 1)
        self.change(lambda d: self.first(d)[0].update(finding_id=self.first(d)[0]["finding_id"] + "__p11"))
        results = scoring.load_results(self.exp, json.loads((self.exp / "plan.json").read_text(encoding="utf-8")))
        self.assertEqual(results[RUN]["status"], "completed")


class ParserBindingTests(unittest.TestCase):
    """B7: the parser version is bound to every new run file; an evaluation never relabels it."""

    def test_a_house_run_is_stamped_1_1_and_cannot_be_evaluated_as_1_0(self):
        """Integration: a new house run file carries parser_version 1.1; an evaluation under parser 1.0 with a finding
        without a place is rejected with the reason, under 1.1 it is written; course runs keep 1.0."""
        with tempfile.TemporaryDirectory() as tmp:
            root = demo_tree(Path(tmp) / "project")
            settings = json.loads((root / "review-metrics.json").read_text(encoding="utf-8"))
            settings["arms"] = ["house_diff_only", "l4_diff_only"]
            write_text(root / "review-metrics.json", json.dumps(settings))
            write_text(root / "replay" / "demo-02__house_diff_only.txt", "MUSS | - | boundary | loop is one short\n")
            for name in ("demo-01", "demo-03"):
                write_text(root / "replay" / f"{name}__house_diff_only.txt", "NONE\n")
            pipeline.run_all(root, references=REFS, experiment="exp")
            runs = root / "out" / "exp" / "runs"
            stamps = {
                p.stem: json.loads(p.read_text(encoding="utf-8")).get("parser_version") for p in runs.glob("*.json")
            }
            self.assertEqual({v for k, v in stamps.items() if "house" in k}, {"1.1"})
            self.assertEqual({v for k, v in stamps.items() if "house" not in k}, {"1.0"})
            found = "demo-02__house_diff_only__r1__general__t1-f001"
            course = json.loads((DEMO / "assignments.json").read_text(encoding="utf-8"))
            asg = root / "asg.json"
            asg.write_text(
                json.dumps(
                    [a for a in course if "__l4_diff_only__" in a["finding_id"]]
                    + [
                        {
                            "finding_id": found,
                            "defect_id": "D1",
                            "assessment": "confirmed",
                            "duplicate_of": None,
                            "decided_by": "maintainer",
                            "reason": "matches D1",
                        }
                    ]
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError) as caught:
                scoring.evaluate(root, "exp", REFS, asg, "p10", "1.0")
            self.assertIn("parser 1.1", str(caught.exception))
            self.assertFalse((root / "out" / "exp" / "evaluations").exists())
            self.assertEqual(scoring.evaluate(root, "exp", REFS, asg, "p11", "1.1")["parser"], "1.1")


class ReplacementReadTests(unittest.TestCase):
    """Required case 7: the read paths show the latest row of a finding (addendum 1.2, no. 4); only anchored on the
    experiment's lines."""

    @staticmethod
    def row(fid="f1", assessment=None, **changes):
        base = {
            "record_type": "finding",
            "finding_id": fid,
            "run_id": "r1",
            "raw_ref": "runs/r1.json",
            "cause": "t",
            "location": "a.py:1",
            "severity": "high",
            "defect_class": None,
            "assessment": assessment,
            "line_hash": f"{fid}-{assessment}",
        }
        return base | changes

    def test_the_latest_row_of_a_finding_wins_in_ledger_order(self):
        """Unit: of two rows with the same finding_id the later one applies; current_rows leaves out the replaced one
        and keeps other kinds of rows."""
        rows = [self.row(), {"record_type": "run", "line_hash": "x"}, self.row(assessment="confirmed"), self.row("f2")]
        latest = scoring.latest_findings(rows)
        self.assertEqual((latest["f1"]["assessment"], latest["f2"]["assessment"]), ("confirmed", None))
        kept = scoring.current_rows(rows)
        self.assertEqual([r["line_hash"] for r in kept], ["x", "f1-confirmed", "f2-None"])

    def test_a_later_row_may_not_change_an_unchangeable_field(self):
        """Unit: if a later row changes run_id, raw_ref, cause, location, severity or defect_class, that is an error."""
        for field, value in (
            ("run_id", "r2"),
            ("raw_ref", "x"),
            ("cause", "u"),
            ("location", None),
            ("severity", "low"),
            ("defect_class", "k"),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                scoring.latest_findings([self.row(), self.row(assessment="confirmed", **{field: value})])
        self.assertEqual(
            len(scoring.latest_findings([self.row(), self.row(assessment="x", severity="low")], strict=False)), 1
        )

    def test_ledger_rows_are_limited_to_the_lines_of_the_experiment(self):
        """Unit: ledger_rows delivers only rows from ledger-lines.json; the same finding_id in another experiment stays
        out."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            lines = [json.dumps(self.row(assessment=a)) for a in (None, "confirmed")]
            (tmp / "l.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
            scoring.write_json(tmp / "e1" / "ledger-lines.json", ["f1-None"])
            self.assertEqual([r["assessment"] for r in scoring.ledger_rows(tmp / "l.jsonl", tmp / "e1")], [None])


if __name__ == "__main__":
    unittest.main()
