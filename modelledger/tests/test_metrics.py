"""Tests for modelledger.metrics (RFC 0029 measurement contract, section 7 and 13.4)."""

import copy
import unittest

from modelledger import contracts as c
from modelledger import metrics as m

# (hits, findings_total) per arm for expected = 30, and the expected percent triple
# (precision, recall, f1) of the course table.
COURSE_ROWS = [
    ("l4_diff_only", 16, 51, (31.37, 53.33, 39.51)),
    ("l4_context", 30, 60, (50.0, 100.0, 66.67)),
    ("l5_no_context", 17, 51, (33.33, 56.67, 41.98)),
    ("l5_full", 28, 79, (35.44, 93.33, 51.38)),
    ("l5_selective_15", 29, 70, (41.43, 96.67, 58.0)),
    ("l6_general", 29, 70, (41.43, 96.67, 58.0)),
    ("l6_ensemble", 26, 41, (63.41, 86.67, 73.24)),
]


def run(run_id, status="completed", expected=1, hits=1, partial=False):
    return {
        "run_id": run_id,
        "case_id": "c1",
        "variant": "l4_diff_only",
        "run_status": status,
        "expected": expected,
        "hits": hits,
        "partial": partial,
    }


class CourseRowTests(unittest.TestCase):
    def test_seven_course_rows(self):
        """Unit: course table rows reproduce the published percentages."""
        course_arms = [arm for arm, spec in c.ARMS.items() if spec["findings_format"] == "course"]
        self.assertEqual([r[0] for r in COURSE_ROWS], course_arms)
        # the five house arms (three of them with requirements) and house_operation are not course rows:
        # 7 course arms + 6 = 13 arms
        self.assertEqual(len(course_arms) + 6, len(c.ARMS))
        for arm, hits, total, (prec, rec, f1) in COURSE_ROWS:
            with self.subTest(arm=arm):
                result = m.course_metrics({"hits": hits, "findings_total": total, "expected": 30})
                self.assertEqual(round(result["precision"] * 100, 2), prec)
                self.assertEqual(round(result["recall"] * 100, 2), rec)
                self.assertEqual(round(result["f1"] * 100, 2), f1)


class ZeroDenominatorTests(unittest.TestCase):
    def test_course_no_findings(self):
        """Unit: reference solutions but no findings."""
        r = m.course_metrics({"hits": 0, "findings_total": 0, "expected": 3})
        self.assertIsNone(r["precision"])
        self.assertEqual(r["recall"], 0.0)
        self.assertEqual(r["f1"], 0.0)

    def test_course_all_zero(self):
        """Unit: nothing at all gives all rates None."""
        r = m.course_metrics({"hits": 0, "findings_total": 0, "expected": 0})
        self.assertEqual((r["precision"], r["recall"], r["f1"]), (None, None, None))

    def test_contract_no_tp_fp(self):
        """Unit: only missed defects."""
        r = m.contract_metrics({"tp": 0, "fp": 0, "fn": 2, "duplicates": 0, "unclear": 0})
        self.assertIsNone(r["precision"])
        self.assertEqual(r["recall"], 0.0)
        self.assertEqual(r["f1"], 0.0)

    def test_contract_all_zero(self):
        """Unit: all counts zero gives all rates None."""
        r = m.contract_metrics({"tp": 0, "fp": 0, "fn": 0, "duplicates": 0, "unclear": 0})
        self.assertEqual((r["precision"], r["recall"], r["f1"]), (None, None, None))


class Example134Tests(unittest.TestCase):
    def test_contract_example(self):
        """Unit: 13.4 example, contract mode, duplicate is noise only."""
        r = m.contract_metrics({"tp": 1, "fp": 0, "fn": 0, "duplicates": 1, "unclear": 0})
        self.assertEqual((r["precision"], r["recall"], r["f1"]), (1.0, 1.0, 1.0))
        self.assertEqual(r["duplicates"], 1)

    def test_course_example(self):
        """Unit: 13.4 example, course mode counts the duplicate as finding."""
        r = m.course_metrics({"hits": 1, "findings_total": 2, "expected": 1})
        self.assertEqual((r["precision"], r["recall"]), (0.5, 1.0))
        self.assertAlmostEqual(r["f1"], 2 / 3)

    def test_contract_formulas(self):
        """Unit: contract rates with mixed counts."""
        r = m.contract_metrics({"tp": 3, "fp": 1, "fn": 2, "duplicates": 4, "unclear": 5})
        self.assertEqual(r["precision"], 0.75)
        self.assertEqual(r["recall"], 0.6)
        self.assertAlmostEqual(r["f1"], 6 / 9)
        self.assertEqual((r["duplicates"], r["unclear"]), (4, 5))


class KeySetTests(unittest.TestCase):
    def test_result_keys(self):
        """Unit: result keys are counts plus precision, recall, f1."""
        r1 = m.course_metrics({"hits": 1, "findings_total": 1, "expected": 1})
        r2 = m.contract_metrics({"tp": 1, "fp": 0, "fn": 0, "duplicates": 0, "unclear": 0})
        self.assertEqual(set(r1), set(c.COUNTS_COURSE + c.METRICS_EXTRA))
        self.assertEqual(set(r2), set(c.COUNTS_CONTRACT + c.METRICS_EXTRA))


class OperativeTests(unittest.TestCase):
    def test_three_runs(self):
        """Unit: completed, failed without result, aborted with partial result."""
        runs = [run("r1", "completed", 2, 2), run("r2", "failed", 3, None), run("r3", "aborted", 2, 1, True)]
        s = m.operative_summary(runs)
        self.assertEqual((s["planned"], s["completed"], s["failed"], s["aborted"], s["invalid"]), (3, 1, 1, 1, 0))
        self.assertEqual((s["expected"], s["hits"], s["missed"]), (7, 3, 4))
        self.assertEqual(s["recall"], 3 / 7)
        self.assertEqual(s["failed_runs"], ["r2", "r3"])
        self.assertEqual(s["partial_runs"], ["r3"])
        self.assertEqual(s["clean_completed"], 0)

    def test_clean_cases(self):
        """Unit: failed run with expected 0 is no clean case, completed one is."""
        s = m.operative_summary([run("r1", "failed", 0, None)])
        self.assertEqual(s["clean_completed"], 0)
        self.assertEqual(s["failed_runs"], ["r1"])
        self.assertIsNone(s["recall"])
        s = m.operative_summary([run("r1", "completed", 0, 0)])
        self.assertEqual(s["clean_completed"], 1)
        self.assertEqual(s["failed_runs"], [])

    def test_result_keys(self):
        """Unit: summary has exactly the documented keys."""
        s = m.operative_summary([run("r1")])
        self.assertEqual(
            set(s),
            {
                "planned",
                "completed",
                "failed",
                "aborted",
                "invalid",
                "expected",
                "hits",
                "missed",
                "recall",
                "failed_runs",
                "partial_runs",
                "clean_completed",
            },
        )

    def test_example_planned_run(self):
        """Unit: contracts.EXAMPLE_PLANNED_RUN is a valid input."""
        s = m.operative_summary([copy.deepcopy(c.EXAMPLE_PLANNED_RUN)])
        self.assertEqual((s["planned"], s["hits"], s["recall"]), (1, 1, 1.0))

    def test_empty_list(self):
        """Unit: no runs gives zero counts and recall None."""
        s = m.operative_summary([])
        self.assertEqual((s["planned"], s["expected"], s["recall"]), (0, 0, None))


def block(repetition, hits, total, expected):
    return {
        "repetition": repetition,
        "course": {"hits": hits, "findings_total": total, "expected": expected},
        "contract": {"tp": hits, "fp": total - hits, "fn": expected - hits, "duplicates": 0, "unclear": 0},
    }


class SpreadTests(unittest.TestCase):
    def test_mean_min_max_over_blocks(self):
        """Unit: mean, minimum and maximum per metric over the blocks, blocks with None left out and named."""
        out = m.spread([block(1, 1, 2, 2), block(2, 2, 2, 2), block(3, 0, 0, 2)])
        self.assertEqual((out["repetitions"], out["single"], out["note"]), (3, False, None))
        precision = out["summary"]["course"]["precision"]
        self.assertEqual((precision["mean"], precision["min"], precision["max"]), (0.75, 0.5, 1.0))
        self.assertEqual((precision["valid_blocks"], precision["null_blocks"]), (2, [3]))
        recall = out["summary"]["course"]["recall"]
        self.assertEqual((recall["mean"], recall["min"], recall["max"], recall["valid_blocks"]), (0.5, 0.0, 1.0, 3))
        self.assertEqual(out["summary"]["contract"]["recall"]["null_blocks"], [])
        self.assertEqual([b["repetition"] for b in out["blocks"]], [1, 2, 3])
        self.assertIsNone(out["blocks"][2]["course"]["precision"])  # raw block values stay

    def test_blocks_are_micro_means_not_means_of_case_rates(self):
        """Unit: a block computes from summed counts; the metric is not the mean of rates per case."""
        block_values = m.spread([block(1, 3, 4, 4)])["blocks"][0]["course"]
        self.assertEqual((block_values["precision"], block_values["recall"]), (0.75, 0.75))

    def test_single_repetition_says_no_spread(self):
        """Unit: with one block the note reads 'one repetition, no spread' and there is no averaging."""
        out = m.spread([block(1, 1, 1, 1)])
        self.assertEqual((out["repetitions"], out["single"], out["summary"]), (1, True, None))
        self.assertEqual(out["note"], "one repetition, no spread")
        self.assertEqual(out["blocks"][0]["course"]["f1"], 1.0)

    def test_all_blocks_without_value(self):
        """Unit: if all blocks are None, mean, minimum and maximum are None and the valid blocks 0."""
        out = m.spread([block(1, 0, 0, 0), block(2, 0, 0, 0)])
        f1 = out["summary"]["course"]["f1"]
        self.assertEqual(
            (f1["mean"], f1["min"], f1["max"], f1["valid_blocks"], f1["null_blocks"]), (None, None, None, 0, [1, 2])
        )

    def test_spread_errors(self):
        """Unit: empty list, duplicate or unfitting repetition and missing counts are ValueError."""
        bad = [
            [],
            [block(1, 1, 1, 1), block(1, 1, 1, 1)],
            [block(0, 1, 1, 1)],
            [block("1", 1, 1, 1)],
            [{"repetition": 1, "course": {"hits": 1, "findings_total": 1, "expected": 1}}],
            [{**block(1, 1, 1, 1), "extra": 1}],
            [block(1, 3, 1, 1)],
            ["x"],
        ]
        for blocks in bad:
            with self.subTest(blocks=blocks), self.assertRaises(ValueError):
                m.spread(blocks)


class ErrorTests(unittest.TestCase):
    def assertRaisesField(self, field, func, *args):
        with self.assertRaises(ValueError) as ctx:
            func(*args)
        self.assertIn(field, str(ctx.exception))

    def test_course_errors(self):
        """Unit: course input validation."""
        ok = {"hits": 1, "findings_total": 2, "expected": 3}
        for field in ok:
            bad = dict(ok)
            del bad[field]
            with self.subTest(missing=field):
                self.assertRaisesField(field, m.course_metrics, bad)
        self.assertRaisesField("extra", m.course_metrics, {**ok, "extra": 1})
        self.assertRaisesField("hits", m.course_metrics, {**ok, "hits": True})
        self.assertRaisesField("hits", m.course_metrics, {**ok, "hits": 1.0})
        self.assertRaisesField("expected", m.course_metrics, {**ok, "expected": -1})
        self.assertRaisesField("hits", m.course_metrics, {**ok, "hits": 4})
        self.assertRaisesField("hits", m.course_metrics, {**ok, "hits": 3, "findings_total": 2})

    def test_contract_errors(self):
        """Unit: contract input validation."""
        ok = {"tp": 1, "fp": 0, "fn": 0, "duplicates": 0, "unclear": 0}
        bad = dict(ok)
        del bad["unclear"]
        self.assertRaisesField("unclear", m.contract_metrics, bad)
        self.assertRaisesField("extra", m.contract_metrics, {**ok, "extra": 1})
        self.assertRaisesField("fp", m.contract_metrics, {**ok, "fp": False})
        self.assertRaisesField("fn", m.contract_metrics, {**ok, "fn": -2})
        self.assertRaisesField("counts", m.contract_metrics, [1, 2])

    def test_operative_errors(self):
        """Unit: operative input validation."""
        f = m.operative_summary
        self.assertRaisesField("run_status", f, [run("r1", "weird", 1, None)])
        self.assertRaisesField("run_id", f, [run("r1"), run("r1")])
        bad = run("r1")
        del bad["partial"]
        self.assertRaisesField("partial", f, [bad])
        self.assertRaisesField("hits", f, [run("r1", "completed", 1, None)])
        self.assertRaisesField("hits", f, [run("r1", "failed", 1, 1, False)])
        self.assertRaisesField("partial", f, [run("r1", "completed", 1, 1, True)])
        self.assertRaisesField("hits", f, [run("r1", "aborted", 1, None, True)])
        self.assertRaisesField("expected", f, [run("r1", "completed", -1, 0)])
        self.assertRaisesField("hits", f, [run("r1", "completed", 1, 2)])
        self.assertRaisesField("hits", f, [run("r1", "completed", 1, True)])
        self.assertRaisesField("extra", f, [{**run("r1"), "extra": 1}])

    def test_a_run_id_that_is_not_text_is_a_value_error(self):
        """Unit (required case 7): run_id as list, object, number, null, empty string: ValueError (no TypeError from the
        set lookup)."""
        for bad in ([], ["r1"], {}, {"a": 1}, 3, None, ""):
            with self.subTest(run_id=bad):
                self.assertRaisesField("run_id", m.operative_summary, [{**run("r1"), "run_id": bad}])


if __name__ == "__main__":
    unittest.main()
