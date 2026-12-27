"""Tests for modelledger.recheck: redo the transcript check of calls that lacked only the transcript (P2f).

The scenarios work on a copy of the frozen Claude archive (``fixtures/archive_direct/claude``, see
``test_archive_direct``): its run ``demo-02__l4_diff_only__r1`` failed for want of the transcript. ``lay_transcript``
puts the stored transcript where the guest tool keeps it (CLI 2.1.319); every other state is built from the copy. No
reviewer is started.
"""

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from modelledger import ledger, operation, pipeline, recheck, scoring
from modelledger.tests.fixtures import add_line_break_row
from modelledger.tests.test_archive_direct import ArchiveCase, read, write
from modelledger.tests.test_findings import parse_house_findings_v10
from modelledger.tests.test_integration import (
    REFS,
    assignments_for,
    demo_tree,
    edit_json,
    hash_tree,
    ledger_rows,
    read_json,
    stdout_of,
    write_text,
)

RUN = "demo-02__l4_diff_only__r1"
REASON = "no isolation evidence: transcript"


class RecheckCase(ArchiveCase):
    """A copy of the Claude archive: project ``root``, experiment ``exp``, references ``refs``, home ``home``."""

    def setUp(self):
        super().setUp()
        self.base = self.copy("claude")
        self.root, self.refs, self.home = self.base / "project", self.base / "references", self.base / "home"
        self.exp = self.root / "out" / "exp"

    def broken_run(self):
        """The archived run: failed for want of the transcript only."""
        run = self.run_file()
        self.assertEqual((run["run_status"], run["abort_reason"]), ("failed", REASON))
        return run

    @staticmethod
    def counts(**given):
        return {"checked": 0, "completed": 0, "invalid": 0, "unchanged": 0, "retried": 0} | given

    def redo(self):
        return self.recheck(self.base)

    def ledger_bytes(self):
        return (self.root / "out" / "metrics-ledger.jsonl").read_bytes()

    def scored(self, attempt=1):
        """(demo-02 case entry, arm scores) after scoring with the demo assignments."""
        write(self.exp / "assignments.json", assignments_for(["l4_diff_only"], attempt=attempt))
        arm = pipeline.score_all(self.root, "exp", references=self.refs)["arms"][0]
        return next(k for k in arm["cases"] if k["case_id"] == "demo-02"), arm

    def findings(self):
        return [r for r in ledger_rows(self.root, "exp") if r["record_type"] == "finding" and r["run_id"] == RUN]

    def run_file(self, name=RUN + ".json"):
        return read_json(self.exp / "runs" / name)

    def run_rows(self):
        return [r for r in ledger_rows(self.root, "exp") if r["record_type"] == "run" and r["run_id"] == RUN]


class RecheckTests(RecheckCase):
    def test_a_run_without_its_transcript_becomes_completed_and_counts(self):
        """E2E: the transcript is supplied later; recheck catches up on the check: completed, start context measured,
        counted in the score, plan.json unchanged."""
        self.broken_run()
        plan_before = hash_tree(self.exp)["plan.json"]
        case, _ = self.scored()
        self.assertFalse(case["quality_counted"])
        self.lay_transcript(self.base)
        self.assertEqual(self.redo(), self.counts(checked=1, completed=1))
        run = self.run_file()
        self.assertEqual((run["run_status"], run["abort_reason"], run["partial"]), ("completed", None, False))
        rec = run["calls"][0]["review_result"]["start_record"]
        self.assertEqual((rec["start_context_chars"], rec["evidence_gaps"]), (2687, []))
        self.assertTrue(rec["transcript_path"].endswith(".jsonl") and "--" in rec["transcript_path"])
        self.assertEqual(run["recheck"]["before"], [{"call_id": RUN + "__general__t1", "reason": REASON}])
        case, arm = self.scored()
        self.assertEqual((case["run_status"], case["quality_counted"], case["course"]["hits"]), ("completed", True, 1))
        self.assertEqual(len(self.findings()), 2)
        self.assertEqual(hash_tree(self.exp)["plan.json"], plan_before)

    def test_the_ledger_is_only_appended_to_and_still_verifies(self):
        """E2E: the recheck appends rows (nothing overwritten), verify-ledger passes, report runs."""
        self.broken_run()
        path = self.root / "out" / "metrics-ledger.jsonl"
        before = path.read_text(encoding="utf-8").splitlines()
        self.lay_transcript(self.base)
        self.redo()
        after = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(after[: len(before)], before)
        self.assertGreater(len(after), len(before))
        self.assertEqual(ledger.verify(path), [])
        self.scored()
        text = pipeline.report_all(self.root, "exp").read_text(encoding="utf-8")
        self.assertIn("Completeness: yes", text)
        self.assertEqual([r["run_status"] for r in self.run_rows()], ["failed", "completed"])

    def test_a_second_recheck_finds_nothing_to_do(self):
        """E2E: after the recheck there is no candidate left; nothing is changed."""
        self.broken_run()
        self.lay_transcript(self.base)
        self.redo()
        before = hash_tree(self.exp)
        self.assertEqual(self.redo(), self.counts())
        self.assertEqual(hash_tree(self.exp), before)

    def test_a_proven_breach_in_the_transcript_makes_the_run_invalid(self):
        """E2E: if the rechecked transcript shows a different system prompt, the run becomes invalid."""
        self.assertEqual(self.run_file()["abort_reason"], REASON)
        path, lines = self.base / "transcript.jsonl", []
        for line in path.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            if (entry.get("attachment") or {}).get("type") == "prompt_snapshot":
                entry["attachment"]["systemPrompt"] = ["another system prompt"]
            lines.append(json.dumps(entry))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        self.lay_transcript(self.base)
        self.assertEqual(self.redo(), self.counts(checked=1, invalid=1))
        run = self.run_file()
        self.assertEqual((run["run_status"], run["abort_reason"]), ("invalid", "isolation:system prompt differs"))

    def test_command_prints_the_counts_and_exits_zero(self):
        """Functional: the command recheck ends with exit 0 and names runs that were checked, are now completed, invalid
        and unchanged."""
        code, out, _ = stdout_of(
            "recheck", "--project", str(self.root), "--experiment", "exp-reparse", "--references", str(self.refs)
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            out.strip(), "0 runs checked, 0 now completed, 0 invalid, 0 unchanged (0 already retried, left as they are)"
        )

    def test_other_reasons_stay_untouched(self):
        """E2E: runs with another reason (exit 1) and a transcript that is still missing stay unchanged byte for byte,
        in the ledger too."""
        path = self.exp / "runs" / (RUN + ".json")
        data = read(path)
        data["abort_reason"] = data["calls"][0]["abort_reason"] = data["calls"][0]["review_result"]["abort_reason"] = (
            "exit code 1"
        )
        write(path, data)
        before, ledger_before = hash_tree(self.exp), self.ledger_bytes()
        self.assertEqual(self.redo(), self.counts())
        self.assertEqual(hash_tree(self.exp), before)
        self.assertEqual(self.ledger_bytes(), ledger_before)
        other = self.copy("claude")  # a second copy: the transcript stays missing
        folder, ledger_file = other / "project" / "out" / "exp", other / "project" / "out" / "metrics-ledger.jsonl"

        def files():  # the index is read as data: the frozen file is laid out with another indent than the writer's
            return {k: v for k, v in hash_tree(folder).items() if k != "ledger-lines.json"}, read(
                folder / "ledger-lines.json"
            )

        before, ledger_before = files(), ledger_file.read_bytes()
        self.assertEqual(self.recheck(other), self.counts(checked=1, unchanged=1))
        self.assertEqual(files(), before)
        self.assertEqual(ledger_file.read_bytes(), ledger_before)

    def assert_refused(self, text):
        """The recheck raises ValueError naming ``text`` and leaves run files and ledger as they were."""
        before, ledger_before = hash_tree(self.exp), self.ledger_bytes()
        with self.assertRaises(ValueError) as caught:
            self.redo()
        self.assertIn(text, str(caught.exception))
        self.assertEqual(hash_tree(self.exp), before)
        self.assertEqual(self.ledger_bytes(), ledger_before)

    def test_changed_settings_are_no_reason_to_refuse(self):
        """E2E: a change of effort, model or output limit in the project settings after the run is no reason to refuse:
        the binding to the plan is checked against the archived evidence; the appended rows carry reviewer, model and
        effort of the plan."""
        plan = read(self.exp / "plan.json")
        reviewer = read(self.root / "review-metrics.json")["reviewer"]
        for change in ({"effort": "low"}, {"model": "other"}, {"timeout_s": 5}):
            with self.subTest(change=change):
                root = self.copy("claude")
                self.use(root / "project", reviewer | change)
                self.lay_transcript(root)
                self.assertEqual(self.recheck(root), self.counts(checked=1, completed=1))
                row = [
                    r for r in ledger_rows(root / "project", "exp") if r["record_type"] == "run" and r["run_id"] == RUN
                ][-1]
                self.assertEqual(
                    (row["run_status"], row["reviewer_provider"], row["reviewer_effort"]),
                    ("completed", plan["reviewer"]["provider"], plan["reviewer"]["effort"]),
                )

    def test_drifted_cases_are_refused(self):
        """E2E: a diff or case version changed against the plan is rejected before anything is written."""
        self.lay_transcript(self.base)
        case = self.root / "cases" / "demo-02" / "case.json"
        edit_json(case, lambda d: d.__setitem__("case_version", "2"))
        self.assert_refused("case_version")
        edit_json(case, lambda d: (d.__setitem__("case_version", "1"), d.__setitem__("diff", d["diff"] + "+x\n")))
        self.assert_refused(RUN)

    def age_plan(self):
        """An old plan: from before the jobs kept case_version and area."""
        edit_json(self.exp / "plan.json", lambda d: [(j.pop("case_version"), j.pop("area")) for j in d["jobs"]])

    def test_case_version_and_area_are_bound_for_new_and_old_plans(self):
        """E2E: new plan: changed area rejected; old plan: changed version rejected, missing evidence rejected (the
        current value is no substitute); an unchanged old plan runs and writes the old values."""
        self.lay_transcript(self.base)
        case = self.root / "cases" / "demo-02" / "case.json"
        planned = {key: read(case)[key] for key in ("area", "case_version")}
        edit_json(case, lambda d: d.__setitem__("area", "elsewhere"))
        self.assert_refused("area")
        edit_json(case, lambda d: d.__setitem__("area", planned["area"]))
        self.age_plan()
        edit_json(case, lambda d: d.__setitem__("case_version", "2"))
        self.assert_refused("case_version")
        edit_json(case, lambda d: d.__setitem__("case_version", planned["case_version"]))
        lines = read_json(self.exp / "ledger-lines.json")
        (self.exp / "ledger-lines.json").write_text("[]", encoding="utf-8")
        self.assert_refused("no evidence")
        (self.exp / "ledger-lines.json").write_text(json.dumps(lines), encoding="utf-8")
        self.assertEqual(self.redo(), self.counts(checked=1, completed=1))
        row = self.run_rows()[-1]
        self.assertEqual((row["case_version"], row["area"]), (planned["case_version"], planned["area"]))

    def test_an_already_retried_first_attempt_is_left_alone(self):
        """E2E: transcript error -> retry -> transcript there -> recheck leaves the first attempt alone (retried), score
        runs."""
        self.lay_transcript(self.base)
        first, ledger_before = (self.exp / "runs" / (RUN + ".json")).read_bytes(), self.ledger_bytes()
        lines_before = (self.exp / "ledger-lines.json").read_bytes()
        self.redo()  # the second attempt is made from the completed run, then the first state is restored
        second = read_json(self.exp / "runs" / (RUN + ".json"))
        (self.exp / "runs" / (RUN + ".json")).write_bytes(first)
        (self.root / "out" / "metrics-ledger.jsonl").write_bytes(ledger_before)
        (self.exp / "ledger-lines.json").write_bytes(lines_before)
        second.pop("recheck")
        second["attempt"] = 2
        write(self.exp / "runs" / (RUN + ".t2.json"), json.loads(json.dumps(second).replace("__t1", "__t2")))
        write(
            self.exp / "retries.json",
            {
                "retried_at": second["calls"][0]["review_result"]["finished_at"],
                "runs": [
                    {
                        "run_id": RUN,
                        "attempt": 2,
                        "file": f"runs/{RUN}.t2.json",
                        "first_status": "failed",
                        "first_reason": REASON,
                    }
                ],
            },
        )
        self.assertEqual(self.redo(), self.counts(checked=1, unchanged=1, retried=1))
        self.assertEqual((self.exp / "runs" / (RUN + ".json")).read_bytes(), first)
        self.assertEqual(self.ledger_bytes(), ledger_before)
        case, _ = self.scored(attempt=2)
        self.assertEqual((case["run_status"], case["course"]["hits"]), ("completed", 1))


class RecheckThenReparseTests(RecheckCase):
    def test_a_run_that_is_unparsable_after_recheck_is_chosen_by_reparse(self):
        """Integration: after a successful recheck (evidence complete) review_result.run_status stays the technical
        status (completed), the parser failure stands at the call; recheck --reparse selects the run."""
        name = "demo-02__house_diff_only__r1"
        path = self.root / "out" / "exp-reparse" / "runs" / f"{name}.json"
        data = read(path)  # an unparsable answer whose transcript check failed for want of the transcript
        call = data["calls"][0]
        result = call["review_result"]
        result["start_record"].update(
            start_context_chars=None, start_context_sources=None, evidence_gaps=["transcript"]
        )
        result.update(run_status="failed", abort_reason=REASON)
        call.update(status="failed", abort_reason=REASON)
        data.update(run_status="failed", abort_reason=REASON)
        write(path, data)
        # the stored transcript was written for the other arm: it carries the instructions of this one
        old = read(self.exp / "runs" / f"{RUN}.json")["calls"][0]["reviewer_input"]["instructions"]
        entries = [
            json.loads(line) for line in (self.base / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        swapped = json.dumps(entries, ensure_ascii=False).replace(
            json.dumps(old)[1:-1], json.dumps(call["reviewer_input"]["instructions"])[1:-1]
        )
        target = recheck.transcript_path(result["start_record"]["cwd"], result["session_ref"], self.home)
        target.parent.mkdir(parents=True)
        target.write_text(
            "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in json.loads(swapped)),
            encoding="utf-8",
            newline="\n",
        )
        done = recheck.recheck_experiment(self.root, "exp-reparse", references=self.refs, home=self.home)
        self.assertEqual(done["invalid"], 1)
        call = read(path)["calls"][0]
        self.assertEqual((call["status"], call["review_result"]["run_status"]), ("invalid", "completed"))
        self.assertTrue(call["abort_reason"].startswith("unparsable answer"))
        self.assertEqual(recheck.reparse_experiment(self.root, "exp-reparse")["reparsed"], 1)
        self.assertTrue(path.with_name(f"{name}.p11.json").is_file())


class ReparseTests(unittest.TestCase):
    """Required case 8b: stored answers that only parser 1.0 could not read are read again with 1.1, no model call."""

    RUN2 = "demo-02__house_diff_only__r1"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = demo_tree(Path(tmp.name) / "project")
        edit_json(self.root / "review-metrics.json", lambda d: d.update(arms=["house_diff_only"]))
        for name, text in (
            ("demo-01", "NONE\n"),
            ("demo-02", "MUSS | - | boundary | loop is one short\n"),
            ("demo-03", "NONE\n"),
        ):
            write_text(self.root / "replay" / f"{name}__house_diff_only.txt", text)
        # the experiment was made while parser 1.0 was the reader: the dash place is unreadable there
        with (
            mock.patch.dict(pipeline.PARSERS, {"house": parse_house_findings_v10}),
            mock.patch.object(pipeline, "PARSER_VERSION", "1.0"),
        ):  # the files carry the version they were read with
            pipeline.run_all(self.root, references=REFS, experiment="exp")
        self.exp = self.root / "out" / "exp"
        self.ledger = self.root / "out" / "metrics-ledger.jsonl"

    def reparse(self):
        return stdout_of("recheck", "--project", str(self.root), "--experiment", "exp", "--reparse")

    def test_the_unparsable_run_is_read_again_and_the_original_stays(self):
        """Integration (required case 8b): `recheck --reparse` writes .p11.json and new rows with __p11 ids; original,
        old rows and plan.json stay; a second call changes nothing."""
        original = (self.exp / "runs" / f"{self.RUN2}.json").read_bytes()
        self.assertEqual(json.loads(original)["abort_reason"], "unparsable answer: 1 problem line(s)")
        plan, old_ledger = (self.exp / "plan.json").read_bytes(), self.ledger.read_bytes()
        code, out, err = self.reparse()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("1 read again", out)
        new = read_json(self.exp / "runs" / f"{self.RUN2}.p11.json")
        self.assertEqual(
            (new["run_status"], new["parser_version"], new["reparse"]["of"]), ("completed", "1.1", f"{self.RUN2}.json")
        )
        self.assertEqual(
            [f["finding_id"] for f in new["calls"][0]["findings"]], [f"{self.RUN2}__general__t1-f001__p11"]
        )
        self.assertIsNone(new["calls"][0]["findings"][0]["location"])
        self.assertEqual((self.exp / "runs" / f"{self.RUN2}.json").read_bytes(), original)
        self.assertEqual((self.exp / "plan.json").read_bytes(), plan)
        self.assertEqual(self.ledger.read_bytes()[: len(old_ledger)], old_ledger)
        rows = [
            r
            for r in ledger_rows(self.root, "exp")
            if r.get("run_id") == self.RUN2 and r["record_type"] in ("run", "finding")
        ]
        self.assertEqual(
            [(r["record_type"], r.get("run_status"), r.get("finding_id", "")[-5:]) for r in rows],
            [("run", "invalid", ""), ("run", "completed", ""), ("finding", None, "__p11")],
        )
        self.assertEqual(ledger.verify(self.ledger), [])
        after = self.ledger.read_bytes()
        self.assertIn("1 already read", self.reparse()[1])
        self.assertEqual(self.ledger.read_bytes(), after)

    def test_reparse_reads_a_ledger_with_unicode_line_breaks(self):
        """Integration (required case 2): a record with U+0085, U+2028, U+2029 in the ledger: `recheck --reparse` reads
        the file, writes .p11.json and rows, the ledger stays valid."""
        add_line_break_row(self.ledger)
        code, out, err = self.reparse()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("1 read again", out)
        self.assertTrue((self.exp / "runs" / f"{self.RUN2}.p11.json").is_file())
        self.assertEqual(ledger.verify(self.ledger), [])

    def booked(self):
        """(record_type, run_status, finding suffix) of every run/finding row of RUN2 in the ledger itself."""
        rows = [json.loads(x) for x in self.ledger.read_text(encoding="utf-8").splitlines()]
        return [
            (r["record_type"], r.get("run_status"), r.get("finding_id", "")[-5:])
            for r in rows
            if r.get("run_id") == self.RUN2 and r["record_type"] in ("run", "finding")
        ]

    def assert_complete_once(self):
        self.assertTrue((self.exp / "runs" / f"{self.RUN2}.p11.json").is_file())
        self.assertEqual(self.booked(), [("run", "invalid", ""), ("run", "completed", ""), ("finding", None, "__p11")])
        rows = [json.loads(x) for x in self.ledger.read_text(encoding="utf-8").splitlines()]
        index = read_json(self.exp / "ledger-lines.json")
        self.assertEqual(len(index), len(set(index)))
        self.assertLessEqual({r["line_hash"] for r in rows if r.get("run_id") == self.RUN2}, set(index))
        self.assertEqual(ledger.verify(self.ledger), [])

    def test_a_reparse_stopped_after_its_first_row_is_completed_without_double_rows(self):
        """Integration: stop between the first row of the new reading and .p11.json: the second call books only the
        missing row and writes .p11.json; no row twice."""
        real, seen = ledger.append, []

        def flaky(path, rec, *args):
            seen.append(rec["record_type"])
            if len(seen) == 2:
                raise RuntimeError("process ended")
            return real(path, rec, *args)

        with mock.patch.object(ledger, "append", flaky), self.assertRaises(RuntimeError):
            recheck.reparse_experiment(self.root, "exp")
        self.assertFalse((self.exp / "runs" / f"{self.RUN2}.p11.json").exists())
        self.assertEqual(recheck.reparse_experiment(self.root, "exp")["reparsed"], 1)
        self.assert_complete_once()

    def test_a_reparse_stopped_between_a_row_and_its_index_is_completed_without_double_rows(self):
        """Integration: stop after the first row of the new reading was appended and before its hash stands in
        ledger-lines.json: the second call recognizes the row in the ledger (same planned content), adds the hash and
        does not append it again."""
        hit = []

        def crashing(real):
            def write(path, data, **options):
                if "ledger-lines.json" in str(path) and not hit:
                    hit.append(path)
                    raise RuntimeError("process ended")
                return real(path, data, **options)

            return write

        with (
            mock.patch.object(recheck, "write_json", crashing(recheck.write_json)),
            mock.patch.object(operation, "write_json", crashing(operation.write_json)),
            self.assertRaises(RuntimeError),
        ):
            recheck.reparse_experiment(self.root, "exp")
        self.assertEqual(recheck.reparse_experiment(self.root, "exp")["reparsed"], 1)
        self.assert_complete_once()

    def test_the_existence_check_and_the_p11_file_are_under_the_experiment_lock(self):
        """Integration: while another closing holds the lock of the experiment and writes the .p11.json, reparse waits;
        after that it finds the file there (`already`), does not overwrite it and appends no row."""
        target, other = self.exp / "runs" / f"{self.RUN2}.p11.json", b'{"written": "by another closer"}'
        before, result = self.ledger.read_bytes(), {}
        with operation._lock(self.exp):
            worker = threading.Thread(target=lambda: result.update(recheck.reparse_experiment(self.root, "exp")))
            worker.start()
            time.sleep(1.0)
            target.write_bytes(other)
        worker.join(60)
        self.assertEqual((target.read_bytes(), self.ledger.read_bytes(), result.get("already")), (other, before, 1))

    def test_an_isolation_case_is_never_chosen(self):
        """Integration (required case 8b): a run with an isolation: reason is never read again, even if its answer could
        now be read."""
        path = self.exp / "runs" / "demo-01__house_diff_only__r1.json"
        data = read_json(path)
        data["calls"][0].update(status="invalid", abort_reason="isolation:tool event")
        data["calls"][0]["review_result"]["text"] = "MUSS | - | - | x\n"
        data.update(run_status="invalid", abort_reason="isolation:tool event")
        scoring.write_json(path, data)
        self.assertIn("1 runs checked", self.reparse()[1])  # only demo-02
        self.assertFalse((self.exp / "runs" / "demo-01__house_diff_only__r1.p11.json").exists())

    def test_an_answer_that_stays_unreadable_is_left_alone(self):
        """Integration (required case 8b): unreadable under parser 1.1 too: no .p11 file, no new rows."""
        path = self.exp / "runs" / f"{self.RUN2}.json"
        data = read_json(path)
        data["calls"][0]["review_result"]["text"] = "MUSS | nowhere\n"
        scoring.write_json(path, data)
        before = self.ledger.read_bytes()
        self.assertIn("1 still unreadable", self.reparse()[1])
        self.assertEqual((self.ledger.read_bytes(), list((self.exp / "runs").glob("*.p11.json"))), (before, []))

    def test_an_evaluation_with_parser_1_1_chooses_the_reread_file_and_names_it(self):
        """Integration (required case 8b): an evaluation package with parser 1.1 selects .p11, otherwise the last
        attempt, and names the selection; with parser 1.0 it stays with the original."""
        self.reparse()
        asg = self.root / "asg.json"
        asg.write_text(
            json.dumps(
                [
                    {
                        "finding_id": f"{self.RUN2}__general__t1-f001__p11",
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
        package = scoring.evaluate(self.root, "exp", REFS, asg, "p11", "1.1")
        chosen = {r["run_id"]: r["file"] for r in package["runs"]}
        self.assertEqual(chosen[self.RUN2], f"runs/{self.RUN2}.p11.json")
        self.assertEqual(chosen["demo-01__house_diff_only__r1"], "runs/demo-01__house_diff_only__r1.json")
        scores = read_json(self.exp / "evaluations" / "p11.scores.json")
        self.assertEqual(next(k for k in scores["arms"][0]["cases"] if k["case_id"] == "demo-02")["course"]["hits"], 1)
        none = self.root / "none.json"
        none.write_text("[]", encoding="utf-8")
        old = scoring.evaluate(self.root, "exp", REFS, none, "p10", "1.0")
        self.assertEqual({r["run_id"]: r["file"] for r in old["runs"]}[self.RUN2], f"runs/{self.RUN2}.json")


if __name__ == "__main__":
    unittest.main()
