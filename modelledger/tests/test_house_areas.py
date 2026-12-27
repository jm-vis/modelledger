"""Tests for ``house-assign-areas``, ``house-check --path`` and the reserved names in ``house-areas``.

The rounds are copies of the stored house rounds 14 and 15 under the project ``Demo``; every call names the temporary
home. No model, no network.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from modelledger import house_areas, house_mirror
from modelledger import house_round as hr
from modelledger._vendor import prozesssperre
from modelledger.tests.opfix import git, put
from modelledger.tests.test_house_required import ONE, TWO, RequiredBase
from modelledger.tests.test_house_round import R15

REPO = Path(hr.__file__).resolve().parents[1]
CORE, DOCS = ["src/core", "Core"], ["docs", "Docs"]
QUOTES = "'\u2018\u2019\u201a\u201b"  # PowerShell reads each of the five as a single quotation mark

VALID = (
    "a.py",
    "docs/a.md",
    "-start/a.md",
    ".gitignore",
    ".github/a.yml",
    "docs/\u00fcber uns.md",
    "docs/$(x) `y; & #1.md",
    *(f"docs/it{mark}s.md" for mark in QUOTES),
)
INVALID = (  # a path that no change may have, a part of the reason
    ("", "must not be empty"),
    ("  ", "must not be empty"),
    ("docs/a\u200b.md", "control or invisible"),
    ("docs/a\n.md", "control or invisible"),
    ("docs/a\u3164.md", "control or invisible"),
    ("docs/a\ud800.md", "control or invisible"),
    ("docs\\a.md", "must use / as the separator"),
    ("/docs/a.md", "must be relative"),
    ("C:/docs/a.md", "must be relative"),
    ("c:a.md", "must be relative"),
    ("docs//a.md", "empty segment"),
    ("./docs/a.md", ". or .."),
    ("docs/../a.md", ". or .."),
    ("docs/a?.md", "not allowed in a file name"),
    ("docs/a:b", "not allowed in a file name"),
    ("docs/a.", "end with a dot or a space"),
    ("docs/a ", "end with a dot or a space"),
    ("docs /a.md", "end with a dot or a space"),
    (".git/config", ".git"),
    ("sub/.GIT/config", ".git"),
)


class AreasBase(RequiredBase):
    def setUp(self):
        super().setUp()
        self.mirror = self.root / "mirror"
        self.configure(
            projects=["Other", "Demo"], areas={"Demo": [CORE, DOCS]}, defect_classes=None, mirror_dir=str(self.mirror)
        )

    @property
    def file(self):
        return self.home / hr.SETTINGS_FILE

    def given(self):
        return json.loads(self.file.read_text(encoding="utf-8"))

    def table(self, project="Demo"):
        return self.given()["areas"][project]

    def assign(self, *paths, area="New", project="Demo", apply=True):
        options = [f"--path={p}" for p in paths] + (["--apply"] if apply else [])
        return self.home_call("house-assign-areas", f"--project={project}", f"--area={area}", *options)

    def check(self, *paths, package="P", project="Demo", gate="code"):
        names = (f"--project={project}", f"--package={package}", f"--gate={gate}")
        return self.home_call("house-check", *names, *(f"--path={p}" for p in paths))

    def state(self):
        """Every file of the home and of the copy but the lock file, with its bytes."""
        files = [p for folder in (self.home, self.mirror) for p in folder.rglob("*") if p.is_file()]
        return {str(p): p.read_bytes() for p in files if p.name != hr.LOCK_FILE}

    def refused(self, done, code, *parts):
        self.assertEqual(done[0], code, done[1])
        for part in parts:
            self.assertIn(part, done[1])


class Assign(AreasBase):
    def test_without_apply_nothing_changes_and_with_it_the_entry_stands_last(self):
        before = self.state()
        code, out = self.assign("new/a.py", apply=False)
        self.assertEqual((code, "new/a.py -> New" in out, "nothing written" in out), (0, True, True), out)
        self.assertEqual(self.state(), before)
        self.assertFalse((self.home / hr.LOCK_FILE).exists())
        code, out = self.assign("new/a.py")
        self.assertEqual((code, "new/a.py -> New" in out), (0, True), out)
        self.assertEqual(self.table(), [CORE, DOCS, ["new/a.py", "New"]])

    def test_a_path_that_has_an_area_keeps_it_and_the_area_is_named(self):
        before = self.file.read_bytes()
        code, out = self.assign("docs/a.md", "docs", "src/core/x/y.py")
        self.assertEqual(code, 0, out)
        for line in ("docs/a.md -> Docs", "docs -> Docs", "src/core/x/y.py -> Core"):
            self.assertIn(f"has an area: {line}\n", out)
        self.assertEqual(self.file.read_bytes(), before)

    def test_new_known_and_repeated_paths_in_one_call(self):
        self.assertEqual(self.assign("new", "docs/a.md", "new")[0], 0)
        self.assertEqual(self.table(), [CORE, DOCS, ["new", "New"]])

    def test_a_folder_and_a_file_below_it_in_both_orders(self):
        for paths, entries in (
            (("lib", "lib/a.py"), [["lib", "New"]]),
            (("lib/a.py", "lib"), [["lib/a.py", "New"], ["lib", "New"]]),
        ):
            with self.subTest(paths=paths):
                self.configure(areas={"Demo": [CORE, DOCS]})
                shown = self.assign(*paths, apply=False)[1]
                done = self.assign(*paths)[1]
                self.assertEqual(self.table(), [CORE, DOCS, *entries])

                def listed(text):
                    return [line for line in text.splitlines() if " -> " in line]

                self.assertEqual([line.replace("would add: ", "added: ") for line in listed(shown)], listed(done))
                self.assertEqual(shown.count("would add: "), len(entries))
                self.assertEqual(done.count("added: "), len(entries))

    def test_a_slash_at_the_end_of_a_folder_is_removed(self):
        self.assertEqual(self.assign("lib/")[0], 0)
        self.assertEqual(self.table()[-1], ["lib", "New"])

    def test_a_second_run_leaves_the_file_byte_for_byte(self):
        self.assign("new")
        before = self.state()
        code, out = self.assign("new")
        self.assertEqual((code, self.state()), (0, before), out)

    def test_every_other_setting_keeps_its_value_and_its_place(self):
        self.configure(
            areas={"Zeta": [["z", "Z"]], "Demo": [CORE, DOCS], "Alpha": [["a", "A"]]},
            checked_versions={"vibe": ["1"], "codex": ["2", "1"]},
            audit_since="2026-12-01T00:00:00Z",
            session_link=False,
        )
        before = self.given()
        self.assertIsNone(before["defect_classes"])
        self.assertEqual(self.assign("new")[0], 0)
        before["areas"]["Demo"].append(["new", "New"])
        self.assertEqual(json.dumps(self.given()), json.dumps(before))  # as text: the order counts at every level

    def test_a_project_without_a_table_and_without_a_ledger(self):
        self.assertEqual(self.assign("app", project="Other")[0], 0)
        self.assertEqual(self.given()["areas"], {"Demo": [CORE, DOCS], "Other": [["app", "New"]]})
        self.edit_json(self.file, lambda d: d.pop("areas"))
        self.assertEqual(self.assign("app")[0], 0)
        self.assertEqual(self.given()["areas"], {"Demo": [["app", "New"]]})
        self.assertFalse(self.ledger_file("Demo").exists())

    def test_a_byte_order_mark_does_not_stop_it(self):
        self.file.write_bytes(b"\xef\xbb\xbf" + self.file.read_bytes())
        self.assertEqual(self.assign("new")[0], 0)
        self.assertEqual(self.table()[-1], ["new", "New"])

    def test_every_form_of_an_area_that_is_allowed(self):
        for number, area in enumerate(("Core", "House runner", "a-b_c.d/e & f", "7", "Multiple areas")):
            with self.subTest(area=area):
                self.assertEqual(self.assign(f"n{number}", area=area)[0], 0)
                self.assertEqual(self.table()[-1], [f"n{number}", area])


class Refused(AreasBase):
    def setUp(self):
        super().setUp()
        self.round(ONE, "1", src=R15)
        self.changes(ONE, "docs/a.md")
        self.book(ONE)  # a ledger and its copy, both must stay as they are

    def test_wrong_input_is_exit_2_and_changes_nothing(self):
        before = self.state()
        for name in ("demo", "Unknown", ""):
            with self.subTest(project=name):
                self.refused(self.assign("new", project=name), 2, f"project {name!r} is unknown (known: Other, Demo)")
        for area in ("", " ", " a", "a ", "<area>", "a<b", "a>b", 'a"b', "a'b", "a\u2019b", "a\\b", "\u00fc", "a\tb"):
            with self.subTest(area=area):
                self.refused(self.assign("new", area=area), 2, f"area {area!r}")
        for area in ("unassigned", "multiple"):
            with self.subTest(area=area):
                self.refused(self.assign("new", area=area), 2, f"area {area!r} is reserved")
        for path, reason in (*INVALID, ("lib//", "empty segment"), ("/", "must not be empty")):
            with self.subTest(path=path):
                self.refused(self.assign("new", path), 2, f"path {path!r} ", reason)
        self.assertEqual(self.state(), before)

    def test_a_path_under_an_entry_named_unassigned_is_refused(self):
        self.configure(areas={"Demo": [["old", "unassigned"], ["old/x", "Core"], DOCS]})
        before = self.state()
        for done in (self.assign("new", "old/a.md"), self.assign("old/a.md", apply=False)):
            self.refused(done, 2, "path 'old/a.md': an entry of the setting areas names it 'unassigned'", "by hand")
            self.assertNotIn("new", done[1])
        self.assertEqual(self.state(), before)
        self.assertEqual(self.assign("new")[0], 0)

    def test_invalid_settings_are_exit_2_and_stay_as_they_are(self):
        good = self.given()
        for text, reason in (
            (json.dumps(good | {"area": 1}), "unknown setting"),
            (json.dumps(good | {"areas": {"Demo": [["a"]]}}), "areas"),
            (json.dumps(good | {"projects": "Demo"}), "projects"),
            ("{", "cannot read the settings"),
        ):
            with self.subTest(reason=reason):
                self.file.write_text(text, encoding="utf-8")
                before = self.state()
                self.refused(self.assign("new"), 2, reason)
                self.assertEqual(self.state(), before)
        self.file.unlink()
        self.refused(self.assign("new"), 2, "no house-rounds.json in this folder")
        self.assertFalse(self.file.exists())

    def test_a_missing_option_is_a_usage_error(self):
        for argv in (["--project=Demo", "--area=New"], ["--project=Demo", "--path=a"], ["--area=New", "--path=a"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as stop:
                self.home_call("house-assign-areas", *argv)
            self.assertEqual(stop.exception.code, 2)

    def test_a_held_lock_is_exit_1(self):
        before = self.state()
        with prozesssperre.zielsperre(self.home / hr.LOCK_FILE), mock.patch.object(hr, "LOCK_WAIT_S", 0):
            self.refused(self.assign("new"), 1, "error: ")
        self.assertEqual(self.state(), before)

    def test_a_failure_before_the_rename_keeps_the_old_settings(self):
        before = self.state()
        with mock.patch.object(os, "replace", side_effect=OSError("disk full")):
            self.refused(self.assign("new"), 1, "disk full")
        self.assertEqual(self.state(), before)

    def test_a_refused_rename_is_tried_again(self):
        replace, refusals = os.replace, [PermissionError(13, "in use")] * 20

        def busy(source, target):
            if Path(target) == self.file and refusals:
                raise refusals.pop()
            return replace(source, target)

        with mock.patch.object(os, "replace", busy):
            self.assertEqual(self.assign("new")[0], 0)
        self.assertEqual((refusals, self.table()[-1]), ([], ["new", "New"]))
        before = self.state()
        with mock.patch.object(os, "replace", side_effect=PermissionError(13, "in use")):
            self.refused(self.assign("more"), 1, "in use")
        self.assertEqual(self.state(), before)


class Copy(AreasBase):
    def test_the_copy_equals_the_settings(self):
        self.assertEqual(self.assign("new")[0], 0)
        self.assertEqual((self.mirror / hr.SETTINGS_FILE).read_bytes(), self.file.read_bytes())

    def test_a_copy_that_cannot_be_written_leaves_the_entry_valid(self):
        self.mirror.write_text("a file, no folder", encoding="utf-8")
        code, out = self.assign("new")
        self.assertEqual((code, "mirror: not written: " in out), (0, True), out)
        self.assertEqual(self.table()[-1], ["new", "New"])
        self.mirror.unlink()
        self.assertEqual(self.assign("new"), (0, "has an area: new -> New\nproject Demo: 0 entries added\n"))
        self.assertEqual((self.mirror / hr.SETTINGS_FILE).read_bytes(), self.file.read_bytes())

    def test_without_the_setting_there_is_no_copy(self):
        self.configure(mirror_dir=None)
        self.assertEqual(self.assign("new")[0], 0)
        self.assertFalse(self.mirror.exists())


class AtTheSameTime(AreasBase):
    def test_every_entry_of_calls_at_the_same_time_stands_while_others_read(self):
        """Eight calls and four readers: on Windows an open file refuses the rename for an instant."""
        start, stop, errors = threading.Barrier(8), threading.Event(), []

        def call(number):
            try:
                start.wait()
                house_areas.assign(self.home, "Demo", "New", [f"n{number}/a.py"], apply=True)
            except Exception as exc:
                errors.append(repr(exc))

        def read():
            while not stop.is_set():
                try:
                    hr.load_home(self.home)
                except Exception as exc:
                    errors.append(repr(exc))

        readers = [threading.Thread(target=read) for _ in range(4)]
        writers = [threading.Thread(target=call, args=(number,)) for number in range(8)]
        for thread in (*readers, *writers):
            thread.start()
        for thread in writers:
            thread.join()
        stop.set()
        for thread in readers:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(self.table()[:2], [CORE, DOCS])
        self.assertEqual(sorted(self.table()[2:]), [[f"n{number}/a.py", "New"] for number in range(8)])

    def together(self, first, second):
        """``first(hook)`` runs until its hook, there ``second`` starts. Only when ``second`` asks for the key lock does
        ``first`` go on, and ``second`` gets the lock after ``first`` gave it back. Returns when both ended."""
        asked, errors, order = threading.Event(), [], []
        key_lock = prozesssperre.zielsperre

        def run():
            try:
                second()
            except Exception as exc:
                errors.append(repr(exc))

        thread = threading.Thread(target=run)

        @contextmanager
        def noted(path, *wait):
            if path.name != hr.LOCK_FILE:
                with key_lock(path, *wait):
                    yield
                return
            name = "second" if threading.current_thread() is thread else "first"
            if name == "second":
                asked.set()
            with key_lock(path, *wait):
                order.append(f"{name} in")
                yield
                order.append(f"{name} out")

        def hook(*_):
            if thread.ident is None:
                thread.start()
                order.append("asked" if asked.wait(30) else "not asked")
                time.sleep(0.2)  # without the lock of ``first`` the other one would get in here

        with mock.patch.object(prozesssperre, "zielsperre", noted):
            first(hook)
            thread.join()
        self.assertEqual((errors, order), ([], ["first in", "asked", "first out", "second in", "second out"]))

    def assert_both(self, before):
        before["areas"]["Demo"].append(["new", "New"])
        self.assertEqual(self.given(), before)
        self.assertEqual([len(self.rows("Demo", kind)) for kind in ("experiment", "run", "finding")], [1, 2, 3])
        for path in (self.file, self.ledger_file("Demo")):
            self.assertEqual((self.mirror / path.relative_to(self.home)).read_bytes(), path.read_bytes())
        self.assertEqual(self.call(["verify-ledger", str(self.ledger_file("Demo"))]), (0, "ok\n"))
        self.assertEqual(self.imp(ONE)["state"], "known")  # last: it brings the copy up to date

    def test_an_assignment_waits_for_a_booking(self):
        self.round(ONE, "1")
        before = self.given()
        self.together(
            lambda hook: self.imp(ONE, _after_append=hook),
            lambda: house_areas.assign(self.home, "Demo", "New", ["new"], apply=True),
        )
        self.assert_both(before)

    def test_a_booking_waits_for_an_assignment(self):
        self.round(ONE, "1")
        before, update = self.given(), house_mirror.update

        def first(hook):
            def patched(*args):
                hook()
                return update(*args)

            with mock.patch.object(house_mirror, "update", patched):
                house_areas.assign(self.home, "Demo", "New", ["new"], apply=True)

        self.together(first, lambda: self.imp(ONE))
        self.assert_both(before)

    def test_a_booking_that_waits_uses_the_areas_as_they_are_then(self):
        """The import and the follow-up start before the new entry stands in the file and book after it."""
        write = hr.write_settings
        for name, second in (
            ("import", lambda: self.imp(ONE)),
            ("refresh", lambda: hr.refresh(self.home, "2026-12-26T00:00:00Z", apply=True)),
        ):
            with self.subTest(command=name):
                self.configure(areas={"Demo": [CORE, DOCS]})
                if name == "import":
                    self.round(ONE, "1", src=R15)
                    self.changes(ONE, "new/a.py")
                else:
                    self.ledger_file("Demo").unlink()
                    shutil.rmtree(self.mirror)
                    self.assertEqual(self.imp(ONE)["state"], "new")
                    self.assertEqual({r["area"] for r in self.runs()}, {"unassigned"})

                def first(hook):
                    def patched(*args):
                        hook()
                        write(*args)

                    with mock.patch.object(hr, "write_settings", patched):
                        house_areas.assign(self.home, "Demo", "New", ["new"], apply=True)

                self.together(first, second)
                self.assertEqual(self.runs()[-1]["area"], "New")


class Check(AreasBase):
    def remedy(self, path, project="Demo"):
        return f"python -m modelledger house-assign-areas '--project={project}' '--home={self.home.resolve()}' '--area=<area>' '--path={path}' --apply"

    def test_with_an_area_for_every_path_nothing_is_added_to_the_output(self):
        self.assertEqual(self.check("docs/a.md", "src/core/a.py"), self.check())
        self.assertEqual(self.check("docs/a.md"), (0, "note: new package P in project Demo\n"))

    def test_exactly_the_paths_without_an_area_are_named_for_a_new_and_a_booked_package(self):
        self.round(ONE, "1", src=R15)
        self.book(ONE)
        before = self.state()
        for package in ("P", "New"):
            with self.subTest(package=package):
                code, out = self.check("docs/a.md", "new/a.py", "srcs/core.py", "new/a.py", package=package)
                self.assertEqual(code, 2, out)
                self.assertEqual(
                    out.splitlines(),
                    [
                        "error: 2 paths have no area in project Demo (areas in use: Core, Docs)",
                        "no area: new/a.py",
                        self.remedy("new/a.py"),
                        "no area: srcs/core.py",
                        self.remedy("srcs/core.py"),
                    ],
                )
        self.refused(self.check("a.py", project="Other"), 2, "1 path has no area in project Other (areas in use: none)")
        self.assertEqual(self.state(), before)

    def test_a_path_under_an_entry_named_unassigned_gets_a_hint_and_the_others_their_call(self):
        self.configure(areas={"Demo": [["old", "unassigned"], DOCS]})
        code, out = self.check("old/a.md", "docs/a.md", "new/a.md")
        lines = out.splitlines()
        self.assertEqual((code, lines[0][:32], len(lines)), (2, "error: 2 paths have no area in p", 5), out)
        self.assertEqual(lines[1], "no area: old/a.md")
        self.assertIn("an entry of the setting areas names it 'unassigned'; change the name", lines[2])
        self.assertEqual(lines[3:], ["no area: new/a.md", self.remedy("new/a.md")])

    def test_a_path_of_wrong_form_is_refused_without_a_call_to_fix_it(self):
        for path, reason in (*INVALID, ("docs/", "empty segment")):
            with self.subTest(path=path):
                done = self.check("new/a.py", path)
                self.refused(done, 2, f"path {path!r} ", reason)
                self.assertNotIn("house-assign-areas", done[1])
                self.assertNotIn("no area", done[1])
        for path in VALID:
            with self.subTest(path=path):
                self.refused(self.check(path) if not path.startswith("docs/") else self.check(f"x{path}"), 2, "no area")
                self.assertEqual(self.assign(path)[0], 0)
                self.assertEqual(self.check(path)[0], 0)

    def test_every_path_of_wrong_form_is_named(self):
        self.refused(self.check("docs/../a.md", "docs/a.md", "/b"), 2, "'docs/../a.md' ", "'/b' ")

    def test_project_package_and_gate_go_first(self):
        self.round(ONE, "1", src=R15)
        self.book(ONE)
        for done, part in (
            (self.check("new/a.py", project="demo"), "project 'demo' is unknown"),
            (self.check("new/a.py", package="p"), "already booked"),
            (self.check("..", package="a b"), "package 'a b' is no plain name"),
            (self.check("..", gate="a b"), "gate 'a b' is no plain name"),
        ):
            self.refused(done, 2, part)
            self.assertEqual(len(done[1].splitlines()), 1, done[1])
            self.assertNotIn("area", done[1])

    def test_the_same_paths_are_missing_as_in_the_import(self):
        paths = ("docs/a.md", "new/a.py", "docs", "docs2/a.md", "src/a.py", "src/core/b.py", "NEW/a.py")
        self.round(ONE, "1", src=R15)
        self.changes(ONE, *paths)
        self.edit_json(
            self.rounds / f"{ONE}-runde.json",
            lambda d: d["review_state"]["changes"][0].update(**{"kind": "renamed", "from": "old/a.md"}),
        )
        checked = [line[9:] for line in self.check(*paths)[1].splitlines() if line.startswith("no area: ")]
        booked = [line[18:] for line in self.import_cli(ONE)[1].splitlines() if line.startswith("note: no area for ")]
        self.assertEqual(checked, ["new/a.py", "docs2/a.md", "src/a.py", "NEW/a.py"])
        self.assertEqual(booked, checked)

    def test_a_round_after_the_assignment_carries_this_area(self):
        self.assertEqual(self.check("new/a.py")[0], 2)
        self.assertEqual(self.assign("new/a.py", area="House runner")[0], 0)
        self.assertEqual(self.check("new/a.py")[0], 0)
        self.round(TWO, "2", src=R15)
        self.changes(TWO, "new/a.py")
        code, out = self.import_cli(TWO)
        self.assertEqual(code, 0, out)
        self.assertEqual({r["area"] for r in self.rows("Demo", "run")}, {"House runner"})

    def test_the_call_to_fix_it_works_in_powershell_as_it_is_printed(self):
        shell = shutil.which("powershell") or shutil.which("pwsh")
        if shell is None or sys.platform != "win32":
            self.skipTest("the call is written for PowerShell on Windows")
        home = self.root / "house home's $x"
        self.home = self.home.rename(home)
        paths = [f"-d/{QUOTES} $home `n; & #1.md", "docs-/a b.md"]
        code, out = self.check(*paths)
        self.assertEqual(code, 2, out)
        calls = [line for line in out.splitlines() if line.startswith("python -m modelledger house-assign-areas ")]
        self.assertEqual(len(calls), 2)

        def run(lines):
            script = self.root / "call.ps1"
            program = "function python { & '" + sys.executable.replace("'", "''") + "' @args }\n"
            script.write_text(program + "\n".join(lines) + "\nexit $LASTEXITCODE\n", encoding="utf-8-sig")
            argv = [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
            return subprocess.run(argv, cwd=REPO, capture_output=True, timeout=120).returncode

        before = self.state()
        self.assertEqual(run(calls[:1]), 2)  # the area is still to be named
        self.assertEqual(self.state(), before)
        self.assertEqual(run([line.replace("<area>", "House runner") for line in calls]), 0)
        self.assertEqual(self.table()[2:], [[path, "House runner"] for path in paths])
        self.assertEqual(self.check(*paths)[0], 0)


class Propose(AreasBase):
    def test_a_reserved_name_is_no_proposal(self):
        for name in ("unassigned/a.py", "docs/a.md", "multiple"):
            put(self.repo / name, "x\n")
        git(self.repo, "add", "-A")
        self.round(ONE, "1")
        self.edit_json(
            self.ev / "panel" / ONE / "codex.ask.json", lambda d: d["findings"]["items"][0].update(file="multiple")
        )
        self.book(ONE)
        self.configure(areas={"Demo": [["scripts", "Scripts"], ["pkg", "Pkg"], ["tests", "Tests"]]})
        code, out = self.home_call("house-areas", "--project", "Demo", "--repo", self.repo)
        self.assertEqual(code, 0, out)
        table = json.loads(out[out.index("{") :])["areas"]["Demo"]
        self.assertEqual(table[3:], [["docs", "docs"]])
        for name, number in (("unassigned", 0), ("multiple", 1)):
            line = next(line for line in out.splitlines() if line.startswith(f"note: {name}: "))
            self.assertIn(f"findings {number}; ", line)
            self.assertIn("another area name by hand", line)

    def test_the_note_for_a_reserved_name_is_a_way_out_also_for_an_entry_that_is_there(self):
        put(self.repo / "unassigned/a.py", "x\n")
        git(self.repo, "add", "-A")
        others = [["scripts", "Scripts"], ["pkg", "Pkg"], ["tests", "Tests"]]
        for entry in ([], [["unassigned", "unassigned"]]):
            with self.subTest(entry=entry):
                self.configure(areas={"Demo": others + entry})
                note = self.home_call("house-areas", "--project", "Demo", "--repo", self.repo)[1].splitlines()[0]
                self.assertIn("note: unassigned: findings 0; ", note)
                self.assertIn("give the path another area name by hand in the setting areas", note)
                self.assertNotIn("house-assign-areas", note)
                self.configure(areas={"Demo": [*others, ["unassigned", "Core"]]})  # as the note says
                out = self.home_call("house-areas", "--project", "Demo", "--repo", self.repo)[1]
                self.assertNotIn("note: unassigned", out)
