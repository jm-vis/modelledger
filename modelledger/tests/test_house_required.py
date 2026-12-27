"""Tests for the required fields of a house round (package K): area, effort, recipe and defect class, the follow-up
``house-refresh`` and the evaluations over the last row of a run.

The rounds are copies of the stored house rounds 14 (three findings: Codex MUST, Vibe MAY twice) and 15 (none) under
the project ``Demo``. The limits and versions of ``procedure`` stand in the round file as the house runner writes them.
No model, no network.
"""

import hashlib
import json
import subprocess
import unittest
from unittest import mock

from modelledger import contracts, ledger, matching
from modelledger import house_round as hr
from modelledger.tests.fixtures import example
from modelledger.tests.test_house_round import R15, log_line
from modelledger.tests.test_house_settle import BEFORE_2, NO_COPY, SettleBase
from modelledger.tests.test_matching import asg, fnd, ref

LIMITS = {
    "codex": {"max_turns": "not_applicable", "timeout_ms": 600000},
    "vibe": {"max_turns": 80, "timeout_ms": 900000},
}
PROCEDURE = {"quorum_version": "0.4.0+abc", "runner_version": "aaaaaaaaaaaa", "seats": LIMITS}
RUBRIC = "sha256:65797bab661f587913c1a5618d4644ce98044fb39d633eafb9192b09b5e1517b"
ONE, TWO = "pk-code-r1-w1", "pk-code-r2-w1"


class RequiredBase(SettleBase):
    def setUp(self):
        super().setUp()
        self.configure(rounds_dir=str(self.rounds))

    def procedure(self, stem, **changes):
        self.edit_json(self.rounds / f"{stem}-runde.json", lambda d: d.update(procedure=PROCEDURE | changes))

    def changes(self, stem, *paths):
        entries = [{"kind": "modified", "path": p, "state": "applied", "sha256": "a" * 64} for p in paths]
        self.edit_json(self.rounds / f"{stem}-runde.json", lambda d: d["review_state"].update(changes=entries))

    def seat(self, stem, seat):
        data = json.loads((self.rounds / f"{stem}-runde.json").read_text(encoding="utf-8"))
        return next(r["run_id"] for r in data["reviewers"] if r["id"] == seat)

    def edit_log(self, run_id, change):
        log, lines = self.ev / "runs.jsonl", []
        for line in log.read_text(encoding="utf-8").splitlines():
            data = json.loads(line)
            if data["run_id"] == run_id:
                change(data)
            lines.append(json.dumps(data, ensure_ascii=False))
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def as_tool(self, stem, seat, tool, version):
        """The seat as a run of another guest tool, in the round file and in its log line."""

        def change(d):
            next(r for r in d["reviewers"] if r["id"] == seat).update(tool=tool)

        self.edit_json(self.rounds / f"{stem}-runde.json", change)
        self.edit_log(self.seat(stem, seat), lambda d: d.update(tool=tool, version=version))

    def runs(self, seat="codex", project="Demo"):
        return [r for r in self.rows(project, "run") if r["seat"] == seat]

    def home_call(self, *argv):
        return self.call([*map(str, argv), "--home", str(self.home)])

    def import_cli(self, stem):
        return self.home_call("import-round", "--file", self.rounds / f"{stem}-runde.json")

    def assess_cli(self, *assignments):
        path = self.root / "assess.json"
        path.write_text(json.dumps(assignments), encoding="utf-8")
        return self.home_call("house-assess", "--project", "Demo", "--assignments", path)

    def to_1_1(self, project="Demo"):
        """The ledger as the program wrote it before package K: rows of schema 1.1 without the required fields."""
        rows = self.rows(project)
        self.ledger_file(project).unlink()
        for row in rows:
            old = {k: v for k, v in row.items() if k not in (*hr.ENVELOPE, "recipe", "refreshed_at")}
            old["status"] = {k: v for k, v in row["status"].items() if k in old}
            old["schema_version"] = "1.1"
            if row["record_type"] == "run":
                for key in ("area", "reviewer_effort", "recipe_version"):
                    old[key], old["status"][key] = None, "not_observed"
            ledger.append(self.ledger_file(project), old)

    def refresh(self, *argv):
        return self.home_call("house-refresh", *argv)


class L1Contract(unittest.TestCase):
    def row(self, version="1.2", state="not_supported", value=None):
        run = contracts.new_record("run", house=True, run_id="r", origin={"state": "unknown"}, reviewer_effort=value)
        run["status"]["reviewer_effort"] = state
        if version == "1.1":
            for key in ("recipe", "refreshed_at"):
                del run[key], run["status"][key]
        return run | {"schema_version": version, "written_at": "t", "prev_hash": "0" * 64, "line_hash": "a" * 64}

    def errors(self, *args):
        return contracts.validate_record(self.row(*args), "house_round")

    def test_the_new_states_stand_with_null_in_schema_1_2_only(self):
        for state in ("not_supported", "not_connected"):
            with self.subTest(state=state):
                self.assertEqual(self.errors("1.2", state), [])
                self.assertEqual(self.errors("1.2", state, "high"), [f"reviewer_effort: status {state} requires null"])
                refused = f"status.reviewer_effort: {state} only in schema_version 1.2"
                self.assertIn(refused, self.errors("1.1", state))
                old = example("run")
                old["reviewer_effort"], old["status"]["reviewer_effort"] = None, state
                self.assertIn(refused, contracts.validate_record(old))
        self.assertEqual(self.errors("1.1", "not_observed"), [])

    def test_the_new_fields_belong_to_schema_1_2(self):
        row = self.row()
        for key in ("recipe", "refreshed_at"):
            with self.subTest(key=key):
                short = {k: v for k, v in row.items() if k != key}
                short["status"] = {k: v for k, v in row["status"].items() if k != key}
                self.assertEqual(contracts.validate_record(short, "house_round"), [f"{key}: required field missing"])
                self.assertIn(
                    f"{key}: unknown field for run",
                    contracts.validate_record(row | {"schema_version": "1.1"}, "house_round"),
                )

    def test_a_recipe_has_exactly_its_parts(self):
        row = self.row()
        del row["status"]["recipe"]
        good = dict.fromkeys(contracts.RECIPE_FIELDS)
        self.assertEqual(contracts.validate_record(row | {"recipe": good}, "house_round"), [])
        for bad in ("x", {}, good | {"model": "m"}):
            errors = contracts.validate_record(row | {"recipe": bad}, "house_round")
            self.assertEqual(len(errors), 1, errors)
            self.assertTrue(errors[0].startswith("recipe: must have exactly"), errors)


class L1Settings(RequiredBase):
    def test_every_new_setting_is_checked(self):
        good = {
            "areas": {"Demo": [["pkg", "Core"]]},
            "checked_versions": {"vibe": ["3.1.5"]},
            "rounds_dir": str(self.rounds),
        }
        self.configure(**good)
        cfg = hr.load_home(self.home)
        self.assertEqual(
            {k: cfg[k] for k in ("areas", "checked_versions")}, {k: good[k] for k in good if k != "rounds_dir"}
        )
        self.assertEqual(cfg["rounds_dir"], self.rounds)
        for key, values in {
            "areas": ([], {"Demo": [["pkg"]]}, {"Demo": {"pkg": "Core"}}, {"a/b": []}),
            "checked_versions": ([], {"vibe": "3.1.5"}, {"vibe": [""]}),
            "rounds_dir": ("rounds", 1, None),
            "defect_classes": ("classes.json", 1),
        }.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    self.configure(**(good | {key: value}))
                    with self.assertRaisesRegex(hr.HouseRoundError, key):
                        hr.load_home(self.home)
            self.edit_json(self.home / hr.SETTINGS_FILE, lambda d, key=key: d.pop(key))

    def test_the_source_table_names_every_required_field_and_recipe_part(self):
        self.assertEqual(
            set(hr.SOURCE_FIELDS),
            {"area", "reviewer_effort", "defect_class", *contracts.RECIPE_FIELDS},
        )
        for name, entry in hr.SOURCE_FIELDS.items():  # every entry not_supported has the versions it was checked at
            unsupported = {t for t, state in entry.get("tools", {}).items() if state == "not_supported"}
            self.assertEqual(set(entry.get("checked", {})), unsupported, name)


class A3Import(RequiredBase):
    def test_codex_vibe_and_claude_fill_every_required_field(self):
        self.configure(areas={"Demo": [["pkg", "Core"]]})
        self.round(ONE, "1")
        self.round(TWO, "2", src=R15, later=True)
        self.as_tool(TWO, "vibe", "claude", "2.1.333")
        for stem in (ONE, TWO):
            self.procedure(stem)
            self.changes(stem, "pkg/a.py")
            self.book(stem)
        self.assertEqual(ledger.verify(self.ledger_file("Demo")), [])
        vibe, claude = self.runs("vibe")
        codex = self.runs("codex")[0]
        self.assertEqual((codex["reviewer_effort"], codex["area"]), ("medium", "Core"))
        self.assertEqual(
            codex["recipe"],
            {
                "rubric_id": RUBRIC,
                "tool": "codex",
                "tool_version": "0.167.0-alpha.3.2",
                "quorum_version": "0.4.0+abc",
                "runner_version": "aaaaaaaaaaaa",
                "max_turns": "not_applicable",
                "timeout_ms": 600000,
            },
        )
        text = json.dumps(codex["recipe"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        self.assertEqual(codex["recipe_version"], hashlib.sha256(text.encode("utf-8")).hexdigest()[:8])
        for run, tool, version in ((vibe, "vibe", "3.1.5"), (claude, "claude", "2.1.333")):
            self.assertEqual((run["reviewer_effort"], run["status"]["reviewer_effort"]), (None, "not_supported"))
            self.assertEqual(
                [run["recipe"][k] for k in ("tool", "tool_version", "max_turns", "timeout_ms")],
                [tool, version, 80, 900000],
            )
        for run in (codex, vibe, claude):
            self.assertEqual((run["schema_version"], run["refreshed_at"]), ("1.2", None))
            self.assertNotIn("recipe_version", run["status"])  # complete, not partial

    def test_an_effort_only_requested_is_never_booked(self):
        self.round(ONE, "1")

        def change(d):
            d["run"]["thinking_effective"] = {"state": "not_observed", "value": None}

        self.edit_log(self.seat(ONE, "codex"), change)
        self.assertEqual(
            log_line(self.ev / "runs.jsonl", self.seat(ONE, "codex"))["run"]["thinking_requested"]["value"], "medium"
        )
        self.book(ONE)
        run = self.runs()[0]
        self.assertEqual((run["reviewer_effort"], run["status"]["reviewer_effort"]), (None, "not_observed"))

    def test_the_log_wins_over_the_source_table(self):
        self.round(ONE, "1")

        def value(d):
            d["run"]["thinking_effective"] = {"state": "observed", "value": "low"}

        def unsupported(d):
            d["run"]["thinking_effective"] = {"state": "not_supported", "value": None}

        self.edit_log(self.seat(ONE, "vibe"), value)
        self.edit_log(self.seat(ONE, "codex"), unsupported)
        self.book(ONE)
        self.assertEqual(self.runs("vibe")[0]["reviewer_effort"], "low")
        self.assertEqual(self.runs()[0]["status"]["reviewer_effort"], "not_supported")

    def test_a_tool_without_an_entry_is_not_connected(self):
        self.round(ONE, "1")
        self.procedure(ONE)
        self.as_tool(ONE, "codex", "other", "1")
        self.book(ONE)
        run = self.runs()[0]
        self.assertEqual((run["reviewer_effort"], run["status"]["reviewer_effort"]), (None, "not_connected"))

    def test_a_round_file_without_procedure_gives_a_partial_recipe(self):
        self.round(ONE, "1")
        self.book(ONE)
        recipe = self.runs()[0]["recipe"]
        self.assertEqual(
            [recipe[k] for k in ("quorum_version", "runner_version", "max_turns", "timeout_ms")],
            [None, None, "not_applicable", None],
        )
        for seat in ("codex", "vibe"):
            self.assertEqual(self.runs(seat)[0]["status"]["recipe_version"], "partial")


class A9Area(RequiredBase):
    TABLE = [["pkg/sub", "Inner"], ["pkg", "Core"], ["tests", "Tests"]]

    def booked(self, *paths, table=None):
        """The area of a round with these changed paths, its state and the output of the import."""
        self.ledger_file("Demo").unlink(missing_ok=True)
        self.configure(areas={"Demo": self.TABLE if table is None else table})
        if not (self.rounds / f"{ONE}-runde.json").exists():
            self.round(ONE, "1", src=R15)
        self.changes(ONE, *paths)
        code, out = self.import_cli(ONE)
        self.assertEqual(code, 0, out)
        self.assertIn(f"{ONE}: booked", out.splitlines()[-1])  # the house runner shows the last line
        runs = self.rows("Demo", "run")
        self.assertEqual(len({r["area"] for r in runs}), 1)
        return runs[0]["area"], runs[0]["status"].get("area"), [x for x in out.splitlines() if "no area" in x]

    def test_one_area_several_none_and_no_path(self):
        self.assertEqual(self.booked("pkg/a.py", "pkg/b/c.py"), ("Core", None, []))
        self.assertEqual(self.booked("pkg/sub/a.py"), ("Inner", None, []))  # the first entry that matches
        self.assertEqual(self.booked("pkg/a.py", "tests/a.py"), ("multiple", None, []))
        self.assertEqual(self.booked(), (None, "not_observed", []))
        self.assertEqual(
            self.booked("pkg/a.py", "tests/a.py", "new/b.py", "c.py"),
            ("unassigned", None, ["note: no area for new/b.py", "note: no area for c.py"]),
        )

    def test_whole_folder_names_and_letter_case_count(self):
        self.assertEqual(self.booked("tests-extra/a.py")[0], "unassigned")
        self.assertEqual(self.booked("Tests/a.py")[0], "unassigned")
        self.assertEqual(self.booked("tests")[0], "Tests")

    def test_an_excluded_change_has_no_path_and_does_not_count(self):
        self.round(ONE, "1", src=R15)
        self.changes(ONE, "pkg/a.py")
        self.edit_json(
            self.rounds / f"{ONE}-runde.json",
            lambda d: d["review_state"]["changes"].append({"kind": "modified", "state": "excluded"}),
        )
        self.configure(areas={"Demo": self.TABLE})
        self.book(ONE)
        self.assertEqual(self.runs()[0]["area"], "Core")

    def test_the_table_of_another_project_is_not_used(self):
        self.round(ONE, "1", src=R15)
        self.changes(ONE, "pkg/a.py")
        self.configure(areas={"Other": self.TABLE})
        self.assertIn("note: no area for pkg/a.py", self.import_cli(ONE)[1])
        self.assertEqual(self.runs()[0]["area"], "unassigned")

    def test_import_rounds_and_settle_show_the_note_of_what_they_book(self):
        self.round(ONE, "1", src=R15)
        self.changes(ONE, "new/a.py")
        folder = self.root / "one"
        folder.mkdir()
        name = f"{ONE}-runde.json"
        (folder / name).write_bytes((self.rounds / name).read_bytes())
        note = "note: no area for new/a.py"
        self.assertNotIn(note, self.home_call("import-rounds", "--dir", folder)[1])  # counted, nothing booked
        self.assertIn(note, self.settle()[1])
        self.assertNotIn(note, self.settle()[1])
        self.ledger_file("Demo").unlink()
        self.assertIn(note, self.home_call("import-rounds", "--dir", folder, "--apply")[1])
        self.assertNotIn(note, self.home_call("import-rounds", "--dir", folder, "--apply")[1])

    def test_the_report_counts_the_findings_per_area_with_the_present_table(self):
        self.round(ONE, "1")
        self.book(ONE)
        self.configure(areas={"Demo": [["scripts/tests", "Tests"], ["scripts", "Scripts"]]})
        text = hr.report(self.home, "Demo")
        self.assertIn("\n## Findings by area\n\n- Scripts: findings 2 (confirmed 0)", text)
        self.assertIn("\n- Tests: findings 1 (confirmed 0)", text)
        self.configure(areas={"Demo": [["scripts", "All"]]})
        self.assertIn("\n- All: findings 3 (confirmed 0)", hr.report(self.home, "Demo", "P"))
        self.configure(areas={})
        self.assertIn("\n- unassigned: findings 3 (confirmed 0)", hr.report(self.home, "Demo"))

    def test_the_area_table_is_found_in_another_letter_case_of_the_project(self):
        self.round(ONE, "1")
        self.book(ONE)
        self.configure(areas={"Demo": [["scripts", "All"]]})
        if not self.ledger_file("demo").is_file():
            self.skipTest("the file system tells demo.jsonl from Demo.jsonl")
        self.assertEqual(hr.report(self.home, "demo"), hr.report(self.home, "Demo"))
        done = [self.home_call("house-areas", "--project", p, "--repo", self.repo) for p in ("demo", "Demo")]
        self.assertEqual(done[0], done[1])

    def test_house_areas_proposes_the_folders_without_an_area(self):
        self.round(ONE, "1")
        self.book(ONE)
        self.configure(areas={"Demo": [["tests", "Tests"]]})
        before = (self.home / hr.SETTINGS_FILE).read_bytes()
        argv = ("house-areas", "--project", "Demo", "--repo")
        code, out = self.home_call(*argv, self.repo)
        self.assertEqual(code, 0, out)
        self.assertIn("note: scripts/tests: findings 1\n", out)
        self.assertIn("note: scripts: findings 2\n", out)
        self.assertIn("note: pkg: findings 0\n", out)
        self.assertEqual(
            json.loads(out[out.index("{") :]),
            {
                "areas": {
                    "Demo": [
                        ["tests", "Tests"],
                        ["scripts/tests", "scripts/tests"],
                        ["pkg", "pkg"],
                        ["scripts", "scripts"],
                    ]
                }
            },
        )
        self.assertEqual((self.home / hr.SETTINGS_FILE).read_bytes(), before)
        self.assertEqual(self.home_call("house-areas", "--project", "New", "--repo", self.repo)[0], 0)  # no ledger yet
        bare = self.root / "bare.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        for folder in (self.root / "none", bare):
            code, out = self.home_call(*argv, folder)
            self.assertEqual((code, "is no git work tree" in out), (2, True), out)


class A10Recipe(RequiredBase):
    def test_a_new_version_is_a_new_recipe_and_the_report_names_the_changed_part(self):
        for n, (stem, changed) in enumerate(
            (
                (ONE, {}),
                (TWO, {"runner_version": "bbbbbbbbbbbb"}),
                ("pk-code-r3-w1", {"runner_version": "bbbbbbbbbbbb", "quorum_version": "0.5.0+def"}),
            ),
            1,
        ):
            self.round(stem, str(n), src=R15)
            self.procedure(stem, **changed)
            for seat in ("codex", "vibe"):  # one day per round; the rows are booked in the reverse order
                self.edit_log(
                    self.seat(stem, seat),
                    lambda d, n=n: d["run"]["started_at"].update(value=f"2026-12-0{n}T10:00:00.000Z"),
                )
        for stem in ("pk-code-r3-w1", TWO, ONE):
            self.book(stem)
        codex = {r["recipe_version"] for r in self.runs()}
        self.assertEqual(len(codex), 3)
        text = hr.report(self.home, "Demo")
        lines = [x for x in text.splitlines() if x.startswith("- recipe ")]
        version = {
            r["recipe"]["quorum_version"] + r["recipe"]["runner_version"]: r["recipe_version"] for r in self.runs()
        }
        self.assertEqual(
            [x for x in lines if ", codex" in x],
            [
                f"- recipe 1 ({version['0.4.0+abcaaaaaaaaaaaa']}, codex): runs 1, first of codex",
                f"- recipe 3 ({version['0.4.0+abcbbbbbbbbbbbb']}, codex): runs 1, runner_version aaaaaaaaaaaa -> "
                "bbbbbbbbbbbb",
                f"- recipe 5 ({version['0.5.0+defbbbbbbbbbbbb']}, codex): runs 1, quorum_version 0.4.0+abc -> 0.5.0+def",
            ],
        )
        self.assertIn(
            "seat codex (voting): APPROVED, guest pending 01a251b1-1862-7a62-a82e-4cc23909019f, recipe 3", text
        )

    def test_another_question_model_or_effort_is_the_same_recipe(self):
        for stem, n in ((ONE, "1"), (TWO, "2")):
            self.round(stem, n, src=R15)
            self.procedure(stem)
        (self.rounds / f"{TWO}-codex-request.json").write_text('{"question": "another one"}', encoding="utf-8")
        self.changes(TWO, "other/file.py")
        self.edit_json(self.rounds / f"{TWO}-runde.json", lambda d: d["reviewers"][0].update(model="other-model"))
        self.edit_log(self.seat(TWO, "codex"), lambda d: d["run"]["thinking_effective"].update(value="high"))
        self.book(ONE)
        self.book(TWO)
        one, two = self.runs()
        self.assertNotEqual(one["reviewer_effort"], two["reviewer_effort"])
        self.assertEqual(one["recipe_version"], two["recipe_version"])

    def test_the_report_names_runs_without_a_recipe_and_a_partial_one(self):
        self.round(ONE, "1", src=R15)
        self.book(ONE)
        self.assertIn(", codex, partial): runs 1, first of codex", hr.report(self.home, "Demo", "P"))
        self.to_1_1()
        self.assertIn("\n- without a recipe: runs 2\n", hr.report(self.home, "Demo", "P"))


class L5Catalog(RequiredBase):
    def setUp(self):
        super().setUp()
        self.found = self.round(ONE, "1")

    def give(self, seat, position, value):
        def change(d):
            d["findings"]["items"][position]["class"] = value

        self.edit_json(self.ev / "panel" / ONE / f"{seat}.ask.json", change)

    def classes(self):
        return [f["defect_class"] for f in hr._latest(self.rows("Demo")).values()]

    def test_the_import_books_a_class_of_the_catalog_only(self):
        self.catalog("DC-1")
        self.give("codex", 0, "DC-1")
        code, out = self.import_cli(ONE)
        self.assertEqual((code, out.count("note: class 5 not in catalog")), (0, 1), out)
        self.assertEqual(self.classes(), ["DC-1", None, None])
        self.assertEqual(self.rows("Demo", "finding")[1]["status"]["defect_class"], "not_observed")
        self.assertNotIn("defect_classes is not set", out)

    def test_a_reviewer_without_a_class_gives_no_note(self):
        self.catalog("DC-1", "5")
        self.assertNotIn("not in catalog", self.import_cli(ONE)[1])
        self.assertEqual(self.classes(), [None, "5", "5"])

    def test_without_the_setting_all_stays_as_it_was(self):
        code, out = self.import_cli(ONE)
        self.assertEqual((code, self.classes()), (0, [None, "5", "5"]))
        hint = "note: defect_classes is not set in house-rounds.json"
        self.assertTrue(out.startswith(hint), out)
        code, out = self.settle(*self.settled(*self.found))
        self.assertEqual((code, out.startswith(hint)), (0, True), out)
        self.assertIn("; open 0; ", hr.report(self.home, "Demo", "P"))
        self.assertEqual(self.classes(), [None, "5", "5"])  # the raw value stays through an assessment
        code, out = self.assess_cli(self.judge(self.found[0]) | {"defect_class": "DC-1"})
        self.assertEqual((code, "needs the setting defect_classes" in out), (2, True), out)

    def commands(self):
        given = self.root / "given.json"
        given.write_text(json.dumps([self.judge(self.found[0])]), encoding="utf-8")
        fix = self.root / "fix.json"
        fix.write_text(json.dumps(self.fix(self.found[0])), encoding="utf-8")
        demo = ("--project", "Demo")
        return [
            ("import-round", "--file", self.rounds / f"{ONE}-runde.json"),
            ("import-rounds", "--dir", self.rounds, "--apply"),
            ("house-assess", *demo, "--assignments", given),
            ("house-repair", *demo, "--repair", fix, "--repo", self.repo),
            self.argv(self.write())[:-3],
            ("house-check", *demo, "--package", "P", "--gate", "code"),
            ("house-report", *demo),
            ("house-refresh", "--apply"),
            ("house-areas", *demo, "--repo", self.repo),
            ("house-assign-areas", *demo, "--area", "Core", "--path", "new", "--apply"),
        ]

    def test_an_unreadable_catalog_stops_every_command(self):
        self.configure(projects=["Demo"])
        path = self.root / "classes.json"
        self.configure(defect_classes=str(path))
        for text in (None, "{", "[]", '{"classes": []}', '{"classes": [{"id": 1}]}'):
            if text is not None:
                path.write_text(text, encoding="utf-8")
            for argv in self.commands():
                argv = [*argv, "--close"] if argv[0] == "house-settle" else argv
                with self.subTest(text=text, command=argv[0]):
                    code, out = self.home_call(*argv)
                    self.assertEqual((code, "defect_classes" in out), (2, True), out)
                    self.assertFalse(self.ledger_file("Demo").exists())
        self.catalog("DC-1")  # the finished round is still there and booked by the next settle
        self.assertEqual(self.settle()[0], 3)
        self.assertEqual(len(self.rows("Demo", "finding")), 3)

    def test_every_command_hints_at_the_missing_setting(self):
        self.configure(projects=["Demo"])
        for argv in self.commands():
            argv = [*argv, "--close"] if argv[0] == "house-settle" else argv
            with self.subTest(command=argv[0]):
                self.assertIn("note: defect_classes is not set", self.home_call(*argv)[1])


class L5Writing(RequiredBase):
    def setUp(self):
        super().setUp()
        self.must, self.may, self.other = self.round(ONE, "1")
        self.catalog("DC-1", "DC-2")
        self.book(ONE)

    def latest(self, fid):
        return hr._latest(self.rows("Demo"))[fid]

    def test_assess_books_and_ends_with_exit_3_without_a_needed_class(self):
        code, out = self.assess_cli(self.judge(self.must), self.judge(self.may), self.judge(self.other, "rejected"))
        self.assertEqual(code, 3, out)
        self.assertIn(f"open: {self.must}: defect class missing\n", out)
        self.assertEqual(out.count("open: "), 1, out)  # neither the MAY nor the rejected finding needs one
        self.assertIn("assessments: 3 written, 0 unchanged", out)
        code, out = self.assess_cli(self.judge(self.may))  # only the findings of this file count
        self.assertEqual((code, out), (0, NO_COPY + "assessments: 0 written, 1 unchanged\n"))
        code, out = self.assess_cli(self.judge(self.must) | {"defect_class": "DC-1"})  # the class alone is a new row
        self.assertEqual((code, out), (0, NO_COPY + "assessments: 1 written, 0 unchanged\n"))
        self.assertEqual(self.latest(self.must)["defect_class"], "DC-1")
        self.assertEqual(self.assess_cli(self.judge(self.must) | {"defect_class": "DC-1"})[1][-13:], " 1 unchanged\n")

    def test_a_missing_key_keeps_the_class(self):
        self.assess_cli(self.judge(self.must) | {"defect_class": "DC-1"})
        self.assertEqual(self.assess_cli(self.judge(self.must, reason="looked again"))[0], 0)
        self.assertEqual(
            (self.latest(self.must)["defect_class"], self.latest(self.must)["assessment_reason"]),
            ("DC-1", "looked again"),
        )

    def test_a_raw_value_of_an_old_row_is_not_carried_on(self):
        self.ledger_file("Demo").unlink()
        self.edit_json(self.home / hr.SETTINGS_FILE, lambda d: d.pop("defect_classes"))
        self.book(ONE)
        self.assertEqual(self.latest(self.may)["defect_class"], "5")
        self.catalog("DC-1")
        self.assertEqual(self.assess_cli(self.judge(self.may))[0], 0)
        self.assertIsNone(self.latest(self.may)["defect_class"])
        self.assertEqual(ledger.verify(self.ledger_file("Demo")), [])

    def test_a_wrong_class_is_an_input_error_in_both_ways(self):
        twin = self.round(TWO, "2", later=True)[0]
        self.book(TWO)
        before = self.bytes()
        for entry, part in (
            (self.judge(self.must) | {"defect_class": "5"}, f"{self.must}: defect_class '5' is not in the catalog"),
            (self.judge(self.must) | {"defect_class": None}, "defect_class None is not in the catalog"),
            (self.judge(self.must) | {"defect_class": ["DC-1"]}, "defect_class <list> is not in the catalog"),
            (
                self.judge(twin, duplicate_of=self.must) | {"defect_class": "DC-1"},
                f"{twin}: a duplicate takes no defect_class, book it at the end of the duplicate chain",
            ),
        ):
            with self.subTest(part=part):
                for code, out in (self.assess_cli(entry), self.settle([entry])):
                    self.assertEqual((code, part in out), (2, True), out)
                    self.assertEqual(self.bytes(), before)

    def test_settle_needs_the_class_of_a_confirmed_must(self):
        assignments, repairs = self.settled(self.must, self.may, self.other)
        before = self.bytes()
        done = self.settle(assignments, repairs, BEFORE_2)
        self.assert_refused(3, "line:852: defect class missing", done, before)
        self.assertEqual(done[1].count("open: "), 1, done[1])
        self.assertIn(": fix missing, defect class missing", self.settle(assignments, repairs[1:])[1])
        assignments[0]["defect_class"] = "DC-2"
        code, out = self.settle(assignments, repairs, BEFORE_2)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.latest(self.must)["defect_class"], "DC-2")
        self.catalog("DC-1")  # a class that left the catalog counts no more
        self.assertEqual(self.settle()[0], 3)

    def test_a_confirmed_should_needs_a_class_too(self):
        self.ledger_file("Demo").unlink()
        self.edit_json(
            self.ev / "panel" / ONE / "codex.ask.json", lambda d: d["findings"]["items"][0].update(level="SHOULD")
        )
        self.book(ONE)
        self.assertEqual(self.assess_cli(self.judge(self.must))[0], 3)

    def test_a_duplicate_counts_with_the_class_of_its_original(self):
        twin = self.round(TWO, "2", later=True)[0]
        self.book(TWO)
        self.assertEqual(self.assess_cli(self.judge(self.may))[0], 0)
        code, out = self.assess_cli(self.judge(twin, duplicate_of=self.may))  # a MUST in the chain of a MAY
        self.assertEqual(code, 3, out)
        self.assertIn(f"open: {twin}: defect class of original {self.may} missing", out)
        self.assertEqual(self.assess_cli(self.judge(self.may))[0], 3)  # the MAY itself needs one now
        self.assertIn("; open 6; ", hr.report(self.home, "Demo", "P"))
        self.assertEqual(self.assess_cli(self.judge(self.may) | {"defect_class": "DC-1"})[0], 0)
        self.assertEqual(self.assess_cli(self.judge(twin, duplicate_of=self.may))[0], 0)
        self.assertIsNone(self.latest(twin)["defect_class"])
        self.assertIn("\n- DC-1: findings 2 (confirmed 2)\n", hr.report(self.home, "Demo", "P"))

    def test_only_the_original_of_a_chain_needs_the_class(self):
        twin = self.round(TWO, "2", later=True)
        self.book(TWO)
        self.assess_cli(self.judge(self.must) | {"defect_class": "DC-1"})
        code, out = self.assess_cli(*(self.judge(f, duplicate_of=self.must) for f in twin))
        self.assertEqual(code, 0, out)

    def test_the_report_shows_the_classes_by_frequency_and_per_area(self):
        self.configure(areas={"Demo": [["scripts/tests", "Tests"], ["scripts", "Scripts"]]})
        self.assess_cli(
            self.judge(self.must) | {"defect_class": "DC-2"},
            self.judge(self.may) | {"defect_class": "DC-2"},
            self.judge(self.other, "rejected") | {"defect_class": "DC-1"},
        )
        self.round(TWO, "2", package="Late", later=True)
        self.book(TWO)
        text = hr.report(self.home, "Demo")
        self.assertIn(
            "\n## Findings by defect class\n\n- DC-2: findings 2 (confirmed 2)\n- DC-1: findings 1 (confirmed 0)\n"
            "- without a class: findings 3 (confirmed 0)\n",
            text,
        )
        self.assertIn("\n- Scripts: findings 4 (confirmed 1); DC-1 1, DC-2 1, without a class 2\n", text)
        self.assertIn("\n- Tests: findings 2 (confirmed 1); DC-2 1, without a class 1\n", text)
        self.assertNotIn("without a class", hr.report(self.home, "Demo", "P"))

    def test_assess_and_score_of_a_project_refuse_the_key(self):
        entry = asg(1) | {"defect_class": "DC-1"}
        path = self.root / "a.json"
        path.write_text(json.dumps([entry]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "keys must be"):
            matching.load_assignments(path)
        self.assertEqual(matching.load_assignments(path, house=True), [entry])
        self.assertEqual(
            matching.validate_assignments([fnd(1)], ref("D1"), [entry]), ["r-f001: unknown key 'defect_class'"]
        )


class A6Known(RequiredBase):
    def test_a_row_of_schema_1_1_stays_known(self):
        self.round(ONE, "1")
        self.book(ONE)
        self.to_1_1()
        self.assertEqual({r["schema_version"] for r in self.rows("Demo")}, {"1.1"})
        self.catalog("DC-1")  # with a catalog and an area table every new field differs
        self.configure(areas={"Demo": [["scripts", "Scripts"]]})
        before = self.bytes()
        cfg = hr.load_home(self.home)

        def decision():
            return hr.classify(hr.gather(cfg, self.rounds / f"{ONE}-runde.json"), hr._directory(cfg))["state"]

        for field in hr.MUTABLE:  # each of them alone makes the old comparison a conflict
            if field not in ("guest_state", "refreshed_at"):
                with (
                    self.subTest(field=field),
                    mock.patch.object(hr, "MUTABLE", tuple(f for f in hr.MUTABLE if f != field)),
                ):
                    self.assertEqual(decision(), "conflict")
        self.assertEqual(decision(), "known")
        self.assertEqual(self.imp(ONE)["written"], 0)
        self.assertEqual(self.bytes(), before)

    def test_other_changed_evidence_stays_a_conflict(self):
        self.round(ONE, "1")
        self.book(ONE)
        self.to_1_1()
        self.edit_json(self.rounds / f"{ONE}-runde.json", lambda d: d["reviewers"][0].update(model="other"))
        self.assertEqual(self.imp(ONE)["state"], "conflict")


class A7Refresh(RequiredBase):
    def setUp(self):
        super().setUp()
        self.configure(areas={"Demo": [["pkg", "Core"]]})
        for stem, n in ((ONE, "1"), (TWO, "2")):
            self.round(stem, n, src=R15)
            self.changes(stem, "pkg/a.py")
            self.procedure(stem)
            self.book(stem)
        self.to_1_1()

    def test_it_counts_then_books_once(self):
        before = self.bytes()
        code, out = self.refresh()
        self.assertEqual((code, self.bytes()), (0, before), out)
        self.assertIn("Demo: runs 4, to refresh 4 (counted, nothing written)\n", out)
        code, out = self.refresh("--project", "Demo", "--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("Demo: runs 4, refreshed 4\n", out)
        self.assertTrue(self.bytes().startswith(before))  # an old row is never changed
        self.assertEqual(ledger.verify(self.ledger_file("Demo")), [])
        old, new = [r for r in self.rows("Demo", "run") if r["run_id"] == self.seat(ONE, "codex")]
        self.assertEqual((old["schema_version"], new["schema_version"]), ("1.1", "1.2"))
        self.assertEqual((new["area"], new["reviewer_effort"], new["recipe"]["timeout_ms"]), ("Core", "medium", 600000))
        self.assertIsNotNone(new["refreshed_at"])
        same = [k for k in old if k not in (*hr.ENVELOPE, *hr.MUTABLE, "status")]
        self.assertEqual([new[k] for k in same], [old[k] for k in same])
        after = self.bytes()
        code, out = self.refresh("--apply")
        self.assertEqual((code, self.bytes()), (0, after), out)
        self.assertIn("Demo: runs 4, refreshed 0\n", out)
        for stem in (ONE, TWO):
            self.assertEqual(self.imp(stem)["state"], "known")

    def test_a_pending_guest_is_looked_up_again_and_only_a_pending_one(self):
        guests = [r["session_ref"] for r in self.runs()]
        self.assertEqual([r["guest_state"] for r in self.runs()], ["pending", "pending"])
        self.refresh("--apply")
        self.link(**{guests[0]: 0})
        self.configure(rounds_dir=str(self.rounds), areas={"Demo": [["pkg", "Core"]]})
        lookups = self.root / "lookups.jsonl"
        lookups.unlink(missing_ok=True)
        self.assertIn("Demo: runs 4, refreshed 2\n", self.refresh("--apply")[1])  # both rounds carry this guest id
        self.assertEqual(
            [r["guest_state"] for r in hr._runs(self.rows("Demo")).values() if r["seat"] == "codex"], ["linked"] * 2
        )
        self.assertEqual(len(lookups.read_text(encoding="utf-8").splitlines()), 2)
        self.refresh("--apply")
        self.assertEqual(len(lookups.read_text(encoding="utf-8").splitlines()), 2)

    def test_a_missing_round_file_or_log_line_is_named_and_its_values_stay(self):
        (self.rounds / f"{ONE}-runde.json").unlink()
        gone = self.seat(TWO, "codex")
        log = self.ev / "runs.jsonl"
        lines = [x for x in log.read_text(encoding="utf-8").splitlines() if json.loads(x)["run_id"] != gone]
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        code, out = self.refresh("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn(f"note: Demo: {ONE}: no round file, values unchanged\n", out)
        self.assertIn(f"note: Demo: {TWO}: no line of run {gone} in the run log, values unchanged\n", out)
        self.assertIn("Demo: runs 4, refreshed 1\n", out)

    def test_a_round_file_of_another_panel_is_not_used(self):
        self.edit_json(self.rounds / f"{ONE}-runde.json", lambda d: d.update(panel_id="mqp-other"))
        code, out = self.refresh("--apply")
        self.assertIn(f"note: Demo: {ONE}: the round file is not that of the booked attempt, values unchanged\n", out)
        self.assertIn("Demo: runs 4, refreshed 2\n", out)

    def test_without_rounds_dir_it_is_exit_2(self):
        self.edit_json(self.home / hr.SETTINGS_FILE, lambda d: d.pop("rounds_dir"))
        code, out = self.refresh()
        self.assertEqual((code, "rounds_dir is not set" in out), (2, True), out)
        self.configure(rounds_dir=str(self.root / "none"))
        self.assertEqual(self.refresh()[0], 2)

    def test_only_the_named_project(self):
        self.round("pk-code-r3-w1", "3", src=R15, project="Other")
        self.book("pk-code-r3-w1")
        self.to_1_1("Other")
        self.refresh("--project", "Other", "--apply")
        self.assertEqual([len(self.rows(p, "run")) for p in ("Demo", "Other")], [4, 4])
        self.assertIn("Demo: runs 4, refreshed 4\n", self.refresh("--apply")[1])
        for name in ("None", "demo"):  # the exact name, also where the file system ignores the case
            self.assertEqual(self.refresh("--project", name)[0], 1)

    def test_an_unreadable_log_line_is_named_and_the_others_go_on(self):
        self.edit_log(self.seat(ONE, "codex"), lambda d: d.update(format_version=0))
        code, out = self.refresh("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn(f"note: Demo: {ONE}: line of run {self.seat(ONE, 'codex')} in the run log: ", out)
        self.assertIn("Demo: runs 4, refreshed 3\n", out)

    def stopped(self, tail=b""):
        before = self.bytes()

        def stop(row):
            with open(self.ledger_file("Demo"), "ab") as handle:
                handle.write(tail)
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            hr.refresh(self.home, "t", "Demo", apply=True, _after_append=stop)
        self.assertNotEqual(self.bytes(), before)
        code, out = self.refresh("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("Demo: runs 4, refreshed 3\n", out)
        self.assertEqual(ledger.verify(self.ledger_file("Demo")), [])
        new = [r["run_id"] for r in self.rows("Demo", "run") if r["schema_version"] == "1.2"]
        self.assertCountEqual(new, {r["run_id"] for r in self.rows("Demo", "run")})

    def test_stop_between_two_rows(self):
        self.stopped()

    def test_stop_inside_a_row(self):
        self.stopped(b'{"record_type":"run","area":"' + "ü".encode()[:1])


class A8Once(RequiredBase):
    def test_every_evaluation_counts_a_refreshed_run_once(self):
        found = self.round(ONE, "1")
        self.round(TWO, "2", package="Late", src=R15, later=True)
        for stem in (ONE, TWO):
            self.changes(stem, "pkg/a.py")
            self.book(stem)
        self.assertEqual(self.settle(*self.settled(*found), BEFORE_2)[0], 0)
        self.to_1_1()
        lines = [hr.report(self.home, "Demo", p).splitlines()[-1] for p in ("P", "Late")]
        trend = hr.report(self.home, "Demo").partition("## Trend by package")[2]
        for area in ("One", "Two"):  # two follow-up rows of every run
            self.configure(areas={"Demo": [["pkg", area]]})
            self.assertIn("Demo: runs 4, refreshed 4\n", self.refresh("--apply")[1])
        self.assertEqual(len(self.runs()), 6)
        self.assertEqual([hr.report(self.home, "Demo", p).splitlines()[-1] for p in ("P", "Late")], lines)
        text = hr.report(self.home, "Demo")
        self.assertEqual(text.partition("## Trend by package")[2], trend)
        self.assertEqual(text.count("  - seat "), 4)
        self.assertEqual(text.count(f"    - {found[0]} "), 1)
        self.assertIn("codex, partial): runs 2, first of codex\n", text)
        self.assertEqual(hr._runs(self.rows("Demo"))[self.seat(ONE, "codex")]["area"], "Two")
        self.assertLess(text.index("- package P: "), text.index("- package Late: "))
        self.assertEqual(self.settle()[0], 0)

    def test_the_age_of_a_duplicate_stays_the_start_of_its_run(self):
        old = self.round(ONE, "1")[0]
        new = self.round(TWO, "2", later=True)[0]
        self.book(ONE)
        self.book(TWO)
        self.to_1_1()
        self.refresh("--apply")
        self.assertEqual(self.assess_cli(self.judge(new, duplicate_of=old))[0], 0)
        self.assertEqual(self.assess_cli(self.judge(old, duplicate_of=new))[0], 1)


class L8PackageLine(RequiredBase):
    def line(self):
        return hr.report(self.home, "Demo", "P").splitlines()[-1]

    def test_runs_without_verdict_and_the_acceptance_rate(self):
        a, b, c = self.round(ONE, "1")
        self.round(TWO, "2", src=R15)  # its Vibe seat stopped at the turn limit
        self.book(ONE)
        self.book(TWO)
        self.assertIn("; aborted runs 1; runs without verdict 1 (aborted 1); findings 3; ", self.line())
        self.assertIn("; unclear 0; not assessed 3; acceptance rate not observed; ", self.line())
        self.assess_cli(self.judge(a), self.judge(b, "unclear"))
        self.assertIn("; unclear 1; not assessed 1; acceptance rate 100.00 % (1 of 1); ", self.line())
        self.assess_cli(self.judge(b, "rejected"), self.judge(c, "rejected"))
        self.assertIn("; unclear 0; not assessed 0; acceptance rate 33.33 % (1 of 3); ", self.line())

    def test_a_run_without_verdict_that_was_not_aborted(self):
        self.round(ONE, "1", src=R15)
        self.edit_log(self.seat(ONE, "vibe"), lambda d: d["abort_reason"].update(state="not_observed", value=None))
        self.book(ONE)
        self.assertIn("; aborted runs 0; runs without verdict 1 (aborted 0); ", self.line())


if __name__ == "__main__":
    unittest.main()
