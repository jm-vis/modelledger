"""Results computed from numbers read from outside are checked (P3f F1 fix round 3).

Where a block computes a new value from foreign numbers (a sum, a share, a percent value) or formats one, the result is
a finite number a float can hold before it is used, returned, shown or written; else the promised channel. A single
value that passes its own check is not enough: two of them can sum beyond the float range. The saturation series
(``malformed.saturations``) therefore sets every number node of a valid input at once, in turn to ``1e308``,
``10**308``, ``-1e308`` and the mixed assignment ``10**308, 10**308, 0.5, ...``, on inputs where every sum has several
summands (two calls per run, three runs per arm, three arms in the comparison). The call ends in the promised channel,
or every number of its result is finite (``scores.json``, the return value, the output text without ``inf``/``nan``).

Fix round 5: every saturation series runs through ``malformed.series`` from its row of ``malformed.PROMISE``.
"""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from modelledger import __main__ as cli
from modelledger import metrics, pipeline, report, scoring
from modelledger import settings as cfg
from modelledger.tests import malformed
from modelledger.tests.scripted_reviewer import complete_record
from modelledger.tests.test_error_channel import compare_outcome, score_and_evaluate
from modelledger.tests.test_integration import REFS, demo_tree, prepare, write_text

IDENTITY = ("repetition", "attempt")  # compared with the plan: a saturated value only ends in the channel there
RATES = ("precision", "recall", "f1", "mean", "min", "max")  # rates of the comparison: range checked from 0 to 1


def compare(root, first="expa/e1", second="expb/e1") -> tuple:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(["report", "--project", str(root), "--compare", first, second])
    return code, out.getvalue(), err.getvalue()


class SeriesMixin:
    def assert_result_or_channel(self, label, run, check):
        """``run()`` ends with ValueError, or ``check(result)`` holds (every number of the result finite)."""
        try:
            result = run()
        except ValueError:
            return "channel"
        self.assertTrue(check(result), f"{label}: a result carries a number that is not finite")
        return "result"


# --- scoring: the sums of the consumption values (F1R3-1) -------------------------------------------------------------


class EffortSumTests(SeriesMixin, unittest.TestCase):
    """Arm ``l6_ensemble`` (two calls per run) over the three demo cases: three runs, the two with an answer have two
    calls each, with cost, five usage fields and a complete start record."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = demo_tree(Path(cls._tmp.name) / "project")
        cls.exp = prepare(cls.root, "m", ["l6_ensemble"])
        cls.files = sorted((cls.exp / "runs").glob("*.json"))
        cls.stored = {p: p.read_text(encoding="utf-8") for p in cls.files}
        cls.enriched = []
        for n, path in enumerate(cls.files):
            data = json.loads(cls.stored[path])
            for m, call in enumerate(data["calls"]):
                call["review_result"] = dict(
                    call.get("review_result") or {},
                    cost=0.25 + m,
                    usage={
                        "input_tokens": 100 + n,
                        "output_tokens": 10,
                        "cache_write_tokens": 0,
                        "cache_read_tokens": 3,
                        "reasoning_tokens": 7,
                    },
                    start_record=complete_record("x", start_context_chars=1000 + m),
                )
            cls.enriched.append(data)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def tearDown(self):
        for path, text in self.stored.items():
            write_text(path, text)

    def write(self, datas):
        for path, data in zip(self.files, datas, strict=True):
            write_text(path, json.dumps(data))

    def score(self):
        return pipeline.score_all(self.root, "m", references=REFS)

    def scores_text(self) -> str:
        return (self.exp / "scores.json").read_text(encoding="utf-8")

    def with_costs(self, *raw):
        """The enriched first run file with two calls whose costs are the JSON texts ``raw``."""
        data = json.loads(json.dumps(self.enriched[0]))
        self.assertEqual(len(data["calls"]), len(raw))
        for n, call in enumerate(data["calls"]):
            call["review_result"]["cost"] = f"@cost{n}@"
        text = json.dumps(data)
        for n, value in enumerate(raw):
            text = text.replace(f'"@cost{n}@"', value)
        self.write(self.enriched)
        write_text(self.files[0], text)
        return self.files[0].name

    def test_the_enriched_experiment_is_scored_with_finite_sums(self):
        """Integration: the enriched starting experiment (two calls per run) is scored; cost 0.25 + 1.25 = 1.5,
        scores.json without infinity and NaN."""
        self.write(self.enriched)
        scores = self.score()
        efforts = [a["effort"]["cost"] for r in scores["arms"][0]["runs"] for a in r["attempts"]]
        self.assertIn(1.5, efforts)
        self.assertTrue(malformed.finite_text(self.scores_text()))

    def test_two_costs_of_1e308_are_a_value_error_naming_the_run_file(self):
        """Integration (counter case 1, verbatim): two calls with cost=1e308 pass the single check; the floating point
        sum would be inf: score_all ends with ValueError that names the run file; scores.json gets no Infinity."""
        name = self.with_costs("1e308", "1e308")
        with self.assertRaises(ValueError) as caught:
            self.score()
        self.assertIn(name, str(caught.exception))

    def test_two_costs_of_the_int_10_308_are_a_value_error_naming_the_run_file(self):
        """Integration (counter case 2, verbatim): two calls each with the whole number 10**308: the whole-number sum
        lies outside the floating point range (without an exception when summing): ValueError that names the run
        file."""
        name = self.with_costs("1" + "0" * 308, "1" + "0" * 308)
        with self.assertRaises(ValueError) as caught:
            self.score()
        self.assertIn(name, str(caught.exception))

    def test_saturation_of_all_run_files(self):
        """Integration (saturation series, row score_all+evaluate/run files): all number nodes of all run files at once
        set to 1e308, 10**308, -1e308 and mixed (once all, once without the id fields repetition and attempt); before
        every assignment of values, scores.json and the valid package e0 lie at the output place: score_all and evaluate
        each end with ValueError that names a file, with an unchanged output place (evaluations included), or with
        results in which every number is finite."""
        self.write(self.enriched)
        self.score()  # fix round 4: a valid output of the unmutated input is there before each saturation
        scoring.evaluate(self.root, "m", REFS, self.exp / "assignments.json", "e0")  # fix round 5: and a package
        places = malformed.run_place(self.exp)
        names = sorted(
            {p.name for p in self.exp.rglob("*") if p.is_file()} | {"e1.json", "e1.scores.json", "e1.report.md"}
        )
        evaluated = {"accepted": 0, "refused": 0}

        def call(datas, attempt):
            self.write(datas)
            score_and_evaluate(self.root, "m", REFS, attempt, evaluated)

        malformed.series(
            "score_all+evaluate/run files",
            self.enriched,
            call,
            places=places,
            exclude=tuple(self.files),
            names=names,
            skips=((), IDENTITY),
        )
        self.assertEqual(sum(evaluated.values()), 8)
        self.assertEqual(malformed.RAN["score_all+evaluate/run files"][0], 8)


# --- report: the sums of the comparison and the report (F1R3-2) -------------------------------------------------------


class CompareSumTests(SeriesMixin, unittest.TestCase):
    """Three arms (``l4_diff_only``, ``l6_ensemble``, ``l5_no_context`` without an answer) over the three demo cases:
    three runs per arm; two evaluation packages."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = demo_tree(Path(cls._tmp.name) / "project")
        for name in ("expa", "expb"):
            exp = prepare(cls.root, name, ["l4_diff_only", "l6_ensemble", "l5_no_context"])
            scoring.evaluate(cls.root, name, REFS, exp / "assignments.json", "e1")
        cls.scores_path = cls.root / "out" / "expa" / "evaluations" / "e1.scores.json"
        cls.stored = cls.scores_path.read_text(encoding="utf-8")
        cls.scores = json.loads(cls.stored)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def tearDown(self):
        write_text(self.scores_path, self.stored)

    def load(self, spec):
        return report.load_package(self.root / "out", spec, cfg.load_settings(self.root))

    def test_the_three_arms_compare(self):
        """Functional: the starting comparison with three arms per package delivers the table without inf and nan (exit
        0)."""
        code, out, err = compare(self.root)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(self.scores["arms"]), 3)
        self.assertTrue(malformed.finite_text(out))

    def test_findings_total_10_308_10_308_0_5_over_three_arms_is_refused(self):
        """Unit and functional (counter case, verbatim): three arms with course.findings_total 10**308, 10**308, 0.5
        (every single value finite and convertible): render_compare called directly raises ValueError, report --compare
        ends with exit 1 and `error: …`, never with OverflowError."""
        one, two = self.load("expa/e1"), self.load("expb/e1")
        for arm, value in zip(one["scores"]["arms"], (10**308, 10**308, 0.5), strict=True):
            arm["course"]["findings_total"] = value
        with self.assertRaises(ValueError):
            report.render_compare(one, two)
        data = json.loads(self.stored)
        for n, arm in enumerate(data["arms"]):
            arm["course"]["findings_total"] = f"@total{n}@"
        text = json.dumps(data)
        for n, raw in enumerate(("1" + "0" * 308, "1" + "0" * 308, "0.5")):
            text = text.replace(f'"@total{n}@"', raw)
        write_text(self.scores_path, text)
        code, out, err = compare(self.root)
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(err.startswith("error: "), err)

    def test_a_percent_value_beyond_the_float_range_is_refused(self):
        """Unit (formatting of percentages): _pct(1e308) would be `inf %`: ValueError; 0.5 stays `50.00 %`."""
        with self.assertRaises(ValueError):
            report._pct(1e308)
        self.assertTrue(report._pct(0.5).startswith("50.00"))

    def test_saturation_through_the_comparison(self):
        """Integration (saturation series, row report --compare/scores, saturated): all number nodes of the counting
        data of expa set at once (once all, once without the rates): report --compare ends with exit 1 and `error: …`
        that names the file of counting data or the package, with an unchanged output place, or with a table without a
        number that is not finite."""
        self.saturate_comparison(lambda: compare_outcome(self.root))

    def saturate_comparison(self, run):
        """The row ``report --compare/scores, saturated``: every saturation of the scores of ``expa`` written to its
        file, then ``run()`` through ``attempt``; the output place is the one of the kind ``compare`` (fix round 6)."""

        def call(text, attempt):
            write_text(self.scores_path, text)
            attempt(run)

        malformed.series(
            "report --compare/scores, saturated",
            self.scores,
            call,
            places=malformed.compare_place(self.root / "out", "expa", "expb"),
            exclude=(self.scores_path,),
            names=("e1.scores.json", "expa/e1"),
            as_text=True,
            skips=((), RATES),
        )

    def test_f1r6_2_the_saturation_series_of_the_comparison_watches_the_top_of_both_experiments(self):
        """Integration (defect injection): the same saturation series of the comparison, whose call changes `plan.json`
        on the top level of expb at every refusal: the series reports “refused, but the output place changed” with this
        file; its output place thus covers the top level of both experiments."""
        plan = self.root / "out" / "expb" / "plan.json"
        stored = plan.read_bytes()

        def run():
            try:
                return compare_outcome(self.root)
            except malformed.Rejected:
                plan.write_bytes(stored + b" ")  # the injected defect: a refusal changes a file of the experiment
                raise

        try:
            with self.assertRaises(AssertionError) as caught:
                self.saturate_comparison(run)
            self.assertIn("refused, but the output place changed: ['expb/plan.json']", str(caught.exception))
        finally:
            plan.write_bytes(stored)

    def test_saturation_of_objects_handed_in_directly(self):
        """Unit (saturation series, rows report.render_compare, saturated and report.render_report, saturated): the same
        settings of the counting data directly to render_compare and as input of the report to render_report (with
        coverage): ValueError or a text without a number that is not finite."""
        two = self.load("expb/e1")
        base = self.load("expa/e1")
        report_input = dict(
            self.scores, coverage={"cost": {"observed": 2, "total": 3}, "input_tokens": {"observed": 1, "total": 3}}
        )

        def compare_call(scores, attempt):
            attempt(lambda: malformed.Outcome(texts=(report.render_compare(base | {"scores": scores}, two),)))

        def report_call(data, attempt):
            attempt(lambda: malformed.Outcome(texts=(report.render_report(data),)))

        malformed.series("report.render_compare, saturated", self.scores, compare_call, skips=((), RATES))
        malformed.series("report.render_report, saturated", report_input, report_call, skips=((), RATES))


# --- metrics: direct callers with numbers -----------------------------------------------------------------------------


def planned(run_id, expected=2, hits=1):
    return {
        "run_id": run_id,
        "case_id": "c",
        "variant": "a",
        "run_status": "completed",
        "expected": expected,
        "hits": hits,
        "partial": False,
    }


class MetricsSumTests(SeriesMixin, unittest.TestCase):
    def test_saturation_of_operative_summary(self):
        """Unit (saturation series): three planned runs, all numbers set at once: operative_summary ends with ValueError
        or delivers only finite numbers; two runs with expected 10**308 are a ValueError (the sum is no convertible
        number)."""
        runs = [planned("r1"), planned("r2"), planned("r3")]

        def call(data, attempt):
            attempt(lambda: malformed.Outcome(values=(metrics.operative_summary(data),)))

        malformed.series("metrics.operative_summary, saturated", runs, call)
        with self.assertRaises(ValueError):
            metrics.operative_summary([planned("r1", 10**308, 0), planned("r2", 10**308, 0)])

    def test_saturation_of_the_count_metrics_and_the_spread(self):
        """Unit (saturation series): course_metrics, contract_metrics and spread (two blocks) with all numbers set at
        once: ValueError or only finite numbers in the result."""
        course = {"hits": 1, "findings_total": 3, "expected": 2}
        contract = {"tp": 1, "fp": 1, "fn": 1, "duplicates": 0, "unclear": 1}
        blocks = [{"repetition": n, "course": dict(course), "contract": dict(contract)} for n in (1, 2)]
        for name, func, valid in (
            ("course_metrics", metrics.course_metrics, course),
            ("contract_metrics", metrics.contract_metrics, contract),
            ("spread", metrics.spread, blocks),
        ):

            def call(data, attempt, func=func):
                attempt(lambda: malformed.Outcome(values=(func(data),)))

            with self.subTest(block=name):
                malformed.series(f"metrics.{name}, saturated", valid, call)


# --- the run id of the plan: a safe single file name (F1R3-3) ---------------------------------------------------------


class RunIdTests(unittest.TestCase):
    """A case folder whose name is a safe file name but no ``_ID`` (a space, an umlaut) is a valid case: ``run_all``
    writes its run, ``score_all`` and the comparison read it. A ``case_version`` and ``reference_version`` written as a
    number (``case.json`` and the reference files are taken unchecked) stay valid as well."""

    NAMES = ("case 1", "fäll 2")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = demo_tree(self.tmp / "project")
        self.refs = self.tmp / "refs"
        shutil.copytree(REFS, self.refs)
        for case in ("demo-01", "demo-03"):
            shutil.rmtree(self.root / "cases" / case)
            (self.refs / f"{case}.json").unlink()
        source = json.loads((self.root / "cases" / "demo-02" / "case.json").read_text(encoding="utf-8"))
        answer = (self.root / "replay" / "demo-02__l4_diff_only.txt").read_bytes()
        for n, name in enumerate(self.NAMES):
            folder = self.root / "cases" / name
            folder.mkdir()
            write_text(
                folder / "case.json",
                json.dumps(source | {"case_id": name, "case_version": 2 if n else "1"}, ensure_ascii=False),
            )
            shutil.copyfile(self.refs / "demo-02.json", self.refs / f"{name}.json")
            (self.root / "replay" / f"{name}__l4_diff_only.txt").write_bytes(answer)
        for path in self.refs.glob("*.json"):  # every reference as the number 1 (one version over the store)
            data = json.loads(path.read_text(encoding="utf-8"))
            write_text(path, json.dumps(data | {"reference_version": 1}, ensure_ascii=False))

    def run_experiment(self, name):
        pipeline.run_all(self.root, arms=["l4_diff_only"], references=self.refs, experiment=name)
        exp = self.root / "out" / name
        findings = [
            f["finding_id"]
            for p in sorted((exp / "runs").glob("*.json"))
            for c in json.loads(p.read_text(encoding="utf-8"))["calls"]
            for f in c["findings"]
        ]
        write_text(
            exp / "assignments.json",
            json.dumps(
                [
                    {
                        "finding_id": f,
                        "defect_id": None,
                        "assessment": "rejected",
                        "duplicate_of": None,
                        "decided_by": "maintainer",
                        "reason": "test",
                    }
                    for f in findings
                ]
            ),
        )
        return exp

    def test_a_case_folder_with_a_space_and_one_with_an_umlaut_run_and_are_scored(self):
        """Integration (compatibility through the real way): cases in the folders `case 1` and `fäll 2` (the latter with
        case_version as a number, all references with reference_version as a number): run_all writes their runs,
        score_all scores them, evaluate writes the packages and report --compare delivers the table (exit 0)."""
        for name in ("u", "v"):
            exp = self.run_experiment(name)
            self.assertTrue((exp / "runs" / "case 1__l4_diff_only__r1.json").is_file())
            self.assertTrue((exp / "runs" / "fäll 2__l4_diff_only__r1.json").is_file())
            scores = pipeline.score_all(self.root, name, references=self.refs)
            self.assertEqual({k["case_id"] for k in scores["arms"][0]["cases"]}, {"demo-02", *self.NAMES})
            scoring.evaluate(self.root, name, self.refs, exp / "assignments.json", "e1")
        code, out, err = compare(self.root, "u/e1", "v/e1")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("| l4_diff_only |", out)

    def test_f1r4_3_a_reference_version_that_is_a_list_is_evaluated(self):
        """Integration (through the real way): all references with reference_version [1] (the writer passes it through
        unchecked): run_all, score_all and evaluate run through; the package carries [1] as version, a second version
        {"a": 1} beside [1] is a ValueError that names the reference folder (no TypeError)."""
        for path in self.refs.glob("*.json"):
            data = json.loads(path.read_text(encoding="utf-8"))
            write_text(path, json.dumps(data | {"reference_version": [1]}, ensure_ascii=False))
        exp = self.run_experiment("w")
        pipeline.score_all(self.root, "w", references=self.refs)
        package = scoring.evaluate(self.root, "w", self.refs, exp / "assignments.json", "e1")
        self.assertEqual(package["reference_version"], [1])
        self.assertIn("reference [1]", package["label"])
        other = self.refs / "demo-02.json"
        write_text(other, json.dumps(json.loads(other.read_text(encoding="utf-8")) | {"reference_version": {"a": 1}}))
        with self.assertRaises(ValueError) as caught:
            scoring.evaluate(self.root, "w", self.refs, exp / "assignments.json", "e2")
        self.assertIn(str(self.refs.resolve()), str(caught.exception))
        self.assertFalse((exp / "evaluations" / "e2.json").exists())

    def test_run_ids_that_could_leave_the_runs_folder_are_refused(self):
        """Unit: `../outside`, `a/b`, `a\\b`, `C:x`, `.`, `..`, empty string, NUL: check_plan raises ValueError that
        names plan.json; `case 1__l4_diff_only__r1` and `fäll 2__x__r1` are valid."""

        def plan(run_id):
            return {
                "experiment_id": "x",
                "arms": ["a"],
                "repetitions": 1,
                "case_classes": [],
                "jobs": [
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
                ],
            }

        for bad in ("../outside", "a/b", "a\\b", "C:x", ".", "..", "", "a\0b"):
            with self.subTest(run_id=bad):
                with self.assertRaises(ValueError) as caught:
                    scoring.check_plan("plan.json", plan(bad))
                self.assertIn("plan.json", str(caught.exception))
        for good in ("case 1__l4_diff_only__r1", "fäll 2__x__r1", "demo-02__l4_diff_only__r1"):
            scoring.check_plan("plan.json", plan(good))


if __name__ == "__main__":
    unittest.main()
