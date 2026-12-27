"""Tests for modelledger.operation: closing, resuming and reading operation experiments, settings (P3c).

The direct review of a change (``operation.review``, with its diff and order checks) was removed; ModelQuorum is the
review path. What stays is reading, closing and assessing operation experiments that exist on disk. The tests write
such an experiment with ``OperationBase.stage`` (``opfix.stage_operation``): the same files, fields and sums the review
wrote, with a scripted answer. Nothing here starts a model, ``sitzungsbeleg`` or the network.
"""

import json
import os
import shutil
import subprocess
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from modelledger import contracts as c
from modelledger import ledger, operation, pipeline, report, scoring
from modelledger import settings as cfg
from modelledger.scoring import ledger_rows, read_json, write_json
from modelledger.scoring import ledger_rows as scoring_rows
from modelledger.tests.opfix import OperationBase, git, put


def stop_after_start_rows(test) -> Path:
    """An experiment that ends right after its experiment and case rows (before the reviewer returned)."""
    done = test.stage(upto="start")
    return test.project / "out" / done["experiment_id"]


class AbortedTests(OperationBase):
    def crashed(self):
        """A review whose reviewer never returns: the experiment stays without a run file."""
        return stop_after_start_rows(self)

    def test_a_result_less_review_is_closed_as_aborted_only_when_old_enough(self):
        """Integration (required case 6): an experiment that is too young (reviewer time limit of the plan plus 60 s)
        stays unchanged, an old one becomes aborted with run file and run row; --operations shows it; a second closing
        writes nothing."""
        exp = self.crashed()
        s = cfg.load_settings(self.project)
        self.assertEqual(read_json(exp / "plan.json")["timeout_s"], 60)
        self.assertEqual(operation.settle_aborted(s), [])  # just written: younger than 60 s + 60 s
        self.assertFalse((exp / "runs").exists())
        self.assertEqual(
            [r["run_status"] for r in operation.operation_rows(s)], ["open"]
        )  # not aborted before it is closed
        plan = read_json(exp / "plan.json")
        plan["written_at"] = (datetime.now(UTC) - timedelta(seconds=110)).isoformat(timespec="seconds")
        write_json(exp / "plan.json", plan)
        self.assertEqual(operation.settle_aborted(s), [])  # 110 s < 120 s (room for rounding and a slow machine)
        plan["written_at"] = (datetime.now(UTC) - timedelta(seconds=125)).isoformat(timespec="seconds")
        write_json(exp / "plan.json", plan)
        self.assertEqual(operation.settle_aborted(s), [exp.name])
        run = read_json(exp / "runs" / f"{exp.name}__house_operation__r1.json")
        self.assertEqual((run["run_status"], run["calls"]), ("aborted", []))
        rows = [r for r in ledger_rows(self.ledger_path, exp) if r["record_type"] == "run"]
        self.assertEqual([(r["run_status"], r["variant"]) for r in rows], [("aborted", "house_operation")])
        self.assertEqual(ledger.verify(self.ledger_path), [])
        self.assertEqual(operation.settle_aborted(s), [])
        listed = operation.operation_rows(s)
        self.assertEqual([(r["experiment_id"], r["run_status"]) for r in listed], [(exp.name, "aborted")])


class WriteTargetTests(OperationBase):
    def test_an_earlier_experiment_in_the_repository_is_refused_before_anything_is_written(self):
        """Integration: if an earlier, open operation experiment lies under an out_dir in the repository, the closing
        writes nothing (lock, plan, ledger, run file): settle checks the targets against the work tree of the plan
        before the lock."""
        stop_after_start_rows(self)
        shutil.copytree(self.project / "out", self.repo / "out")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "an out folder inside the repository")
        self.write_settings(out_dir=str(self.repo / "out"), ledger_path=str(self.tmp / "m.jsonl"))
        before = self.tree_hash()
        with self.assertRaises(ValueError) as caught:
            operation.settle_aborted(cfg.load_settings(self.project), 0)
        self.assertIn("would write to the work tree", str(caught.exception))
        self.assertEqual((git(self.repo, "status", "--porcelain"), self.tree_hash()), ("", before))
        self.assertFalse((self.tmp / "m.jsonl").exists())

    def test_a_link_below_raw_into_the_repository_is_refused_before_the_lock(self):
        """Integration: a directory junction `raw/<call_id>` of the open experiment points into a repository folder with
        an unreadable `call.json`: settle stops before the lock is taken and before anything is set aside there (lock
        file, work tree, git status unchanged)."""
        exp = stop_after_start_rows(self)
        put(self.repo / "pkg" / "call.json", '{"partly')
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "a file the closer must never move")
        link = exp / "raw" / f"{exp.name}__house_operation__r1__general__t1"
        if not directory_link(link, self.repo / "pkg"):
            self.skipTest("no directory link can be made here (mklink /J and symlink refused)")
        self.addCleanup(remove_directory_link, link)
        lock, before = exp / "ledger-lines.json.lock", self.tree_hash()
        held = lock.read_bytes()
        with self.assertRaises(ValueError) as caught:
            operation.settle_aborted(cfg.load_settings(self.project), 0)
        self.assertIn("would write to the work tree", str(caught.exception))
        self.assertEqual(
            (git(self.repo, "status", "--porcelain"), self.tree_hash(), lock.read_bytes()), ("", before, held)
        )


def directory_link(link: Path, target: Path) -> bool:
    """A directory link ``link`` -> ``target``: a junction under Windows (no rights needed), else a symlink."""
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        return (
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True).returncode == 0
        )
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        return False
    return True


def remove_directory_link(link: Path) -> None:
    """Remove the link itself, never its target: a symlink with ``unlink``, a Windows junction with ``rmdir``."""
    if os.path.islink(link):
        os.unlink(link)
    elif os.path.lexists(link):
        os.rmdir(link)


def crash_at(name_part, skip=0):
    """A ``write_json`` of the operation module that ends the process (an exception) at the write of a file whose path
    contains ``name_part``, after ``skip`` such writes went through."""
    real, seen = operation.write_json, []

    def write(path, data):
        if name_part in str(path):
            seen.append(path)
            if len(seen) > skip:
                raise RuntimeError(f"process ended before {Path(path).name}")
        return real(path, data)

    return mock.patch.object(operation, "write_json", write)


class ResumableCloseTests(OperationBase):
    def interrupted(self, name_part, skip=0):
        with crash_at(name_part, skip), self.assertRaises(RuntimeError):
            self.stage()
        exp = next(p for p in (self.project / "out").iterdir() if p.name.startswith("op-"))
        return exp, cfg.load_settings(self.project)

    def kinds(self, exp, kind):
        return [r for r in scoring_rows(self.ledger_path, exp) if r["record_type"] == kind]

    def booked(self, exp):
        """Every row of the experiment in the ledger itself (not only those named in ledger-lines.json)."""
        return [json.loads(x) for x in self.ledger_path.read_text(encoding="utf-8").splitlines() if exp.name in x]

    def test_a_stop_after_the_start_rows_keeps_the_planned_reviewer(self):
        """Integration: plan.json stands before the first start row; after a stop after the start rows and a later
        change of model and time limit, the closed experiment (plan, run row, package report) carries the original model
        and the original time limit."""
        exp = stop_after_start_rows(self)
        original = json.loads((self.project / "review-metrics.json").read_text(encoding="utf-8"))["reviewer"]
        self.write_settings(reviewer=original | {"model": "other-model", "timeout_s": 999})
        s = cfg.load_settings(self.project)
        self.assertEqual(operation.settle_aborted(s), [])  # younger than the planned 60 s + 60 s
        self.assertEqual(operation.settle_aborted(s, 0), [exp.name])
        plan = read_json(exp / "plan.json")
        self.assertEqual(
            (plan["reviewer"]["model"], plan["timeout_s"], plan.get("reconstructed")), ("gpt-6-astra", 60, None)
        )
        self.assertEqual(
            [(r["run_status"], r["reviewer_model"]) for r in self.kinds(exp, "run")], [("aborted", "gpt-6-astra")]
        )
        self.assertEqual(operation.package_row(s, exp)["reviewer"], "modelquorum-codex/gpt-6-astra/high")
        self.assertEqual(ledger.verify(self.ledger_path), [])

    def test_a_run_without_reviewer_result_shows_no_start_from_the_plan(self):
        """Functional (required case 5): an operation experiment without a reviewer result (closed as aborted): run row
        with start and end null and status not_observed, package report `Start: not_observed`; the time of the plan
        stands under its own name (planned_at)."""
        exp = stop_after_start_rows(self)
        s = cfg.load_settings(self.project)
        self.assertEqual(operation.settle_aborted(s, 0), [exp.name])
        run = self.kinds(exp, "run")[0]
        self.assertEqual((run["started_at"], run["finished_at"]), (None, None))
        self.assertEqual((run["status"]["started_at"], run["status"]["finished_at"]), ("not_observed", "not_observed"))
        row = operation.package_row(s, exp)
        self.assertEqual(
            (row["started_at"], row["planned_at"]), ("not_observed", read_json(exp / "plan.json")["written_at"])
        )
        self.assertIn("Start: not_observed", report.render_package(row))

    def test_compatibility_a_run_file_of_the_operation_path_loads_in_the_result_check(self):
        """Functional (required case 6, compatibility): the run file of an operation experiment passes the check of
        results unchanged (ids `<call_id>-f…`, run_id of the run)."""
        done = self.stage()
        exp = self.project / "out" / done["experiment_id"]
        results = scoring.load_results(exp, read_json(exp / "plan.json"))
        self.assertEqual(len(results[done["run_id"]]["findings"]), 2)

    def test_an_unreadable_plan_with_start_rows_is_aborted_without_a_reviewer(self):
        """Integration: plan.json written only in part, start rows in the ledger: the plan counts as missing (set aside
        as .broken), the experiment becomes `aborted` `plan missing` without a reviewer assigned and without a value
        from the settings; the minimum age is then one hour."""
        exp = stop_after_start_rows(self)
        (exp / "plan.json").write_bytes(b'{"experiment_id": "op-')
        s = cfg.load_settings(self.project)
        self.assertEqual(operation.settle_aborted(s), [])  # no time limit known: one hour
        self.assertEqual(operation.settle_aborted(s, 0), [exp.name])
        plan = read_json(exp / "plan.json")
        self.assertEqual(
            (plan["plan_missing"], plan["timeout_s"], plan["reviewer"]["model"], plan["package"]),
            (True, None, None, "P3c"),
        )
        self.assertEqual((exp / "plan.json.broken").read_bytes(), b'{"experiment_id": "op-')
        run = read_json(exp / "runs" / f"{exp.name}__house_operation__r1.json")
        self.assertEqual((run["run_status"], run["abort_reason"]), ("aborted", operation.PLAN_MISSING))
        self.assertIn("plan.json was unreadable", " ".join(run["repaired"]))
        self.assertEqual(
            [(r["reviewer_provider"], r["reviewer_model"]) for r in self.kinds(exp, "run")], [(None, None)]
        )
        self.assertEqual(operation.package_row(s, exp)["reviewer"], "unknown")
        self.assertEqual(ledger.verify(self.ledger_path), [])

    def test_a_stop_between_the_first_row_and_its_index_is_found_again(self):
        """Integration: stop after the experiment row was appended and before ledger-lines.json exists: the next closing
        finds the row in the ledger, builds the index and closes as aborted; no row twice."""
        exp, s = self.interrupted("ledger-lines.json")
        self.assertFalse((exp / "ledger-lines.json").exists())
        self.assertEqual([r["record_type"] for r in self.booked(exp)], ["experiment"])
        self.assertEqual(operation.settle_aborted(s, 0), [exp.name])
        self.assertEqual([r["record_type"] for r in self.booked(exp)], ["experiment", "run"])
        self.assertEqual(sorted(read_json(exp / "ledger-lines.json")), sorted(r["line_hash"] for r in self.booked(exp)))
        self.assertEqual(operation.package_row(s, exp)["run_status"], "aborted")
        self.assertEqual(ledger.verify(self.ledger_path), [])

    def test_a_stop_between_a_result_row_and_its_index_adds_no_double_row(self):
        """Integration: stop after the first finding row was appended and before its hash stands in ledger-lines.json:
        the resumption adds the hash and appends only the missing rows."""
        exp, s = self.interrupted("ledger-lines.json", skip=3)
        self.assertEqual([r["record_type"] for r in self.booked(exp)], ["experiment", "case", "run", "finding"])
        self.assertEqual(len(read_json(exp / "ledger-lines.json")), 3)
        self.assertEqual(operation.settle_aborted(s, 0), [exp.name])
        self.assertEqual(
            [r["record_type"] for r in self.booked(exp)], ["experiment", "case", "run", "finding", "finding", "effort"]
        )
        self.assertEqual(sorted(read_json(exp / "ledger-lines.json")), sorted(r["line_hash"] for r in self.booked(exp)))
        self.assertEqual(ledger.verify(self.ledger_path), [])

    def test_a_partly_written_run_file_counts_as_missing_and_is_repaired(self):
        """Integration: a run file written only in part is no mark of a closed experiment: the report shows `open`, the
        next closing sets it aside as .broken, writes it anew (reason in `repaired`) and appends no row twice."""
        exp, s = self.interrupted(f"{os.sep}runs{os.sep}")
        path = exp / "runs" / f"{exp.name}__house_operation__r1.json"
        put(path, '{"run_id": "op-')
        self.assertEqual(operation.package_row(s, exp)["run_status"], "open")
        counts = {k: len(self.kinds(exp, k)) for k in ("run", "finding", "effort")}
        self.assertEqual(operation.settle_aborted(s, 0), [exp.name])
        run = read_json(path)
        self.assertEqual((run["run_status"], len(run["calls"])), ("completed", 1))
        self.assertIn(f"{path.name} was unreadable", " ".join(run["repaired"]))
        self.assertEqual(path.with_name(path.name + ".broken").read_text(encoding="utf-8"), '{"run_id": "op-')
        self.assertEqual({k: len(self.kinds(exp, k)) for k in ("run", "finding", "effort")}, counts)
        self.assertEqual(len(self.booked(exp)), len(read_json(exp / "ledger-lines.json")))

    def test_a_stop_after_the_rows_before_the_run_file_is_resumed_without_double_rows(self):
        """Integration: stop after the result rows and before the run file: the next closing writes the run file
        (completed, with the findings), the rows stand exactly once."""
        exp, s = self.interrupted(f"{os.sep}runs{os.sep}")
        self.assertFalse((exp / "runs").exists())
        self.assertEqual(operation.package_row(s, exp)["run_status"], "open")
        counts = {k: len(self.kinds(exp, k)) for k in ("run", "finding", "effort")}
        self.assertEqual(counts, {"run": 1, "finding": 2, "effort": 1})
        self.assertEqual(operation.settle_aborted(s, 0), [exp.name])
        run = read_json(exp / "runs" / f"{exp.name}__house_operation__r1.json")
        self.assertEqual((run["run_status"], len(run["calls"])), ("completed", 1))
        self.assertEqual({k: len(self.kinds(exp, k)) for k in ("run", "finding", "effort")}, counts)
        self.assertEqual(operation.package_row(s, exp)["severities"], {"high": 1, "medium": 1, "low": 0})
        self.assertEqual(ledger.verify(self.ledger_path), [])

    def test_a_stop_in_the_middle_of_the_rows_adds_only_the_missing_ones(self):
        """Integration: stop after the run row (finding rows missing): the resumption adds exactly the missing rows."""
        real, calls = operation.ledger.append, []

        def flaky(path, rec, *a):
            calls.append(rec["record_type"])
            if calls.count("finding") == 1 and rec["record_type"] == "finding":
                raise RuntimeError("process ended")
            return real(path, rec, *a)

        with mock.patch.object(operation.ledger, "append", flaky), self.assertRaises(RuntimeError):
            self.stage()
        exp = next(p for p in (self.project / "out").iterdir() if p.name.startswith("op-"))
        s = cfg.load_settings(self.project)
        self.assertEqual((len(self.kinds(exp, "run")), len(self.kinds(exp, "finding"))), (1, 0))
        operation.settle_aborted(s, 0)
        self.assertEqual(
            {k: len(self.kinds(exp, k)) for k in ("run", "finding", "effort")}, {"run": 1, "finding": 2, "effort": 1}
        )

    def test_two_closers_at_once_wait_for_each_other_and_lose_no_line(self):
        """Integration: two closing processes on the same experiment meet at a start barrier; the second asks for the
        lock of the experiment while the first holds it, and gets it only after the first has released it (time stamps);
        after that exactly one run row, ledger-lines.json equal to the ledger, ledger valid."""
        exp, s = stop_after_start_rows(self), cfg.load_settings(self.project)
        stamps = self.tmp / "stamps"
        stamps.mkdir()
        code = "import sys; from modelledger.tests.opfix import settle_child; settle_child(*sys.argv[1:])"
        scripts = Path(__file__).resolve().parents[2]
        procs = [
            subprocess.Popen(
                [sys.executable, "-B", "-c", code, str(self.project), str(stamps), n],
                cwd=scripts,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for n in ("1", "2")
        ]
        outs = [p.communicate(timeout=120) for p in procs]
        self.assertEqual([p.returncode for p in procs], [0, 0], outs)
        self.assertEqual(sorted(o[0].strip() for o in outs), sorted(["[]", f"['{exp.name}']"]))
        events = [
            {
                e["event"]: e["t"]
                for e in map(json.loads, (stamps / f"stamps-{n}.jsonl").read_text(encoding="utf-8").splitlines())
            }
            for n in ("1", "2")
        ]
        first, second = sorted(events, key=lambda e: e["enter"])
        self.assertLess(second["want"], first["leave"])  # the second closer asked while the first held the lock
        self.assertGreaterEqual(second["enter"], first["leave"])  # and got it only after the first let go
        self.assertEqual(operation.settle_aborted(s, 0), [])
        lines = read_json(exp / "ledger-lines.json")
        booked = [
            json.loads(x)["line_hash"]
            for x in self.ledger_path.read_text(encoding="utf-8").splitlines()
            if exp.name in x
        ]
        self.assertEqual((sorted(lines), len(self.kinds(exp, "run"))), (sorted(booked), 1))
        self.assertEqual(ledger.verify(self.ledger_path), [])


class SettingsAndContractTests(OperationBase):
    def test_project_repo_and_areas_are_validated(self):
        """Unit: project and repo are text or None, areas a list of [prefix, area] pairs; the first fitting prefix
        wins."""
        s = cfg.load_settings(self.project)
        self.assertEqual((s["project"], s["repo"], s["areas"]), ("demo", "mini", [["pkg", "pkg-area"]]))
        for bad in ({"areas": [["pkg"]]}, {"areas": "pkg"}, {"areas": [["", "x"]]}, {"project": ""}, {"repo": 3}):
            with self.subTest(bad=bad):
                self.write_settings(**bad)
                with self.assertRaises(ValueError):
                    cfg.load_settings(self.project)
        areas = [["pkg/sub", "deep"], ["pkg", "wide"], ["pk", "short"]]
        self.assertEqual(cfg.area_of(areas, ["pkg/x.py"]), "wide")
        self.assertEqual(cfg.area_of(areas, ["pkg/sub/x.py", "pkg/y.py"]), "deep")
        self.assertEqual(cfg.area_of(areas, ["pkgx/y.py", "other.py"]), "unassigned")

    def test_the_operation_arm_is_bound_to_the_operation_comparison(self):
        """Functional: house_operation runs only in operation, is no default of arms, and the operation case passes
        validate_record."""
        pipeline._check_arms(["house_operation"], "operation")
        with self.assertRaises(ValueError):
            pipeline._check_arms(["house_operation"], "course")
        self.assertNotIn("house_operation", cfg.load_settings(self.project)["arms"])
        self.assertEqual(c.validate_record(c.EXAMPLE_OPERATION_CASE, "operation"), [])
        self.assertNotEqual(c.validate_record(c.EXAMPLE_OPERATION_CASE, "course"), [])

    def test_retired_cases_are_not_loaded_by_the_run_inputs(self):
        """Functional (retired cases): `_load_inputs` leaves out cases with case_status retired in the reference."""
        from modelledger.tests.test_integration import REFS, demo_tree

        root = demo_tree(self.tmp / "demo-project")
        refs = self.tmp / "refs"
        import shutil

        shutil.copytree(REFS, refs)
        data = read_json(refs / "demo-03.json")
        data["case_status"] = "retired"
        write_json(refs / "demo-03.json", data)
        cases, _, _ = pipeline._load_inputs(cfg.load_settings(root), refs)
        self.assertEqual(sorted(cases), ["demo-01", "demo-02"])


if __name__ == "__main__":
    unittest.main()
