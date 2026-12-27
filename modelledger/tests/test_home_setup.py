"""Tests for the place of the house home and for ``init`` (package N, N1 and N2): T1 and T2; T14 runs the commands of
the README. The evidence and the user folder of their own are those of ``test_panel_import``."""

import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import modelledger
from modelledger import house_round as hr
from modelledger.tests.test_panel_import import EXAMPLE, STEM, PanelBase, home_files

REPO = Path(modelledger.__file__).resolve().parent.parent
PANEL_COMMAND = 'modelquorum panel --request ../lineup.json --root . --out ../review-1 --log "{}" --round 1'


class WayBase(PanelBase):
    """A project folder with the files of the example next to it, in which commands run as they are printed."""

    def setUp(self):
        super().setUp()
        shutil.rmtree(self.home)
        self.project = self.root / "my project"
        self.project.mkdir()

    def shell(self, line: str) -> subprocess.CompletedProcess:
        """A printed command, word for word, in the shell of the system."""
        env = os.environ | {
            "PYTHONPATH": str(REPO),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
        }
        return subprocess.run(
            line, shell=True, cwd=self.project, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120
        )

    def run_all(self, lines):
        for line in lines:
            done = self.shell(line)
            self.assertEqual((done.returncode, done.stderr), (0, ""), (line, done.stdout))
        return done


class T1Place(WayBase):
    def test_home_goes_first(self):
        os.environ[hr.HOME_ENV] = str(self.root / "variable")
        self.assertEqual(hr.home_of(str(self.root / "option")), self.root / "option")

    def test_then_the_variable(self):
        os.environ[hr.HOME_ENV] = str(self.root / "variable")
        self.assertEqual(hr.home_of(None), self.root / "variable")

    def test_then_the_user_folder(self):
        self.assertEqual(hr.home_of(None), self.user / ".modelledger")  # an empty variable is none
        del os.environ[hr.HOME_ENV]
        self.assertEqual(hr.home_of(None), self.user / ".modelledger")

    def test_without_init_the_message_names_the_command(self):
        code, out = self.call("house-report", "--project", "Demo")
        self.assertEqual(code, 1)
        self.assertIn(f"{self.home}: no house-rounds.json in this folder", out)
        self.assertTrue(out.endswith("set it up with: python -m modelledger init\n"), out)

    def test_with_home_the_command_names_the_place(self):
        place = self.root / "a place"
        code, out = self.call("house-report", "--project", "Demo", "--home", place)
        self.assertEqual(code, 1)
        self.assertTrue(out.endswith(f'set it up with: python -m modelledger init --home "{place}"\n'), out)

    def test_the_printed_commands_lead_to_the_report(self):
        self.lead_to_the_report("python -m modelledger init", self.home)

    def test_the_printed_commands_lead_to_the_report_with_home_and_a_space(self):
        self.lead_to_the_report('python -m modelledger init --home "../ledger home"', self.root / "ledger home")

    def lead_to_the_report(self, init: str, home: Path):
        lines = self.run_all([init]).stdout.splitlines()
        self.assertEqual(lines[0], f"set up: {home}")
        self.assertEqual(lines[1], f"run log, the path for --log of modelquorum panel: {home / 'runs.jsonl'}")
        self.assertEqual(lines[-2], PANEL_COMMAND.format(home / "runs.jsonl"))
        self.assertIn("must lie outside the project folder", lines[2])
        self.assertIn("first write the lineup file", lines[3])
        shutil.copy(EXAMPLE / "runs.jsonl", home / "runs.jsonl")  # what modelquorum panel writes
        report = self.run_all([lines[-1]]).stdout.splitlines()[-1]
        self.assertTrue(report.startswith("python -m modelledger house-report --project my-app"), report)
        self.assertIn(f"({STEM}, panel ", self.run_all([report]).stdout)


class T2Init(WayBase):
    def test_the_settings(self):
        self.assertEqual(self.call("init")[0], 0)
        raw = (self.home / hr.SETTINGS_FILE).read_bytes()
        self.assertEqual(
            json.loads(raw.decode("utf-8")),
            {
                "panel_dir": str(self.home / "panel"),
                "runs_log": str(self.home / "runs.jsonl"),
                "rounds_dir": str(self.home / "rounds"),
                "defect_classes": None,
                "mirror_dir": None,
                "session_link": False,
            },
        )
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["house-rounds.json", "panel", "rounds"])

    def kept(self, raw: bytes, code: int, *says):
        self.home.mkdir()
        (self.home / hr.SETTINGS_FILE).write_bytes(raw)
        got, out = self.call("init")
        self.assertEqual(got, code, out)
        for word in says:
            self.assertIn(word, out)
        self.assertEqual(home_files(self.home), {hr.SETTINGS_FILE: raw})

    def own(self, **changes) -> bytes:
        place = self.root / "mine"
        data = {"panel_dir": str(place / "p"), "runs_log": str(place / "log.jsonl"), "rounds_dir": str(place / "r")}
        return json.dumps({k: v for k, v in (data | changes).items() if v is not False}).encode("utf-8")

    def test_valid_settings_stay(self):
        self.kept(self.own(), 0, f"already set up: {self.home}", f"panel: {self.root / 'mine' / 'log.jsonl'}")

    def test_invalid_settings_stay(self):
        self.kept(b"{", 1, "house-rounds.json: cannot read the settings")

    def test_settings_without_rounds_dir_stay(self):
        entry = f'add the entry "rounds_dir": {json.dumps(str(self.home / "rounds"))}'
        self.kept(self.own(rounds_dir=False), 1, "rounds_dir: not set", entry)

    def test_an_unreadable_catalog_is_exit_2(self):
        self.kept(self.own(defect_classes=str(self.root / "none.json")), 2, "defect_classes")

    def test_import_panel_without_rounds_dir_writes_nothing(self):
        self.setup_home()
        self.edit(self.home / hr.SETTINGS_FILE, lambda d: d.pop("rounds_dir"))
        self.assert_untouched(*self.argv(), code=1, says=["rounds_dir: not set", 'add the entry "rounds_dir": '])
        self.assertFalse((self.home / hr.LOCK_FILE).exists())

    def test_a_second_call_completes_a_stopped_one(self):
        with mock.patch.object(hr.os, "replace", side_effect=OSError("disk full")):
            self.assertEqual(self.call("init"), (1, "error: disk full\n"))
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["panel", "rounds"])
        (self.home / "rounds").rmdir()  # stopped even earlier
        code, out = self.call("init")
        self.assertEqual((code, out.splitlines()[0]), (0, f"set up: {self.home}"))
        self.assertTrue((self.home / "rounds").is_dir())
        self.assertEqual(self.call("init")[1].splitlines()[0], f"already set up: {self.home}")

    def test_the_place_is_a_file(self):
        self.home.write_bytes(b"mine")
        code, out = self.call("init")
        self.assertEqual(code, 1)
        self.assertIn(f"{self.home}: is a file; the house home must be a folder", out)
        self.assertEqual(self.home.read_bytes(), b"mine")

    def test_a_relative_place_becomes_a_full_path(self):
        done = self.shell("python -m modelledger init --home ../ledger-home")
        self.assertEqual(done.stdout.splitlines()[0], f"set up: {self.root / 'ledger-home'}")
        self.assertEqual(hr.load_home(self.root / "ledger-home")["panel_dir"], self.root / "ledger-home" / "panel")


README = REPO / "README.md"


@unittest.skipUnless(README.is_file(), "the README is not part of an installed package")
class T14Readme(WayBase):
    def block(self, name: str) -> str:
        found = re.findall(rf"<!-- {name} -->\n```\w+\n(.*?)```\n<!-- /{name} -->", README.read_text("utf-8"), re.S)
        self.assertEqual(len(found), 1, name)
        return found[0]

    def commands(self) -> list:
        """The commands of ModelLedger of the README; that of ModelQuorum stands where it belongs."""
        init, panel, *rest = self.block("first-use").splitlines()
        self.assertEqual(panel, PANEL_COMMAND.format("$HOME/.modelledger/runs.jsonl"))
        self.assertEqual(len(rest), 2)
        return [init, *rest]

    def test_the_commands_with_the_example_result(self):
        init, *rest = self.commands()
        self.run_all([init])
        shutil.copy(EXAMPLE / "runs.jsonl", self.home / "runs.jsonl")  # in place of modelquorum panel
        self.assertIn(f"({STEM}, panel ", self.run_all(rest).stdout)
        self.assertEqual(len(self.rows("my-app")), 6)

    def test_the_assessment_with_the_example_result(self):
        """The example file and the commands of the README, word for word: exactly the finding it names is assessed."""
        text = self.block("assessments-example")
        (entry,) = json.loads(text)
        init, *rest = self.commands()
        self.run_all([init])
        shutil.copy(EXAMPLE / "runs.jsonl", self.home / "runs.jsonl")  # in place of modelquorum panel
        before, booked = self.run_all(rest).stdout.splitlines(), self.rows("my-app")
        self.assertEqual(sum(": assessment pending [" in line for line in before), 3)
        (self.root / "assessments.json").write_text(text, encoding="utf-8")
        assess, report = self.block("assess").splitlines()
        self.assertEqual(self.run_all([assess]).stdout, "assessments: 1 written, 0 unchanged\n")
        after = self.run_all([report]).stdout.splitlines()
        (line,) = (line for line in before if line.startswith(f"    - {entry['finding_id']} MUST "))
        findings = [row for row in before if ": assessment pending [" in row]
        findings[findings.index(line)] = line.replace(": assessment pending [", ": confirmed [")
        self.assertEqual([row for row in after if row.startswith("    - ")], findings)
        *old, new = self.rows("my-app")
        self.assertEqual(old, booked)  # the row of the import stays
        said = {k: new[k] for k in ("finding_id", "defect_id", "assessment", "duplicate_of")}
        self.assertEqual(said | {"decided_by": new["assessed_by"], "reason": new["assessment_reason"]}, entry)

    def test_the_lineup_of_the_readme_with_a_result_that_fits_it(self):
        text = self.block("lineup-example")
        lineup = json.loads(text)
        # what ModelQuorum 0.4.2 accepts: exactly these fields, and for this seat no optional one
        self.assertEqual(lineup.keys(), {"type", "question", "paths", "mode", "seats"})
        self.assertEqual((lineup["type"], lineup["mode"]), ("review", "parallel"))
        self.assertTrue(isinstance(lineup["question"], str) and lineup["question"])
        self.assertEqual([type(path) for path in lineup["paths"]], [str])
        self.lineup.write_text(text, encoding="utf-8")
        (seat,) = lineup["seats"]
        self.assertEqual(seat, {"id": "reviewer-1", "tool": "codex", "role": "voting"})
        shutil.rmtree(self.panel)
        self.panel.mkdir()
        request = {k: lineup[k] for k in ("type", "question", "paths")} | {"tool": seat["tool"]}
        (self.panel / f"{seat['id']}.request.json").write_text(json.dumps(request), encoding="utf-8")
        result = json.loads((EXAMPLE / "review-1" / "codex.ask.json").read_text(encoding="utf-8"))
        line = json.loads((EXAMPLE / "runs.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((line["tool"], seat["tool"]), ("codex", "codex"))
        nobody = dict.fromkeys(("tool", "session_id", "source"))  # started in a terminal, without --origin
        for data in (result, line):  # the lineup names neither a model nor a thinking level
            for key in ("model_requested", "thinking_requested"):
                data["run"][key] = {"state": "not_requested", "value": None}
            data["origin"].update(nobody, state="unknown")
        del result["thinking_requested"]
        line["panel"]["seat"] = seat["id"]
        (self.panel / f"{seat['id']}.ask.json").write_text(json.dumps(result), encoding="utf-8")
        init, *rest = self.commands()
        self.run_all([init])
        (self.home / "runs.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
        self.assertIn(f"  - seat {seat['id']} (voting): REVISE", self.run_all(rest).stdout)
        origins = [row["origin"] for row in self.rows("my-app") if "origin" in row]
        self.assertEqual(origins, [{"state": "unknown"}] * 2)  # the attempt and its run


if __name__ == "__main__":
    unittest.main()
