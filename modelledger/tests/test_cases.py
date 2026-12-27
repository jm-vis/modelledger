"""Tests for modelledger.cases (case and reference loading, reviewer input)."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from modelledger import cases
from modelledger import contracts as c
from modelledger.tests.fixtures import case_file, reference_file

HOUSE_FORMAT = (
    "Report each finding as one line `<MUSS|SOLL|HINWEIS> | <file>:<line> | <error class "
    "or -> | <text>`. If you find nothing, answer with the single line `NONE`. Report "
    "nothing else."
)


def write_case(root, case, folder=None):
    d = Path(root) / (folder or case["case_id"])
    d.mkdir(parents=True)
    (d / "case.json").write_text(json.dumps(case), encoding="utf-8")
    return d / "case.json"


def make_case(case_id="c1", **over):
    return case_file(case_id, **over)


class LoadCasesTests(unittest.TestCase):
    def test_reads_two_cases_sorted(self):
        """Functional: two case folders are read and sorted by case_id."""
        with tempfile.TemporaryDirectory() as tmp:
            write_case(tmp, make_case("b-case"))
            write_case(tmp, make_case("a-case"))
            (Path(tmp) / "a-case" / "notes.txt").write_text("ignored", encoding="utf-8")
            result = cases.load_cases(tmp)
            self.assertEqual(list(result), ["a-case", "b-case"])
            self.assertEqual(set(result["a-case"]), set(c.CASE_FORM))

    def test_missing_key_unknown_key_and_id_mismatch(self):
        """Functional: broken cases raise ValueError naming the path."""
        bad = []
        no_diff = make_case("m1")
        del no_diff["diff"]
        bad.append(("m1", no_diff, None))
        bad.append(("x1", make_case("x1", extra=1), None))
        bad.append(("n1", make_case("other"), "n1"))
        bad.append(("t1", make_case("t1", task=5), None))
        bad.append(("k1", make_case("k1", contexts=["a"]), None))
        for name, case, folder in bad:
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                path = write_case(tmp, case, folder)
                with self.assertRaises(ValueError) as ctx:
                    cases.load_cases(tmp)
                self.assertIn(str(path), str(ctx.exception))

    def test_missing_directory(self):
        """Functional: missing case_dir raises FileNotFoundError."""
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(FileNotFoundError):
            cases.load_cases(Path(tmp) / "nope")

    def test_task_may_be_none(self):
        """Functional: task None is a valid case."""
        with tempfile.TemporaryDirectory() as tmp:
            write_case(tmp, make_case("c1", task=None))
            self.assertIsNone(cases.load_cases(tmp)["c1"]["task"])

    def test_retired_cases_are_left_out(self):
        """Functional (required case 4): retired leaves out exactly the named case ids; empty by default; unknown and
        defective ones do no harm."""
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("a", "b", "c"):
                write_case(tmp, make_case(name))
            (Path(tmp) / "b" / "case.json").write_text("{broken", encoding="utf-8")
            with self.assertRaises(ValueError):
                cases.load_cases(tmp)
            self.assertEqual(list(cases.load_cases(tmp, retired={"b"})), ["a", "c"])
            self.assertEqual(list(cases.load_cases(tmp, retired=frozenset({"b", "c", "nowhere"}))), ["a"])
            self.assertEqual(list(cases.load_cases(tmp, retired={"a", "b", "c"})), [])


def with_meta(**changes):
    case = make_case("c1")
    case["meta"].update(changes)
    return case


class MetaTests(unittest.TestCase):
    def assert_rejected(self, case, word=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_case(tmp, case)
            with self.assertRaises(ValueError) as ctx:
                cases.load_cases(tmp)
            self.assertIn(str(path), str(ctx.exception))
            if word:
                self.assertIn(word, str(ctx.exception))

    def test_valid_meta_is_loaded(self):
        """Functional: a case with a complete meta is loaded and keeps its meta."""
        with tempfile.TemporaryDirectory() as tmp:
            write_case(tmp, make_case("c1"))
            meta = cases.load_cases(tmp)["c1"]["meta"]
            self.assertEqual(set(meta), set(c.CASE_META_FORM))

    def test_valid_variants(self):
        """Functional: size None, a source manifest instead of a revision and null texts are valid."""
        good = [
            with_meta(size=None),
            with_meta(size=0),
            with_meta(candidate_revision=None, source_manifest={"a.py": "a" * 64}),
            with_meta(diff_hash=None),
            with_meta(visible_requirements=None, defect_family=None),
        ]
        for i, case in enumerate(good):
            with self.subTest(i=i), tempfile.TemporaryDirectory() as tmp:
                write_case(tmp, case)
                self.assertEqual(list(cases.load_cases(tmp)), ["c1"])

    def test_missing_and_unknown_meta_key(self):
        """Functional: meta keys must be exactly CASE_META_FORM."""
        missing = make_case("c1")
        del missing["meta"]["language"]
        self.assert_rejected(missing, "meta")
        self.assert_rejected(with_meta(extra="x"), "meta")
        no_meta = make_case("c1")
        del no_meta["meta"]
        self.assert_rejected(no_meta)
        self.assert_rejected(make_case("c1", meta=["case_class"]), "meta")

    def test_wrong_case_class(self):
        """Functional: case_class outside demo, development, assessment is rejected (house is no class)."""
        for bad in ("house", None, 1):
            with self.subTest(bad=bad):
                self.assert_rejected(with_meta(case_class=bad), "case_class")

    def test_both_revisions_none(self):
        """Functional: candidate_revision and source_manifest must not both be None."""
        self.assert_rejected(with_meta(candidate_revision=None, source_manifest=None), "candidate_revision")

    def test_bad_hashes(self):
        """Functional: diff_hash needs 64 lowercase hex characters or None; the manifest maps path to such a hash."""
        for bad in ("abc", "A" * 64, "a" * 64 + "\n", 5):
            with self.subTest(diff_hash=bad):
                self.assert_rejected(with_meta(diff_hash=bad), "diff_hash")
        for bad in ({"a.py": "abc"}, {"a.py": "A" * 64}, {"a.py": None}, ["a.py"], "m.json"):
            with self.subTest(source_manifest=bad):
                self.assert_rejected(with_meta(source_manifest=bad), "source_manifest")

    def test_bad_size_and_texts(self):
        """Functional: size is a non-negative int or None; text fields are strings or None."""
        for bad in (-1, 1.5, True, "12"):
            with self.subTest(size=bad):
                self.assert_rejected(with_meta(size=bad), "size")
        for field in (
            "project",
            "repo",
            "base_revision",
            "candidate_revision",
            "visible_requirements",
            "language",
            "risk_group",
            "split",
            "defect_family",
        ):
            with self.subTest(field=field):
                self.assert_rejected(with_meta(**{field: 5}), field)

    def test_validate_meta_lists_errors(self):
        """Unit: validate_meta returns error texts and an empty list for a valid meta."""
        self.assertEqual(cases.validate_meta(copy.deepcopy(c.EXAMPLE_CASE["meta"])), [])
        self.assertTrue(cases.validate_meta({"case_class": "house"}))
        self.assertTrue(cases.validate_meta("x"))


def make_reference(**over):
    return reference_file(**over)


def write_ref(root, case_id, ref):
    p = Path(root) / f"{case_id}.json"
    p.write_text(json.dumps(ref), encoding="utf-8")
    return p


class LoadReferencesTests(unittest.TestCase):
    def test_valid_reference(self):
        """Functional: a valid reference is loaded by case_id."""
        with tempfile.TemporaryDirectory() as tmp:
            write_ref(tmp, "c1", make_reference())
            result = cases.load_references(tmp)
            self.assertEqual(set(result["c1"]), set(c.REFERENCE_FORM))

    def test_invalid_references(self):
        """Functional: duplicate defect_id, bad severity, non-bool critical, bad keys fail."""
        d = c.EXAMPLE_REFERENCE["defects"][0]
        variants = {
            "dup": make_reference(defects=[d, dict(d)]),
            "severity": make_reference(defects=[{**d, "severity": "urgent"}]),
            "critical": make_reference(defects=[{**d, "critical": "yes"}]),
            "defect_key": make_reference(defects=[{**d, "more": 1}]),
            "no_evidence": make_reference(defects=[{k: v for k, v in d.items() if k != "evidence"}]),
            "no_confirmed_by": make_reference(defects=[{k: v for k, v in d.items() if k != "confirmed_by"}]),
            "evidence_type": make_reference(defects=[{**d, "evidence": 5}]),
            "confirmed_by_type": make_reference(defects=[{**d, "confirmed_by": ["x"]}]),
            "top_key": {**make_reference(), "more": 1},
        }
        for name, ref in variants.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                path = write_ref(tmp, "c1", ref)
                with self.assertRaises(ValueError) as ctx:
                    cases.load_references(tmp)
                self.assertIn(str(path), str(ctx.exception))

    def test_evidence_and_confirmed_by_may_be_none(self):
        """Functional: evidence and confirmed_by are strings or null."""
        d = c.EXAMPLE_REFERENCE["defects"][0]
        with tempfile.TemporaryDirectory() as tmp:
            write_ref(tmp, "c1", make_reference(defects=[{**d, "evidence": None, "confirmed_by": None}]))
            self.assertIsNone(cases.load_references(tmp)["c1"]["defects"][0]["evidence"])

    def test_empty_defects_is_valid(self):
        """Functional: a clean case has an empty defects list."""
        with tempfile.TemporaryDirectory() as tmp:
            write_ref(tmp, "c1", make_reference(defects=[]))
            self.assertEqual(cases.load_references(tmp)["c1"]["defects"], [])


MARKS = {
    "cause": "REFMARK-cause-91c4",
    "location": "REFMARK-location-5b2e",
    "impact": "REFMARK-impact-77aa",
    "defect_id": "REFMARK-defect-03fd",
    "reference_version": "REFMARK-version-e8d1",
    "evidence": "REFMARK-evidence-4c19",
    "confirmed_by": "REFMARK-confirmed-a07e",
}
HOUSE_ARMS = ("house_diff_only", "house_context")


class ReviewerInputTests(unittest.TestCase):
    def arms(self):
        for arm, spec in c.ARMS.items():
            if spec["roles"]:
                for role in spec["roles"]:
                    yield arm, role
            else:
                yield arm, None

    def test_reference_separation_all_arms(self):
        """Functional: required case 5, no reference text reaches any arm's input."""
        with tempfile.TemporaryDirectory() as tmp:
            write_case(tmp, make_case("c1"))
            defect = {
                "defect_id": MARKS["defect_id"],
                "cause": MARKS["cause"],
                "location": MARKS["location"],
                "impact": MARKS["impact"],
                "severity": "high",
                "critical": True,
                "evidence": MARKS["evidence"],
                "confirmed_by": MARKS["confirmed_by"],
            }
            ref_dir = Path(tmp) / "references"
            ref_dir.mkdir()
            write_ref(
                ref_dir,
                "c1",
                {"reference_version": MARKS["reference_version"], "case_status": "confirmed", "defects": [defect]},
            )
            loaded = cases.load_cases(tmp)
            self.assertEqual(list(loaded), ["c1"])
            for arm, role in self.arms():
                with self.subTest(arm=arm, role=role):
                    result = cases.reviewer_input(loaded["c1"], arm, role)
                    dumped = json.dumps(result)
                    for mark in MARKS.values():
                        self.assertNotIn(mark, dumped)
                    self.assertEqual(c.check_reviewer_input(result), [])
                    expected = {"case_id", "arm", "title", "diff", "instructions"}
                    if c.ARMS[arm]["includes_task"]:
                        expected.add("task")
                    if c.ARMS[arm]["includes_requirements"]:
                        expected.add("requirements")
                    if c.ARMS[arm]["includes_context"]:
                        expected.add("context")
                    self.assertEqual(set(result), expected)
                    self.assertTrue(result["instructions"])

    def test_reference_separation_covers_nine_arms(self):
        """Functional: the arm loop above visits all thirteen arms (the three requirements arms of addenda 1.4 and
        1.5 and house_operation of P3c among them), both house arms included."""
        seen = {arm for arm, _ in self.arms()}
        self.assertEqual(len(c.ARMS), 13)
        self.assertEqual(seen, set(c.ARMS))
        self.assertTrue(set(HOUSE_ARMS) <= seen)

    def test_house_arm_input_has_no_reference_text(self):
        """Functional: a house case whose reference marks never occur in the case: no house input carries one."""
        case = make_case("h1", contexts={"pkg/a.py": "A = 1\n", "pkg/b.py": "B = 2\n"})
        for arm in HOUSE_ARMS:
            with self.subTest(arm=arm):
                result = cases.reviewer_input(case, arm)
                dumped = json.dumps(result)
                for mark in MARKS.values():
                    self.assertNotIn(mark, dumped)
                self.assertEqual(c.check_reviewer_input(result), [])

    def test_house_diff_only_input(self):
        """Functional: house_diff_only: the house wording, no task, no context."""
        result = cases.reviewer_input(make_case("h1"), "house_diff_only")
        self.assertEqual(set(result), {"case_id", "arm", "title", "diff", "instructions"})
        self.assertEqual(result["instructions"], "Review the change (title and diff). " + HOUSE_FORMAT)
        self.assertEqual(cases.selected_contexts(make_case("h1"), "house_diff_only"), [])

    def test_house_context_input(self):
        """Functional: house_context: the house wording plus task and all touched modules, sorted."""
        case = make_case("h1", contexts={"pkg/b.py": "B = 2\n", "pkg/a.py": "A = 1\n"})
        result = cases.reviewer_input(case, "house_context")
        self.assertEqual(set(result), {"case_id", "arm", "title", "diff", "instructions", "task", "context"})
        self.assertEqual(result["instructions"], "Review the change (title, diff, task and context). " + HOUSE_FORMAT)
        self.assertEqual(result["task"], case["task"])
        self.assertEqual(result["context"], "### pkg/a.py\nA = 1\n\n\n### pkg/b.py\nB = 2\n\n")
        self.assertEqual(cases.selected_contexts(case, "house_context"), ["pkg/a.py", "pkg/b.py"])

    def test_house_context_with_no_modules_and_without_task(self):
        """Functional: no touched modules gives an empty context; a missing task is an error."""
        self.assertEqual(cases.reviewer_input(make_case("h1", contexts={}), "house_context")["context"], "")
        with self.assertRaises(ValueError):
            cases.reviewer_input(make_case("h1", task=None), "house_context")

    def test_diff_only_has_five_keys(self):
        """Unit: EXAMPLE_CASE for l4_diff_only yields exactly five keys."""
        result = cases.reviewer_input(c.EXAMPLE_CASE, "l4_diff_only")
        self.assertEqual(len(result), 5)

    def test_errors(self):
        """Unit: task None, role rules and unknown arm raise ValueError."""
        no_task = make_case(task=None)
        with self.assertRaises(ValueError):
            cases.reviewer_input(no_task, "l4_context")
        for role in (None, "other"):
            with self.assertRaises(ValueError):
                cases.reviewer_input(c.EXAMPLE_CASE, "l6_ensemble", role)
        with self.assertRaises(ValueError):
            cases.reviewer_input(c.EXAMPLE_CASE, "l4_diff_only", "security")
        with self.assertRaises(ValueError):
            cases.reviewer_input(c.EXAMPLE_CASE, "no_such_arm")

    def test_selective_15_truncates_sorted(self):
        """Unit: selective_15 keeps the first 15 sorted names; full keeps all 20."""
        contexts = {f"f{i:02d}.py": f"text{i}" for i in range(20)}
        case = make_case(contexts=contexts)
        sel = cases.reviewer_input(case, "l5_selective_15")["context"]
        self.assertIn("### f14.py\ntext14\n", sel)
        self.assertNotIn("f15.py", sel)
        self.assertLess(sel.index("### f00.py"), sel.index("### f01.py"))
        self.assertIn("\n\n### f01.py", sel)
        full = cases.reviewer_input(case, "l5_full")["context"]
        self.assertIn("### f19.py", full)

    def test_selected_contexts_per_arm_kind(self):
        """Unit: selected_contexts names, per kind of arm, the sources in the order of reviewer_input."""
        contexts = {f"f{i:02d}.py": f"### Usage\ntext{i}" for i in reversed(range(20))}
        case = make_case(contexts=contexts)
        names = sorted(contexts)
        expected = {
            "l4_diff_only": [],
            "l5_no_context": [],
            "l4_context": names,
            "l5_full": names,
            "l5_selective_15": names[:15],
        }
        for arm, want in expected.items():
            with self.subTest(arm=arm):
                self.assertEqual(cases.selected_contexts(case, arm), want)
                if want:
                    built = "\n".join(f"### {n}\n{contexts[n]}\n" for n in want)
                    self.assertEqual(cases.reviewer_input(case, arm)["context"], built)
        with self.assertRaises(ValueError):
            cases.selected_contexts(case, "no_such_arm")

    def test_instructions_cover_all_arms(self):
        """Unit: INSTRUCTIONS has an entry per arm and one per ensemble role."""
        for arm, spec in c.ARMS.items():
            if spec["roles"]:
                for role in spec["roles"]:
                    self.assertTrue(cases.INSTRUCTIONS[f"{arm}:{role}"])
            else:
                self.assertTrue(cases.INSTRUCTIONS[arm])


if __name__ == "__main__":
    unittest.main()
