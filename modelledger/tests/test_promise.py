"""Every row of the promise was run by a series (P3f F1 fix round 5).

``malformed.PROMISE`` is the table of CONTRACTS “Scope of the promise” (``test_docs`` compares both);
``malformed.series`` records every row whose series kept the promise in ``malformed.RAN``. The check does not depend on
the order of the run: rows that are not in ``RAN`` when it starts (this module run on its own, or before the series) are
run here, by loading the two modules of the series (``test_error_channel``, ``test_number_results``) and running them
with their output dropped. In the whole run with ``discover`` the rows are run already, and nothing runs twice. A series
that fails stays a missing row, because only a series that kept the promise records its row.
"""

import io
import tempfile
import unittest
from pathlib import Path

from modelledger.tests import malformed

SERIES_MODULES = ("modelledger.tests.test_error_channel", "modelledger.tests.test_number_results")


def run_missing_series() -> None:
    """Run the two modules of the series if a row of ``PROMISE`` is not in ``RAN`` yet (output dropped)."""
    if set(malformed.PROMISE) <= set(malformed.RAN):
        return
    suite = unittest.defaultTestLoader.loadTestsFromNames(SERIES_MODULES)
    unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)


class PromiseCoverageTests(unittest.TestCase):
    def test_every_row_of_the_promise_was_run_by_a_series(self):
        """Unit: every row of PROMISE was run in this process by a series that kept its promise, with at least one
        input; if rows are missing at the start, the test runs the two modules of the series itself (independent of the
        order, no skip); no series ran under a name outside the table (malformed.series takes only rows of the
        table)."""
        run_missing_series()
        self.assertEqual(sorted(set(malformed.PROMISE) - set(malformed.RAN)), [], "rows no series ran")
        self.assertEqual(sorted(set(malformed.RAN) - set(malformed.PROMISE)), [], "series without a row")
        self.assertTrue(all(inputs > 0 for inputs, _, _ in malformed.RAN.values()), malformed.RAN)

    def test_a_row_declares_what_a_series_must_check(self):
        """Unit: a series that does not supply a declared check, or supplies one that is not declared, fails at the run
        itself: output place declared but not handed in; file name not declared but handed in; result check declared but
        nothing handed in."""

        def call(value, attempt):
            attempt(lambda: None)

        with self.assertRaises(AssertionError):  # the row declares an output place
            malformed.series("ledger.append", {"x": 1}, call, names=("l.jsonl",))
        with self.assertRaises(AssertionError):  # the row says: no file name
            malformed.series("matching.counts", {"x": 1}, call, names=("x",))
        with self.assertRaises(AssertionError) as caught:  # all_finite declared, nothing handed in
            malformed.series("matching.counts", {"x": 1}, call)
        self.assertIn("declared, but nothing handed in", str(caught.exception))
        with self.assertRaises(AssertionError) as caught:  # nothing declared, a result handed in
            malformed.series(
                "ledger.verify", {"x": 1}, lambda v, attempt: attempt(lambda: malformed.Outcome(texts=("1",)))
            )
        self.assertIn("not declared, but something handed in", str(caught.exception))

    def test_a_name_must_be_a_file_and_a_place_must_come_from_the_builder_of_its_kind(self):
        """Unit: before any input, series rejects: a name without a file ending (case folder `house-p3-index`), a folder
        as a name, a package spec in a row that does not declare it, and an empty list of names; an output place as a
        list built by hand, an output place of the wrong kind and a place that does not come from the builder. The
        package spec is valid only in a row that declares it."""

        def call(value, attempt):
            raise AssertionError("no input may run")

        folder = Path(__file__).resolve().parent
        for names in (("house-p3-index",), (str(folder),), ("expa/e1",), ()):
            with self.subTest(names=names):
                with self.assertRaises(AssertionError) as caught:
                    malformed.series("matching.load_assignments", {"x": 1}, call, names=names)
                self.assertIn("every name must be a file", str(caught.exception))
        run = malformed.run_place(folder)
        for places, says in (
            ([(folder, False), (folder / "evaluations", True)], "built by hand"),
            (malformed.compare_place(folder), "declares the output place 'run'"),
            (malformed.review_place(folder, folder), "declares the output place 'run'"),
        ):
            with self.subTest(places=says):
                with self.assertRaises(AssertionError) as caught:
                    malformed.series("score_all+evaluate/run", {"x": 1}, call, places=places, names=("plan.json",))
                self.assertIn(says, str(caught.exception))
        with self.assertRaises(AssertionError):  # a place is never made by hand, not even of the right kind
            malformed.Place("run", list(run))
        self.assertTrue(malformed._a_file("expa/e1", package=True))
        self.assertFalse(malformed._a_file("expa/e1", package=False))
        self.assertEqual(malformed.PROMISE["report --compare/scores, saturated"]["file"], malformed.PACKAGE_SPEC)

    def test_a_name_is_found_only_as_a_whole_part_of_a_path(self):
        """Unit: names_a_file does not find `scores.json` in `e1.scores.json` nor `e1.json` in `e1.json5`, but it does
        find `plan.json:` at the start of a sentence, `…/runs/plan.json.` at the end of a sentence and a full path."""
        self.assertFalse(malformed.names_a_file("x/e1.scores.json: bad", ("scores.json",)))
        self.assertFalse(malformed.names_a_file("x/e1.json5: bad", ("e1.json",)))
        self.assertTrue(malformed.names_a_file("plan.json: bad", ("plan.json",)))
        self.assertTrue(malformed.names_a_file("see out/e/runs/plan.json.", ("plan.json",)))
        self.assertTrue(malformed.names_a_file(r"C:\t\l.jsonl: bad", (r"C:\t\l.jsonl",)))

    def test_f1r6_2_the_place_of_a_comparison_holds_the_top_of_both_experiments(self):
        """Unit: the output place of the kind compare covers the top level of out and of both experiments (not
        recursive) and both folders evaluations (recursive); a file on the top level of an experiment is part of the
        state of the output place."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            for name in ("expa", "expb"):
                (out / name / "evaluations").mkdir(parents=True)
                (out / name / "plan.json").write_bytes(b"{}")
                (out / name / "evaluations" / "e1.json").write_bytes(b"{}")
            place = malformed.compare_place(out, "expa", "expb")
            self.assertEqual(place.kind, "compare")
            self.assertEqual(
                set(place),
                {
                    (out, False),
                    (out / "expa", False),
                    (out / "expb", False),
                    (out / "expa" / "evaluations", True),
                    (out / "expb" / "evaluations", True),
                },
            )
            state = malformed.outputs(place)
            self.assertIn(str(out / "expa" / "plan.json"), state)
            self.assertIn(str(out / "expb" / "plan.json"), state)


if __name__ == "__main__":
    unittest.main()
