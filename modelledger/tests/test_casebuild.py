"""Tests for modelledger.casebuild (case, reference and manifest builder) and the house case set."""

import contextlib
import copy
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from modelledger import casebuild, cases, ledger
from modelledger import contracts as c
from modelledger.tests.fixtures import add_line_break_row, case_file

PACKAGE = Path(casebuild.__file__).resolve().parent
HOUSE = PACKAGE / "cases" / "house"
SHA = re.compile(r"[0-9a-f]{64}")
A_OLD, A_NEW = "A = 1\n", "A = 2  # ä €\n"
CTX_OLD, CTX_NEW = "C = 'a'\n", "C = 'ä'  # €\n"
NEW_FILE = "N = 3\n"
DEFECTS = [
    {
        "defect_id": "mini-01-d1",
        "cause": "CAUSEMARK-7f3a",
        "location": "LOCMARK-pkg/a.py:1",
        "impact": "IMPACTMARK-2b9e",
        "severity": "high",
        "critical": True,
        "evidence": "EVIDMARK-verdict.md:3",
        "confirmed_by": "abc1234",
    },
    {
        "defect_id": "mini-01-d2",
        "cause": "CAUSEMARK-91c0",
        "location": "LOCMARK-pkg/a.py:2",
        "impact": "IMPACTMARK-5d41",
        "severity": "low",
        "critical": False,
        "evidence": "EVIDMARK-verdict.md:9",
        "confirmed_by": "abc1234",
    },
]
SOLUTION_MARKS = ("CAUSEMARK", "LOCMARK", "IMPACTMARK", "EVIDMARK", "mini-01-d")


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def forbidden_keys(node):
    """Every key anywhere in a JSON structure that must not reach a reviewer."""
    found = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key in c.FORBIDDEN_IN_REVIEWER_INPUT:
                found.append(key)
            found += forbidden_keys(value)
    elif isinstance(node, list):
        for value in node:
            found += forbidden_keys(value)
    return found


class MiniRepo(unittest.TestCase):
    """A real git repository in a temp folder: base commit, a diff file with three file blocks."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "repo"
        (self.repo / "pkg").mkdir(parents=True)
        config = self.tmp / "gitconfig"
        config.write_bytes(b"")
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": str(config),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        self.git("init", "-q")
        for name, text in (("a.py", A_OLD), ("b.py", "B = 2\n"), ("ctx.py", CTX_OLD)):
            (self.repo / "pkg" / name).write_bytes(text.encode("utf-8"))
        self.git("add", ".")
        tree = self.git("write-tree").decode().strip()
        self.base = self.git("commit-tree", tree, "-m", "base").decode().strip()
        (self.repo / "pkg" / "a.py").write_bytes(A_NEW.encode("utf-8"))
        (self.repo / "pkg" / "ctx.py").write_bytes(CTX_NEW.encode("utf-8"))
        (self.repo / "pkg" / "new.py").write_bytes(NEW_FILE.encode("utf-8"))
        self.git("add", "-N", "pkg/new.py")
        self.diff_bytes = self.git("diff", "--no-color", self.base)
        self.diff = self.tmp / "change.diff"
        self.diff.write_bytes(self.diff_bytes)
        self.case_dir, self.ref_dir = self.tmp / "cases", self.tmp / "refs"

    def git(self, *args):
        done = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, env=self.env, check=True)
        return done.stdout

    def spec(self, **changes):
        spec = {
            "case_id": "mini-01",
            "case_version": "1",
            "title": "Change A",
            "task": "Change A to 2.",
            "visible_requirements": "A stays a number.",
            "area": "pkg",
            "risk_group": "medium",
            "defect_family": "input-validation",
            "split": "house-p1",
            "language": "python",
            "project": "houserepo",
            "repo": "mini",
            "base_revision": self.base,
            "diff_file": str(self.diff),
            "target_file": "pkg/a.py",
            "context_files": ["pkg/b.py", "pkg/ctx.py", "pkg/new.py"],
            "defects": copy.deepcopy(DEFECTS),
        }
        spec.update(changes)
        return spec

    def build(self, **changes):
        return casebuild.build_case(self.spec(**changes), self.repo)

    def write(self, **changes):
        built = self.build(**changes)
        casebuild.write_case(*built, self.case_dir, self.ref_dir)
        return built


class BuildTests(MiniRepo):
    def test_case_form_and_meta(self):
        """Functional: case.json carries exactly CASE_FORM and a meta of exactly CASE_META_FORM."""
        case, _, _ = self.build()
        self.assertEqual(set(case), set(c.CASE_FORM))
        meta = case["meta"]
        self.assertEqual(set(meta), set(c.CASE_META_FORM))
        self.assertEqual(meta["case_class"], "development")
        self.assertEqual(
            (meta["project"], meta["repo"], meta["split"], meta["language"]),
            ("houserepo", "mini", "house-p1", "python"),
        )
        self.assertEqual((meta["base_revision"], meta["candidate_revision"]), (self.base, None))
        self.assertEqual((meta["risk_group"], meta["defect_family"]), ("medium", "input-validation"))
        self.assertEqual(meta["visible_requirements"], "A stays a number.")
        self.assertEqual(
            (case["case_id"], case["case_version"], case["area"], case["task"]),
            ("mini-01", "1", "pkg", "Change A to 2."),
        )

    def test_diff_hash_is_the_hash_of_the_whole_diff_file(self):
        """Functional: diff_hash equals the SHA-256 of the delivered diff file, not of the excerpt."""
        case, _, _ = self.build()
        self.assertEqual(case["meta"]["diff_hash"], sha(self.diff_bytes))
        self.assertNotEqual(case["meta"]["diff_hash"], sha(case["diff"]))

    def test_diff_is_the_block_of_the_target_file(self):
        """Functional: the case diff is exactly the block of the target file, bytes as in the file."""
        case, _, _ = self.build()
        text = self.diff_bytes.decode("utf-8")
        start = text.index("diff --git a/pkg/a.py b/pkg/a.py")
        end = text.index("diff --git", start + 1)
        self.assertEqual(case["diff"], text[start:end])
        self.assertNotIn("ctx.py", case["diff"])

    def build_plain(self):
        return self.build()[0]

    def test_lf_diff_has_no_normalization_note(self):
        """Functional: an LF diff file leaves no line_endings_normalized note in the manifest."""
        self.assertNotIn("line_endings_normalized", self.build()[2])

    def test_crlf_diff_file_is_normalized_to_lf(self):
        """Functional: a CRLF diff file gives an LF case diff, the hash of the delivered file and a manifest note."""
        plain = self.build_plain()
        crlf = self.diff_bytes.replace(b"\n", b"\r\n")
        self.diff.write_bytes(crlf)
        case, _, _ = self.build()
        self.assertNotIn("\r", case["diff"])
        self.assertEqual(case["diff"], plain["diff"])
        _, _, manifest = self.build()
        self.assertEqual(manifest["line_endings_normalized"], "LF")
        self.assertEqual(case["meta"]["diff_hash"], sha(crlf))
        self.assertEqual(case["meta"]["size"], 2)
        self.assertEqual(case["contexts"], {"pkg/b.py": "B = 2\n", "pkg/ctx.py": CTX_NEW, "pkg/new.py": NEW_FILE})
        self.assertEqual(case["meta"]["source_manifest"]["pkg/a.py"], sha(A_NEW))

    def test_size_counts_changed_lines(self):
        """Functional: size counts the lines starting with + or - without the +++ and --- headers."""
        case, _, _ = self.build()
        self.assertEqual(case["meta"]["size"], 2)

    def test_contexts_are_the_candidate_state(self):
        """Functional: base content plus the diff block; unchanged files keep the base; new files are the diff."""
        case, _, _ = self.build()
        self.assertEqual(case["contexts"], {"pkg/b.py": "B = 2\n", "pkg/ctx.py": CTX_NEW, "pkg/new.py": NEW_FILE})

    def test_source_manifest_hashes_contexts_and_target(self):
        """Functional: source_manifest maps every context file and the target file to the hash of its candidate
        state."""
        case, _, _ = self.build()
        want = {
            "pkg/a.py": sha(A_NEW),
            "pkg/b.py": sha("B = 2\n"),
            "pkg/ctx.py": sha(CTX_NEW),
            "pkg/new.py": sha(NEW_FILE),
        }
        self.assertEqual(case["meta"]["source_manifest"], want)

    def test_empty_context_list(self):
        """Functional: no context files gives empty contexts and a manifest with the target only."""
        case, _, _ = self.build(context_files=[])
        self.assertEqual(case["contexts"], {})
        self.assertEqual(list(case["meta"]["source_manifest"]), ["pkg/a.py"])

    def test_reference_has_the_spec_defects(self):
        """Functional: the reference lists exactly the spec defects with evidence and confirmed_by."""
        _, ref, _ = self.build()
        self.assertEqual(set(ref), set(c.REFERENCE_FORM))
        self.assertEqual(ref["reference_version"], "1")
        self.assertEqual(ref["case_status"], "confirmed")
        self.assertEqual(ref["defects"], DEFECTS)
        for defect in ref["defects"]:
            self.assertEqual(set(defect), set(c.DEFECT_FORM))

    def test_defect_without_evidence_gets_none(self):
        """Functional: evidence and confirmed_by default to None; other missing or unknown keys are errors."""
        short = [{k: v for k, v in DEFECTS[0].items() if k not in ("evidence", "confirmed_by")}]
        _, ref, _ = self.build(defects=short)
        self.assertEqual((ref["defects"][0]["evidence"], ref["defects"][0]["confirmed_by"]), (None, None))
        for bad in ({k: v for k, v in DEFECTS[0].items() if k != "cause"}, {**DEFECTS[0], "more": 1}):
            with self.subTest(bad=sorted(bad)), self.assertRaises(ValueError):
                self.build(defects=[bad])

    def test_empty_defects_is_a_clean_case(self):
        """Functional: a control case has an empty defect list."""
        _, ref, _ = self.build(defects=[])
        self.assertEqual(ref["defects"], [])

    def test_manifest_has_the_way_of_reconstruction_and_no_solution(self):
        """Functional: manifest = spec without defects plus diff_hash, source_manifest, built_at, tool,
        diff_file_name."""
        case, _, manifest = self.build()
        self.assertNotIn("defects", manifest)
        self.assertEqual(manifest["tool"], "casebuild")
        self.assertEqual(manifest["diff_file_name"], "change.diff")
        self.assertEqual(manifest["diff_hash"], case["meta"]["diff_hash"])
        self.assertEqual(manifest["source_manifest"], case["meta"]["source_manifest"])
        self.assertRegex(manifest["built_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|\+00:00)$")
        for key in ("base_revision", "target_file", "context_files", "case_id"):
            self.assertEqual(manifest[key], self.spec()[key])


class BuildErrorTests(MiniRepo):
    def test_diff_without_block_for_target(self):
        """Functional: a diff without a block for target_file raises ValueError."""
        with self.assertRaises(ValueError) as caught:
            self.build(target_file="pkg/b.py")
        self.assertIn("pkg/b.py", str(caught.exception))

    def test_unknown_revision_with_new_target_file_is_refused(self):
        """Functional: a revision that is no commit fails even if the target is new and no context file is listed."""
        spec = self.spec(base_revision="0" * 40, target_file="pkg/new.py", context_files=[])
        with self.assertRaises(ValueError) as caught:
            casebuild.build_case(spec, self.repo)
        self.assertIn("0" * 40, str(caught.exception))

    def test_unknown_base_revision_or_file(self):
        """Functional: an unknown revision, a context file found nowhere, or a missing diff file is a ValueError."""
        for changes in (
            {"base_revision": "0" * 40},
            {"context_files": ["pkg/nowhere.py"]},
            {"diff_file": str(self.tmp / "none.diff")},
        ):
            with self.subTest(changes=list(changes)), self.assertRaises(ValueError):
                self.build(**changes)

    def test_spec_keys_are_checked(self):
        """Functional: a spec with a missing or unknown key raises ValueError."""
        spec = self.spec()
        del spec["title"]
        with self.assertRaises(ValueError):
            casebuild.build_case(spec, self.repo)
        with self.assertRaises(ValueError):
            casebuild.build_case({**self.spec(), "case_class": "house"}, self.repo)


class WriteTests(MiniRepo):
    def test_files_are_written_and_loadable(self):
        """Functional: case.json, manifest.json and <case_id>.json exist and pass load_cases and load_references."""
        self.write()
        folder = self.case_dir / "mini-01"
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["case.json", "manifest.json"])
        self.assertEqual(sorted(p.name for p in self.ref_dir.iterdir()), ["mini-01.json"])
        loaded = cases.load_cases(self.case_dir)["mini-01"]
        self.assertEqual(loaded["meta"]["case_class"], "development")
        refs = cases.load_references(self.ref_dir)["mini-01"]
        self.assertEqual(len(refs["defects"]), 2)
        self.assertEqual(refs["defects"][0]["confirmed_by"], "abc1234")

    def test_case_files_have_no_reference_key(self):
        """Functional: neither case.json nor manifest.json holds a key of the reference solution."""
        self.write()
        for name in ("case.json", "manifest.json"):
            data = json.loads((self.case_dir / "mini-01" / name).read_text(encoding="utf-8"))
            self.assertEqual(forbidden_keys(data), [], name)
        for name in ("case.json", "manifest.json"):
            text = (self.case_dir / "mini-01" / name).read_text(encoding="utf-8")
            for mark in SOLUTION_MARKS:
                self.assertNotIn(mark, text, name)

    def test_multibyte_characters_survive(self):
        """Functional: ä and € stay intact in the diff, the contexts and the file; no BOM."""
        case, _, _ = self.write()
        self.assertIn("ä €", case["diff"])
        self.assertIn("€", case["contexts"]["pkg/ctx.py"])
        raw = (self.case_dir / "mini-01" / "case.json").read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        loaded = json.loads(raw.decode("utf-8"))
        self.assertEqual(loaded["diff"], case["diff"])
        self.assertEqual(sha(loaded["contexts"]["pkg/ctx.py"]), loaded["meta"]["source_manifest"]["pkg/ctx.py"])

    def test_bad_meta_is_refused(self):
        """Functional: a meta with an unknown key or case_class house is not written."""
        for bad in ({"extra": 1}, {"case_class": "house"}):
            case, ref, manifest = self.build()
            case["meta"].update(bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                casebuild.write_case(case, ref, manifest, self.case_dir, self.ref_dir)
            self.assertFalse((self.case_dir / "mini-01").exists())

    def test_reference_dir_inside_case_dir_is_refused(self):
        """Functional: a reference folder inside the case folder, or the other way round, or the same one."""
        built = self.build()
        for case_dir, ref_dir in (
            (self.tmp / "x", self.tmp / "x" / "refs"),
            (self.tmp / "y" / "cases", self.tmp / "y"),
            (self.tmp / "z", self.tmp / "z"),
        ):
            with self.subTest(case_dir=case_dir.name), self.assertRaises(ValueError):
                casebuild.write_case(*built, case_dir, ref_dir)
            self.assertFalse(case_dir.exists())

    def test_reference_dir_inside_the_repository_is_refused(self):
        """Functional: a reference folder inside the repository, even beside the case folder, is refused and nothing is
        written."""
        built = self.build()
        case_dir, ref_dir = self.repo / "cases", self.repo / "refs"
        with self.assertRaises(ValueError) as caught:
            casebuild.write_case(*built, case_dir, ref_dir)
        self.assertIn("repository", str(caught.exception))
        self.assertFalse(case_dir.exists() or ref_dir.exists())

    def test_reference_dir_in_casebuilds_own_repository_is_refused(self):
        """Functional: a case folder outside any repository does not open the repository of casebuild itself to
        references."""
        built = self.build()
        ref_dir = PACKAGE / "_p2a_probe_refs"
        with self.assertRaises(ValueError):
            casebuild.write_case(*built, self.tmp / "cases-no-repo", ref_dir)
        self.assertFalse(ref_dir.exists() or (self.tmp / "cases-no-repo").exists())

    def test_reference_file_symlink_into_the_repository_is_refused(self):
        """Functional: a <case_id>.json symlink in a folder outside the repository, pointing into it, is refused and not
        followed."""
        target = PACKAGE / "_p2a_symlink_probe.txt"
        self.assertFalse(target.exists())
        self.ref_dir.mkdir()
        link = self.ref_dir / "mini-01.json"
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("file symlinks cannot be created here")
        built = self.build()
        try:
            with self.assertRaises(ValueError):
                casebuild.write_case(*built, self.case_dir, self.ref_dir)
            self.assertFalse(target.exists())
        finally:
            if target.exists():
                target.unlink()

    def test_reference_dir_outside_the_repository_is_written(self):
        """Functional: a case folder inside the repository with a reference folder outside it is the normal layout."""
        built = self.build()
        casebuild.write_case(*built, self.repo / "cases", self.ref_dir)
        self.assertTrue((self.ref_dir / "mini-01.json").is_file())

    def test_existing_files_are_never_overwritten(self):
        """Functional (required case 4): case.json, manifest.json or the reference file already there stop the write;
        nothing is touched."""
        built = self.build()
        for name, rel in (
            ("case", "cases/mini-01/case.json"),
            ("manifest", "cases/mini-01/manifest.json"),
            ("reference", "refs/mini-01.json"),
        ):
            root = self.tmp / f"w-{name}"
            planted = root / rel
            planted.parent.mkdir(parents=True)
            planted.write_bytes(b"{}\n")
            with self.subTest(name), self.assertRaises(ValueError) as caught:
                casebuild.write_case(*built, root / "cases", root / "refs")
            self.assertIn("exists", str(caught.exception))
            self.assertEqual([p for p in root.glob("**/*") if p.is_file() and p != planted], [])
            self.assertEqual(planted.read_bytes(), b"{}\n")
        self.write()
        before = (self.case_dir / "mini-01" / "case.json").read_bytes()
        with self.assertRaises(ValueError):
            casebuild.write_case(*built, self.case_dir, self.ref_dir)
        self.assertEqual((self.case_dir / "mini-01" / "case.json").read_bytes(), before)

    def test_forbidden_key_in_case_is_refused(self):
        """Functional: a reference-solution key in the case or the manifest stops the write."""
        case, ref, manifest = self.build()
        manifest["notes"] = {"cause": "leak"}
        with self.assertRaises(ValueError):
            casebuild.write_case(case, ref, manifest, self.case_dir, self.ref_dir)
        self.assertFalse(self.ref_dir.exists())


class MainTests(MiniRepo):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = casebuild.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def spec_file(self, with_defects=False):
        spec = self.spec()
        if not with_defects:
            del spec["defects"]
        path = self.tmp / "spec.json"
        path.write_text(json.dumps(spec), encoding="utf-8")
        return path

    def test_spec_and_defects_file_are_mixed(self):
        """Functional: --spec without defects plus --defects builds case, manifest and reference; exit 0."""
        defects = self.tmp / "d.json"
        defects.write_text(json.dumps(DEFECTS), encoding="utf-8")
        code, _, err = self.run_main(
            "--spec",
            str(self.spec_file()),
            "--defects",
            str(defects),
            "--case-dir",
            str(self.case_dir),
            "--reference-dir",
            str(self.ref_dir),
            "--repo",
            str(self.repo),
        )
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(cases.load_references(self.ref_dir)["mini-01"]["defects"]), 2)

    def test_spec_with_inline_defects(self):
        """Functional: a spec that carries its defects works without --defects."""
        code, _, _ = self.run_main(
            "--spec",
            str(self.spec_file(True)),
            "--case-dir",
            str(self.case_dir),
            "--reference-dir",
            str(self.ref_dir),
            "--repo",
            str(self.repo),
        )
        self.assertEqual(code, 0)

    def test_defects_twice_is_exit_1(self):
        """Functional: defects in the spec and in --defects at once is a domain error, exit 1."""
        defects = self.tmp / "d.json"
        defects.write_text("[]", encoding="utf-8")
        code, _, err = self.run_main(
            "--spec",
            str(self.spec_file(True)),
            "--defects",
            str(defects),
            "--case-dir",
            str(self.case_dir),
            "--reference-dir",
            str(self.ref_dir),
            "--repo",
            str(self.repo),
        )
        self.assertEqual(code, 1)
        self.assertIn("defects", err)

    def test_domain_errors_are_exit_1(self):
        """Functional: a missing spec file and a reference folder inside the case folder give exit 1 with a message."""
        code, _, err = self.run_main(
            "--spec",
            str(self.tmp / "none.json"),
            "--case-dir",
            str(self.case_dir),
            "--reference-dir",
            str(self.ref_dir),
        )
        self.assertEqual(code, 1)
        self.assertTrue(err)
        code, _, err = self.run_main(
            "--spec",
            str(self.spec_file(True)),
            "--case-dir",
            str(self.case_dir),
            "--reference-dir",
            str(self.case_dir / "refs"),
            "--repo",
            str(self.repo),
        )
        self.assertEqual(code, 1)
        self.assertTrue(err)


def put_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(data, indent=2) + "\n").encode("utf-8"))


def tree_hashes(root):
    return {str(p.relative_to(root)): sha(p.read_bytes()) for p in sorted(Path(root).glob("**/*")) if p.is_file()}


def defect(defect_id, **changes):
    return {
        "defect_id": defect_id,
        "cause": f"cause of {defect_id}",
        "location": "pkg/a.py:3",
        "impact": f"impact of {defect_id}",
        "severity": "medium",
        "critical": False,
        "evidence": "run op-1 finding 9",
        "confirmed_by": "9f8e7d6",
    } | changes


def run_tool(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = casebuild.main(list(args))
        except SystemExit as exc:  # argparse usage error
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class AddDefectsTests(MiniRepo):
    """``add-defects``: one batch of annotations makes the next version of the whole reference store."""

    def setUp(self):
        super().setUp()
        self.src, self.target = self.tmp / "refs-v1", self.tmp / "refs-v2"
        stored = (("mini-01", copy.deepcopy(DEFECTS)), ("mini-02", []), ("mini-03", [defect("mini-03-d1")]))
        for name, defects in stored:
            put_json(
                self.src / f"{name}.json", {"reference_version": "1", "case_status": "confirmed", "defects": defects}
            )
        self.new = [
            {"case_id": "mini-01", "defect": defect("mini-01-d3")},
            {"case_id": "mini-02", "defect": defect("mini-02-d1", critical=True, severity="high")},
        ]

    def add(self, batch=None, target=None):
        put_json(self.tmp / "batch.json", self.new if batch is None else batch)
        return run_tool(
            "add-defects",
            "--source",
            str(self.src),
            "--target",
            str(target or self.target),
            "--batch",
            str(self.tmp / "batch.json"),
            "--cases",
            str(self.tmp / "cases"),
        )

    def test_target_inside_or_over_the_case_folder_is_refused(self):
        """Functional: case folder without a Git root; target below it, equal to it or above it: rejected, nothing
        created; without --cases a faulty call."""
        (self.tmp / "cases" / "house-01").mkdir(parents=True)
        for name, target in (
            ("below", self.tmp / "cases" / "refs-v2"),
            ("same", self.tmp / "cases"),
            ("above", self.tmp),
        ):
            with self.subTest(name):
                code, _, err = self.add(target=target)
                self.assertEqual(code, 1)
                self.assertIn("case", err)
                self.assertFalse((self.tmp / "cases" / "refs-v2").exists())
        link = self.tmp / "via-link"
        try:
            os.symlink(self.tmp / "cases", link, target_is_directory=True)
        except (OSError, NotImplementedError):
            link = None
        if link:
            with self.subTest("through a link"):
                self.assertEqual(self.add(target=link / "refs-v2")[0], 1)
                self.assertFalse((self.tmp / "cases" / "refs-v2").exists())
        code, _, _ = run_tool(
            "add-defects",
            "--source",
            str(self.src),
            "--target",
            str(self.target),
            "--batch",
            str(self.tmp / "batch.json"),
        )
        self.assertEqual(code, 2)

    def test_batch_makes_the_next_reference_version(self):
        """Functional (required case 3): new folder, reference_version plus one everywhere, defects appended unchanged,
        clean case becomes defective, source byte-identical."""
        before = tree_hashes(self.src)
        code, _, err = self.add()
        self.assertEqual((code, err), (0, ""))
        refs = cases.load_references(self.target)
        self.assertEqual({r["reference_version"] for r in refs.values()}, {"2"})
        self.assertEqual(refs["mini-01"]["defects"], DEFECTS + [self.new[0]["defect"]])
        self.assertEqual(refs["mini-02"]["defects"], [self.new[1]["defect"]])
        self.assertEqual(refs["mini-03"]["defects"], [defect("mini-03-d1")])
        for ref in refs.values():
            for item in ref["defects"]:
                self.assertEqual(set(item), set(c.DEFECT_FORM))
        self.assertEqual(
            {k: v["case_status"] for k, v in refs.items()},
            {"mini-01": "confirmed", "mini-02": "defective", "mini-03": "confirmed"},
        )
        self.assertEqual(tree_hashes(self.src), before)

    def test_refusals_leave_no_target(self):
        """Functional (required case 3): target folder in the repo, existing target folder, duplicate defect_id, missing
        impact or critical, unknown case: exit 1, nothing written."""

        def without(key):
            return [
                {"case_id": "mini-01", "defect": {k: v for k, v in defect("mini-01-d3").items() if k != key}},
            ]

        wrong = [
            ("duplicate in the batch", "defect_id", [self.new[0], self.new[0]]),
            ("duplicate of a stored one", "defect_id", [{"case_id": "mini-01", "defect": defect("mini-01-d1")}]),
            ("no impact", "impact", without("impact")),
            ("no critical", "critical", without("critical")),
            ("critical not a bool", "critical", [{"case_id": "mini-01", "defect": defect("x", critical="yes")}]),
            ("bad severity", "severity", [{"case_id": "mini-01", "defect": defect("x", severity="huge")}]),
            ("unknown case", "mini-09", [{"case_id": "mini-09", "defect": defect("x")}]),
            ("extra key", "keys", [{"case_id": "mini-01", "defect": defect("x"), "note": 1}]),
            ("empty batch", "empty", []),
            ("not a list", "list", {"case_id": "mini-01"}),
        ]
        for name, word, batch in wrong:
            with self.subTest(name):
                code, _, err = self.add(batch)
                self.assertEqual(code, 1)
                self.assertIn(word, err)
                self.assertFalse(self.target.exists())
        (self.tmp / "taken").mkdir()
        for name, target in (("existing target", self.tmp / "taken"), ("inside the repository", self.repo / "refs-v2")):
            with self.subTest(name):
                code, _, err = self.add(target=target)
                self.assertEqual(code, 1)
                self.assertTrue(err)
                self.assertEqual(list(target.glob("*")) if target.exists() else [], [])

    def test_source_with_mixed_versions_is_refused(self):
        """Functional: a store with mixed reference_version values is no complete version: rejected."""
        put_json(self.src / "mini-03.json", {"reference_version": "2", "case_status": "confirmed", "defects": []})
        code, _, err = self.add()
        self.assertEqual(code, 1)
        self.assertIn("version", err)
        self.assertFalse(self.target.exists())


class ReviewFixture(unittest.TestCase):
    """A project with operation experiments: sealed evidence, ledger rows (latest row wins) and annotations."""

    DIFF = "diff --git a/pkg/a.py b/pkg/a.py\n--- a/pkg/a.py\n+++ b/pkg/a.py\n@@ -1 +1 @@\n-A = 1\n+A = 2\n"
    CANDIDATE = {"pkg/a.py": "A = 2\n", "pkg/ctx.py": "C = 'ä'\n"}
    COMMITS = ("abc1234", "def5678", "0a1b2c3")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.project, self.target = self.tmp / "project", self.tmp / "refs-new"
        self.worktree = self.tmp / "worktree"
        put_json(
            self.project / "review-metrics.json",
            {"case_dir": "cases", "ledger_path": "out/ledger.jsonl", "out_dir": "out"},
        )
        self.ledger = self.project / "out" / "ledger.jsonl"
        for name, text in self.CANDIDATE.items():
            (self.worktree / name).parent.mkdir(parents=True, exist_ok=True)
            (self.worktree / name).write_bytes(text.encode("utf-8"))
        self.lines = {}
        self.stage("op-1")

    def finding(self, exp, n, assessment=None, reason=None):
        return c.new_record(
            "finding",
            finding_id=f"{exp}-f00{n}",
            run_id=f"{exp}__run",
            raw_ref=f"runs/{exp}.json",
            cause=f"text {n}",
            location="pkg/a.py:1",
            severity="high",
            defect_class="boundary",
            assessment=assessment,
            assessed_by="main session" if assessment else None,
            assessment_reason=reason,
            assessed_at="2026-11-09T10:00:00+01:00" if assessment else None,
        )

    def put(self, exp, record):
        self.lines.setdefault(exp, []).append(ledger.append(self.ledger, record))
        put_json(self.project / "out" / exp / "ledger-lines.json", self.lines[exp])

    def stage(self, exp, assessed=True):
        folder = self.project / "out" / exp / "evidence"
        (folder / "diff").mkdir(parents=True)
        (folder / "diff" / "change.diff").write_bytes(self.DIFF.encode("utf-8"))
        (folder / "order.txt").write_bytes(b"Review order\n")
        for name, text in self.CANDIDATE.items():
            (folder / "candidate" / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / "candidate" / name).write_bytes(text.encode("utf-8"))
        put_json(
            folder / "evidence.json",
            {
                "base_revision": "b" * 40,
                "source_manifest": {n: sha(t) for n, t in self.CANDIDATE.items()},
                "diff_files": ["change.diff"],
                "order_file": "order.txt",
                "project": "houserepo",
                "repo": "mini",
                "area": "pkg",
                "task": "Change A to 2.",
            },
        )
        self.put(
            exp, c.new_record("experiment", experiment_id=exp, comparison_kind="operation", metric="review_quality")
        )
        for n in (1, 2, 3):
            self.put(exp, self.finding(exp, n))
        if assessed:
            self.put(exp, self.finding(exp, 1, "confirmed", f"fix commit {self.COMMITS[0]} repairs it"))
            self.put(exp, self.finding(exp, 2, "confirmed", f"fix {self.COMMITS[1]}, see the review"))
            self.put(exp, self.finding(exp, 3, "rejected", "style only"))

    def annotation(self, n, exp="op-1", **changes):
        return {
            "experiment_id": exp,
            "finding_id": f"{exp}-f00{n}",
            "defect": defect(
                f"house-p3-01-d{n}",
                confirmed_by=self.COMMITS[n - 1],
                location="pkg/a.py:1",
                critical=n == 1,
                severity="high",
                impact=f"impact {n}",
            )
            | changes,
        }

    def build(self, batch=None, case_id="house-p3-01", exp="op-1"):
        put_json(self.tmp / "batch.json", [self.annotation(1), self.annotation(2)] if batch is None else batch)
        return run_tool(
            "from-review",
            "--project",
            str(self.project),
            "--experiment",
            exp,
            "--case-id",
            case_id,
            "--batch",
            str(self.tmp / "batch.json"),
            "--target",
            str(self.target),
        )


class FromReviewTests(ReviewFixture):
    def test_builds_case_and_reference_from_the_evidence(self):
        """Functional (required case 4): case and reference from evidence and batch, through load_cases/load_references;
        impact and critical from the annotation."""
        code, _, err = self.build()
        self.assertEqual((code, err), (0, ""))
        case = cases.load_cases(self.project / "cases")["house-p3-01"]
        meta = case["meta"]
        self.assertEqual((meta["case_class"], meta["split"], case["case_version"]), ("development", "house-p3", "1"))
        self.assertEqual(
            (meta["base_revision"], meta["candidate_revision"], meta["project"], meta["repo"]),
            ("b" * 40, None, "houserepo", "mini"),
        )
        self.assertEqual((case["diff"], meta["diff_hash"], meta["size"]), (self.DIFF, sha(self.DIFF), 2))
        self.assertEqual(
            (case["contexts"], case["task"], case["area"], meta["defect_family"]),
            (self.CANDIDATE, "Change A to 2.", "pkg", "boundary"),
        )
        self.assertEqual(meta["source_manifest"], {n: sha(t) for n, t in self.CANDIDATE.items()})
        ref = cases.load_references(self.target)["house-p3-01"]
        self.assertEqual((ref["reference_version"], ref["case_status"]), ("1", "confirmed"))
        self.assertEqual(ref["defects"], [self.annotation(1)["defect"], self.annotation(2)["defect"]])
        self.assertEqual((ref["defects"][0]["critical"], ref["defects"][0]["impact"]), (True, "impact 1"))
        manifest = json.loads((self.project / "cases" / "house-p3-01" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(forbidden_keys(manifest) + forbidden_keys(case), [])
        self.assertEqual(manifest["experiment_id"], "op-1")

    def test_a_ledger_with_unicode_line_breaks_does_not_stop_from_review(self):
        """Integration (required case 2): a record with U+0085, U+2028, U+2029 in the ledger: from-review builds case
        and reference."""
        add_line_break_row(self.ledger)
        code, _, err = self.build()
        self.assertEqual((code, err), (0, ""))
        self.assertTrue((self.project / "cases" / "house-p3-01" / "case.json").is_file())

    def test_case_comes_from_the_evidence_never_from_the_working_tree(self):
        """Functional (required case 4): after a change of the work tree the built case stays byte-identical."""
        self.build()
        first = (self.project / "cases" / "house-p3-01" / "case.json").read_text(encoding="utf-8")
        (self.worktree / "pkg" / "a.py").write_bytes(b"A = 99  # fixed later\n")
        (self.worktree / "pkg" / "new.py").write_bytes(b"X = 1\n")
        self.target = self.tmp / "refs-second"
        self.assertEqual(self.build(case_id="house-p3-02")[0], 0)
        second = (self.project / "cases" / "house-p3-02" / "case.json").read_text(encoding="utf-8")
        self.assertEqual(second, first.replace("house-p3-01", "house-p3-02"))

    def test_refusals_build_nothing(self):
        """Functional (required case 4): missing annotation, foreign or unconfirmed finding, wrong commit, duplicate
        defect_id, manipulated evidence: exit 1, no case, no reference."""

        def moved(n, **kw):
            return self.annotation(n, **kw)

        wrong = [
            ("missing annotation of a confirmed finding", "f002", [self.annotation(1)]),
            ("annotation of a rejected finding", "f003", [self.annotation(1), self.annotation(2), self.annotation(3)]),
            (
                "annotation of an unknown finding",
                "f009",
                [self.annotation(1), self.annotation(2), moved(2) | {"finding_id": "op-1-f009"}],
            ),
            ("annotation of another experiment", "op-2", [self.annotation(1), self.annotation(2, exp="op-2")]),
            ("confirmed_by differs from the commit", "commit", [self.annotation(1), moved(2, confirmed_by="1234567")]),
            (
                "duplicate defect_id",
                "defect_id",
                [
                    self.annotation(1),
                    self.annotation(2) | {"defect": self.annotation(2)["defect"] | {"defect_id": "house-p3-01-d1"}},
                ],
            ),
            ("annotation twice for one finding", "twice", [self.annotation(1), self.annotation(1), self.annotation(2)]),
        ]
        for name, word, batch in wrong:
            with self.subTest(name):
                code, _, err = self.build(batch)
                self.assertEqual(code, 1)
                self.assertIn(word, err)
                self.assertFalse((self.project / "cases").exists() or self.target.exists())
        with self.subTest("evidence content changed"):
            (self.project / "out" / "op-1" / "evidence" / "candidate" / "pkg" / "a.py").write_bytes(b"A = 3\n")
            code, _, err = self.build()
            self.assertEqual(code, 1)
            self.assertIn("pkg/a.py", err)
            self.assertFalse((self.project / "cases").exists() or self.target.exists())

    def test_confirmed_by_must_be_a_whole_commit_hash(self):
        """Functional: confirmed_by is, as a whole, 7 to 40 hex characters; a suffix, 41 characters and non-hex fail
        before any write, capital letters are fine after normalization."""
        for name, value in (
            ("suffix", "abc1234-no-commit"),
            ("41 characters", "a" * 41),
            ("not hex", "abcdefg"),
            ("too short", "abc123"),
            ("not text", 1234567),
        ):
            with self.subTest(name):
                code, _, err = self.build([self.annotation(1, confirmed_by=value), self.annotation(2)])
                self.assertEqual(code, 1)
                self.assertIn("confirmed_by", err)
                self.assertFalse((self.project / "cases").exists() or self.target.exists())
        code, _, err = self.build([self.annotation(1, confirmed_by="ABC1234"), self.annotation(2)])
        self.assertEqual((code, err), (0, ""))

    def test_without_evidence_or_experiment_or_confirmed_finding(self):
        """Functional (required case 4): without evidence, unknown experiment, no confirmed finding: it stops."""
        self.stage("op-2", assessed=False)
        shutil.rmtree(self.project / "out" / "op-1" / "evidence")
        for name, exp, batch in (
            ("no evidence", "op-1", None),
            ("unknown experiment", "op-9", None),
            ("nothing confirmed", "op-2", []),
        ):
            with self.subTest(name):
                code, _, err = self.build(batch, exp=exp)
                self.assertEqual(code, 1)
                self.assertTrue(err)
                self.assertFalse((self.project / "cases").exists() or self.target.exists())

    def test_existing_case_id_is_refused(self):
        """Functional (required case 4): an existing case id is rejected, the existing case stays byte-identical."""
        self.build()
        path = self.project / "cases" / "house-p3-01" / "case.json"
        before = path.read_bytes()
        self.target = self.tmp / "refs-again"
        code, _, err = self.build()
        self.assertEqual(code, 1)
        self.assertIn("exists", err)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.target.exists())

    def test_latest_ledger_row_decides(self):
        """Functional: the latest finding row applies; a later rejection takes back the confirmation."""
        self.put("op-1", self.finding("op-1", 2, "rejected", "style only after all"))
        code, _, err = self.build()
        self.assertEqual(code, 1)
        self.assertIn("f002", err)
        code, _, err = self.build([self.annotation(1)])
        self.assertEqual((code, err), (0, ""))


class EvidenceFormTests(ReviewFixture):
    """Required case 9: the reader of evidence.json checks keys and types."""

    def folder(self):
        return self.project / "out" / "op-1" / "evidence"

    def change(self, mutate):
        path = self.folder() / "evidence.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        result = mutate(data)
        put_json(path, result if isinstance(result, list) else data)  # a list result is the new root

    def test_the_form_is_checked_with_the_file_name(self):
        """Unit (required case 9): root list, missing key, unknown key, diff_files as a string or empty, base_revision
        as a number, order_file/project as a number, repo as a number, manifest hash with a line feed or of the wrong
        length: ValueError with the file name."""
        cases = {
            "root list": lambda d: [],
            "missing key": lambda d: d.pop("order_file"),
            "unknown key": lambda d: d.update(extra="x"),
            "diff_files text": lambda d: d.update(diff_files="change.diff"),
            "diff_files empty": lambda d: d.update(diff_files=[]),
            "diff_files numbers": lambda d: d.update(diff_files=[1]),
            "base_revision number": lambda d: d.update(base_revision=1234567),
            "order_file number": lambda d: d.update(order_file=3),
            "project number": lambda d: d.update(project=3),
            "repo number": lambda d: d.update(repo=3),
            "area list": lambda d: d.update(area=["pkg"]),
            "hash with line feed": lambda d: d["source_manifest"].update(
                {"pkg/a.py": d["source_manifest"]["pkg/a.py"] + "\n"}
            ),
            "hash too short": lambda d: d["source_manifest"].update({"pkg/a.py": "abc"}),
            "hash number": lambda d: d["source_manifest"].update({"pkg/a.py": 5}),
        }
        original = (self.folder() / "evidence.json").read_text(encoding="utf-8")
        for name, mutate in cases.items():
            with self.subTest(name):
                (self.folder() / "evidence.json").write_text(original, encoding="utf-8", newline="\n")
                self.change(mutate)
                with self.assertRaises(ValueError) as caught:
                    casebuild._evidence(self.folder())
                self.assertIn("evidence.json", str(caught.exception))

    def test_compatibility_valid_evidence_with_repo_null_passes(self):
        """Unit (required case 9, compatibility): the evidence of the fixture passes; `repo` and `area` null pass as
        well (setting without repo)."""
        self.assertEqual(casebuild._evidence(self.folder())["repo"], "mini")
        self.change(lambda d: d.update(repo=None, area=None))
        self.assertIsNone(casebuild._evidence(self.folder())["repo"])


class AuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.refs, self.cases = self.tmp / "refs", self.tmp / "cases"
        same = {"cause": "split without a limit", "location": "config.py:5"}
        data = {
            "c1": [defect("D1", **same)],
            "c2": [defect("D1", **same)],
            "c3": [defect("D3", evidence=None, confirmed_by=None)],
            "c4": [defect("D4")],
            "c5": [defect("D5")],
        }
        for name, defects in data.items():
            put_json(
                self.refs / f"{name}.json",
                {
                    "reference_version": "2",
                    "defects": defects,
                    "case_status": "retired" if name == "c4" else "confirmed",
                },
            )
        for name in ("c1", "c2", "c3", "c4", "c6"):
            case = case_file(name)
            case["meta"] = case["meta"] | {"defect_family": "boundary"}
            put_json(self.cases / name / "case.json", case)

    def sections(self, text):
        found = {}
        for block in text.split("\n## ")[1:]:
            head, _, body = block.partition("\n")
            found[head] = body
        return found

    def test_audit_lists_what_the_maintenance_review_needs(self):
        """Functional (required case 4): duplicate, defect without confirmed_by, family with three cases, case without a
        reference, reference without a case, retired case; read only, at most about 60 lines."""
        before = tree_hashes(self.tmp)
        code, out, err = run_tool("audit", "--references", str(self.refs), "--cases", str(self.cases))
        self.assertEqual((code, err), (0, ""))
        found = self.sections(out)
        self.assertEqual(len(found), len(casebuild.AUDIT_SECTIONS))
        dup, bare, family, no_ref, no_case, retired = (found[h] for h in casebuild.AUDIT_SECTIONS)
        self.assertTrue("c1:D1" in dup and "c2:D1" in dup and "c3" not in dup)
        self.assertIn("c3:D3", bare)
        self.assertNotIn("c1:D1", bare)
        self.assertTrue("boundary" in family and "c1" in family and "c3" in family and "c4" not in family)
        self.assertIn("c6", no_ref)
        self.assertIn("c5", no_case)
        self.assertIn("c4", retired)
        self.assertLessEqual(len(out.splitlines()), 60)
        self.assertEqual(tree_hashes(self.tmp), before)

    def test_audit_prints_the_six_headings(self):
        """Functional: the six headings of the audit, spelled out here instead of read from ``AUDIT_SECTIONS``, in this
        order; title, count line and the line of an incomplete defect in their full wording."""
        code, out, err = run_tool("audit", "--references", str(self.refs), "--cases", str(self.cases))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(
            [line for line in out.splitlines() if line.startswith("#")],
            [
                "# Maintenance review of the case set",
                "## Duplicates (same cause and location)",
                "## Defects without evidence or confirmed_by",
                "## Defect families with three or more cases",
                "## Cases without a reference",
                "## References without a case",
                "## Retired cases",
            ],
        )
        self.assertIn("Reference 2, 5 cases with a reference.", out.splitlines())
        self.assertIn("- c3:D3: evidence, confirmed_by missing", out.splitlines())

    def test_audit_without_a_case_folder_says_so(self):
        """Functional: without a case folder the sections that need the cases are dropped, with a note; the others
        stay."""
        code, out, _ = run_tool("audit", "--references", str(self.refs))
        self.assertEqual(code, 0)
        self.assertIn("c1:D1", self.sections(out)[casebuild.AUDIT_SECTIONS[0]])
        self.assertIn("(no case folder given)", out)


class HouseSetTests(unittest.TestCase):
    """The delivered house case set under cases/house: shape, layering, no solution in the repo."""

    def case_paths(self):
        return sorted(p for p in HOUSE.iterdir() if p.is_dir() and (p / "case.json").is_file())

    def read(self, path):
        return json.loads(Path(path).read_text(encoding="utf-8"))

    def test_ten_cases_with_matching_ids(self):
        """Functional: exactly ten cases house-01 to house-10, case_id equal to the folder name."""
        paths = self.case_paths()
        self.assertEqual([p.name for p in paths], [f"house-{i:02d}" for i in range(1, 11)])
        for path in paths:
            self.assertEqual(self.read(path / "case.json")["case_id"], path.name)

    def test_cases_load_and_are_development_cases(self):
        """Functional: load_cases reads the set; every case is development, split house-p1, python, no revision."""
        loaded = cases.load_cases(HOUSE)
        self.assertEqual(len(loaded), 10)
        for case_id, case in loaded.items():
            meta = case["meta"]
            with self.subTest(case=case_id):
                self.assertEqual((meta["case_class"], meta["split"]), ("development", "house-p1"))
                self.assertEqual(
                    (meta["project"], meta["repo"], meta["language"]), ("houserepo", "00_HouseRepo", "python")
                )
                self.assertIsNone(meta["candidate_revision"])
                self.assertRegex(meta["diff_hash"], SHA)
                self.assertTrue(meta["base_revision"] and meta["defect_family"] and meta["risk_group"])
                self.assertGreater(meta["size"], 0)
                self.assertTrue(case["task"] and meta["visible_requirements"])

    def test_every_case_has_a_manifest_and_a_spec_without_solution(self):
        """Functional: manifest.json and _specs/<id>.json exist, agree with the case and hold no solution key."""
        for path in self.case_paths():
            case = self.read(path / "case.json")
            manifest = self.read(path / "manifest.json")
            spec = self.read(HOUSE / "_specs" / f"{path.name}.json")
            with self.subTest(case=path.name):
                self.assertEqual(manifest["diff_hash"], case["meta"]["diff_hash"])
                self.assertEqual(manifest["source_manifest"], case["meta"]["source_manifest"])
                self.assertEqual(manifest["tool"], "casebuild")
                self.assertEqual(manifest["base_revision"], case["meta"]["base_revision"])
                for name, data in (("case", case), ("manifest", manifest), ("spec", spec)):
                    self.assertEqual(forbidden_keys(data), [], name)
                self.assertNotIn("defects", spec)
                self.assertNotIn("defects", manifest)
                self.assertEqual(spec["target_file"], manifest["target_file"])

    def test_contexts_match_the_source_manifest(self):
        """Functional: every context text hashes to its source_manifest entry; the manifest adds the target only."""
        for case_id, case in cases.load_cases(HOUSE).items():
            manifest = case["meta"]["source_manifest"]
            spec = self.read(HOUSE / "_specs" / f"{case_id}.json")
            with self.subTest(case=case_id):
                self.assertEqual(sorted(manifest), sorted(set(case["contexts"]) | {spec["target_file"]}))
                self.assertEqual(sorted(case["contexts"]), sorted(spec["context_files"]))
                for name, text in case["contexts"].items():
                    self.assertEqual(manifest[name], sha(text), name)
                self.assertIn(f"diff --git a/{spec['target_file']} b/{spec['target_file']}", case["diff"])

    def test_case_diffs_are_lf(self):
        """Functional: no case diff carries a CR; a normalized manifest says so."""
        for case_id, case in cases.load_cases(HOUSE).items():
            manifest = self.read(HOUSE / case_id / "manifest.json")
            with self.subTest(case=case_id):
                self.assertNotIn("\r", case["diff"])
                if case_id >= "house-06" and case_id != "house-10":
                    self.assertEqual(manifest["line_endings_normalized"], "LF")

    def test_both_house_arms_can_read_every_case(self):
        """Functional: house_diff_only and house_context build a reviewer input for each case."""
        for case_id, case in cases.load_cases(HOUSE).items():
            for arm in ("house_diff_only", "house_context"):
                with self.subTest(case=case_id, arm=arm):
                    self.assertEqual(c.check_reviewer_input(cases.reviewer_input(case, arm)), [])

    def test_layering_per_error_class(self):
        """Functional: each defect_family has two cases at least, or INDEX.md lists it as a single case."""
        index = (HOUSE / "INDEX.md").read_text(encoding="utf-8")
        families = {}
        for case_id, case in cases.load_cases(HOUSE).items():
            families.setdefault(case["meta"]["defect_family"], []).append(case_id)
        self.assertGreaterEqual(len(families), 2)
        for family, ids in families.items():
            with self.subTest(family=family):
                if len(ids) < 2:
                    lines = [line for line in index.splitlines() if family in line and "single case" in line]
                    self.assertTrue(lines, f"{family} has one case and is not marked single case")
                self.assertIn(family, index)

    def test_index_lists_every_case_with_its_family_and_size(self):
        """Functional: the INDEX table has one row per case with file, base, family and size; edge cases are marked."""
        index = (HOUSE / "INDEX.md").read_text(encoding="utf-8")
        for case_id, case in cases.load_cases(HOUSE).items():
            rows = [line for line in index.splitlines() if line.startswith("|") and f"`{case_id}`" in line]
            with self.subTest(case=case_id):
                self.assertEqual(len(rows), 1)
                spec = self.read(HOUSE / "_specs" / f"{case_id}.json")
                for part in (
                    spec["target_file"],
                    case["meta"]["base_revision"][:8],
                    case["meta"]["defect_family"],
                    str(case["meta"]["size"]),
                ):
                    self.assertIn(part, rows[0])
                self.assertRegex(rows[0], r"\| (yes|no) \|")


if __name__ == "__main__":
    unittest.main()
