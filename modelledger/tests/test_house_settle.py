"""Tests for ``house-settle``, the references of ``house-repair`` and the package report (package E, A1 to A6, A9, A10,
A12).

The rounds are copies of the stored house rounds 14 (three findings, voting Codex and advisory Vibe) and 15 (none) under
the project ``Demo``, package ``P``; the repo of the references is a small git repository. No model, no network.
"""

import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from modelledger import house_round as hr
from modelledger import ledger
from modelledger.__main__ import main
from modelledger.tests.opfix import git, put
from modelledger.tests.test_house_round import HERE, PLAN_R2, R14, R14_CODEX, R14_VIBE, R15, Base

# the top folders and files of the stored rounds: without an area a package cannot be closed (rule R7)
TOP = ("house_docs", "30_Projects", "70_Library", "scripts", "BETRIEB-Troubleshooting.md", "codegraph.json")
NO_COPY = "note: mirror_dir is not set in house-rounds.json: no copy of the ledgers, no check for lost rows\n"


class SettleBase(Base):
    def settings(self, **link):
        super().settings(**link)
        self.configure(areas={"Demo": [[name, "Core"] for name in TOP]})

    def setUp(self):
        super().setUp()
        self.repo = self.root / "repo"
        put(self.repo / "pkg" / "a.py", "A = 1\n")
        put(self.repo / "tests" / "test_a.py", "def test_limit():\n    pass\n")
        put(self.root / "outside.py", "def test_limit():\n    pass\n")
        git(self.repo, "init", "-q")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "one")
        self.commit = git(self.repo, "rev-parse", "HEAD")

    def round(self, stem, tag, src=R14, gate="code", package="P", project="Demo", later=False):
        """A round of the package as a copy of ``src``; returns its findings (Codex, Vibe 1, Vibe 2 for round 14)."""
        swap = self.clone(src, stem, tag, later=later)
        self.edit_json(
            self.rounds / f"{stem}-runde.json", lambda d: d.update(project=project, package=package, gate=gate)
        )
        if src != R14:
            return []
        return [swap[R14_CODEX] + "-f001", swap[R14_VIBE] + "-f001", swap[R14_VIBE] + "-f002"]

    def not_started(self, stem, seat):
        """The seat as the house runner writes it when its tool refused the start."""

        def change(d):
            rev = next(r for r in d["reviewers"] if r["id"] == seat)
            rev.update(state="usage_error", exit_code=2, verdict=None, run_id=None, answer_file=None, log_entry=False)
            if rev["role"] == "voting":
                d["reasons"].append(f"{seat}:usage_error")

        self.edit_json(self.rounds / f"{stem}-runde.json", change)

    def break_evidence(self, stem):
        (self.ev / "panel" / stem / "vibe.ask.json").unlink()

    @staticmethod
    def judge(fid, assessment="confirmed", reason="checked", duplicate_of=None):
        return {
            "finding_id": fid,
            "defect_id": None,
            "assessment": assessment,
            "duplicate_of": duplicate_of,
            "decided_by": "main session",
            "reason": reason,
        }

    def fix(self, fid, repair_id=None, **changes):
        return {
            "repair_id": repair_id or f"fix-{fid}",
            "finding_id": fid,
            "patch_ref": f"commit:{self.commit}",
            "test_ref": "tests/test_a.py::test_limit",
            "test_evidence": "green",
        } | changes

    def write(self, assignments=(), repairs=()):
        path = self.root / "settle.json"
        path.write_text(json.dumps({"assignments": list(assignments), "repairs": list(repairs)}), encoding="utf-8")
        return path

    def argv(self, file, *scope, project="Demo", package="P"):
        return [
            "house-settle",
            "--project",
            project,
            "--package",
            package,
            "--file",
            str(file),
            "--repo",
            str(self.repo),
            "--rounds",
            str(self.rounds),
            "--home",
            str(self.home),
            *(scope or ("--close",)),
        ]

    def call(self, argv):
        with redirect_stdout(out := StringIO()), redirect_stderr(err := StringIO()):
            code = main(argv)
        return code, out.getvalue() + err.getvalue()

    def settle(self, assignments=(), repairs=(), scope=(), **names):
        return self.call(self.argv(self.write(assignments, repairs), *scope, **names))

    def settled(self, *findings):
        """Assessments and fixes that complete the findings."""
        return [self.judge(f) for f in findings], [self.fix(f) for f in findings]

    def book(self, stem):
        self.assertIn(self.imp(stem)["state"], ("new", "void"))

    def bytes(self):
        return self.ledger_file("Demo").read_bytes()

    def assert_refused(self, code, part, done, before):
        self.assertEqual(done[0], code, done[1])
        self.assertIn(part, done[1])
        self.assertIn("nothing of the file written", done[1])
        self.assertEqual(self.bytes(), before)


BEFORE_2 = ("--gate", "code", "--before-round", "2")
BEFORE_3 = ("--gate", "code", "--before-round", "3")


class A1Open(SettleBase):
    def test_a_finding_without_assessment_without_fix_or_unclear_is_open(self):
        a, b, c = self.round("pk-code-r1-w1", "1")
        self.book("pk-code-r1-w1")
        before = self.bytes()
        rest = [self.judge(b, "rejected"), self.judge(c, "rejected")]
        place = f"open: {a} gate code round 1 MUST scripts/tests/test-check-defect-classes.ps1 line:852: "
        for name, assignments, missing in (
            ("unassessed", rest, "assessment missing"),
            ("no fix", [self.judge(a), *rest], "fix missing"),
            ("unclear", [self.judge(a, "unclear"), *rest], "assessment unclear"),
        ):
            with self.subTest(case=name):
                done = self.settle(assignments, scope=BEFORE_2)
                self.assert_refused(3, place + missing, done, before)
                self.assertIn("not settled: package P, gate code before round 2: 1 findings open", done[1])

    def test_an_empty_file_is_enough_without_findings(self):
        self.round("pk-code-r1-w1", "1", src=R15)
        self.assertEqual(self.settle(scope=BEFORE_2)[0], 0)


class A2Booking(SettleBase):
    def setUp(self):
        super().setUp()
        self.found = self.round("pk-code-r1-w1", "1")
        self.book("pk-code-r1-w1")

    def assert_once(self):
        """Each finding is assessed and repaired exactly once, by its id."""
        rows = self.rows("Demo")
        self.assertCountEqual(
            [r["finding_id"] for r in rows if r["record_type"] == "finding" and r["assessment"]], self.found
        )
        self.assertCountEqual(
            [(r["repair_id"], r["finding_id"]) for r in rows if r["record_type"] == "repair"],
            [(f"fix-{f}", f) for f in self.found],
        )
        self.assertEqual(self.call(["verify-ledger", str(self.ledger_file("Demo"))])[0], 0)

    def test_a_complete_file_books_once(self):
        assignments, repairs = self.settled(*self.found)
        code, out = self.settle(assignments, repairs)
        self.assertEqual(code, 0, out)
        self.assertEqual(
            out,
            "note: defect_classes is not set in house-rounds.json: defect classes are neither checked nor required\n"
            + NO_COPY
            + "settled: package P, close: assessments 3 booked, 0 already booked; repairs 3 booked, "
            "0 already booked; 0 findings open\n",
        )
        kinds = [(r["record_type"], bool(r.get("assessment"))) for r in self.rows("Demo")][-6:]
        self.assertEqual(kinds, [("finding", True)] * 3 + [("repair", False)] * 3)
        before = self.bytes()
        code, out = self.settle(assignments, repairs)
        self.assertEqual((code, self.bytes()), (0, before), out)
        self.assertIn("assessments 0 booked, 3 already booked; repairs 0 booked, 3 already booked", out)
        self.assert_once()

    def test_the_same_rejection_after_unclear_is_booked_again(self):
        a, b, c = self.found
        file = [self.judge(x, "rejected") for x in self.found]
        self.assertEqual(self.settle(file)[0], 0)
        hr.assess(self.home, "Demo", [self.judge(a, "unclear")], "t")
        self.assertEqual(self.settle()[0], 3)
        code, out = self.settle(file)
        self.assertEqual(code, 0, out)
        self.assertIn("assessments 1 booked, 2 already booked", out)
        self.assertEqual(hr._latest(self.rows("Demo"))[a]["assessment"], "rejected")

    def test_a_repair_id_with_other_content_is_a_conflict(self):
        assignments, repairs = self.settled(*self.found)
        self.assertEqual(self.settle(assignments, repairs)[0], 0)
        before = self.bytes()
        repairs[0]["test_evidence"] = "other"
        assignments[1]["reason"] = "also new"
        done = self.settle(assignments, repairs)
        self.assert_refused(4, f"conflict: repair fix-{self.found[0]} is booked with other content", done, before)

    def test_a_booked_fix_is_not_checked_again(self):
        assignments, repairs = self.settled(*self.found)
        self.assertEqual(self.settle(assignments, repairs)[0], 0)
        (self.repo / "tests" / "test_a.py").unlink()
        self.assertEqual(self.settle(assignments, repairs)[0], 0)

    def stopped(self, after, tail=b""):
        """The booking stops after ``after`` rows, the next line cut to ``tail``; then the same file again."""
        assignments, repairs = self.settled(*self.found)
        file, count = self.write(assignments, repairs), []

        def stop(row):
            count.append(row)
            if len(count) == after:
                with open(self.ledger_file("Demo"), "ab") as handle:
                    handle.write(tail)
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            hr.settle(self.home, "Demo", "P", file, self.repo, self.rounds, "t", _after_append=stop)
        code, out = self.call(self.argv(file))
        self.assertEqual(code, 0, out)
        self.assert_once()

    def test_stop_between_two_lines(self):
        for after in (2, 4):
            with self.subTest(after=after):
                self.ledger_file("Demo").unlink()
                self.book("pk-code-r1-w1")
                self.stopped(after)

    def test_stop_inside_a_line(self):
        self.stopped(4, b'{"record_type":"repair","test_evidence":"gr' + "ü".encode()[:1])

    def test_findings_of_an_earlier_attempt_of_the_same_round_are_booked_but_do_not_block(self):
        a2 = self.round("pk-code-r2-w1", "2")
        assignments, repairs = self.settled(*self.found)
        code, out = self.settle([*assignments, self.judge(a2[0], "rejected")], repairs, BEFORE_2)
        self.assertEqual(code, 0, out)
        self.assertIn("assessments 4 booked", out)
        self.assertEqual(self.settle(scope=BEFORE_3)[0], 3)

    def test_form_errors_of_the_file(self):
        a = self.found[0]
        before = self.bytes()
        good = {"assignments": [self.judge(a)], "repairs": [self.fix(a)]}
        bad = {
            "list": [],
            "missing list": {"assignments": []},
            "extra key": {**good, "note": "x"},
            "wrong type": {**good, "repairs": {}},
            "assignments no list": {**good, "assignments": {}},
            "unknown field": {**good, "repairs": [{**self.fix(a), "source_run_id": "r"}]},
            "finding twice": {**good, "assignments": [self.judge(a), self.judge(a, "rejected")]},
            "repair twice": {**good, "repairs": [self.fix(a), self.fix(a)]},
        }
        path = self.root / "settle.json"
        for name, data in bad.items():
            with self.subTest(case=name):
                path.write_text(json.dumps(data), encoding="utf-8")
                code, out = self.call(self.argv(path))
                self.assertEqual((code, self.bytes()), (2, before), out)
        path.write_text("{", encoding="utf-8")
        self.assertEqual(self.call(self.argv(path))[0], 2)
        good["assignments"][0]["further_defect_ids"] = []  # the optional field, as in house-assess
        path.write_text(json.dumps(good), encoding="utf-8")
        self.assertEqual(self.call(self.argv(path))[0], 3)

    def test_exactly_one_scope_is_required(self):
        file = self.write()
        for scope in (
            ("--gate", "code"),
            ("--before-round", "2"),
            ("--close", "--gate", "code"),
            ("--close", "--gate", "code", "--before-round", "2"),
        ):
            with self.subTest(scope=scope), self.assertRaises(SystemExit) as caught:
                self.call(self.argv(file, *scope))
            self.assertEqual(caught.exception.code, 2)


class A3References(SettleBase):
    def setUp(self):
        super().setUp()
        self.found = self.round("pk-code-r1-w1", "1")
        self.book("pk-code-r1-w1")
        hr.assess(self.home, "Demo", [self.judge(f) for f in self.found], "t")

    def repair(self, entry):
        path = self.root / "repair.json"
        path.write_text(json.dumps(entry), encoding="utf-8")
        return self.call(
            [
                "house-repair",
                "--project",
                "Demo",
                "--repair",
                str(path),
                "--repo",
                str(self.repo),
                "--home",
                str(self.home),
            ]
        )

    def assert_both_refuse(self, cases):
        before = self.bytes()
        for changes, part in cases:
            with self.subTest(**changes):
                entry = self.fix(self.found[0], **changes)
                code, out = self.settle(repairs=[entry, *map(self.fix, self.found[1:])])
                self.assertEqual((code, self.bytes()), (2, before), out)
                self.assertIn(part, out)
                code, out = self.repair(entry)
                self.assertEqual((code, self.bytes()), (2, before), out)
                self.assertIn(part, out)

    def test_a_reference_that_does_not_exist_is_refused_in_both_ways(self):
        inside = self.repo / "pkg" / "a.py"
        self.assert_both_refuse(
            [
                ({"patch_ref": f"file:{str(inside)[len(inside.drive) :]}"}, "no such file"),  # rooted, without a drive
                ({"patch_ref": "commit:" + "0" * 40}, "no such commit"),
                ({"patch_ref": "commit:HEAD"}, "no such commit"),
                ({"patch_ref": "file:pkg/none.py"}, "no such file"),
                ({"patch_ref": "file:pkg"}, "no such file"),
                ({"patch_ref": "file:../outside.py"}, "no such file"),
                ({"patch_ref": "round 15"}, "must be commit:<hash>"),
                ({"patch_ref": f"file:{self.repo / 'pkg' / 'a.py'}"}, "no such file"),
                ({"test_ref": "tests/none.py"}, "no such file"),
                ({"test_ref": "../outside.py::test_limit"}, "no such file"),
                ({"test_ref": "tests/test_a.py::test_other"}, "the test name does not stand in"),
                ({"test_ref": "tests/test_a.py::"}, "the test name does not stand in"),
            ]
        )

    def test_both_forms_of_patch_and_test_are_taken(self):
        a, b, c = self.found
        self.assertEqual(self.repair(self.fix(a))[0], 0)
        code, out = self.settle(
            repairs=[
                self.fix(b, patch_ref="file:pkg/a.py", test_ref="tests/test_a.py"),
                self.fix(c, patch_ref=f"commit:{self.commit[:8]}"),
            ]
        )
        self.assertEqual(code, 0, out)

    def test_evidence_of_several_lines_stays_on_the_line_of_its_finding(self):
        fix = self.fix(self.found[0], test_evidence="pytest\n12 passed")
        self.assertEqual(self.repair(fix)[0], 0)
        text = hr.report(self.home, "Demo", "P")
        self.assertIn(f", repair {fix['repair_id']} (pytest 12 passed) [pk-code-r1-w1, run ", text)

    def test_house_repair_needs_the_repo(self):
        with self.assertRaises(SystemExit) as caught:
            self.call(["house-repair", "--project", "Demo", "--repair", "x.json", "--home", str(self.home)])
        self.assertEqual(caught.exception.code, 2)

    def test_house_repair_with_a_file_that_is_no_json_is_an_input_error(self):
        path = self.home / "broken.json"
        path.write_text("{", encoding="utf-8")
        code, out = self.call(
            [
                "house-repair",
                "--project",
                "Demo",
                "--repair",
                str(path),
                "--repo",
                str(self.repo),
                "--home",
                str(self.home),
            ]
        )
        self.assertEqual(code, 2, out)
        self.assertIn("cannot read JSON", out)

    def test_a12_an_accepted_risk_in_its_exact_form_only(self):
        self.assert_both_refuse(
            [
                ({"patch_ref": "accepted:maintainer", "test_ref": "tests/test_a.py"}, "an accepted risk needs"),
                ({"patch_ref": "accepted: ", "test_ref": "none"}, "an accepted risk needs"),
                ({"patch_ref": "accepted:maintainer", "test_ref": "none", "test_evidence": " "}, "non-empty text"),
                ({"patch_ref": "file:pkg/a.py", "test_ref": "none"}, "an accepted risk needs"),
                ({"patch_ref": f"commit:{self.commit}", "test_ref": "none"}, "an accepted risk needs"),
            ]
        )

    def test_a12_an_accepted_risk_does_not_block_and_is_reported_as_accepted(self):
        a, b, c = self.found
        risk = {"patch_ref": "accepted:maintainer", "test_ref": "none", "test_evidence": "one user, once a year"}
        self.assertEqual(self.repair(self.fix(a, "risk-1", **risk))[0], 0)
        code, out = self.settle([self.judge(c, "rejected")], [self.fix(b, "risk-2", **risk)])
        self.assertEqual(code, 0, out)
        text = hr.report(self.home, "Demo", "P")
        self.assertIn(": confirmed, accepted risk risk-1 by maintainer (one user, once a year) [", text)
        self.assertNotIn("repair risk-", text)
        self.assertIn("confirmed 2; rejected 1; open 0; fixes 0; accepted risks 2;", text)


class A4Duplicates(SettleBase):
    def setUp(self):
        super().setUp()
        self.old = self.round("pk-plan-r1-w1", "1", gate="plan", package="Earlier")
        self.new = self.round("pk-code-r1-w1", "2", later=True)
        self.book("pk-plan-r1-w1")
        self.book("pk-code-r1-w1")
        self.rest = [self.judge(f, "rejected") for f in self.new[1:]]

    def duplicate(self):
        return self.settle([self.judge(self.new[0], duplicate_of=self.old[0]), *self.rest])

    def test_a_duplicate_is_complete_with_the_fix_of_its_original_in_another_package(self):
        before = self.bytes()
        self.assert_refused(3, f"original {self.old[0]} is not assessed", self.duplicate(), before)
        hr.assess(self.home, "Demo", [self.judge(self.old[0], "rejected")], "t")
        before = self.bytes()
        self.assert_refused(3, f"original {self.old[0]} is rejected", self.duplicate(), before)
        hr.assess(self.home, "Demo", [self.judge(self.old[0])], "t")
        before = self.bytes()
        self.assert_refused(3, f"fix of original {self.old[0]} missing", self.duplicate(), before)
        hr.repair(self.home, "Demo", self.fix(self.old[0]), self.repo)
        self.assertEqual(self.duplicate()[0], 0)

    def test_a_finding_of_another_package_is_an_input_error(self):
        before = self.bytes()
        for done in (self.settle([self.judge(self.old[0]), *self.rest]), self.settle(repairs=[self.fix(self.old[0])])):
            self.assert_refused(2, f"{self.old[0]}: a finding of another package", done, before)
        done = self.settle(repairs=[self.fix("nothing")])
        self.assert_refused(2, "nothing is not a finding of project Demo", done, before)
        done = self.settle(repairs=[self.fix(self.new[0])])
        self.assert_refused(2, "is not confirmed", done, before)


class A5Rounds(SettleBase):
    def test_a_wrong_project_or_package_is_no_success(self):
        self.round("pk-code-r1-w1", "1", src=R15)
        self.assertEqual(self.settle()[0], 0)
        for names in ({"project": "Other"}, {"package": "p"}, {"project": "demo"}):
            with self.subTest(**names):
                code, out = self.settle(**names)
                self.assertEqual(code, 2, out)
                self.assertIn("no attempt of the package booked", out)

    def test_a_gap_in_the_rounds(self):
        self.round("pk-code-r1-w1", "1", src=R15)
        self.round("pk-code-r3-w1", "3", src=R15)
        for scope in ((), ("--gate", "code", "--before-round", "4")):
            code, out = self.settle(scope=scope)
            self.assertEqual(code, 2, out)
            self.assertIn("error: gate code round 2: no valid attempt booked", out)
        self.assertEqual(self.settle(scope=BEFORE_2)[0], 0)
        self.assertEqual(self.settle(scope=("--gate", "plan", "--before-round", "2"))[0], 2)

    def test_the_last_round_not_booked_is_caught_up_and_blocks(self):
        self.round("pk-code-r1-w1", "1", src=R15)
        self.book("pk-code-r1-w1")
        found = self.round("pk-code-r2-w1", "2")
        code, out = self.settle(scope=BEFORE_3)
        self.assertEqual((code, out.count("open: ")), (3, 3), out)
        self.assertEqual({r["finding_id"] for r in self.rows("Demo", "finding")}, set(found))  # it stays booked
        self.assertEqual(self.settle(*self.settled(*found), scope=BEFORE_3)[0], 0)

    def test_a_round_stopped_after_its_attempt_row_is_completed_and_blocks(self):
        self.round("pk-code-r1-w1", "1")

        def stop(row):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.imp("pk-code-r1-w1", _after_append=stop)
        code, out = self.settle()
        self.assertEqual((code, out.count("open: ")), (3, 3), out)

    def test_a_second_gate_never_booked_blocks(self):
        self.round("pk-plan-r1-w1", "1", src=R15, gate="plan")
        self.book("pk-plan-r1-w1")
        self.round("pk-code-r1-w1", "2")
        code, out = self.settle()
        self.assertEqual((code, out.count("gate code round 1")), (3, 3), out)

    def test_an_advisory_seat_that_never_started_leaves_a_valid_attempt(self):
        self.round("pk-code-r1-w1", "1")
        self.not_started("pk-code-r1-w1", "vibe")
        self.assertEqual(self.imp("pk-code-r1-w1")["state"], "new")
        exp, run = self.rows("Demo", "experiment")[0], self.rows("Demo", "run")
        self.assertEqual(
            (exp["attempt_kind"], exp["round_verdict"], exp["variants"], exp["planned_runs"]),
            ("attempt", "REVISE", ["codex", "vibe"], 2),
        )
        self.assertEqual([r["seat"] for r in run], ["codex"])
        self.assertEqual(self.imp("pk-code-r1-w1")["state"], "known")
        self.assertEqual(ledger.verify(self.ledger_file("Demo")), [])

    def test_without_a_started_voting_seat_the_attempt_is_void_and_its_findings_block(self):
        _, b, c = self.round("pk-code-r1-w1", "1")
        self.not_started("pk-code-r1-w1", "codex")
        self.assertEqual(self.imp("pk-code-r1-w1")["state"], "void")
        exp = self.rows("Demo", "experiment")[0]
        self.assertEqual(
            (exp["attempt_kind"], exp["round_verdict"], exp["void_reasons"]),
            ("void_attempt", None, ["codex:usage_error"]),
        )
        self.assertEqual(ledger.verify(self.ledger_file("Demo")), [])
        self.assertIn("seat vibe (advisory)", hr.report(self.home, "Demo", "P"))
        self.assertEqual(self.settle(scope=BEFORE_2)[0], 2)  # the round needs its repetition
        self.round("pk-code-r1-w2", "2", src=R15)
        code, out = self.settle(scope=BEFORE_2)
        self.assertEqual(code, 3, out)
        self.assertEqual([f in out for f in (b, c)], [True, True])
        self.assertEqual(self.settle(*self.settled(b, c), scope=BEFORE_2)[0], 0)

    def test_a_voting_seat_that_never_started_gives_no_approval(self):
        self.round("pk-code-r1-w1", "1", src=R15)

        def second_voter(d):
            d["reviewers"][1].update(role="voting")

        self.edit_json(self.rounds / "pk-code-r1-w1-runde.json", second_voter)
        self.not_started("pk-code-r1-w1", "vibe")
        self.book("pk-code-r1-w1")
        exp = self.rows("Demo", "experiment")[0]
        self.assertEqual((exp["attempt_kind"], exp["round_verdict"]), ("attempt", None))

    def test_no_seat_started_at_all_is_void_without_runs(self):
        self.round("pk-code-r1-w1", "1", src=R15)
        for seat in ("codex", "vibe"):
            self.not_started("pk-code-r1-w1", seat)
        self.assertEqual(self.imp("pk-code-r1-w1")["state"], "void")
        self.assertEqual(self.rows("Demo", "run"), [])

    def test_a_seat_without_run_id_for_another_reason_and_an_unreadable_panel_output_are_incomplete(self):
        self.round("pk-code-r1-w1", "1", src=R15)
        self.edit_json(
            self.rounds / "pk-code-r1-w1-runde.json", lambda d: d["reviewers"][1].update(run_id=None, state="failed")
        )
        self.assertEqual(self.imp("pk-code-r1-w1")["state"], "incomplete")
        self.edit_json(
            self.rounds / "pk-code-r1-w1-runde.json",
            lambda d: d.update(panel_id=None, panel_state=None, reasons=["panel_output_unreadable"]),
        )
        self.assertEqual(self.imp("pk-code-r1-w1")["state"], "incomplete")

    def test_incomplete_evidence_blocks_the_next_round_and_the_close_but_not_its_repetition(self):
        self.round("pk-code-r1-w1", "1", src=R15)
        self.round("pk-code-r2-w1", "2", src=R15)
        self.break_evidence("pk-code-r2-w1")
        for scope in (BEFORE_3, ()):
            code, out = self.settle(scope=scope)
            self.assertEqual(code, 5, out)
            self.assertIn("evidence incomplete: pk-code-r2-w1 (", out)
        note = "note: evidence incomplete: pk-code-r2-w1 (vibe: result vibe.ask.json missing)"
        code, out = self.settle(scope=BEFORE_2)
        self.assertEqual((code, note in out), (0, True), out)
        self.round("pk-code-r2-w2", "3", src=R15)
        for scope in (BEFORE_3, ()):
            code, out = self.settle(scope=scope)
            self.assertEqual((code, note in out), (0, True), out)
        self.assertNotIn("pk-code-r2-w1", hr.report(self.home, "Demo", "P"))

    def void(self, stem, tag, gate):
        self.round(stem, tag, src=R15, gate=gate)
        self.edit_json(
            self.rounds / f"{stem}-runde.json",
            lambda d: d.update(panel_id=None, panel_state=None, reasons=["panel_usage_error"]),
        )

    def test_a_last_round_or_a_second_gate_that_is_only_void_refuses_the_close(self):
        self.round("pk-plan-r1-w1", "1", src=R15, gate="plan")
        self.void("pk-plan-r2-w1", "2", "plan")
        self.void("pk-code-r1-w1", "3", "code")
        code, out = self.settle()
        self.assertEqual(code, 2, out)
        self.assertIn("gate plan round 2: no valid attempt", out)
        self.assertIn("gate code round 1: no valid attempt", out)
        self.round("pk-plan-r2-w2", "4", src=R15, gate="plan")
        self.assertEqual(self.settle()[0], 2)
        self.round("pk-code-r1-w2", "5", src=R15)
        self.assertEqual(self.settle()[0], 0)

    def test_changed_evidence_of_a_booked_round_is_a_conflict(self):
        self.round("pk-code-r1-w1", "1", src=R15)
        self.book("pk-code-r1-w1")
        self.edit_json(self.rounds / "pk-code-r1-w1-runde.json", lambda d: d.update(panel_state="other"))
        self.assert_refused(4, "conflict: pk-code-r1-w1: ", self.settle(), self.bytes())


class A6Report(SettleBase):
    def test_the_package_line_of_rounds_14_and_15(self):
        self.imp(R14)
        self.imp(R15)
        # the sums of the stored log lines: Codex 76050 + 55809 ms, 481677 + 395672 and 1498 + 1264 tokens; Vibe has
        # values in round 14 only
        line = (
            "package L4: rounds code 2; void attempts 0; aborted runs 1; runs without verdict 1 (aborted 1); findings 3; "
            "cases 3; confirmed 0; rejected 0; open 3; fixes 0; accepted risks 0; unclear 0; not assessed 3; "
            "acceptance rate not observed; "
            "codex: review time 131859 ms, input tokens 877349, output tokens 2762; "
            "vibe: review time 220147 ms (not observed: 1 runs), input tokens 1746804 (not observed: 1 runs), "
            "output tokens 22298 (not observed: 1 runs)"
        )
        self.assertTrue(
            hr.report(self.home, "House", "L4").endswith(f"\n\n{line}\n"), hr.report(self.home, "House", "L4")
        )
        text = hr.report(self.home, "House")
        self.assertTrue(text.endswith(f"findings 3, cases 3\n\n## Trend by package\n\n- {line}\n"), text)
        self.assertIn(f"line:852: assessment pending [{R14}, run {R14_CODEX}]", text)

    def test_without_any_observed_value_only_the_gap_is_named(self):
        self.imp(R15)
        line = hr.report(self.home, "House", "L4").splitlines()[-1]
        self.assertIn("input tokens not observed: 1 runs, output tokens not observed: 1 runs", line)

    def test_one_package_alone_and_the_trend_in_the_order_of_the_first_round(self):
        self.round("pk-code-r1-w1", "1", package="Late", project="House", later=True)
        self.imp("pk-code-r1-w1")  # booked first, run last
        self.imp(PLAN_R2)
        text = hr.report(self.home, "House")
        self.assertLess(text.index("- package L4: "), text.index("- package Late: "))
        self.assertNotIn(PLAN_R2, hr.report(self.home, "House", "Late"))
        with self.assertRaises(hr.HouseRoundError):
            hr.report(self.home, "House", "none")

    def test_cli_names_the_package(self):
        self.catalog("DC-1")
        self.imp(R14)
        code, out = self.call(["house-report", "--project", "House", "--package", "L4", "--home", str(self.home)])
        self.assertEqual((code, out), (0, hr.report(self.home, "House", "L4")))


class A9CommandLine(SettleBase):
    def test_close_from_a_plain_environment_gives_utf_8(self):
        found = self.round("pk-code-r1-w1", "1")
        self.edit_json(
            self.ev / "panel" / "pk-code-r1-w1" / "codex.ask.json",
            lambda d: d["findings"]["items"][0].update(line=None, section="Prüfung → Abschluss"),
        )
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith(("CLAUDE", "ANTHROPIC", "PYTHONIOENCODING", "PYTHONUTF8"))
        }

        def run(file):
            done = subprocess.run(
                [sys.executable, "-m", "modelledger", *self.argv(file)],
                capture_output=True,
                env=env,
                cwd=HERE.parents[1],
            )
            return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")

        code, out, err = run(self.write())
        self.assertEqual(code, 3, err)
        self.assertIn("section:Prüfung → Abschluss: assessment missing", out)
        code, out, err = run(self.write(*self.settled(*found)))
        self.assertEqual((code, err), (0, ""), out)

    def test_a10_help_names_the_fields_and_exit_codes(self):
        with redirect_stdout(out := StringIO()), self.assertRaises(SystemExit):
            main(["house-settle", "--help"])
        text = " ".join(out.getvalue().split())
        for part in (
            "--project",
            "--package",
            "--file",
            "--repo",
            "--rounds",
            "--gate",
            "--before-round",
            "--close",
            "--home",
            "assignments",
            "repairs",
            "2 input error, 3 open findings, 4 conflict, 5 incomplete",
        ):
            self.assertIn(part, text)


if __name__ == "__main__":
    unittest.main()
