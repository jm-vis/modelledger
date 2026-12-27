"""Tests of the two requirements arms ``house_requirements`` and ``house_standard`` (addendum 1.4, required
cases 1 to 10).

Cases 1 and 5 compare against SHA-256 anchors computed on the code before the package: the test calculates the sum
at the new code and compares it with the literal, it never rebuilds the expected text. Nothing here calls a model.
"""

import copy
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from modelledger import cases, pipeline
from modelledger import contracts as c
from modelledger import settings as cfg
from modelledger.session_logs import input_text
from modelledger.tests.fixtures import build_input, modelquorum_settings
from modelledger.tests.scripted_reviewer import NORM
from modelledger.tests.test_integration import ClaudeProject, edit_json, ledger_rows, read_json, write_text

HOUSE = Path(__file__).resolve().parents[1] / "cases" / "house"
NEW_ARMS = ("house_requirements", "house_standard")
OLD_HOUSE_ARMS = ("house_diff_only", "house_context")
TODAYS_DEFAULT = (
    "l4_diff_only",
    "l4_context",
    "l5_no_context",
    "l5_full",
    "l5_selective_15",
    "l6_general",
    "l6_ensemble",
    "house_diff_only",
    "house_context",
)
HOUSE_FORMAT = (
    "Report each finding as one line `<MUSS|SOLL|HINWEIS> | <file>:<line> | <error class "
    "or -> | <text>`. If you find nothing, answer with the single line `NONE`. Report "
    "nothing else."
)
# The wording of the work order, one text with single spaces where the template breaks its lines.
STANDARD = " ".join(
    [
        "Report a finding only if the change behaves wrongly against the task, the requirements or a contract visible in the",
        "material: name the input or situation and the wrong result. Do not report style, naming or the wording of messages;",
        "missing tests; performance or portability that no requirement asks for; inputs that the code in the material cannot",
        "produce; behaviour that the task or the requirements ask for or leave open; remarks without effect on a result. If",
        "you cannot decide from the material whether something is a defect, report it as HINWEIS and say what you could not",
        "check.",
    ]
)
# Anchors of the state before the package (SHA-256 over the UTF-8 bytes; the two hashes at the end are return values).
ANCHOR_INSTRUCTIONS = "c9a4fa240f01af2cd0803196abbc064076d5aa839f0fcbcbbe14909d95a4cbb6"
# ANCHORS recomputed for the cleaned house-07 in the clean-up package; earlier values: source commit.
ANCHORS = {
    "house_diff_only": {
        "input_text": "33d237546222e53ba92c5a019c3a71b81b3adde649fbefaf8bdc5a4f773eff1e",
        "build_input": "c735ce6a87e349b54532179aa8bcee73be62cdf1cd5770fbe9a215d03a27632f",
        "input_hash": "484ca7452c376a6a3302f03a9c061c83e323126144e3bf94629c254fd4b36144",
    },
    "house_context": {
        "input_text": "7efcb3bf8ad7fc599824aa954071773a788880f275ee1676131870db5777ceb5",
        "build_input": "3b7e2e8951387625de379f73387b9777cedef71818e0dbdff653c367dca4d7a6",
        "input_hash": "ab44697f902f9f2f336886cf2d0dd5355af1db572990ca513d198448ee08aa57",
    },
}


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def house_case(number: int) -> dict:
    """A house case read with json.loads from the UTF-8 text of its file."""
    return json.loads((HOUSE / f"house-{number:02d}" / "case.json").read_text(encoding="utf-8"))


def without_requirements(case: dict, value) -> dict:
    result = copy.deepcopy(case)
    result["meta"]["visible_requirements"] = value
    return result


class AnchorTests(unittest.TestCase):
    def test_case_1_old_arms_are_unchanged_character_for_character(self):
        """Required case 1: input text, Codex input and input hash of house_diff_only and house_context at house-07
        equal the anchors; no key ``requirements``, no block ``Requirements:``."""
        case = house_case(7)
        for arm, anchors in ANCHORS.items():
            with self.subTest(arm=arm):
                rin = cases.reviewer_input(case, arm)
                self.assertNotIn("requirements", rin)
                self.assertNotIn("Requirements:", input_text(rin))
                self.assertNotIn("Requirements:", build_input(rin))
                self.assertEqual(sha(input_text(rin)), anchors["input_text"])
                self.assertEqual(sha(build_input(rin)), anchors["build_input"])
                self.assertEqual(pipeline._input_hash(case, arm), anchors["input_hash"])

    def test_case_5_the_eleven_old_instructions_are_unchanged(self):
        """Required case 5: the eleven keys of INSTRUCTIONS before the package, serialized as in the work order, have
        the anchor sum."""
        old = {
            key: text for key, text in cases.INSTRUCTIONS.items() if key not in NEW_ARMS and key != "house_standard_v2"
        }
        self.assertEqual(len(old), 11)
        self.assertEqual(sha(json.dumps(old, sort_keys=True, ensure_ascii=False)), ANCHOR_INSTRUCTIONS)

    def test_case_5_the_standard_is_in_house_standard_exactly_once_and_only_there(self):
        """Required case 5: house_standard holds the standard exactly once and ends with the house format;
        house_requirements does not hold it; no other instruction does."""
        text = cases.INSTRUCTIONS["house_standard"]
        self.assertEqual(text.count(STANDARD), 1)
        self.assertTrue(text.endswith(HOUSE_FORMAT))
        self.assertEqual(
            text, "Review the change (title, diff, task, requirements and context). " + STANDARD + " " + HOUSE_FORMAT
        )
        requirements = cases.INSTRUCTIONS["house_requirements"]
        self.assertEqual(
            requirements, "Review the change (title, diff, task, requirements and context). " + HOUSE_FORMAT
        )
        for key, other in cases.INSTRUCTIONS.items():
            if key != "house_standard":
                with self.subTest(key=key):
                    self.assertNotIn(STANDARD, other)
                    if key != "house_standard_v2":  # the second version opens with the same sentence start
                        self.assertNotIn("Report a finding only if", other)


class InputTests(unittest.TestCase):
    def test_case_2_requirements_equal_the_case_text_and_the_block_sits_between_task_and_diff_once(self):
        """Required case 2: at every house case and both new arms: ``requirements`` is the case text, the block stands
        exactly once, after the task and before the diff."""
        for number in range(1, 11):
            case = house_case(number)
            required = case["meta"]["visible_requirements"]
            for arm in NEW_ARMS:
                with self.subTest(case=case["case_id"], arm=arm):
                    rin = cases.reviewer_input(case, arm)
                    self.assertEqual(rin["requirements"], required)
                    self.assertEqual(rin["task"], case["task"])
                    self.assertEqual(c.check_reviewer_input(rin), [])
                    text = input_text(rin)
                    block = f"Requirements:\n{required}\n\n"
                    self.assertEqual(text.count(block), 1)
                    task_at = text.index(f"Task:\n{case['task']}\n\n")
                    block_at = text.index(block)
                    diff_at = text.index(f"Diff:\n{case['diff']}\n")
                    self.assertLess(task_at, block_at)
                    self.assertEqual(block_at, task_at + len(f"Task:\n{case['task']}\n\n"))  # directly after
                    self.assertEqual(block_at + len(block), diff_at)  # directly before
                    self.assertEqual(text.index("Title: "), 0)
                    if rin["context"]:  # the context follows the diff
                        self.assertLess(diff_at, text.index("\nContext:\n"))

    def test_case_3_no_visible_requirements_means_not_applicable_and_a_value_error(self):
        """Required case 3: no text and only white space: both new arms are not applicable (the way of a missing task),
        reviewer_input raises ValueError naming case and arm; the old arms stay applicable."""
        for value in (None, "", "   ", " \n\t \r\n"):
            case = without_requirements(house_case(3), value)
            for arm in NEW_ARMS:
                with self.subTest(value=value, arm=arm):
                    self.assertFalse(pipeline._applies(case, arm))
                    self.assertEqual(pipeline._reason_not_applicable(case, arm), "arm needs the visible requirements")
                    self.assertIsNone(pipeline._input_hash(case, arm))
                    with self.assertRaises(ValueError) as caught:
                        cases.reviewer_input(case, arm)
                    self.assertIn(repr(case["case_id"]), str(caught.exception))
                    self.assertIn(repr(arm), str(caught.exception))
            for arm in OLD_HOUSE_ARMS:
                with self.subTest(value=value, old=arm):
                    self.assertTrue(pipeline._applies(case, arm))
                    self.assertNotIn("requirements", cases.reviewer_input(case, arm))

    def test_case_3_a_missing_task_keeps_its_own_reason(self):
        """Required case 3: a case without task keeps ``arm needs a task`` for the new arms too."""
        case = copy.deepcopy(house_case(3))
        case["task"] = None
        for arm in NEW_ARMS:
            self.assertEqual(pipeline._reason_not_applicable(case, arm), "arm needs a task")

    def test_case_4_check_reviewer_input_allows_requirements_and_still_refuses_the_reference_keys(self):
        """Required case 4: ``requirements`` is allowed; every key of FORBIDDEN_IN_REVIEWER_INPUT stays refused."""
        self.assertIn("requirements", c.REVIEWER_INPUT_FIELDS)
        rin = cases.reviewer_input(house_case(7), "house_standard")
        self.assertEqual(c.check_reviewer_input(rin), [])
        self.assertEqual(c.check_reviewer_input({"requirements": "x"}), [])
        self.assertEqual(len(c.FORBIDDEN_IN_REVIEWER_INPUT), 9)
        for key in c.FORBIDDEN_IN_REVIEWER_INPUT:
            with self.subTest(key=key):
                errors = c.check_reviewer_input(rin | {key: "x"})
                self.assertEqual(len(errors), 1)
                self.assertIn("reference-solution field", errors[0])
        self.assertEqual(len(c.check_reviewer_input(rin | {"unknown": "x"})), 1)

    def test_case_7_the_codex_input_carries_the_same_block_in_the_same_order(self):
        """Required case 7: build_input of the new arms: instruction first, then the input text; the block stands once,
        between task and diff; the old arms carry no block."""
        case = house_case(7)
        required = case["meta"]["visible_requirements"]
        for arm in NEW_ARMS:
            with self.subTest(arm=arm):
                rin = cases.reviewer_input(case, arm)
                text = build_input(rin)
                self.assertTrue(text.startswith(rin["instructions"] + "\n\n"))
                self.assertTrue(text.endswith(input_text(rin)))
                block = f"Requirements:\n{required}\n\n"
                self.assertEqual(text.count(block), 1)
                self.assertLess(text.index("Task:\n"), text.index(block))
                self.assertEqual(text.index(block) + len(block), text.index("Diff:\n"))
        for arm in OLD_HOUSE_ARMS:
            self.assertNotIn("Requirements:", build_input(cases.reviewer_input(case, arm)))


class ShapeTests(unittest.TestCase):
    def write_settings(self, root, data):
        (Path(root) / "review-metrics.json").write_text(json.dumps(data), encoding="utf-8")

    def test_case_6_every_arm_carries_the_flag_and_only_the_new_arms_set_it(self):
        """Required case 6: includes_requirements is a bool at every arm, true exactly at the two new arms, which
        otherwise mirror house_context."""
        for name, arm in c.ARMS.items():
            with self.subTest(arm=name):
                self.assertIsInstance(arm["includes_requirements"], bool)
                self.assertEqual(arm["includes_requirements"], name in NEW_ARMS or name == "house_standard_v2")
        for name in NEW_ARMS:
            self.assertEqual(c.ARMS[name], c.ARMS["house_context"] | {"includes_requirements": True})

    def test_case_6_the_default_of_arms_is_todays_list_of_nine_in_the_same_order(self):
        """Required case 6: the default of ``arms`` (without a file, with a file lacking the key, and the module
        default) is today's nine arms in order."""
        self.assertEqual(cfg.DEFAULTS["arms"], list(TODAYS_DEFAULT))
        self.assertEqual(cfg.default_arms(), list(TODAYS_DEFAULT))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(cfg.load_settings(tmp)["arms"], list(TODAYS_DEFAULT))
            self.write_settings(tmp, {"out_dir": "elsewhere"})
            self.assertEqual(cfg.load_settings(tmp)["arms"], list(TODAYS_DEFAULT))

    def test_case_6_the_setting_accepts_both_new_arms_when_named(self):
        """Required case 6: allowed are all arms with ``course``, the new ones included, on explicit naming."""
        for name in NEW_ARMS:
            self.assertIn(name, cfg.course_arms())
        with tempfile.TemporaryDirectory() as tmp:
            self.write_settings(tmp, {"arms": list(NEW_ARMS)})
            self.assertEqual(cfg.load_settings(tmp)["arms"], list(NEW_ARMS))
            self.write_settings(tmp, {"arms": ["house_context", "house_standard"]})
            self.assertEqual(cfg.load_settings(tmp)["arms"], ["house_context", "house_standard"])
            self.write_settings(tmp, {"arms": ["house_operation"]})
            with self.assertRaises(ValueError):
                cfg.load_settings(tmp)

    def test_case_6_check_arms_allows_them_in_course_and_refuses_them_in_operation(self):
        """Required case 6: _check_arms: allowed in ``course``, refused in ``operation``."""
        pipeline._check_arms(list(NEW_ARMS), "course")
        pipeline._check_arms(list(NEW_ARMS) + ["house_context"])
        for name in NEW_ARMS:
            with self.subTest(arm=name):
                with self.assertRaises(ValueError) as caught:
                    pipeline._check_arms([name], "operation")
                self.assertIn(name, str(caught.exception))
                self.assertIn("operation", str(caught.exception))


class RecipeTests(unittest.TestCase):
    def test_case_10_each_new_arm_has_its_own_recipe_for_a_real_reviewer_path(self):
        """Required case 10: _recipes gives house_context, house_requirements and house_standard three different
        recipes, each equal to settings.recipe_version over the instruction of the arm; both guests of modelquorum."""
        arms = ["house_context", *NEW_ARMS]
        reviewers = {
            "modelquorum codex": cfg.normalize_reviewer(modelquorum_settings()),
            "modelquorum claude": cfg.normalize_reviewer(
                modelquorum_settings(tool="claude", model="claude-fable-5-2", effort="high")
            ),
        }
        for kind, settings in reviewers.items():
            with self.subTest(kind=kind):
                recipes = pipeline._recipes(arms, settings, "2.1.316")
                self.assertEqual(list(recipes), arms)
                self.assertEqual(len(set(recipes.values())), 3)
                for arm in arms:
                    self.assertEqual(recipes[arm], cfg.recipe_version(settings, "2.1.316", cases.INSTRUCTIONS[arm]))
                    self.assertRegex(recipes[arm], r"^[0-9a-f]{8}$")

    def test_case_8_the_replay_reviewer_gives_no_recipe(self):
        """Required case 8 (limit): the replay reviewer delivers no recipe version."""
        self.assertEqual(pipeline._recipes(list(NEW_ARMS), {"kind": "replay", "replay_dir": "x"}, None), {})


class MockReviewerRunTests(ClaudeProject):
    """Required case 10: a run with the scripted reviewer for house_standard carries its recipe version."""

    def setUp(self):
        super().setUp()
        edit_json(self.root / "review-metrics.json", lambda d: d.update(arms=["house_standard"]))

    @staticmethod
    def behave(rin, role, run_dir, n):
        """The probes get their default answer, every case the answer ``NONE``."""
        return None if rin["case_id"].startswith("probe-") else {"text": "NONE"}

    def test_case_10_the_recipe_of_house_standard_stands_in_the_start_record_and_the_run_file(self):
        """Required case 10: plan recipes, start record of the call, ledger run row: the recipe version of
        house_standard; the case without a task stays invalid."""
        _, plan = self.run_exp(self.behave)
        expected = cfg.recipe_version(NORM, plan["cli_version"], cases.INSTRUCTIONS["house_standard"])
        self.assertEqual(plan["recipes"], {"house_standard": expected})
        self.assertEqual(plan["arms"], ["house_standard"])
        for run in ("demo-01__house_standard__r1", "demo-02__house_standard__r1"):
            data = read_json(self.exp / "runs" / f"{run}.json")
            self.assertEqual(data["run_status"], "completed", run)
            self.assertEqual(data["calls"][0]["review_result"]["start_record"]["recipe_version"], expected, run)
            self.assertEqual(data["calls"][0]["reviewer_input"]["arm"], "house_standard")
            self.assertIn("requirements", data["calls"][0]["reviewer_input"])
        write_text(self.exp / "assignments.json", "[]")
        pipeline.score_all(self.root, "exp", references=self.refs)
        runs = [r for r in ledger_rows(self.root, "exp") if r["record_type"] == "run"]
        done = [r for r in runs if r["run_status"] == "completed"]
        self.assertEqual(len(done), 2)
        self.assertEqual({r["recipe_version"] for r in done}, {expected})
        self.assertEqual(read_json(self.exp / "runs" / "demo-03__house_standard__r1.json")["run_status"], "invalid")


class ReplayRunTests(unittest.TestCase):
    """Required case 8: a plan with both new arms runs through ``run``, ``score`` and ``report`` (replay reviewer)."""

    ARMS = ["house_context", *NEW_ARMS]

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name) / "project"
        for name in ("house-01", "house-02", "house-03"):
            shutil.copytree(HOUSE / name, cls.root / "cases" / name, ignore=shutil.ignore_patterns("manifest.json"))
        blank = cls.root / "cases" / "house-03" / "case.json"
        data = json.loads(blank.read_text(encoding="utf-8"))
        data["meta"]["visible_requirements"] = "  \n"
        write_text(blank, json.dumps(data))
        cls.refs = Path(cls._tmp.name) / "refs"
        cls.refs.mkdir()
        (cls.root / "replay").mkdir()
        defect = {
            "defect_id": "D1",
            "cause": "cause",
            "location": "contracts.py:1",
            "impact": "impact",
            "severity": "high",
            "critical": False,
            "evidence": "p1a-r1.md:10",
            "confirmed_by": "abc1234",
        }
        for name in ("house-01", "house-02", "house-03"):
            write_text(
                cls.refs / f"{name}.json",
                json.dumps({"reference_version": "1", "case_status": "confirmed", "defects": [defect]}),
            )
        write_text(
            cls.root / "review-metrics.json",
            json.dumps(
                {
                    "case_dir": "cases",
                    "ledger_path": "out/metrics-ledger.jsonl",
                    "out_dir": "out",
                    "reviewer": {"kind": "replay", "replay_dir": "replay"},
                    "arms": ["house_context"],
                }
            ),
        )
        for name in ("house-01", "house-02", "house-03"):
            for arm in cls.ARMS:
                if arm == "house_context" or name != "house-03":
                    write_text(cls.root / "replay" / f"{name}__{arm}.txt", "MUSS | contracts.py:12 | - | a defect\n")
        cls.plan = pipeline.run_all(cls.root, arms=cls.ARMS, references=cls.refs, experiment="req")
        assignments = []
        for case in ("house-01", "house-02", "house-03"):
            for arm in cls.ARMS:
                if arm == "house_context" or case != "house-03":
                    assessment = "rejected" if arm == "house_standard" else "confirmed"
                    assignments.append(
                        {
                            "finding_id": f"{case}__{arm}__r1__general__t1-f001",
                            "defect_id": None if assessment == "rejected" else "D1",
                            "assessment": assessment,
                            "duplicate_of": None,
                            "decided_by": "t",
                            "reason": "r",
                        }
                    )
        write_text(cls.root / "out" / "req" / "assignments.json", json.dumps(assignments))
        cls.scores = pipeline.score_all(cls.root, "req", references=cls.refs)
        cls.text = pipeline.report_all(cls.root, "req").read_text(encoding="utf-8")
        cls.rows = ledger_rows(cls.root, "req")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_case_8_the_plan_names_the_arms_and_has_no_recipe(self):
        """Required case 8: the plan carries the three arms and nine jobs; the replay reviewer has no recipe."""
        self.assertEqual(self.plan["arms"], self.ARMS)
        self.assertEqual(len(self.plan["jobs"]), 9)
        self.assertEqual(self.plan["recipes"], {})

    def test_case_8_only_the_case_without_requirements_is_not_applicable_for_the_new_arms(self):
        """Required case 8 and 3: house-03 is not applicable for the new arms (invalid, with its reason), but applicable
        for house_context."""
        by_run = {job["run_id"]: job for job in self.plan["jobs"]}
        for arm in NEW_ARMS:
            job = by_run[f"house-03__{arm}__r1"]
            self.assertEqual(
                (job["applicable"], job["reason"], job["input_hash"]),
                (False, "arm needs the visible requirements", None),
            )
            row = next(r for r in self.rows if r["record_type"] == "run" and r["run_id"] == job["run_id"])
            self.assertEqual(
                (row["run_status"], row["abort_reason"]), ("invalid", "arm needs the visible requirements")
            )
            self.assertTrue(by_run[f"house-01__{arm}__r1"]["applicable"])
        self.assertTrue(by_run["house-03__house_context__r1"]["applicable"])

    def test_case_8_score_and_report_carry_both_arms(self):
        """Required case 8: scores and report list both new arms; the confirmed arm has its hits, the rejected arm
        none."""
        by_arm = {a["variant"]: a for a in self.scores["arms"]}
        self.assertEqual(list(by_arm), self.ARMS)
        self.assertEqual(by_arm["house_requirements"]["operative"]["hits"], 2)
        self.assertEqual(by_arm["house_standard"]["operative"]["hits"], 0)
        self.assertEqual(by_arm["house_requirements"]["operative"]["invalid"], 1)
        for arm in NEW_ARMS:
            self.assertIn(arm, self.text)
        self.assertIn("| course |", self.text)

    def test_case_8_the_run_files_keep_the_requirements_in_the_input(self):
        """Required case 8: the run file of a new arm keeps the reviewer input with ``requirements``; the old arm does
        not."""
        exp = self.root / "out" / "req" / "runs"
        for arm in NEW_ARMS:
            call = read_json(exp / f"house-01__{arm}__r1.json")["calls"][0]["reviewer_input"]
            self.assertEqual(call["requirements"], house_case(1)["meta"]["visible_requirements"])
        old = read_json(exp / "house-01__house_context__r1.json")["calls"][0]["reviewer_input"]
        self.assertNotIn("requirements", old)


if __name__ == "__main__":
    unittest.main()
