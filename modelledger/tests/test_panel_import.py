"""Tests for ``import-panel`` (package N, N4): T5 to T12.

The evidence under ``fixtures/panel_import`` is invented: a lineup file, the folder of a panel with two seats and the
run log, in the form of format 7, and in ``house`` the round file of the same panel with every key the house runner
writes. Every test works on a copy next to a user folder of its own; no test reaches the user
folder or the house home of the machine. The forms of the input are in ``test_panel_import_forms``.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import modelledger
from modelledger import house_round as hr
from modelledger import ledger, panel_import
from modelledger.__main__ import main

EXAMPLE = Path(__file__).resolve().parent / "fixtures" / "panel_import"
CODEX, VIBE = "mq-20270104T091500012Z-0a1b2c3d", "mq-20270104T091500019Z-4e5f6a7b"
CLAUDE = "mq-20270104T091500023Z-8c9d0e1f"
PANEL = "mqp-20270104T091500004Z-c0de0001"
STEM = f"{PANEL}-r1"
REFUSED = "usage error: --route: the installed version cannot be read"  # the words of ModelQuorum 0.4.2
KEYS = [PANEL, CODEX, f"{CODEX}-f001", f"{CODEX}-f002", VIBE, f"{VIBE}-f001"]  # of the rows of the example
ORIGIN = {  # of a call from a session of Claude Code, without ``--origin``
    "state": "observed",
    "tool": "claude",
    "session_id": "00000000-1111-4222-8333-444444444444",
    "source": "CLAUDE_CODE_SESSION_ID",
    "host": "h1-00112233445566778899aabbccddeeff",
    "host_label": None,
}
ENVELOPE = ("written_at", "prev_hash", "line_hash")


def as_claude(text: str) -> str:
    """The evidence of the Vibe seat as that of a Claude seat, with the states Claude Code gives (format 7)."""
    swap = {
        VIBE: CLAUDE,
        '"vibe"': '"claude"',
        "bbbb-4bbb-8bbb-000000000002": "cccc-4ccc-8ccc-000000000003",
        '"value":"mistral"': '"value":"firstParty"',
        '"cache_creation_input_tokens":{"state":"not_supported","value":null}': (
            '"cache_creation_input_tokens":{"state":"observed","value":5100}'
        ),
    }
    for old, new in swap.items():
        text = text.replace(old, new)
    return text


def bare(rows: list) -> list:
    return [{k: v for k, v in row.items() if k not in ENVELOPE} for row in rows]


def files(folder: Path) -> dict:
    """Relative path -> bytes of every file."""
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def home_files(home: Path) -> dict:
    """The files of a house home but its lock files, which every lock writes anew."""
    locks = Path(hr.LOCK_FILE), Path(hr.LEDGER_DIR, "*.jsonl.lock")
    return {name: raw for name, raw in files(home).items() if not any(Path(name).match(str(x)) for x in locks)}


class PanelBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.user = self.root / "user name"
        self.user.mkdir()
        self.env = {"USERPROFILE": str(self.user), "HOME": str(self.user), hr.HOME_ENV: ""}
        patched = mock.patch.dict(os.environ, self.env)
        patched.start()
        self.addCleanup(patched.stop)
        self.home = self.user / ".modelledger"
        self.lineup, self.panel = self.root / "lineup.json", self.root / "review-1"
        shutil.copy(EXAMPLE / "lineup.json", self.lineup)
        shutil.copytree(EXAMPLE / "review-1", self.panel)
        self.log = self.home / "runs.jsonl"
        self.setup_home()

    def setup_home(self):
        self.assertEqual(self.call("init")[0], 0)
        shutil.copy(EXAMPLE / "runs.jsonl", self.log)

    def call(self, *argv) -> tuple:
        """``(exit code, stdout and stderr)`` of a command in this process."""
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = main([str(a) for a in argv])
        return code, out.getvalue()

    def argv(self, *extra, project="Demo", panel=None) -> list:
        return ["import-panel", "--lineup", self.lineup, "--panel", panel or self.panel, "--project", project, *extra]

    def imp(self, *extra, **kw) -> tuple:
        return self.call(*self.argv(*extra, **kw))

    def process(self, *argv, code=None) -> subprocess.CompletedProcess:
        """The same as a process of its own; ``code``: Python that runs in it before the command."""
        start = ["-m", "modelledger"] if code is None else ["-c", code]
        env = os.environ | {"PYTHONPATH": str(Path(modelledger.__file__).resolve().parent.parent)}
        return subprocess.run(
            [sys.executable, "-B", *start, *(str(a) for a in argv)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            cwd=self.root,
            timeout=120,
        )

    def edit(self, path: Path, change):
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")

    def configure(self, **settings):
        self.edit(self.home / hr.SETTINGS_FILE, lambda d: d.update(settings))

    def seat(self, n: int, **changes):
        self.edit(self.lineup, lambda d: d["seats"][n].update(changes))

    def edit_log(self, run_id: str, change):
        """Change the log line of a run; ``change`` returning ``False`` drops it."""
        lines = [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()]
        kept = [d for d in lines if d["run_id"] != run_id or change(d) is not False]
        self.log.write_text("".join(json.dumps(d) + "\n" for d in kept), encoding="utf-8")

    def refuse(self, seat: str, run_id: str):
        """The seat as one whose call ``ask`` refused: only its request and the two lines of the refusal."""
        for ending in (".ask.json", ".answer.md"):
            (self.panel / (seat + ending)).unlink()
        (self.panel / f"{seat}.ask.txt").write_text(f"usage: modelquorum ask --tool <tool> ...\n{REFUSED}\n", "utf-8")
        self.edit_log(run_id, lambda d: False)

    def add_claude(self):
        """A third seat, made of the second one."""
        for ending in (".request.json", ".ask.json"):
            text = (self.panel / f"vibe{ending}").read_text(encoding="utf-8")
            (self.panel / f"claude{ending}").write_text(as_claude(text), encoding="utf-8")
        line = next(x for x in self.log.read_text(encoding="utf-8").splitlines() if VIBE in x)
        with open(self.log, "a", encoding="utf-8") as handle:
            handle.write(as_claude(line) + "\n")
        self.edit(
            self.lineup,
            lambda d: d["seats"].append({"id": "claude", "tool": "claude", "role": "voting", "max_turns": 30}),
        )

    def ledger_file(self, project="Demo") -> Path:
        return self.home / hr.LEDGER_DIR / f"{project}.jsonl"

    def rows(self, project="Demo", kind=None) -> list:
        return [r for r in ledger.read_records(self.ledger_file(project)) if kind in (None, r["record_type"])]

    def evidence(self) -> list:
        """What an import publishes, with the trial folders it must not leave."""
        places = (self.home / "panel", self.home / "rounds")
        return sorted(p.name for place in places for p in place.iterdir())

    def assert_untouched(self, *argv, code: int, says=()):
        """The call ends with ``code`` and its words, and every file of the home stays as it was."""
        before, listed = home_files(self.home), self.evidence()
        got, out = self.call(*argv)
        self.assertEqual(got, code, out)
        for word in (says,) if isinstance(says, str) else says:
            self.assertIn(word, out)
        self.assertNotIn("Traceback", out)
        self.assertEqual((home_files(self.home), self.evidence()), (before, listed))
        return out


class T5WholeWay(PanelBase):
    def test_from_init_to_the_audit(self):
        self.add_claude()
        shutil.rmtree(self.home)
        done = self.process("init")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        shutil.copy(EXAMPLE / "runs.jsonl", self.log)
        with open(self.log, "a", encoding="utf-8") as handle:
            line = next(x for x in self.log.read_text(encoding="utf-8").splitlines() if VIBE in x)
            handle.write(as_claude(line) + "\n")
        before = files(self.panel)
        done = self.process(*self.argv("--package", "slugs", "--gate", "code"))
        self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout)
        self.assertEqual(
            done.stdout.splitlines(),
            [
                f"{STEM}: booked, project Demo, 8 rows written",
                "python -m modelledger house-report --project Demo",
            ],
        )
        keys = [hr.key_of(r)[1] for r in self.rows()]
        runs = [[CODEX, f"{CODEX}-f001", f"{CODEX}-f002"], [VIBE, f"{VIBE}-f001"], [CLAUDE, f"{CLAUDE}-f001"]]
        self.assertEqual(keys, [PANEL, *(key for run in runs for key in run)])
        self.assertEqual([r["guest_state"] for r in self.rows(kind="run")], ["not_supported"] * 3)
        written = [r["usage"]["cache_creation_input_tokens"] for r in self.rows(kind="run")]
        self.assertEqual(written, [None, None, 5100])  # only Claude Code names it
        self.assertEqual(ledger.verify(self.ledger_file()), [])
        report = self.process("house-report", "--project", "Demo")
        self.assertEqual((report.returncode, report.stderr), (0, ""))
        self.assertIn(
            f"- slugs/code round 1 ({STEM}, panel {PANEL}, state not observed): verdict REVISE", report.stdout
        )
        audit = self.process("house-audit")  # R5 names the invented tool versions, nothing else is found
        self.assertEqual(audit.returncode, 1, audit.stdout)
        found = [x for x in audit.stdout.splitlines() if x.startswith("audit: ")]
        self.assertTrue(found and all(x.startswith("audit: R5 ") for x in found), audit.stdout)
        self.configure(checked_versions={"vibe": ["1.0.0"], "claude": ["1.0.0"]})
        audit = self.process("house-audit")
        self.assertEqual((audit.returncode, audit.stderr), (0, ""), audit.stdout)
        self.assertEqual(files(self.panel), before)

    def test_an_out_folder_in_the_ledger_home_is_refused(self):
        out = self.home / hr.LEDGER_DIR
        shutil.copytree(self.panel, out)
        before = files(out)
        done = self.process(*self.argv(panel=out))
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("run the panel with an --out outside the folders of the ledger", done.stderr)
        self.assertEqual((files(out), self.evidence()), (before, []))
        self.assertFalse((self.home / hr.LOCK_FILE).exists())

    def test_every_place_the_import_writes_to_is_refused(self):
        elsewhere = self.root / "elsewhere"
        for name in ("p", "r", "m"):
            (elsewhere / name).mkdir(parents=True)
        cases = {"panel_dir": "p", "rounds_dir": "r", "mirror_dir": "m"}
        copies = elsewhere / "m" / hr.LEDGER_DIR  # the copies of the ledgers lie in it
        copies.mkdir()
        original = (self.home / hr.SETTINGS_FILE).read_bytes()
        for key, name in cases.items():
            inside = [copies] if key == "mirror_dir" else []
            for panel in (elsewhere / name, elsewhere, *inside):  # the place itself and a folder above it
                with self.subTest(key=key, panel=panel.name):
                    (self.home / hr.SETTINGS_FILE).write_bytes(original)
                    self.configure(**{key: str(elsewhere / name)})
                    self.assert_untouched(*self.argv(panel=panel), code=1, says=["--panel", str(elsewhere / name)])
        (self.home / hr.SETTINGS_FILE).write_bytes(original)
        self.assert_untouched(*self.argv(panel=self.user), code=1, says="--panel")
        self.assertEqual(files(elsewhere), {})


class T6SameAsTheHouse(PanelBase):
    """The same evidence through a round file of the house runner and through ``import-panel``."""

    OTHER = {"raw_ref", "area", "recipe", "recipe_version"}

    def house_rows(self) -> list:
        """The rows of a home that books the panel by the round file of the house runner."""
        stem, home = "demo-code-r1-w1", self.root / "house"
        self.assertEqual(self.call("init", "--home", home)[0], 0)
        shutil.copy(EXAMPLE / "runs.jsonl", home / "runs.jsonl")
        (home / "panel" / stem).mkdir()
        for seat in ("codex", "vibe"):
            shutil.copy(EXAMPLE / "review-1" / f"{seat}.ask.json", home / "panel" / stem)
        file = home / "rounds" / f"{stem}-runde.json"
        shutil.copy(EXAMPLE / "house" / file.name, file)
        code, out = self.call("import-round", "--file", file, "--home", home)
        self.assertEqual(code, 0, out)
        return ledger.read_records(home / hr.LEDGER_DIR / "Demo.jsonl")

    def test_run_and_finding_rows_are_equal_but_for_a_fixed_list(self):
        house = self.house_rows()
        self.assertEqual(self.imp("--package", "slugs", "--gate", "code")[0], 0)
        own = self.rows()
        self.assertEqual([hr.key_of(r) for r in own], [hr.key_of(r) for r in house])
        for ours, theirs in zip(bare(own), bare(house), strict=True):
            if ours["record_type"] == "experiment":
                self.assertEqual(ours["origin"], theirs["origin"])
                self.assertEqual(ours["origin"], ORIGIN)
                continue
            for row in (ours, theirs):
                for key in self.OTHER:
                    row.pop(key, None)
                    row["status"].pop(key, None)
            self.assertEqual(ours, theirs)

    def recipe(self, n: int, **limits) -> dict:
        """The recipe of the second seat of a panel of its own under other limits."""

        def apply(text):
            for old in (PANEL, CODEX, VIBE):
                text = text.replace(old, old[:-1] + str(n))
            return text

        self.log.write_text(apply((EXAMPLE / "runs.jsonl").read_text(encoding="utf-8")), encoding="utf-8")
        for seat in ("codex", "vibe"):
            text = (EXAMPLE / "review-1" / f"{seat}.ask.json").read_text(encoding="utf-8")
            (self.panel / f"{seat}.ask.json").write_text(apply(text), encoding="utf-8")
        shutil.copy(EXAMPLE / "lineup.json", self.lineup)
        self.edit(self.lineup, lambda d: [d["seats"][1].pop(k) for k in ("timeout_ms", "max_turns")])
        self.seat(1, **limits)
        code, out = self.imp()
        self.assertEqual(code, 0, out)
        return self.rows(kind="run")[-1]

    def test_other_limits_are_another_recipe(self):
        cases = ({"timeout_ms": 1000}, {"timeout_ms": 2000}, {"timeout_ms": 1000, "max_turns": 5})
        runs = [self.recipe(n, **limits) for n, limits in enumerate(cases)]
        self.assertEqual([r["recipe"]["timeout_ms"] for r in runs], [1000, 2000, 1000])
        self.assertEqual([r["recipe"]["max_turns"] for r in runs], [None, None, 5])
        self.assertEqual(len({r["recipe_version"] for r in runs}), 3)
        self.assertEqual({r["status"]["recipe_version"] for r in runs}, {"partial"})


class T7Again(PanelBase):
    def test_the_second_import_writes_nothing(self):
        self.assertEqual(self.imp()[0], 0)
        out = self.assert_untouched(*self.argv(), code=0, says=f"{STEM}: already read in, project Demo, 0 rows written")
        self.assertEqual(out.splitlines()[-1], "python -m modelledger house-report --project Demo")


class T8Stopped(PanelBase):
    AGAIN = "the same call again does the rest"

    def setUp(self):
        super().setUp()
        self.assertEqual(self.imp()[0], 0)
        self.whole, self.whole_rows = home_files(self.home), bare(self.rows())
        shutil.rmtree(self.home)
        self.setup_home()

    def assert_the_rest_is_done(self):
        code, out = self.imp()
        self.assertEqual(code, 0, out)
        now, ledger_name = home_files(self.home), str(Path(hr.LEDGER_DIR) / "Demo.jsonl")
        self.assertEqual(now.keys(), self.whole.keys())
        self.assertEqual([k for k in now if now[k] != self.whole[k] and k != ledger_name], [])
        self.assertEqual(bare(self.rows()), self.whole_rows)
        self.assertEqual(ledger.verify(self.ledger_file()), [])

    def test_after_write_step_1(self):
        with mock.patch.object(panel_import, "_add_round", side_effect=OSError("disk full")):
            code, out = self.imp()
        self.assertEqual(code, 1)
        self.assertIn("write step 2 of 3 (round file ", out)
        self.assertIn(f"failed: disk full; {self.AGAIN}", out)
        self.assertEqual(self.evidence(), [STEM])
        self.assert_the_rest_is_done()

    def test_after_write_step_2(self):
        with mock.patch.object(hr, "import_round", side_effect=OSError("disk full")):
            code, out = self.imp()
        self.assertEqual(code, 1)
        self.assertIn(f"write step 3 of 3 (booking into project Demo) failed: disk full; {self.AGAIN}", out)
        self.assertEqual(self.evidence(), [STEM, f"{STEM}-runde.json"])
        self.assert_the_rest_is_done()

    def test_in_the_middle_of_the_booking(self):
        real, written = ledger.write_line, []

        def write_line(path, data):
            if len(written) == 3:
                raise OSError("disk full")
            written.append(data)
            real(path, data)

        with mock.patch.object(ledger, "write_line", write_line):
            code, out = self.imp()
        self.assertEqual(code, 1)
        self.assertIn(f"write step 3 of 3 (booking into project Demo) failed: disk full; {self.AGAIN}", out)
        self.assertEqual(len(self.rows()), 3)
        self.assert_the_rest_is_done()

    def test_in_write_step_1(self):
        with mock.patch.object(panel_import.os, "replace", side_effect=PermissionError("in use")):
            code, out = self.imp()
        self.assertEqual((code, self.evidence()), (1, []))
        self.assertIn("write step 1 of 3 (results into ", out)
        self.assertIn(self.AGAIN, out)
        self.assert_the_rest_is_done()

    def test_a_missing_result_of_a_published_folder_is_added(self):
        self.assertEqual(self.imp()[0], 0)
        (self.home / "panel" / STEM / "vibe.ask.json").unlink()
        self.assert_the_rest_is_done()

    def test_a_killed_process_leaves_a_folder_that_does_no_harm(self):
        code = (
            "import os, sys\n"
            "from modelledger import panel_import\n"
            "from modelledger.__main__ import main\n"
            "panel_import._judge = lambda *a: os._exit(9)\n"
            "main(sys.argv[1:])\n"
        )
        self.assertEqual(self.process(*self.argv(), code=code).returncode, 9)
        left = self.evidence()
        self.assertEqual(len(left), 1, left)
        self.assertTrue(left[0].startswith(".import-"), left)
        code, out = self.imp()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.evidence(), [*left, STEM, f"{STEM}-runde.json"])
        self.assertEqual(bare(self.rows()), self.whole_rows)


class T9Conflicts(PanelBase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.imp("--package", "slugs", "--gate", "code")[0], 0)

    def assert_conflict(self, *extra, says, **kw):
        self.assert_untouched(*self.argv(*extra, **kw), code=4, says=says)

    def test_other_content(self):
        self.edit(self.panel / "codex.ask.json", lambda d: d["findings"]["items"][0].update(text="Other words."))
        self.assert_conflict(
            "--package", "slugs", "--gate", "code", says=["codex.ask.json", "another result of seat codex"]
        )

    def test_another_project(self):
        says = [f"{STEM}-runde.json", "project: recorded 'Demo', now 'Other'"]
        self.assert_conflict("--package", "slugs", "--gate", "code", project="Other", says=says)

    def test_another_package(self):
        self.assert_conflict("--package", "x", "--gate", "code", says="package: recorded 'slugs', now 'x'")
        self.assert_conflict("--gate", "code", says="package: recorded 'slugs', now None")

    def test_another_gate(self):
        self.assert_conflict("--package", "slugs", "--gate", "plan", says="gate: recorded 'code', now 'plan'")

    def test_another_role(self):
        self.seat(1, role="voting")
        says = "reviewers.vibe.role: recorded 'advisory', now 'voting'"
        self.assert_conflict("--package", "slugs", "--gate", "code", says=says)

    def test_another_spelling_of_the_project(self):
        def apply(text):
            return text.replace(PANEL, PANEL[:-1] + "2").replace(CODEX, CODEX[:-1] + "e").replace(VIBE, VIBE[:-1] + "c")

        for path in (self.panel / "codex.ask.json", self.panel / "vibe.ask.json", self.log):
            path.write_text(apply(path.read_text(encoding="utf-8")), encoding="utf-8")
        self.assert_conflict(project="demo", says="project demo: project names resolve to the same ledger")
        code, out = self.imp(project="Demo")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.rows(kind="experiment")), 2)

    def test_a_panel_booked_elsewhere_whose_evidence_is_gone(self):
        shutil.rmtree(self.home / "panel" / STEM)
        (self.home / "rounds" / f"{STEM}-runde.json").unlink()
        self.assert_conflict(project="Other", says=f"assignment conflict: {PANEL} is booked in the ledger Demo")


NO_LINK_RIGHT = 1314  # Windows: the user may not create symbolic links; Python has no PermissionError for it


class T10Links(PanelBase):
    def folder_link(self, link: Path, target: Path):
        if sys.platform == "win32":  # a junction needs no right of its own
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)

    def test_the_folder_of_the_results(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "codex.ask.json").write_text("mine", encoding="utf-8")
        self.folder_link(self.home / "panel" / STEM, outside)
        self.assert_untouched(*self.argv(), code=1, says=[str(self.home / "panel" / STEM), "is a link"])
        self.assertEqual(files(outside), {"codex.ask.json": b"mine"})

    def test_the_round_file(self):
        outside = self.root / "outside.json"
        outside.write_text("mine", encoding="utf-8")
        link = self.home / "rounds" / f"{STEM}-runde.json"
        try:
            link.symlink_to(outside)
        except OSError as exc:
            if not isinstance(exc, PermissionError) and getattr(exc, "winerror", None) != NO_LINK_RIGHT:
                raise
            self.skipTest(f"no right to create a symbolic link: {exc}")
        self.assert_untouched(*self.argv(), code=1, says=[str(link), "is a link"])
        self.assertEqual(outside.read_text(encoding="utf-8"), "mine")

    def test_a_home_behind_a_link_is_fine(self):
        self.folder_link(self.root / "way", self.home)
        code, out = self.imp("--home", self.root / "way")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.rows()), 6)

    def test_a_panel_folder_behind_a_link_into_the_home(self):
        self.folder_link(self.root / "way", self.home / "panel")
        self.assert_untouched(*self.argv(panel=self.root / "way"), code=1, says="--panel")


class ProcedureSince(PanelBase):
    def test_the_missing_versions_are_named_as_expected(self):
        """A home that checks the procedure (``procedure_since``) reports the panel; the message names the way out."""
        path = self.home / "house-rounds.json"
        settings = json.loads(path.read_text(encoding="utf-8")) | {"procedure_since": "2026-01-01T00:00:00Z"}
        path.write_text(json.dumps(settings), encoding="utf-8")
        code, out = self.imp()
        self.assertEqual(code, 3, out)
        self.assertIn("lacks quorum_version, runner_version", out)
        self.assertIn("(not for a round of import-panel, which never has the versions)", out)
        self.assertEqual(len(self.rows()), 6)


class NotImported(PanelBase):
    def test_the_audit_names_the_import_of_a_forgotten_panel(self):
        """A panel that ran yesterday or before and was never imported (rule R1)."""
        for run_id in (CODEX, VIBE):
            self.edit_log(run_id, lambda d: d["run"]["started_at"].update(value="2026-01-04T09:15:00.000Z"))
        code, out = self.call("house-audit")
        self.assertEqual(code, 1, out)
        found = [x for x in out.splitlines() if x.startswith("audit: R1 ")]
        self.assertEqual(len(found), 2, out)
        for line in found:
            self.assertIn(f"run of panel {PANEL} is in no ledger; import its round (import-panel, or ", line)
        self.assertEqual(self.imp()[0], 0)
        self.assertNotIn("audit: R1 ", self.call("house-audit")[1])


class T11AtTheSameTime(PanelBase):
    CODE = (
        "import pathlib, sys, time\n"
        "from modelledger.__main__ import main\n"
        "here, name = pathlib.Path(sys.argv[1]), sys.argv[2]\n"
        "(here / ('ready-' + name)).touch()\n"
        "end = time.monotonic() + 60\n"
        "while not (here / 'go').exists() and time.monotonic() < end:\n"
        "    time.sleep(0.005)\n"
        "if not (here / 'go').exists():\n"
        "    sys.exit('the other import was not ready in time')\n"
        "sys.exit(main(sys.argv[3:]))\n"
    )

    def both(self, *projects) -> list:
        gate = self.root / "gate"
        gate.mkdir()
        env = os.environ | {"PYTHONPATH": str(Path(modelledger.__file__).resolve().parent.parent)}
        started = []
        for n, project in enumerate(projects):
            argv = [sys.executable, "-B", "-c", self.CODE, gate, str(n), *self.argv(project=project)]
            started.append(
                subprocess.Popen(
                    [str(a) for a in argv], env=env, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
                )
            )
        while len(list(gate.iterdir())) < len(projects) and all(p.poll() is None for p in started):
            pass
        (gate / "go").touch()
        return [(p.communicate(timeout=120)[0].decode("utf-8"), p.returncode) for p in started]

    def test_one_project_has_every_row_once(self):
        done = self.both("Demo", "Demo")
        self.assertEqual([code for _, code in done], [0, 0], done)
        self.assertEqual([hr.key_of(r)[1] for r in self.rows()], KEYS)
        self.assertEqual(self.evidence(), [STEM, f"{STEM}-runde.json"])

    def test_of_two_projects_one_books(self):
        done = self.both("Demo", "Other")
        self.assertEqual(sorted(code for _, code in done), [0, 4], done)
        (booked,) = [name for name, (_, code) in zip(("Demo", "Other"), done, strict=True) if code == 0]
        self.assertEqual([p.stem for p in (self.home / hr.LEDGER_DIR).iterdir() if p.suffix == ".jsonl"], [booked])
        self.assertEqual([hr.key_of(r)[1] for r in self.rows(booked)], KEYS)
        self.assertEqual(self.evidence(), [STEM, f"{STEM}-runde.json"])


class T12RefusedSeat(PanelBase):
    def approve(self, seat, run_id):
        """The seat as one that approved without a finding."""

        def change(data):
            data.update(verdict="APPROVED", state="approved", exit_code=0)
            data["findings"]["items"] = []

        self.edit(self.panel / f"{seat}.ask.json", change)
        none = {"MUST": 0, "SHOULD": 0, "MAY": 0}
        self.edit_log(run_id, lambda d: d.update(state="approved", findings=none))

    def test_a_refused_voting_seat_leaves_the_round_without_a_verdict(self):
        self.seat(1, role="voting")
        self.approve("codex", CODEX)
        self.refuse("vibe", VIBE)
        code, out = self.imp()
        self.assertEqual(code, 0, out)
        attempt, runs = self.rows(kind="experiment")[0], self.rows(kind="run")
        self.assertEqual((attempt["attempt_kind"], attempt["round_verdict"]), ("attempt", None))
        self.assertEqual(attempt["planned_runs"], 2)
        self.assertEqual([r["run_id"] for r in runs], [CODEX])
        data = json.loads((self.home / "rounds" / f"{STEM}-runde.json").read_text(encoding="utf-8"))
        self.assertEqual(
            data["reviewers"][1],
            {
                "id": "vibe",
                "tool": "vibe",
                "role": "voting",
                "verdict": None,
                "run_id": None,
                "exit_code": 2,
                "state": "usage_error",
                "model": None,
            },
        )
        self.assertNotIn("None", self.call("house-report", "--project", "Demo")[1])

    def test_only_an_advisory_seat_started(self):
        self.refuse("codex", CODEX)
        code, out = self.imp()
        self.assertEqual(code, 0, out)
        self.assertIn(f"{STEM}: booked as void attempt, project Demo", out)
        self.assertEqual(self.rows(kind="experiment")[0]["attempt_kind"], "void_attempt")

    def test_the_only_seat_refused_right_after_init(self):
        self.edit(self.lineup, lambda d: d["seats"].pop())
        for file in [p for p in self.panel.iterdir() if p.name.startswith("vibe.")]:
            file.unlink()
        self.refuse("codex", CODEX)
        self.log.unlink()
        says = ["no review took place", REFUSED, "correct the cause", "with a new --out"]
        self.assert_untouched(*self.argv(), code=5, says=says)

    def test_a_refused_voting_seat_the_lineup_does_not_name(self):
        self.seat(1, role="voting")
        self.edit(self.lineup, lambda d: d["seats"].pop())
        self.refuse("vibe", VIBE)
        self.assert_untouched(*self.argv(), code=4, says="a seat that the lineup file")


if __name__ == "__main__":
    unittest.main()
