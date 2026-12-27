"""The error channel of the blocks of F1 (P3f F1 fix rounds 1 and 2): a malformed input ends in the promised channel,
never in a technical exception.

Method: ``malformed.mutations`` replaces every node of a small valid input in turn by ten plain values and nine hostile
ones (-1, 10**400, 10**5000, infinity, minus infinity, NaN, a lone surrogate, 100 000 characters, a list nested 100 000
deep) and removes every key and list item once; each mutation goes through the block. A block that reads a file gets
the mutation as JSON text, written as it can stand in a file. The call may end without an exception (the mutation can
be a valid input) or in the channel the block promises (table of the work order); any other exception fails the test
with the label of the mutation and the exception type. The root form of every block has its own explicit test, because
an input that is accepted although it is invalid (``operative_summary({})``) is not caught by a series. The series for
``score`` and ``report --compare`` run through the real way (``score_all``, ``main``).

Fix round 4: on the file-based ways (``score_all`` with ``evaluate``, ``report --compare``, ``ledger.append``,
``casebuild from-review``) the output of the unmutated input is in place before every mutation; a refusal must leave
that output place byte for byte as it was and (where the work order promises it) name a file of the attempt; an
accepted mutation must give a result without a number that is not finite, also not as text.

Fix round 5: every series runs through ``malformed.series`` from its row of ``malformed.PROMISE`` (the table of
CONTRACTS “Scope of the promise”), which enforces exactly the checks the row declares. A wrapper here only writes the
input and hands each block call to ``attempt``; a refusal that is no exception is ``malformed.Rejected`` carrying the
message (for an exit 1 the text after ``error: ``), an accepted call returns a ``malformed.Outcome``.
"""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from modelledger import __main__ as cli
from modelledger import casebuild, ledger, matching, metrics, pipeline, report, scoring
from modelledger import settings as cfg
from modelledger.tests import malformed
from modelledger.tests.fixtures import unchained
from modelledger.tests.scripted_reviewer import complete_record
from modelledger.tests.test_casebuild import ReviewFixture, put_json, run_tool
from modelledger.tests.test_integration import REFS, demo_tree, prepare, write_text
from modelledger.tests.test_matching import asg, fnd, ref


class TempCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)


def score_and_evaluate(root: Path, experiment: str, refs: Path, attempt, evaluated: dict = None) -> None:
    """``score_all`` and then ``evaluate`` (package ``e1``) of ``experiment``, each through ``attempt`` of a series:
    an accepted ``score_all`` hands in its return value and ``scores.json`` (parsed and as text), an accepted
    ``evaluate`` its return value and the package files (the two JSON files parsed, all three as text). ``evaluated``
    counts how often ``evaluate`` was accepted and refused."""
    exp = root / "out" / experiment

    def score():
        scores = pipeline.score_all(root, experiment, references=refs)
        text = (exp / "scores.json").read_text(encoding="utf-8")
        return malformed.Outcome(values=(scores, json.loads(text)), texts=(text,))

    def evaluate():
        package = scoring.evaluate(root, experiment, refs, exp / "assignments.json", "e1")
        texts = [
            (exp / "evaluations" / name).read_text(encoding="utf-8")
            for name in ("e1.json", "e1.scores.json", "e1.report.md")
        ]
        return malformed.Outcome(values=(package, json.loads(texts[0]), json.loads(texts[1])), texts=texts)

    attempt(score)
    done = attempt(evaluate)
    if evaluated is not None:
        evaluated["refused" if done is None else "accepted"] += 1


def appended(path: Path, record) -> malformed.Outcome:
    """``ledger.append`` of ``record`` to ``path``; the outcome is the line it wrote (parsed and as text) and the hash
    it returned (fix round 5, F1R5-1: an accepted record is checked where it was written)."""
    before = path.read_bytes() if path.exists() else b""
    line_hash = ledger.append(path, record, wait_seconds=1.0)
    line = path.read_bytes()[len(before) :].decode("utf-8")
    return malformed.Outcome(values=(json.loads(line),), texts=(line, line_hash))


# --- ledger -----------------------------------------------------------------------------------------------------------


class LedgerChannelTests(TempCase):
    def test_append_ends_in_ledger_error_and_writes_nothing(self):
        """Unit (row ledger.append): every single mutation of a valid record to a new and to an existing ledger:
        accepted with the written row and the return value checked, or LedgerError that names the ledger; on a refusal
        the output place (existing ledger with a valid row, empty folder of the new one) is byte-identical; both ledgers
        decide alike."""
        folder, fresh = self.tmp / "existing", self.tmp / "fresh"
        folder.mkdir()
        fresh.mkdir()
        kept, path = folder / "l.jsonl", fresh / "l.jsonl"
        ledger.append(kept, unchained("experiment", experiment_id="first"))

        def call(record, attempt):
            new = attempt(lambda: appended(path, record))
            old = attempt(lambda: appended(kept, record))
            if (new is None) != (old is None):
                raise AssertionError("a new and an existing ledger decide differently")

        # the lock files stay by design and take the holder's info on each lock: the builder leaves them out
        malformed.series(
            "ledger.append",
            unchained("experiment"),
            call,
            places=malformed.ledger_place(kept, path),
            names=(str(path), str(kept)),
        )

    def test_f1r5_1_a_number_no_float_can_hold_is_refused_by_append(self):
        """Unit (counter case, verbatim): planned_runs := 10**400 with the valid status measured, likewise infinity, NaN
        and 10**400 deep in a free text field: append ends with LedgerError that names the ledger; nothing written, lock
        free."""
        path = self.tmp / "l.jsonl"
        ledger.append(path, unchained("experiment", experiment_id="first"))
        before = path.read_bytes()
        for name, record in (
            ("planned_runs 10**400", unchained("experiment", planned_runs=10**400)),
            ("planned_runs inf", unchained("experiment", planned_runs=float("inf"))),
            ("hypothesis nan", unchained("experiment", hypothesis=float("nan"))),
            ("deep 10**400", unchained("experiment", constraints={"n": [10**400]})),
        ):
            with self.subTest(name):
                with self.assertRaises(ledger.LedgerError) as caught:
                    ledger.append(path, record, wait_seconds=1.0)
                self.assertIn(str(path), str(caught.exception))
                self.assertEqual(path.read_bytes(), before)
        ledger.append(path, unchained("experiment", experiment_id="after"), wait_seconds=1.0)  # the lock is free

    def test_f1r5_1_a_number_append_never_writes_is_refused_by_the_reader(self):
        """Unit (counter case, verbatim): second ledger row with planned_runs := Infinity, likewise -Infinity, NaN,
        1e400 and 10**400 as digits: read_records ends with LedgerError that names the file and line 2; verify names the
        line in the problem list."""
        path = self.tmp / "l.jsonl"
        ledger.append(path, unchained("experiment", experiment_id="first"))
        first = path.read_bytes()
        for raw in ("Infinity", "-Infinity", "NaN", "1e400", "1" + "0" * 400):
            with self.subTest(raw=raw[:12]):
                line = json.dumps(unchained("experiment", planned_runs="@n@")).replace('"@n@"', raw)
                path.write_bytes(first + line.encode("utf-8") + b"\n")
                with self.assertRaises(ledger.LedgerError) as caught:
                    ledger.read_records(path)
                self.assertIn(str(path), str(caught.exception))
                self.assertIn("line 2", str(caught.exception))
                self.assertTrue(
                    any(p.startswith("line 2: ") and "finite" in p for p in ledger.verify(path)), ledger.verify(path)
                )

    def test_f1r5_2_append_names_the_ledger_for_every_refusal_of_the_input_check(self):
        """Unit (counter case, verbatim): root None, list, text; a record that validate_record rejects: LedgerError that
        names the ledger file."""
        path = self.tmp / "l.jsonl"
        for name, record in (
            ("None", None),
            ("list", []),
            ("text", "x"),
            ("unknown field", unchained("experiment", bogus=1)),
        ):
            with self.subTest(name):
                with self.assertRaises(ledger.LedgerError) as caught:
                    ledger.append(path, record, wait_seconds=1.0)
                self.assertIn(str(path), str(caught.exception))

    def test_append_refuses_what_the_serializer_cannot_take(self):
        """Unit: number beyond the digit limit, very deep nesting, cyclic record, single surrogate in the value and as
        an existing prev_hash: LedgerError, file byte-identical, lock free (a following append succeeds)."""
        path = self.tmp / "l.jsonl"
        ledger.append(path, unchained("experiment", experiment_id="first"))
        cyclic = {}
        cyclic["self"] = cyclic
        deep = []
        for _ in range(5000):
            deep = [deep]
        bad = {
            "huge int": unchained("experiment", constraints={"n": 10**5000}),
            "very deep": unchained("experiment", constraints={"d": deep}),
            "cyclic": unchained("experiment", constraints=cyclic),
            "surrogate": unchained("experiment", hypothesis="a\ud800"),
        }
        before = path.read_bytes()
        for name, record in bad.items():
            with self.subTest(name):
                with self.assertRaises(ledger.LedgerError):
                    ledger.append(path, record, wait_seconds=1.0)
                self.assertEqual(path.read_bytes(), before)
        ledger.append(path, unchained("experiment", experiment_id="after"), wait_seconds=1.0)  # the lock is free
        foreign = self.tmp / "f.jsonl"  # an existing line whose chain field is a lone surrogate
        foreign.write_bytes(b'{"line_hash":"\\ud800","record_type":"experiment"}\n')
        before = foreign.read_bytes()
        with self.assertRaises(ledger.LedgerError):
            ledger.append(foreign, unchained("experiment"), wait_seconds=1.0)
        self.assertEqual(foreign.read_bytes(), before)

    def test_a_key_that_cannot_be_shown_is_a_ledger_error(self):
        """Unit: a key that is no string and whose display would itself fail (10**5000), likewise 10**400, 1.5, None:
        LedgerError that names the key as no text; nothing written, lock free."""
        path = self.tmp / "l.jsonl"
        for name, key in (("10**5000", 10**5000), ("10**400", 10**400), ("1.5", 1.5), ("None", None)):
            with self.subTest(key=name):
                with self.assertRaises(ledger.LedgerError) as caught:
                    ledger.append(path, unchained("experiment", constraints={key: None}), wait_seconds=1.0)
                self.assertIn("is not text", str(caught.exception))
                self.assertFalse(path.exists())
        ledger.append(path, unchained("experiment"), wait_seconds=1.0)  # the lock is free

    def test_a_deeply_nested_record_that_can_be_written_is_accepted(self):
        """Unit: there is no fixed depth limit: 150 nested lists in a free text field are a record that can be
        written."""
        deep = []
        for _ in range(150):
            deep = [deep]
        path = self.tmp / "l.jsonl"
        ledger.append(path, unchained("experiment", constraints={"d": deep}))
        self.assertEqual(ledger.verify(path), [])
        self.assertEqual(len(ledger.read_records(path)), 1)

    def test_readers_end_in_the_channel_for_every_mutated_line(self):
        """Unit (rows ledger.read_records, ledger.verify): every single mutation of a valid row as the second row of the
        ledger: read_records delivers records without a number that is not finite, or LedgerError with the file name;
        verify a problem list or none, never an exception."""
        path = self.tmp / "l.jsonl"
        ledger.append(path, unchained("experiment", experiment_id="first"))
        ledger.append(path, unchained("experiment", experiment_id="second"))
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        valid = json.loads(lines[1])
        target = self.tmp / "m.jsonl"

        def write(text):
            target.write_text(lines[0] + text + "\n", encoding="utf-8", newline="")

        def read(text, attempt):
            write(text)
            attempt(lambda: malformed.Outcome(values=(ledger.read_records(target),)))

        def verify(text, attempt):
            write(text)

            def run():
                problems = ledger.verify(target)
                if problems:
                    raise malformed.Rejected("; ".join(problems))

            attempt(run)

        malformed.series("ledger.read_records", valid, read, names=(str(target),), as_text=True)
        malformed.series("ledger.verify", valid, verify, as_text=True)

    def test_files_that_are_deep_or_not_utf8_end_in_the_channel(self):
        """Unit: very deeply nested JSON and invalid UTF-8 as a row: read_records LedgerError with file name and line,
        verify a list."""
        for name, data in (("deep", b"[" * 100000 + b"]" * 100000 + b"\n"), ("not utf-8", b"\xff\xfe{}\n")):
            with self.subTest(name):
                path = self.tmp / f"{name}.jsonl"
                path.write_bytes(data)
                with self.assertRaises(ledger.LedgerError) as caught:
                    ledger.read_records(path)
                self.assertIn(str(path), str(caught.exception))
                self.assertIn("line 1", str(caught.exception))
                self.assertTrue(ledger.verify(path))


# --- matching and metrics ---------------------------------------------------------------------------------------------


def triple():
    return {
        "findings": [fnd(1), fnd(2)],
        "reference": ref("D1"),
        "assignments": [asg(1), asg(2, duplicate_of="r-f001")],
    }


class MatchingChannelTests(TempCase):
    def parts(self, mutated):
        t = mutated if isinstance(mutated, dict) else {}
        return t.get("findings"), t.get("reference"), t.get("assignments")

    def test_validate_assignments_never_raises(self):
        """Unit (row matching.validate_assignments): every single mutation of findings, reference and assignments:
        validate_assignments delivers a list of error texts, never an exception."""

        def call(mutated, attempt):
            def run():
                out = matching.validate_assignments(*self.parts(mutated))
                if not (isinstance(out, list) and all(isinstance(x, str) for x in out)):
                    raise AssertionError("the answer is no list of texts")
                if out:
                    raise malformed.Rejected("; ".join(out))

            attempt(run)

        malformed.series("matching.validate_assignments", triple(), call)

    def test_counts_ends_in_value_error(self):
        """Unit (row matching.counts): the same mutations: counts ends with numbers, none of them not finite, or with
        ValueError, in both counting modes."""

        def call(mutated, attempt):
            for mode in ("course", "contract"):
                attempt(lambda mode=mode: malformed.Outcome(values=(matching.counts(*self.parts(mutated), mode),)))

        malformed.series("matching.counts", triple(), call)

    def test_the_roots_are_checked(self):
        """Unit: root form: findings, reference, assignments each no container of the needed form: an error text
        (validate) and ValueError (counts); the valid empty input stays valid."""
        good = triple()
        for name, args in (
            ("findings None", (None, good["reference"], [])),
            ("findings dict", ({}, good["reference"], [])),
            ("reference list", ([], [], [])),
            ("reference no defects", ([], {}, [])),
            ("assignments None", ([], good["reference"], None)),
            ("assignments dict", ([], good["reference"], {})),
        ):
            with self.subTest(name):
                self.assertTrue(matching.validate_assignments(*args))
                with self.assertRaises(ValueError):
                    matching.counts(*args, "course")
        self.assertEqual(matching.validate_assignments([], ref(), []), [])

    def test_an_assessment_that_cannot_be_shown_is_an_error_text(self):
        """Unit: assessment of an otherwise valid assignment as 10**5000, 10**400, very deep list, list, object, number:
        validate_assignments delivers error texts that name assessment (no exception); counts ends with ValueError."""
        deep = []
        for _ in range(100000):
            deep = [deep]
        for name, value in (
            ("10**5000", 10**5000),
            ("10**400", 10**400),
            ("deep list", deep),
            ("list", ["x"]),
            ("object", {"x": 1}),
            ("number", 1.5),
        ):
            with self.subTest(assessment=name):
                t = triple()
                t["assignments"][0]["assessment"] = value
                errors = matching.validate_assignments(t["findings"], t["reference"], t["assignments"])
                self.assertTrue(errors and any("assessment" in e for e in errors), errors)
                with self.assertRaises(ValueError):
                    matching.counts(t["findings"], t["reference"], t["assignments"], "course")

    def test_load_assignments_ends_in_value_error(self):
        """Unit: every single mutation of a valid assignment file (as a file): ValueError with the file name, or
        accepted."""
        path = self.tmp / "a.json"

        def call(text, attempt):
            path.write_text(text, encoding="utf-8")
            attempt(lambda: malformed.Outcome(values=(matching.load_assignments(path),)))

        malformed.series(
            "matching.load_assignments", [asg(1), asg(2, duplicate_of="r-f001")], call, names=(str(path),), as_text=True
        )

    def test_load_assignments_deep_and_not_utf8_files(self):
        """Unit: very deep JSON and invalid UTF-8: ValueError with the file name."""
        for name, data in (("deep", b"[" * 100000 + b"]" * 100000), ("not utf-8", b"[\xff]")):
            with self.subTest(name):
                path = self.tmp / f"{name}.json"
                path.write_bytes(data)
                with self.assertRaises(ValueError) as caught:
                    matching.load_assignments(path)
                self.assertIn(str(path), str(caught.exception))


def planned_run(run_id="r1"):
    return {
        "run_id": run_id,
        "case_id": "c",
        "variant": "a",
        "run_status": "completed",
        "expected": 1,
        "hits": 1,
        "partial": False,
    }


class MetricsChannelTests(unittest.TestCase):
    def test_operative_summary_ends_in_value_error(self):
        """Unit (row metrics.operative_summary): every single mutation of a valid list of runs: ValueError or a summary
        without a number that is not finite."""

        def call(runs, attempt):
            attempt(lambda: malformed.Outcome(values=(metrics.operative_summary(runs),)))

        malformed.series("metrics.operative_summary", [planned_run()], call)

    def test_the_root_must_be_a_list(self):
        """Unit: root None, object, string, number: ValueError (never an exception of another kind, never a summary that
        only seems valid); the empty list stays valid."""
        for bad in (None, {}, {"run_id": "r"}, "runs", 3, 1.5, True):
            with self.subTest(root=bad), self.assertRaises(ValueError):
                metrics.operative_summary(bad)
        self.assertEqual(metrics.operative_summary([])["planned"], 0)


# --- scoring: the real way (score_all) --------------------------------------------------------------------------------


class ScoringChannelTests(TempCase):
    """One case, one run, a retried second attempt: run file, ``.t2`` file, ``retries.json`` and the assignments file of
    this experiment are mutated; every mutation goes through ``score_all``."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = demo_tree(Path(cls._tmp.name) / "project")
        for case in ("demo-01", "demo-03"):
            shutil.rmtree(cls.root / "cases" / case)
        (cls.root / "replay" / "demo-02__l4_diff_only.txt").rename(Path(cls._tmp.name) / "answer.txt")
        cls.exp = prepare(cls.root, "e", ["l4_diff_only"], assignments=[])
        shutil.copyfile(Path(cls._tmp.name) / "answer.txt", cls.root / "replay" / "demo-02__l4_diff_only.txt")
        pipeline.retry_failed(cls.root, "e", references=REFS)
        runs = cls.exp / "runs"
        cls.files = {
            "run": runs / "demo-02__l4_diff_only__r1.json",
            "retry": runs / "demo-02__l4_diff_only__r1.t2.json",
            "retries": cls.exp / "retries.json",
            "assignments": cls.exp / "assignments.json",
            "plan": cls.exp / "plan.json",
        }
        first = json.loads(cls.files["retry"].read_text(encoding="utf-8"))
        ids = [f["finding_id"] for f in first["calls"][0]["findings"]]
        write_text(
            cls.files["assignments"],
            json.dumps(
                [asg(1) | {"finding_id": ids[0], "defect_id": "D1"}]
                + [asg(2) | {"finding_id": ids[1], "defect_id": "D1", "duplicate_of": ids[0]}]
            ),
        )
        scoring.write_json(cls.exp / "plan.json", json.loads((cls.exp / "plan.json").read_text(encoding="utf-8")))
        cls.valid = {k: json.loads(p.read_text(encoding="utf-8")) for k, p in cls.files.items()}
        # fix round 4: the output place holds a valid output of the unmutated input (scores.json and the package e0)
        # before every mutation; every file name of the attempt may be the one a refusal names
        pipeline.score_all(cls.root, "e", references=REFS)
        scoring.evaluate(cls.root, "e", REFS, cls.exp / "assignments.json", "e0")
        cls.places = malformed.run_place(cls.exp)
        cls.saved = malformed.outputs(cls.places)
        cls.names = sorted(
            {p.name for p in cls.exp.rglob("*") if p.is_file()} | {"e1.json", "e1.scores.json", "e1.report.md"}
        )

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def score(self):
        return pipeline.score_all(self.root, "e", references=REFS)

    def score_and_evaluate(self, attempt):
        """The two file-based ways of the evaluation over the current files, each through ``attempt``: ``score_all``
        and ``evaluate`` (package ``e1``); an accepted call hands in ``scores.json`` or the package files, parsed and as
        text, and the return value."""
        score_and_evaluate(self.root, "e", REFS, attempt, self.evaluated)

    def test_f1r4_1_a_text_that_cannot_be_encoded_leaves_scores_json_and_the_package_as_they_were(self):
        """Integration (counter case, verbatim): valid experiment, score_all writes scores.json; then
        plan.reviewer.model is the single surrogate \\ud800: a repeated score_all ends with ValueError that names
        scores.json, scores.json is byte-identical; evaluate ends with ValueError with the file name and creates no
        file, nor a package folder that was not there before."""
        path = self.files["plan"]
        malformed.restore(self.places, self.saved)
        try:
            self.score()
            before = (self.exp / "scores.json").read_bytes()
            plan = json.loads(json.dumps(self.valid["plan"]))
            plan["reviewer"]["model"] = "\ud800"
            write_text(path, json.dumps(plan))  # ASCII JSON: the surrogate stands as \ud800 in the file
            with self.assertRaises(ValueError) as caught:
                self.score()
            self.assertIn("scores.json", str(caught.exception))
            self.assertEqual((self.exp / "scores.json").read_bytes(), before)
            state = malformed.outputs(self.places, (path,))
            with self.assertRaises(ValueError) as caught:
                scoring.evaluate(self.root, "e", REFS, self.exp / "assignments.json", "e1")
            self.assertTrue(
                malformed.names_a_file(str(caught.exception), ("e1.scores.json", "e1.report.md", "e1.json")),
                str(caught.exception),
            )
            self.assertEqual(malformed.changed(state, malformed.outputs(self.places, (path,))), [])
            shutil.rmtree(
                self.exp / "evaluations"
            )  # an experiment without a package: the folder does not come into being
            with self.assertRaises(ValueError):
                scoring.evaluate(self.root, "e", REFS, self.exp / "assignments.json", "e1")
            self.assertFalse((self.exp / "evaluations").exists())
        finally:
            write_text(path, json.dumps(self.valid["plan"]))
            malformed.restore(self.places, self.saved, (path,))

    def test_the_unmutated_experiment_is_valid(self):
        """Integration: the starting experiment (first attempt failed, second attempt completed) is scored."""
        self.assertEqual(len(self.score()["arms"]), 1)

    def test_the_named_forms_of_a_call_are_refused_with_the_file_name(self):
        """Integration: review_result as list, usage with a list as value, cost as string, start_record as list,
        start_context_chars as string, status unknown, session_link as list: ValueError with the file name before any
        processing."""
        cases = {
            "review_result list": lambda d: d["calls"][0].update(review_result=[1]),
            "usage value list": lambda d: d["calls"][0]["review_result"].update(usage={"input_tokens": []}),
            "cost text": lambda d: d["calls"][0]["review_result"].update(cost="1"),
            "start_record list": lambda d: d["calls"][0]["review_result"].update(start_record=[1]),
            "start_context_chars text": lambda d: d["calls"][0]["review_result"].update(
                start_record={"start_context_chars": "1"}
            ),
            "status unknown": lambda d: d["calls"][0].update(status="weird"),
            "session_link list": lambda d: d.update(session_link=[1]),
            "session_link call status": lambda d: d.update(
                session_link={"calls": [{"call_id": "x", "status": "pending"}]}
            ),
        }
        path = self.files["run"]
        try:
            for name, mutate in cases.items():
                with self.subTest(name):
                    data = json.loads(json.dumps(self.valid["run"]))
                    mutate(data)
                    write_text(path, json.dumps(data))
                    with self.assertRaises(ValueError) as caught:
                        self.score()
                    self.assertIn(path.name, str(caught.exception))
        finally:
            write_text(path, json.dumps(self.valid["run"]))

    def test_compatibility_t2_p11_is_chosen_under_parser_1_1(self):
        """Integration (compatibility): registered second attempt with `.t2.p11.json`: under parser 1.1 it is chosen and
        its findings (suffix __p11) are accepted; under parser 1.0 it stays with `.t2.json`."""
        run_id = "demo-02__l4_diff_only__r1"
        data = json.loads(self.files["retry"].read_text(encoding="utf-8"))
        for call in data["calls"]:
            for finding in call["findings"]:
                finding["finding_id"] += "__p11"
        data["parser_version"] = "1.1"
        target = self.files["retry"].with_name(f"{run_id}.t2.p11.json")
        write_text(target, json.dumps(data))
        try:
            plan = json.loads((self.exp / "plan.json").read_text(encoding="utf-8"))
            chosen = scoring.load_results(self.exp, plan, "1.1")[run_id]
            self.assertEqual(chosen["attempts"][-1]["file"], f"runs/{run_id}.t2.p11.json")
            ids = [f["finding_id"] for c in chosen["attempts"][-1]["calls"] for f in c["findings"]]
            self.assertTrue(ids and all(i.endswith("__p11") for i in ids))
            self.assertEqual(chosen["status"], "completed")
            kept = scoring.load_results(self.exp, plan, "1.0")[run_id]
            self.assertEqual(kept["attempts"][-1]["file"], f"runs/{run_id}.t2.json")
        finally:
            target.unlink()

    def mutate_file(self, key, valid=None, row=None):
        """Every mutation of ``valid`` (default: the stored file) written to the file of ``key``, then ``score_all`` and
        ``evaluate`` (``score_and_evaluate``), through the row ``score_all+evaluate/<key>`` of ``PROMISE``; the series
        brings the output place back to the output of the unmutated input before each mutation. The file is restored
        afterwards."""
        path = self.files[key]
        valid = self.valid[key] if valid is None else valid
        row = row or f"score_all+evaluate/{key}"
        self.evaluated = {"accepted": 0, "refused": 0}

        def call(text, attempt):
            write_text(path, text)
            self.score_and_evaluate(attempt)

        try:
            malformed.series(row, valid, call, places=self.places, exclude=(path,), names=self.names, as_text=True)
        finally:
            print(
                f"[series] {row}: evaluate accepted {self.evaluated['accepted']}, refused {self.evaluated['refused']}",
                file=sys.stderr,
            )
            write_text(path, json.dumps(self.valid[key]))
            malformed.restore(self.places, self.saved, (path,))

    def enriched_retry(self) -> dict:
        """The stored ``.t2`` file with a complete start record, consumption values, cost and session link in its call
        (a superset of the stored form: every node of the stored file is still a node here)."""
        data = json.loads(json.dumps(self.valid["retry"]))
        call = data["calls"][0]
        call["review_result"] = dict(call.get("review_result") or {})
        call["review_result"].update(
            cost=0.5,
            usage={
                "input_tokens": 100,
                "output_tokens": 10,
                "cache_write_tokens": 0,
                "cache_read_tokens": None,
                "reasoning_tokens": 3,
            },
            start_record=complete_record("x", start_context_chars=1200, evidence_gaps=["prompt snapshot"]),
        )
        data["session_link"] = {"status": "done", "calls": [{"call_id": call["call_id"], "status": "linked"}]}
        return data

    def test_probes_file(self):
        """Integration: every single mutation of probes.json in both forms (not applicable, as the replay reviewer
        writes it; applicable with both probes): score_all ends without an exception or with ValueError."""
        path = self.exp / "probes.json"
        stored = path.read_text(encoding="utf-8")
        applicable = {
            "written_at": "2026-11-10T10:00:00+00:00",
            "applicable": True,
            "passed": False,
            "isolation_hash": "a" * 64,
            "cli_version": "2.1.316",
            "isolation": {
                "passed": True,
                "reason": None,
                "run_status": "completed",
                "abort_reason": None,
                "session_ref": "s-1",
                "start_record": None,
            },
            "bait": {
                "passed": False,
                "reason": "bait found in the answer",
                "run_status": "completed",
                "abort_reason": None,
                "session_ref": "s-2",
                "start_record": None,
            },
        }
        self.files["probes"], self.valid["probes"] = path, json.loads(stored)
        try:
            self.mutate_file("probes")
            write_text(path, json.dumps(applicable))
            self.score()
            self.mutate_file("probes", applicable, "score_all+evaluate/probes applicable")
        finally:
            write_text(path, stored)
            del self.files["probes"], self.valid["probes"]

    def test_a_probes_file_of_another_form_names_itself(self):
        """Integration: probes.json with root list, without applicable, with isolation as list, with isolation_hash as
        number: ValueError that names probes.json, before any indexing."""
        path = self.exp / "probes.json"
        stored = path.read_text(encoding="utf-8")
        bad = {
            "root list": [],
            "no applicable": {"passed": None, "reason": None},
            "isolation list": {
                "applicable": True,
                "passed": True,
                "isolation_hash": None,
                "isolation": [],
                "bait": {"passed": True, "reason": None},
            },
            "hash number": {
                "applicable": True,
                "passed": True,
                "isolation_hash": 7,
                "isolation": {"passed": True, "reason": None},
                "bait": {"passed": True, "reason": None},
            },
        }
        try:
            for name, data in bad.items():
                with self.subTest(name):
                    write_text(path, json.dumps(data))
                    with self.assertRaises(ValueError) as caught:
                        self.score()
                    self.assertIn("probes.json", str(caught.exception))
        finally:
            write_text(path, stored)

    def test_ledger_index_file(self):
        """Integration: every single mutation of ledger-lines.json: the shared reader of ledger rows scoring.ledger_rows
        ends without an exception or with ValueError that names the file. score_all does not read the file: an index of
        the wrong form leaves the scoring untouched (one run instead of a series over score_all)."""
        path = self.exp / "ledger-lines.json"
        stored = path.read_text(encoding="utf-8")
        ledger_path = cfg.load_settings(self.root)["ledger_path"]

        def call(text, attempt):
            write_text(path, text)
            attempt(lambda: malformed.Outcome(values=(scoring.ledger_rows(ledger_path, self.exp),)))

        try:
            malformed.series(
                "scoring.ledger_rows/ledger-lines.json",
                json.loads(stored),
                call,
                names=("ledger-lines.json",),
                as_text=True,
            )
            write_text(path, "[{}]")
            self.score()  # score_all does not read the index
        finally:
            write_text(path, stored)

    def test_a_ledger_index_of_another_form_names_itself(self):
        """Unit: ledger-lines.json as [{}], null, object, list with a number, very deep, no UTF-8, missing:
        scoring.ledger_rows raises ValueError that names the file."""
        path = self.exp / "ledger-lines.json"
        stored = path.read_bytes()
        ledger_path = cfg.load_settings(self.root)["ledger_path"]
        bad = {
            "list of object": b"[{}]",
            "null": b"null",
            "object": b"{}",
            "number item": b'["a", 1]',
            "deep": b"[" * 100000 + b"]" * 100000,
            "not utf-8": b'["\xff"]',
            "missing": None,
        }
        try:
            for name, data in bad.items():
                with self.subTest(name):
                    if data is None:
                        path.unlink()
                    else:
                        path.write_bytes(data)
                    with self.assertRaises(ValueError) as caught:
                        scoring.ledger_rows(ledger_path, self.exp)
                    self.assertIn("ledger-lines.json", str(caught.exception))
        finally:
            path.write_bytes(stored)

    def test_run_file_of_the_first_attempt(self):
        """Integration: every single mutation of the run file of the first attempt: score_all ends without an exception
        or with ValueError."""
        self.mutate_file("run")

    def test_run_file_of_the_retry(self):
        """Integration: the same for the .t2 run file, whose call carries here a complete start record, usage values,
        cost and a session link (a superset of the stored form, so that the series mutates in the start record and in
        the numbers too); the enriched starting form is scored."""
        data = self.enriched_retry()
        write_text(self.files["retry"], json.dumps(data))
        try:
            self.score()  # the enriched starting point is valid
        finally:
            write_text(self.files["retry"], json.dumps(self.valid["retry"]))
        self.mutate_file("retry", data)

    def test_plan_file(self):
        """Integration: every single mutation of plan.json of the experiment: score_all ends without an exception or
        with ValueError."""
        self.mutate_file("plan")

    def test_a_plan_of_another_form_names_itself(self):
        """Integration: plan.json with root list, jobs as object, run_id with a path separator or '..', duplicate
        run_id, arms as text, repetitions as bool, roles as text, applicable as text, reviewer without model: score_all
        ends before any use with ValueError that names plan.json."""

        def job_change(**change):
            return lambda p: p["jobs"][0].update(change)

        cases = {
            "root list": lambda p: p.clear() or None,
            "jobs object": lambda p: p.update(jobs={}),
            "run_id with separator": job_change(run_id="../outside"),
            "run_id dot dot": job_change(run_id=".."),
            "run_id twice": lambda p: p["jobs"].append(dict(p["jobs"][0])),
            "arms text": lambda p: p.update(arms="l4_diff_only"),
            "repetitions bool": lambda p: p.update(repetitions=True),
            "roles text": job_change(roles="security"),
            "applicable text": job_change(applicable="yes"),
            "reviewer without model": lambda p: p.update(reviewer={"provider": "replay", "effort": "none"}),
        }
        path = self.files["plan"]
        try:
            for name, change in cases.items():
                with self.subTest(name):
                    plan = json.loads(json.dumps(self.valid["plan"]))
                    change(plan)
                    write_text(path, "[]" if name == "root list" else json.dumps(plan))
                    with self.assertRaises(ValueError) as caught:
                        self.score()
                    self.assertIn("plan.json", str(caught.exception))
        finally:
            write_text(path, json.dumps(self.valid["plan"]))

    def test_the_plan_forms_of_phase_2_and_of_operation_are_valid_and_their_mutations_end_in_value_error(self):
        """Unit: an older course plan (without case_version and area per run) and an operation plan (form of
        operation._plan: reference_version null, roles empty, head fields of the operation) pass check_plan; every
        single mutation of the operation plan ends without an exception or with ValueError that names plan.json."""
        old = json.loads(json.dumps(self.valid["plan"]))
        for job in old["jobs"]:
            job.pop("case_version", None), job.pop("area", None)
        scoring.check_plan("plan.json", old)
        op = {
            "experiment_id": "op-1",
            "comparison_kind": "operation",
            "package": "P3f",
            "round": 1,
            "title": "t",
            "base_revision": "b" * 40,
            "workdir": None,
            "timeout_s": 0,
            "arms": ["house_operation"],
            "repetitions": 1,
            "written_at": "2026-11-10T10:00:00+01:00",
            "case_classes": [],
            "reviewer": {"kind": "replay", "provider": "replay", "model": "replay", "effort": "none"},
            "cli_version": None,
            "isolation_hash": None,
            "recipes": {},
            "jobs": [
                {
                    "run_id": "op-1__house_operation__r1",
                    "case_id": "op-1",
                    "arm": "house_operation",
                    "repetition": 1,
                    "pair_id": "op-1__r1",
                    "roles": [],
                    "applicable": True,
                    "reason": None,
                    "input_hash": "a" * 64,
                    "case_version": "1",
                    "area": "pkg",
                    "reference_version": None,
                }
            ],
        }
        scoring.check_plan("plan.json", op)

        def call(mutated, attempt):
            def run():
                scoring.check_plan("plan.json", mutated)  # it checks and hands back nothing

            attempt(run)

        malformed.series("scoring.check_plan/operation plan", op, call, names=("plan.json",))

    def test_retries_file(self):
        """Integration: the same for retries.json."""
        self.mutate_file("retries")

    def test_assignments_file(self):
        """Integration: the same for the assignment file of the experiment."""
        self.mutate_file("assignments")

    def test_a_malformed_file_names_itself(self):
        """Integration: wrong root form of the run file and of retries.json: ValueError names the file."""
        for key in ("run", "retry", "retries"):
            with self.subTest(key=key):
                try:
                    write_text(self.files[key], "[]")
                    with self.assertRaises(ValueError) as caught:
                        self.score()
                    self.assertIn(self.files[key].name, str(caught.exception))
                finally:
                    write_text(self.files[key], json.dumps(self.valid[key]))

    def test_deep_and_not_utf8_files_name_themselves(self):
        """Integration: very deep JSON and invalid UTF-8 in the run file, the .t2 file and retries.json: ValueError with
        the file name."""
        for key in ("run", "retry", "retries"):
            for name, data in (("deep", b"[" * 100000 + b"]" * 100000), ("not utf-8", b"{\xff}")):
                with self.subTest(key=key, kind=name):
                    try:
                        self.files[key].write_bytes(data)
                        with self.assertRaises(ValueError) as caught:
                            self.score()
                        self.assertIn(self.files[key].name, str(caught.exception))
                    finally:
                        write_text(self.files[key], json.dumps(self.valid[key]))


class EffortChannelTests(unittest.TestCase):
    """F1R2-3: the consumption values of a run with two roles (``l6_ensemble``) are summed per attempt."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = demo_tree(Path(cls._tmp.name) / "project")
        cls.exp = prepare(cls.root, "m", ["l6_ensemble"])
        cls.run_file = cls.exp / "runs" / "demo-01__l6_ensemble__r1.json"
        cls.valid = cls.run_file.read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def tearDown(self):
        write_text(self.run_file, self.valid)

    def with_costs(self, *raw):
        """The run file with the given JSON texts as ``review_result.cost`` of its calls, in call order."""
        data = json.loads(self.valid)
        self.assertEqual(len(data["calls"]), len(raw))
        for n, call in enumerate(data["calls"]):
            call["review_result"] = dict(call.get("review_result") or {}, cost=f"@cost{n}@")
        text = json.dumps(data)
        for n, value in enumerate(raw):
            text = text.replace(f'"@cost{n}@"', value)
        write_text(self.run_file, text)

    def test_two_roles_are_scored(self):
        """Integration: the starting experiment with two roles and cost 0.25 and 0.5 is scored, the sum is 0.75."""
        self.with_costs("0.25", "0.5")
        scores = pipeline.score_all(self.root, "m", references=REFS)
        self.assertEqual(scores["arms"][0]["runs"][0]["attempts"][0]["effort"]["cost"], 0.75)

    def test_a_cost_no_float_can_hold_is_refused_with_the_file_name(self):
        """Integration: run of several roles with cost 10**400 and 0.5 (both readable as JSON): score_all ends with
        ValueError that names the run file, not with OverflowError; likewise Infinity, -Infinity, NaN and 10**5000."""
        for name, first in (
            ("10**400", "1" + "0" * 400),
            ("Infinity", "Infinity"),
            ("-Infinity", "-Infinity"),
            ("NaN", "NaN"),
            ("10**5000", "1" + "0" * 5000),
        ):
            with self.subTest(cost=name):
                self.with_costs(first, "0.5")
                with self.assertRaises(ValueError) as caught:
                    pipeline.score_all(self.root, "m", references=REFS)
                self.assertIn(self.run_file.name, str(caught.exception))

    def test_a_sum_beyond_the_float_range_is_a_value_error_naming_the_file(self):
        """Unit: three calls with cost 10**308, 10**308 and 0.5 (each convertible to a floating point number on its own,
        the whole-number sum not): _attempt ends with ValueError that names the run file."""
        plan = json.loads((self.exp / "plan.json").read_text(encoding="utf-8"))
        job = dict(next(j for j in plan["jobs"] if j["applicable"]))
        job["roles"] = list(job["roles"]) + ["third"]
        data = json.loads(self.valid)
        third = json.loads(json.dumps(data["calls"][-1]))
        third.update(call_id=f"{job['run_id']}__third__t1", role="third", findings=[])
        data["calls"].append(third)
        for call, cost in zip(data["calls"], ("@a@", "@b@", 0.5), strict=True):
            call["review_result"] = dict(call.get("review_result") or {}, cost=cost)
        big = "1" + "0" * 308
        write_text(self.run_file, json.dumps(data).replace('"@a@"', big).replace('"@b@"', big))
        with self.assertRaises(ValueError) as caught:
            scoring._attempt(self.exp, plan, job, 1)
        self.assertIn(self.run_file.name, str(caught.exception))


# --- casebuild --------------------------------------------------------------------------------------------------------


class EvidenceChannelTests(ReviewFixture):
    def test_evidence_ends_in_value_error_for_every_mutation(self):
        """Unit: every single mutation of evidence.json: casebuild._evidence ends without an exception or with
        ValueError."""
        folder = self.project / "out" / "op-1" / "evidence"
        path = folder / "evidence.json"
        valid = json.loads(path.read_text(encoding="utf-8"))

        def call(text, attempt):
            write_text(path, text)
            attempt(lambda: malformed.Outcome(values=(casebuild._evidence(folder),)))

        try:
            malformed.series("casebuild._evidence", valid, call, names=("evidence.json",), as_text=True)
        finally:
            write_text(path, json.dumps(valid))

    def test_f1r6_1_an_empty_source_manifest_is_refused_naming_evidence_json(self):
        """Unit (counter case, verbatim): source_manifest := {} with two candidate files: casebuild._evidence ends with
        ValueError whose message names evidence.json (as a whole part of a path), not only the evidence folder."""
        folder = self.project / "out" / "op-1" / "evidence"
        path = folder / "evidence.json"
        stored = path.read_bytes()
        try:
            data = json.loads(stored)
            data["source_manifest"] = {}
            write_text(path, json.dumps(data))
            with self.assertRaises(ValueError) as caught:
                casebuild._evidence(folder)
            self.assertTrue(malformed.names_a_file(str(caught.exception), ("evidence.json",)), str(caught.exception))
        finally:
            path.write_bytes(stored)

    def from_review(self, n):
        """``casebuild from-review`` with case id ``house-p3-<n>`` and reference target ``refs-<n>``. Exit 0: the
        outcome is every file written to the case folder and the target (the JSON files parsed, all as text) and the
        standard output; exit 1 with ``error: …``: ``malformed.Rejected`` carrying the text after ``error: ``; any
        other end is an AssertionError."""
        put_json(self.tmp / "batch.json", [self.annotation(1), self.annotation(2)])
        code, out, err = run_tool(
            "from-review",
            "--project",
            str(self.project),
            "--experiment",
            "op-1",
            "--case-id",
            f"house-p3-{n}",
            "--batch",
            str(self.tmp / "batch.json"),
            "--target",
            str(self.tmp / f"refs-{n}"),
        )
        if code == 1 and err.startswith("error: "):
            raise malformed.Rejected(err[len("error: ") :])
        if code != 0:
            raise AssertionError(f"exit {code}: {err[:80]!r}")
        case_dir = Path(cfg.load_settings(self.project)["case_dir"])
        files = sorted(
            p
            for folder in (case_dir / f"house-p3-{n}", self.tmp / f"refs-{n}")
            for p in folder.rglob("*")
            if p.is_file()
        )
        texts = [p.read_text(encoding="utf-8") for p in files]
        values = [json.loads(t) for p, t in zip(files, texts, strict=True) if p.suffix == ".json"]
        return malformed.Outcome(values=values, texts=texts + [out])

    def review_outputs(self):
        """Fix round 4: the output place of ``from-review`` (the case folder of the project, the reference target of
        the series) after the unmutated case was built."""
        return malformed.review_place(cfg.load_settings(self.project)["case_dir"], self.tmp / "refs-index")

    def review_names(self):
        """The names a refusal of ``from-review`` may give (fix round 5; fix round 6: files only): every file of the
        experiment, the ledger and the batch."""
        exp = self.project / "out" / "op-1"
        return sorted({p.name for p in exp.rglob("*") if p.is_file()} | {self.ledger.name, "batch.json"})

    def series_through_from_review(self, row, path, valid, write):
        """The row ``row`` of ``PROMISE`` through ``from-review``: ``write(text)`` puts each input into ``path``."""
        stored = path.read_bytes()

        def call(text, attempt):
            write(text)
            attempt(lambda: self.from_review("index"))

        try:
            malformed.series(
                row, valid, call, places=self.review_outputs(), exclude=(path,), names=self.review_names(), as_text=True
            )
        finally:
            path.write_bytes(stored)

    def test_from_review_ends_in_exit_1_for_every_mutation_of_the_ledger_index(self):
        """Integration (row from-review/ledger-lines.json): every single mutation of ledger-lines.json of the operation
        experiment: casebuild from-review ends with exit 0 and checked case files, or exit 1 and `error: …` that names a
        file, never with an exception."""
        path = self.project / "out" / "op-1" / "ledger-lines.json"
        self.from_review("start")  # the unmutated case builds; that output is there before each mutation
        self.series_through_from_review(
            "from-review/ledger-lines.json",
            path,
            json.loads(path.read_text(encoding="utf-8")),
            lambda t: write_text(path, t),
        )

    def test_from_review_ends_in_exit_1_for_every_mutation_of_a_finding_row(self):
        """Integration (row from-review/finding row): every single mutation of the first confirmed finding row in the
        ledger: from-review ends with exit 0 and checked case files, or exit 1 and `error: …` that names a file (the row
        is read as written, its chain is not checked)."""
        lines = self.ledger.read_bytes().split(b"\n")
        index = next(n for n, line in enumerate(lines) if b'"assessment":"confirmed"' in line)
        before, after = b"\n".join(lines[:index]) + b"\n", b"\n" + b"\n".join(lines[index + 1 :])
        row = json.loads(lines[index])
        self.from_review(
            "start"
        )  # fix round 4: the unmutated row builds a case; that output is there before each mutation
        self.series_through_from_review(
            "from-review/finding row",
            self.ledger,
            row,
            lambda t: self.ledger.write_bytes(before + t.encode("utf-8") + after),
        )

    def test_f1r5_2_an_empty_index_names_the_file_the_statement_stems_from(self):
        """Integration (counter case, verbatim): ledger-lines.json := []: from-review ends with exit 1 and `error: …`,
        whose text “not an operation experiment” names ledger-lines.json and the ledger."""
        path = self.project / "out" / "op-1" / "ledger-lines.json"
        stored = path.read_bytes()
        try:
            write_text(path, "[]")
            with self.assertRaises(malformed.Rejected) as caught:
                self.from_review("x")
            message = str(caught.exception)
            self.assertIn("not an operation experiment", message)
            self.assertIn("ledger-lines.json", message)
            self.assertIn(self.ledger.name, message)
        finally:
            path.write_bytes(stored)

    def test_f1r5_3_an_accepted_case_build_is_checked(self):
        """Integration (counter case, verbatim): from-review of the unchanged input: the result is the written case
        files and references (JSON parsed, all as text) and the standard output; every number in it is finite."""
        outcome = self.from_review("y")
        self.assertTrue(outcome.values and outcome.texts)
        self.assertTrue(any(isinstance(v, dict) and v.get("case_id") == "house-p3-y" for v in outcome.values))
        self.assertTrue(all(malformed.all_finite(v) for v in outcome.values))
        self.assertTrue(all(malformed.finite_text(t) for t in outcome.texts))

    def test_a_ledger_index_of_another_form_ends_in_exit_1(self):
        """Integration: ledger-lines.json as [{}], null, very deep, no UTF-8: from-review ends with exit 1 and `error:
        …` that names the file."""
        path = self.project / "out" / "op-1" / "ledger-lines.json"
        for name, data in (
            ("list of object", b"[{}]"),
            ("null", b"null"),
            ("deep", b"[" * 100000 + b"]" * 100000),
            ("not utf-8", b'["\xff"]'),
        ):
            with self.subTest(name):
                path.write_bytes(data)
                code, _, err = run_tool(
                    "from-review",
                    "--project",
                    str(self.project),
                    "--experiment",
                    "op-1",
                    "--case-id",
                    "house-p3-x",
                    "--batch",
                    str(self.tmp / "batch.json"),
                    "--target",
                    str(self.target),
                )
                self.assertEqual(code, 1)
                self.assertTrue(err.startswith("error: ") and "ledger-lines.json" in err, err)

    def test_deep_and_not_utf8_files_end_in_value_error(self):
        """Unit: evidence.json very deeply nested or no UTF-8, likewise a candidate file with a matching hash but
        invalid UTF-8: ValueError that names the file."""
        folder = self.project / "out" / "op-1" / "evidence"
        path = folder / "evidence.json"
        valid = path.read_text(encoding="utf-8")
        for name, data in (("deep", b"[" * 100000 + b"]" * 100000), ("not utf-8", b"{\xff}")):
            with self.subTest(name):
                path.write_bytes(data)
                with self.assertRaises(ValueError) as caught:
                    casebuild._evidence(folder)
                self.assertIn("evidence.json", str(caught.exception))
        write_text(path, valid)
        data = json.loads(valid)
        raw = b"A = \xff\n"
        (folder / "candidate" / "pkg" / "a.py").write_bytes(raw)
        data["source_manifest"]["pkg/a.py"] = casebuild._sha(raw)
        write_text(path, json.dumps(data))
        with self.assertRaises(ValueError) as caught:
            casebuild._evidence(folder)
        self.assertIn("a.py", str(caught.exception))


# --- report --compare -------------------------------------------------------------------------------------------------


def one_case_packages(root: Path) -> Path:
    """The demo with one case (``demo-02``, completed) and the evaluation packages ``expa/e1`` and ``expb/e1`` (one arm,
    ``l4_diff_only``). ``demo-01`` (a second completed case) and ``demo-03`` (a failed case: gap, failed run) only
    repeat nodes of ``cases``, ``runs`` and ``gaps`` that the comparison never reads; every node it reads (``spec``,
    ``package``, ``plan.jobs``, ``scores.experiment.comparison_kind``, per arm ``reviewer``, ``variant``, ``course``,
    ``contract``) is still there."""
    root = demo_tree(root)
    for case in ("demo-01", "demo-03"):
        shutil.rmtree(root / "cases" / case)
    demo = json.loads((REFS.parent / "assignments.json").read_text(encoding="utf-8"))
    for name in ("expa", "expb"):
        exp = prepare(
            root,
            name,
            ["l4_diff_only"],
            assignments=[a for a in demo if a["finding_id"].startswith("demo-02__l4_diff_only__")],
        )
        scoring.evaluate(root, name, REFS, exp / "assignments.json", "e1")
    return root


def compared(root: Path, first: str = "expa/e1", second: str = "expb/e1") -> tuple:
    """``(exit code, standard output, standard error)`` of ``report --compare first second``; an exit other than 0, or
    exit 1 without ``error: …``, is an AssertionError."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(["report", "--project", str(root), "--compare", first, second])
    if code not in (0, 1):
        raise AssertionError(f"exit code {code}")
    if code == 1 and not err.getvalue().startswith("error: "):
        raise AssertionError(f"exit 1 without 'error: ': {err.getvalue()[:80]!r}")
    return code, out.getvalue(), err.getvalue()


def compare_outcome(root: Path, first: str = "expa/e1", second: str = "expb/e1") -> malformed.Outcome:
    """The comparison as an attempt of a series: exit 0 hands in the table (standard output) for ``finite_text``;
    exit 1 is ``malformed.Rejected`` carrying the text after ``error: ``."""
    code, out, err = compared(root, first, second)
    if code == 1:
        raise malformed.Rejected(err[len("error: ") :])
    return malformed.Outcome(texts=(out,))


class CompareChannelTests(TempCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = one_case_packages(Path(cls._tmp.name) / "project")
        base = cls.root / "out" / "expa"
        cls.files = {
            "package": base / "evaluations" / "e1.json",
            "scores": base / "evaluations" / "e1.scores.json",
            "plan": base / "plan.json",
        }
        cls.valid = {k: json.loads(p.read_text(encoding="utf-8")) for k, p in cls.files.items()}
        cls.setup_outputs(cls.root)

    @classmethod
    def setup_outputs(cls, root):
        """Fix round 4: the output place of the comparison (it writes nothing: both packages and the top of both
        experiments must stay as they are; fix round 6: made by the builder of the kind ``compare``) and the names a
        refusal may give: ``file_names``, every file of both experiments, and ``names``, these and the two package
        specs (the comparison names a package by its spec, ``expa/e1``; only for the rows that declare it,
        ``malformed.PACKAGE_SPEC``)."""
        out = root / "out"
        cls.places = malformed.compare_place(out, "expa", "expb")
        cls.saved = malformed.outputs(cls.places)
        cls.file_names = sorted({p.name for p in out.rglob("*") if p.is_file()})
        cls.names = cls.file_names + ["expa/e1", "expb/e1"]

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def compare(self):
        """``report --compare expa/e1 expb/e1``: exit 0 or exit 1 with ``error: …`` (else AssertionError)."""
        return compared(self.root)[0]

    def test_the_unmutated_comparison_works(self):
        """Integration: the starting case delivers the table (exit 0)."""
        self.assertEqual(self.compare(), 0)

    def mutate_file(self, key):
        """The row ``report --compare/<key>`` of ``PROMISE`` over the file of ``key``."""
        path = self.files[key]

        def call(text, attempt):
            write_text(path, text)
            attempt(lambda: compare_outcome(self.root))

        try:
            malformed.series(
                f"report --compare/{key}",
                self.valid[key],
                call,
                places=self.places,
                exclude=(path,),
                names=self.names,
                as_text=True,
            )
        finally:
            write_text(path, json.dumps(self.valid[key]))

    def test_a_rate_or_count_no_float_can_hold_is_refused(self):
        """Unit and functional: course.f1 as 10**400 (401 digits, readable as JSON), likewise contract.f1 as 1.5
        (outside 0 to 1), course.hits as 10**400, contract.unclear as NaN: render_compare called directly raises
        ValueError, report --compare ends with exit 1 and `error: …`, never with OverflowError."""

        def load(spec):
            return report.load_package(self.root / "out", spec, cfg.load_settings(self.root))

        path = self.files["scores"]
        for name, part, key, raw in (
            ("course.f1 10**400", "course", "f1", "1" + "0" * 400),
            ("contract.f1 1.5", "contract", "f1", "1.5"),
            ("course.hits 10**400", "course", "hits", "1" + "0" * 400),
            ("contract.unclear NaN", "contract", "unclear", "NaN"),
        ):
            with self.subTest(name):
                data = json.loads(json.dumps(self.valid["scores"]))
                data["arms"][0][part][key] = "@value@"
                try:
                    one = load("expa/e1")  # fix round 4: load_package checks the form itself, so the direct object is
                    one["scores"]["arms"][0][part][key] = json.loads(raw)  # made from the valid one
                    with self.assertRaises(ValueError):
                        report.render_compare(one, load("expb/e1"))
                    write_text(path, json.dumps(data).replace('"@value@"', raw))
                    self.assertEqual(self.compare(), 1)
                finally:
                    write_text(path, json.dumps(self.valid["scores"]))

    def test_f1r4_2_a_reviewer_model_or_variant_that_is_no_text_is_refused(self):
        """Unit and functional (counter cases, verbatim): "reviewer": {"provider": "replay", "model": 1e400, "effort":
        "none"} (infinity when read) and variant equal to 10**400 in the counting data of expa: render_compare called
        directly raises ValueError (field name), report --compare ends with exit 1 and `error: …` that names the file of
        counting data, without comparison output."""

        def load(spec):
            return report.load_package(self.root / "out", spec, cfg.load_settings(self.root))

        path = self.files["scores"]
        for name, change, raw in (
            (
                "model 1e400",
                lambda arm: arm.update(reviewer={"provider": "replay", "model": "@v@", "effort": "none"}),
                "1e400",
            ),
            ("variant 10**400", lambda arm: arm.update(variant="@v@"), "1" + "0" * 400),
        ):
            with self.subTest(name):
                one, two = load("expa/e1"), load("expb/e1")
                direct = json.loads(json.dumps(self.valid["scores"]))
                change(direct["arms"][0])
                text = json.dumps(direct).replace('"@v@"', raw)
                one["scores"] = json.loads(text)
                with self.assertRaises(ValueError) as caught:
                    report.render_compare(one, two)
                self.assertIn("scores.arms[0]", str(caught.exception))
                try:
                    write_text(path, text)
                    with self.assertRaises(ValueError) as caught:
                        load("expa/e1")
                    self.assertIn(path.name, str(caught.exception))
                    out, err = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = cli.main(["report", "--project", str(self.root), "--compare", "expa/e1", "expb/e1"])
                    self.assertEqual((code, out.getvalue()), (1, ""))
                    self.assertTrue(
                        err.getvalue().startswith("error: ") and path.name in err.getvalue(), err.getvalue()
                    )
                finally:
                    write_text(path, json.dumps(self.valid["scores"]))

    def test_package_file(self):
        """Integration: every single mutation of the evaluation package: the way --compare ends with exit 0, or exit 1
        and `error: …`, never with an exception."""
        self.mutate_file("package")

    def test_scores_file(self):
        """Integration: the same for the counting data (scores file of the package)."""
        self.mutate_file("scores")

    def test_plan_file(self):
        """Integration: the same for plan.json of the experiment."""
        self.mutate_file("plan")

    def test_render_compare_checks_objects_handed_in_directly(self):
        """Unit: render_compare with mutated comparison objects (package, scores, plan, spec): ValueError or a table."""

        def load(spec):
            return report.load_package(self.root / "out", spec, cfg.load_settings(self.root))

        one, two = load("expa/e1"), load("expb/e1")

        def call(mutated, attempt):
            attempt(lambda: malformed.Outcome(texts=(report.render_compare(mutated, two),)))

        malformed.series("report.render_compare", one, call)

    def test_deep_and_not_utf8_files_end_in_exit_1(self):
        """Integration: very deep JSON and invalid UTF-8 in package, counting data and plan: exit 1 with `error: …`."""
        for key in ("package", "scores", "plan"):
            for name, data in (("deep", b"[" * 100000 + b"]" * 100000), ("not utf-8", b"{\xff}")):
                with self.subTest(key=key, kind=name):
                    try:
                        self.files[key].write_bytes(data)
                        self.assertEqual(self.compare(), 1)
                    finally:
                        write_text(self.files[key], json.dumps(self.valid[key]))

    def test_split_spec_ends_in_value_error(self):
        """Unit (row report.split_spec): the spec `proj::expa/e1` replaced by every value from REPLACEMENTS and HOSTILE,
        plus the ten fixed specs: split_spec ends with ValueError or with parts without a number that is not finite."""
        fixed = [(f"fixed {spec!r}", spec) for spec in (None, 3, [], {}, "", "::", "a::", "::a", "a::b::c", "x/y")]

        def call(spec, attempt):
            attempt(lambda: malformed.Outcome(values=(list(report.split_spec(spec)),)))

        malformed.series("report.split_spec", "proj::expa/e1", call, extra=fixed)

    def test_f1r5_3_a_spec_that_is_no_text_is_refused(self):
        """Unit (from the full series): split_spec(10**400), split_spec(infinity) and split_spec(None) end with
        ValueError instead of returning the spec unchecked."""
        for spec in (10**400, float("inf"), None):
            with self.subTest(spec=type(spec).__name__), self.assertRaises(ValueError):
                report.split_spec(spec)


class OldPlanCompareChannelTests(unittest.TestCase):
    """F1R2-5: a plan of phase 2 (no ``case_version`` per run) reaches ``historic_case`` through ``load_package``; its
    ``ledger-lines.json`` and the case row in the ledger are read before ``_check_compared``."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = one_case_packages(Path(cls._tmp.name) / "project")
        plan_path = cls.root / "out" / "expa" / "plan.json"
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        for job in plan["jobs"]:
            del job["case_version"], job["area"]
        write_text(plan_path, json.dumps(plan))
        cls.index = cls.root / "out" / "expa" / "ledger-lines.json"
        cls.ledger = cfg.load_settings(cls.root)["ledger_path"]
        CompareChannelTests.setup_outputs.__func__(cls, cls.root)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        self.stored = {p: p.read_bytes() for p in (self.index, self.ledger)}
        self.addCleanup(lambda: [p.write_bytes(data) for p, data in self.stored.items()])

    compare = CompareChannelTests.compare

    def test_the_old_plan_is_completed_from_the_ledger(self):
        """Integration: the old plan without case_version is completed from the case row, the table is created (exit
        0)."""
        self.assertEqual(self.compare(), 0)

    def test_a_ledger_index_of_another_form_ends_in_exit_1(self):
        """Functional: ledger-lines.json of the old plan as [{}], null, list with a number, very deep, no UTF-8: report
        --compare ends with exit 1 and `error: …` that names ledger-lines.json (no TypeError)."""
        for name, data in (
            ("list of object", b"[{}]"),
            ("null", b"null"),
            ("number item", b'["a", 1]'),
            ("deep", b"[" * 100000 + b"]" * 100000),
            ("not utf-8", b'["\xff"]'),
        ):
            with self.subTest(name):
                self.index.write_bytes(data)
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    code = cli.main(["report", "--project", str(self.root), "--compare", "expa/e1", "expb/e1"])
                self.assertEqual(code, 1)
                self.assertTrue(
                    err.getvalue().startswith("error: ") and "ledger-lines.json" in err.getvalue(), err.getvalue()[:200]
                )

    def test_ledger_index_file(self):
        """Integration: every single mutation of ledger-lines.json of the old plan: report --compare ends with exit 0,
        or exit 1 and `error: …`, never with an exception."""

        def call(text, attempt):
            write_text(self.index, text)
            attempt(lambda: compare_outcome(self.root))

        malformed.series(
            "report --compare (old plan)/ledger-lines.json",
            json.loads(self.stored[self.index]),
            call,
            places=self.places,
            exclude=(self.index,),
            names=self.file_names,
            as_text=True,
        )

    def test_case_row_in_the_ledger(self):
        """Integration: every single mutation of the case row of the old plan in the ledger (its hash stays in the
        index): report --compare ends with exit 0, or exit 1 and `error: …`."""
        lines = self.stored[self.ledger].split(b"\n")
        wanted = set(json.loads(self.stored[self.index]))
        index = next(
            n
            for n, line in enumerate(lines)
            if line and b'"record_type":"case"' in line and json.loads(line)["line_hash"] in wanted
        )
        before, after = b"\n".join(lines[:index]) + b"\n", b"\n" + b"\n".join(lines[index + 1 :])
        row = json.loads(lines[index])

        def call(text, attempt):
            self.ledger.write_bytes(before + text.encode("utf-8") + after)
            attempt(lambda: compare_outcome(self.root))

        malformed.series(
            "report --compare (old plan)/case row",
            row,
            call,
            places=self.places,
            exclude=(self.ledger,),
            names=self.names,
            as_text=True,
        )


if __name__ == "__main__":
    unittest.main()
