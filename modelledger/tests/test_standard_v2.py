"""Tests of the arm ``house_standard_v2`` (required cases V1 to V8 of the second variant of the review standard).

V1 to V4 compare against SHA-256 anchors computed on the code before the package: the test calculates the sum at the new
code and compares it with the literal; it never rebuilds the expected text of an old arm. The wording of the second
standard stands here once as a literal, and its own length and sum are checked against the work order, so the literal
cannot drift from it. Nothing here calls a model.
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
NEW = "house_standard_v2"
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
THIRTEEN_KEYS = (
    "house_context",
    "house_diff_only",
    "house_operation",
    "house_requirements",
    "house_standard",
    "l4_context",
    "l4_diff_only",
    "l5_full",
    "l5_no_context",
    "l5_selective_15",
    "l6_ensemble:pattern",
    "l6_ensemble:security",
    "l6_general",
)
INTRO = "Review the change (title, diff, task, requirements and context). "
HOUSE_FORMAT = (
    "Report each finding as one line `<MUSS|SOLL|HINWEIS> | <file>:<line> | <error class "
    "or -> | <text>`. If you find nothing, answer with the single line `NONE`. Report "
    "nothing else."
)
# The wording of the work order, one text with single spaces where the template breaks its lines.
STANDARD_V2 = " ".join(
    [
        "Report a finding only if the change behaves wrongly against the task, the requirements or a contract visible in",
        "the material: name the input or situation and the wrong result. Data that reaches the code from a file, the",
        "command line, the environment or a caller can have any type and value, also where the code in the material",
        "writes such data itself; a crash or a wrong result on such data is a finding. Where the task and the",
        "requirements are silent, measure the change against its evident purpose: a check that lets invalid data pass,",
        "a record that states something that did not happen and a step that loses data a later step needs are",
        "findings. Do not report style, naming or the wording of messages; missing tests; performance or portability",
        "that no requirement asks for; situations that no input can bring about; behaviour that the task or the",
        "requirements ask for; remarks without effect on a result. If you cannot decide from the material whether",
        "something is a defect, report it as HINWEIS and say what you could not check.",
    ]
)
STANDARD_V2_SHA = "42ef9d964dbae78552efb00555a7e1c6e579e5d481a87dab4cf89c90260fbbba"
INSTRUCTION_V2_SHA = "155488b27e5cd763023756f170c1b9d0e40530a6fd209e19dae05685c3b464aa"
# Anchors of the state before the package (SHA-256 over the UTF-8 bytes).
ANCHOR_THIRTEEN = "5683dba8dbcc3004c15d1c0579ef77ed936640de54d45f83f51c09066481908a"
# ANCHORS recomputed for the cleaned house-07 in the clean-up package; earlier values: source commit.
ANCHORS = {
    "house_requirements": {
        "input_text": "e61c26c231775baeb0d10184eb89ba85756c0e385badef78a6ffe249a4afd43f",
        "build_input": "a5e003066ca847ad27eca231ae478a20cf48c9a94250416adfddf93bd5162cbe",
        "input_hash": "dcbde0b45d0618dbf648395266bd09a529ca1b7798b91d9ce4e2900b655cc073",
    },
    "house_standard": {
        "input_text": "e61c26c231775baeb0d10184eb89ba85756c0e385badef78a6ffe249a4afd43f",
        "build_input": "315754e558229721a2c666032770d8df5ee05336e8afda602d37a09e542a1786",
        "input_hash": "a86cab64a189ffb1504d7d6ca76cc8ebce3f470d89ad1312b20b63efca051c1b",
    },
}
BLANKS = (None, "", "   ", " \n\t \r\n")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def house_case(number: int) -> dict:
    """A house case read with json.loads from the UTF-8 text of its file."""
    return json.loads((HOUSE / f"house-{number:02d}" / "case.json").read_text(encoding="utf-8"))


def without_requirements(case: dict, value) -> dict:
    result = copy.deepcopy(case)
    result["meta"]["visible_requirements"] = value
    return result


class WordingTests(unittest.TestCase):
    def test_the_literal_of_this_file_has_the_length_and_sum_of_the_work_order(self):
        """The literal above is the wording of the work order: 1 032 characters, ASCII, no double space."""
        self.assertEqual(len(STANDARD_V2), 1032)
        self.assertTrue(STANDARD_V2.isascii())
        self.assertNotIn("  ", STANDARD_V2)
        self.assertEqual(sha(STANDARD_V2), STANDARD_V2_SHA)


class V1InstructionStockTests(unittest.TestCase):
    def test_v1_the_thirteen_old_instructions_are_unchanged_and_there_are_fourteen_keys(self):
        """V1: json.dumps of the 13 listed entries has the anchor sum; INSTRUCTIONS has exactly 14 keys
        (13 old + 1 new = 14)."""
        self.assertEqual(len(THIRTEEN_KEYS), 13)
        old = {key: cases.INSTRUCTIONS[key] for key in THIRTEEN_KEYS}
        self.assertEqual(sha(json.dumps(old, sort_keys=True, ensure_ascii=False)), ANCHOR_THIRTEEN)
        self.assertEqual(len(cases.INSTRUCTIONS), 14)
        self.assertEqual(set(cases.INSTRUCTIONS), set(THIRTEEN_KEYS) | {NEW})


class V2OldInputTests(unittest.TestCase):
    def test_v2_the_input_of_the_two_arms_of_addendum_1_4_equals_the_anchors(self):
        """V2: input text, Codex input and input hash of house_requirements and house_standard at house-07 equal
        the anchors (three sums each)."""
        case = house_case(7)
        for arm, anchors in ANCHORS.items():
            with self.subTest(arm=arm):
                rin = cases.reviewer_input(case, arm)
                self.assertEqual(sha(input_text(rin)), anchors["input_text"])
                self.assertEqual(sha(build_input(rin)), anchors["build_input"])
                self.assertEqual(pipeline._input_hash(case, arm), anchors["input_hash"])


class V3InstructionTests(unittest.TestCase):
    def test_v3_the_instruction_is_intro_standard_blank_format_and_has_the_sum(self):
        """V3: the instruction of the new arm is intro + second standard + one blank + house format; its sum equals
        the literal of the work order; the standard stands exactly once."""
        text = cases.INSTRUCTIONS[NEW]
        self.assertEqual(text, INTRO + STANDARD_V2 + " " + HOUSE_FORMAT)
        self.assertEqual(len(text), 1276)
        self.assertEqual(sha(text), INSTRUCTION_V2_SHA)
        self.assertEqual(text.count(STANDARD_V2), 1)
        self.assertTrue(text.endswith(HOUSE_FORMAT))
        self.assertEqual(sha(cases._HOUSE_STANDARD_V2), STANDARD_V2_SHA)

    def test_v3_the_two_phrases_of_the_first_version_are_gone(self):
        """V3: the new instruction holds neither ``cannot produce`` nor ``leave open``."""
        text = cases.INSTRUCTIONS[NEW]
        self.assertNotIn("cannot produce", text)
        self.assertNotIn("leave open", text)

    def test_v3_no_other_instruction_holds_the_new_phrases(self):
        """V3: ``Data that reaches the code`` and ``evident purpose`` stand in no other instruction."""
        for key, other in cases.INSTRUCTIONS.items():
            if key != NEW:
                with self.subTest(key=key):
                    self.assertNotIn("Data that reaches the code", other)
                    self.assertNotIn("evident purpose", other)
        self.assertIn("Data that reaches the code", cases.INSTRUCTIONS[NEW])
        self.assertIn("evident purpose", cases.INSTRUCTIONS[NEW])


class V4InputTests(unittest.TestCase):
    def test_v4_the_input_object_equals_that_of_house_standard_except_instructions_and_arm(self):
        """V4: at all ten house cases; keys ``instructions`` and ``arm`` differ (cases.py sets both per arm),
        ``requirements`` is the case text, the input text is equal, build_input is instruction + blank line + text."""
        for number in range(1, 11):
            case = house_case(number)
            with self.subTest(case=case["case_id"]):
                new = cases.reviewer_input(case, NEW)
                old = cases.reviewer_input(case, "house_standard")
                self.assertEqual(new["arm"], NEW)
                self.assertEqual(old["arm"], "house_standard")
                self.assertEqual(new["instructions"], cases.INSTRUCTIONS[NEW])
                self.assertEqual(
                    {k: v for k, v in new.items() if k not in ("instructions", "arm")},
                    {k: v for k, v in old.items() if k not in ("instructions", "arm")},
                )
                self.assertEqual(new["requirements"], case["meta"]["visible_requirements"])
                self.assertEqual(c.check_reviewer_input(new), [])
                self.assertEqual(input_text(new), input_text(old))
                self.assertEqual(build_input(new), cases.INSTRUCTIONS[NEW] + "\n\n" + input_text(new))

    def test_v4_at_house_07_the_input_text_has_the_anchor_sum(self):
        """V4: input text of the new arm at house-07 equals the anchor of house_standard."""
        rin = cases.reviewer_input(house_case(7), NEW)
        self.assertEqual(sha(input_text(rin)), ANCHORS["house_standard"]["input_text"])


class V5NoRequirementsTests(unittest.TestCase):
    def test_v5_no_visible_requirements_means_not_applicable_and_a_value_error(self):
        """V5: no text, empty text, only white space: not applicable with the reason of the old arms; reviewer_input
        raises ValueError naming case and arm."""
        for value in BLANKS:
            case = without_requirements(house_case(3), value)
            with self.subTest(value=value):
                self.assertFalse(pipeline._applies(case, NEW))
                self.assertEqual(pipeline._reason_not_applicable(case, NEW), "arm needs the visible requirements")
                self.assertIsNone(pipeline._input_hash(case, NEW))
                with self.assertRaises(ValueError) as caught:
                    cases.reviewer_input(case, NEW)
                self.assertIn(repr(case["case_id"]), str(caught.exception))
                self.assertIn(repr(NEW), str(caught.exception))


class V6ShapeTests(unittest.TestCase):
    def write_settings(self, root, data):
        (Path(root) / "review-metrics.json").write_text(json.dumps(data), encoding="utf-8")

    def test_v6_the_arm_equals_house_standard_and_there_are_thirteen_arms(self):
        """V6: ARMS[new] == ARMS[house_standard]; ARMS has 13 entries (12 old + 1 new = 13)."""
        self.assertEqual(c.ARMS[NEW], c.ARMS["house_standard"])
        self.assertEqual(len(c.ARMS), 13)
        names = list(c.ARMS)
        self.assertEqual(names.index(NEW), names.index("house_standard") + 1)
        self.assertEqual(names.index("house_operation"), names.index(NEW) + 1)

    def test_v6_the_default_is_the_list_of_nine_in_the_same_order(self):
        """V6: the default of ``arms`` stays today's nine arms in order; the new arm is no default."""
        self.assertEqual(cfg.DEFAULTS["arms"], list(TODAYS_DEFAULT))
        self.assertEqual(cfg.default_arms(), list(TODAYS_DEFAULT))
        self.assertNotIn(NEW, cfg.default_arms())
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(cfg.load_settings(tmp)["arms"], list(TODAYS_DEFAULT))
            self.write_settings(tmp, {"out_dir": "elsewhere"})
            self.assertEqual(cfg.load_settings(tmp)["arms"], list(TODAYS_DEFAULT))

    def test_v6_the_setting_accepts_the_arm_when_named(self):
        """V6: allowed on explicit naming; an operation-only arm stays refused."""
        self.assertIn(NEW, cfg.course_arms())
        with tempfile.TemporaryDirectory() as tmp:
            self.write_settings(tmp, {"arms": [NEW]})
            self.assertEqual(cfg.load_settings(tmp)["arms"], [NEW])
            self.write_settings(tmp, {"arms": ["house_context", NEW]})
            self.assertEqual(cfg.load_settings(tmp)["arms"], ["house_context", NEW])
            self.write_settings(tmp, {"arms": ["house_operation"]})
            with self.assertRaises(ValueError):
                cfg.load_settings(tmp)

    def test_v6_check_arms_allows_it_in_course_and_refuses_it_in_operation(self):
        """V6: _check_arms: allowed in ``course``, refused in ``operation``."""
        pipeline._check_arms([NEW], "course")
        pipeline._check_arms([NEW, "house_context"])
        with self.assertRaises(ValueError) as caught:
            pipeline._check_arms([NEW], "operation")
        self.assertIn(NEW, str(caught.exception))
        self.assertIn("operation", str(caught.exception))


class V7RecipeTests(unittest.TestCase):
    def test_v7_four_arms_have_four_different_recipes_for_a_real_reviewer_path(self):
        """V7: _recipes of house_context, house_requirements, house_standard and the new arm gives four different
        recipes (4 arms, 4 instruction texts), each equal to settings.recipe_version over the instruction."""
        arms = ["house_context", "house_requirements", "house_standard", NEW]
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
                self.assertEqual(len(set(recipes.values())), 4)
                for arm in arms:
                    self.assertEqual(recipes[arm], cfg.recipe_version(settings, "2.1.316", cases.INSTRUCTIONS[arm]))
                    self.assertRegex(recipes[arm], r"^[0-9a-f]{8}$")


class V7MockReviewerRunTests(ClaudeProject):
    """V7: a run with the scripted reviewer for the new arm carries its recipe version."""

    def setUp(self):
        super().setUp()
        edit_json(self.root / "review-metrics.json", lambda d: d.update(arms=[NEW]))

    @staticmethod
    def behave(rin, role, run_dir, n):
        """The probes get their default answer, every case the answer ``NONE``."""
        return None if rin["case_id"].startswith("probe-") else {"text": "NONE"}

    def test_v7_the_recipe_stands_in_the_start_record_and_the_run_file(self):
        """V7: plan recipes, start record of the call, ledger run row: the recipe version of the new arm; the case
        without a task stays invalid."""
        _, plan = self.run_exp(self.behave)
        expected = cfg.recipe_version(NORM, plan["cli_version"], cases.INSTRUCTIONS[NEW])
        self.assertEqual(plan["recipes"], {NEW: expected})
        self.assertEqual(plan["arms"], [NEW])
        for run in (f"demo-01__{NEW}__r1", f"demo-02__{NEW}__r1"):
            data = read_json(self.exp / "runs" / f"{run}.json")
            self.assertEqual(data["run_status"], "completed", run)
            self.assertEqual(data["calls"][0]["review_result"]["start_record"]["recipe_version"], expected, run)
            self.assertEqual(data["calls"][0]["reviewer_input"]["arm"], NEW)
            self.assertIn("requirements", data["calls"][0]["reviewer_input"])
        write_text(self.exp / "assignments.json", "[]")
        pipeline.score_all(self.root, "exp", references=self.refs)
        runs = [r for r in ledger_rows(self.root, "exp") if r["record_type"] == "run"]
        done = [r for r in runs if r["run_status"] == "completed"]
        # The demo project of the base class has three cases (demo-01, demo-02, demo-03), one run each for the
        # single arm: demo-01 and demo-02 have a task and visible requirements and run to completion (2 done);
        # demo-03 has task None and no visible requirements, so it is not applicable and stays invalid (3 - 1 = 2).
        self.assertEqual(len(done), 2)
        self.assertEqual({r["recipe_version"] for r in done}, {expected})
        self.assertEqual(read_json(self.exp / "runs" / f"demo-03__{NEW}__r1.json")["run_status"], "invalid")


class V8ReplayRunTests(unittest.TestCase):
    """V8: a plan with house_context and the new arm over three cases runs through ``run``, ``score`` and
    ``report`` (replay reviewer); one case has requirements of white space only."""

    ARMS = ["house_context", NEW]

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
        cls.plan = pipeline.run_all(cls.root, arms=cls.ARMS, references=cls.refs, experiment="v2")
        assignments = []
        for case in ("house-01", "house-02", "house-03"):
            for arm in cls.ARMS:
                if arm == "house_context" or case != "house-03":
                    assignments.append(
                        {
                            "finding_id": f"{case}__{arm}__r1__general__t1-f001",
                            "defect_id": "D1",
                            "assessment": "confirmed",
                            "duplicate_of": None,
                            "decided_by": "t",
                            "reason": "r",
                        }
                    )
        write_text(cls.root / "out" / "v2" / "assignments.json", json.dumps(assignments))
        cls.scores = pipeline.score_all(cls.root, "v2", references=cls.refs)
        cls.text = pipeline.report_all(cls.root, "v2").read_text(encoding="utf-8")
        cls.rows = ledger_rows(cls.root, "v2")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_v8_the_plan_has_six_jobs_and_no_recipe(self):
        """V8: 3 cases x 2 arms = 6 jobs; the replay reviewer gives no recipe."""
        self.assertEqual(self.plan["arms"], self.ARMS)
        self.assertEqual(len(self.plan["jobs"]), 6)
        self.assertEqual(self.plan["recipes"], {})

    def test_v8_only_the_case_without_requirements_is_not_applicable_for_the_new_arm(self):
        """V8: house-03 is not applicable for the new arm (reason as in V5, no input sum) and invalid in the
        ledger with the same reason; for house_context it is applicable."""
        by_run = {job["run_id"]: job for job in self.plan["jobs"]}
        job = by_run[f"house-03__{NEW}__r1"]
        self.assertEqual(
            (job["applicable"], job["reason"], job["input_hash"]), (False, "arm needs the visible requirements", None)
        )
        row = next(r for r in self.rows if r["record_type"] == "run" and r["run_id"] == job["run_id"])
        self.assertEqual((row["run_status"], row["abort_reason"]), ("invalid", "arm needs the visible requirements"))
        self.assertTrue(by_run[f"house-01__{NEW}__r1"]["applicable"])
        self.assertTrue(by_run["house-03__house_context__r1"]["applicable"])

    def test_v8_score_and_report_carry_both_arms_in_the_order_of_the_plan(self):
        """V8: scores list both arms in plan order; the report names the new arm."""
        by_arm = {a["variant"]: a for a in self.scores["arms"]}
        self.assertEqual(list(by_arm), self.ARMS)
        # From setUpClass: 3 cases, one finding per arm and applicable case, each assigned to D1 as confirmed.
        # house_context: 3 applicable cases = 3 hits. New arm: house-03 is not applicable (white-space
        # requirements), so 3 - 1 = 2 hits and 1 invalid.
        self.assertEqual(by_arm[NEW]["operative"]["hits"], 2)
        self.assertEqual(by_arm[NEW]["operative"]["invalid"], 1)
        self.assertEqual(by_arm["house_context"]["operative"]["hits"], 3)
        self.assertIn(NEW, self.text)
        self.assertLess(self.text.index("## Arm house_context"), self.text.index(f"## Arm {NEW}"))
        self.assertIn("| course |", self.text)


if __name__ == "__main__":
    unittest.main()
