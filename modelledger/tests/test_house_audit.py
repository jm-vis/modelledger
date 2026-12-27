"""Tests for ``house-audit``, the check at every booking (package K, rules R1 to R8) and the copy of the ledgers.

The rounds are copies of the stored house rounds 14 and 15, two days later, under the project ``Demo``. A connection of
the import is cut by patching the function that makes it; the check itself is never patched. No model, no network.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta
from unittest import mock

from modelledger import house_audit, house_mirror, ledger
from modelledger import house_round as hr
from modelledger.contracts import RECIPE_FIELDS, SOURCE_FIELDS
from modelledger.tests.test_house_required import ONE, PROCEDURE, TWO, RequiredBase
from modelledger.tests.test_house_round import R15
from modelledger.tests.test_house_settle import BEFORE_2


class AuditBase(RequiredBase):
    def setUp(self):
        super().setUp()
        self.mirror = self.root / "mirror"
        self.catalog("DC-1", "DC-2")
        self.configure(
            mirror_dir=str(self.mirror), audit_since="2026-12-09T00:00:00Z", procedure_since="2026-12-08T00:00:00+00:00"
        )

    def ready(self, stem=ONE, tag="1", **names):
        """A finished round with everything the runner writes, not yet booked."""
        found = self.round(stem, tag, later=True, **names)
        self.procedure(stem)
        return found

    def audit(self):
        return self.home_call("house-audit")

    def counted(self, out):
        return dict(Counter(x.split()[1] for x in out.splitlines() if x.startswith("audit: ")))

    def assert_rules(self, done, **rules):
        self.assertEqual((self.counted(done[1]), done[0]), (rules, 1 if rules else 0), done[1])

    def rebook(self, seat="codex", states=None, **changes):
        """A further row of the run with other values, as an import with a fault would write it."""
        row = list(r for r in self.rows("Demo", "run") if r["seat"] == seat)[-1]
        row = {k: v for k, v in row.items() if k not in hr.ENVELOPE} | changes
        row["status"] = {k: v for k, v in (row["status"] | (states or {})).items() if v is not None}
        ledger.append(self.ledger_file("Demo"), row)

    def without(self, name):
        """The patch that cuts the connection of one required field in the import."""
        recipe, rows = hr._recipe, hr.rows
        if name == "area":
            return mock.patch.object(hr, "_area", return_value=(None, []))
        if name == "reviewer_effort":
            return mock.patch.object(hr, "_effort", return_value=(None, "not_observed"))
        if name == "defect_class":

            def bare(att):
                out = rows(att)
                for row in (r for r in out if r["record_type"] == "finding"):
                    row["defect_class"], row["status"]["defect_class"] = None, "not_observed"
                return out

            return mock.patch.object(hr, "rows", bare)
        return mock.patch.object(hr, "_recipe", lambda *a: recipe(*a) | {name: None})


class A4Clean(AuditBase):
    def test_a_complete_home_has_no_finding(self):
        found = self.ready()
        assignments, repairs = self.settled(*found)
        assignments[0]["defect_class"] = "DC-1"
        self.assertEqual(self.settle(assignments, repairs)[0], 0)
        home = {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
        done = self.audit()
        self.assert_rules(done)
        self.assertEqual(done[1], "findings: R1 0, R2 0, R3 0, R4 0, R5 0, R6 0, R7 0, R8 0\n")
        self.assertEqual({p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}, home)

    def test_a_run_with_two_follow_up_rows_is_audited_once_by_its_last_row(self):
        self.ready()
        self.book(ONE)
        for effort in ("first", "last"):
            self.rebook(reviewer_effort=effort, states={"reviewer_effort": "measured"})
        done = self.audit()
        self.assert_rules(done, R2=1)
        self.assertIn("reviewer_effort is 'last'", done[1])
        self.assertNotIn("'first'", done[1])

    def test_it_writes_nothing_and_takes_no_lock(self):
        self.ready()
        self.book(ONE)
        for lock in [*self.home.rglob("*.lock")]:
            lock.unlink()
        self.assertEqual(self.audit()[0], 0)
        self.assertEqual([*self.home.rglob("*.lock")], [])

    def test_usage_and_read_errors_are_exit_2(self):
        self.ready()
        self.book(ONE)
        path = self.ledger_file("Demo")
        whole = path.read_bytes()
        path.write_bytes(whole + b"{\n")
        self.assertEqual(self.audit()[0], 2)
        path.write_bytes(whole)
        self.edit_json(self.home / hr.SETTINGS_FILE, lambda d: d.pop("rounds_dir"))
        self.assertEqual(self.audit()[0], 2)

    def test_the_new_settings_are_checked(self):
        for key, values in {
            "audit_since": ("2026-12-08T00:00:00", "yesterday", 1, None),
            "procedure_since": ("2026-12-08", 1),
            "audit_accepted": ({}, [["r"]], [["r", ""]], [[1, "x"]]),
            "mirror_dir": ("copy", 1, str(self.home)),
        }.items():
            good = json.loads((self.home / hr.SETTINGS_FILE).read_text(encoding="utf-8"))
            for value in values:
                with self.subTest(key=key, value=value):
                    self.configure(**{key: value})
                    with self.assertRaisesRegex(hr.HouseRoundError, f"{hr.SETTINGS_FILE}: {key}: "):
                        hr.load_home(self.home)
            self.configure(**good)


class A4Rules(AuditBase):
    def test_r1_a_run_of_a_panel_in_no_ledger(self):
        self.ready()
        self.assert_rules(self.audit(), R1=2)
        codex = self.seat(ONE, "codex")
        self.configure(audit_accepted=[[codex, "stopped before the round file"]])
        done = self.audit()
        self.assert_rules(done, R1=1)
        self.assertIn(f"accepted: R1 {codex}: stopped before the round file\n", done[1])
        self.edit_log(self.seat(ONE, "vibe"), lambda d: d.update(panel=None))
        self.assert_rules(self.audit())

    def test_r1_not_before_24_hours_and_not_before_audit_since(self):
        self.ready()
        for now, count in (("2026-12-10T15:00:00", 0), ("2026-12-12T00:00:00", 2)):
            done = hr.audit(self.home, datetime.fromisoformat(now).replace(tzinfo=UTC))
            self.assertEqual(self.counted("\n".join(done["lines"])), {"R1": count} if count else {})
        self.configure(audit_since="2026-12-10T00:00:00Z")
        self.assert_rules(self.audit())

    def test_r1_only_after_more_than_24_hours(self):
        start = datetime(2026, 12, 10, 12, tzinfo=UTC)
        cfg = {"audit_since": None, "audit_accepted": {}}
        log = {"r": {"panel": {"id": "p"}, "time": start.isoformat()}}
        for seconds, count in ((0, 0), (1, 1)):
            now = start + timedelta(hours=24, seconds=seconds)
            self.assertEqual(len(house_audit.unbooked(cfg, log, set(), now)), count)

    def test_r1_a_run_without_a_readable_time_is_never_left_out(self):
        self.ready()
        self.edit_log(self.seat(ONE, "codex"), lambda d: (d["run"].pop("started_at"), d.update(time="soon")))
        self.configure(audit_since="2026-12-12T00:00:00Z")
        self.assert_rules(self.audit(), R1=1)

    def test_r2_every_field_of_the_source_table(self):
        self.ready()
        self.book(ONE)
        self.assert_rules(self.audit())
        whole = self.bytes()
        for name in SOURCE_FIELDS.keys() - {"defect_class"}:
            seat = "vibe" if name == "max_turns" else "codex"
            with self.subTest(name=name):
                if name in RECIPE_FIELDS:
                    recipe = self.runs(seat)[-1]["recipe"] | {name: None}
                    self.rebook(seat, {"recipe_version": "partial"}, recipe=recipe, recipe_version=self.version(recipe))
                else:
                    self.rebook(seat, {name: "not_observed"}, **{name: None})
                done = self.audit()
                self.assert_rules(done, R2=1)
                self.assertIn(f"empty although the source has a value: {name};", done[1])
                self.assertIn("then house-refresh --apply", done[1])
            self.ledger_file("Demo").write_bytes(whole)

    @staticmethod
    def version(recipe):
        text = json.dumps(recipe, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]

    def test_r2_a_field_added_to_the_table_alone_is_noticed(self):
        self.ready()
        self.book(ONE)
        with mock.patch.dict(SOURCE_FIELDS, {"new_field": {"file": "log", "field": "state"}}):
            done = self.audit()
        self.assert_rules(done, R2=2, R3=2)  # empty, and without a state
        self.assertIn("empty although the source has a value: new_field;", done[1])

    def test_r2_another_value_version_or_state(self):
        self.ready()
        self.book(ONE)
        whole = self.bytes()
        for part, seat, states, changes in (
            ("area is 'Other', the source says 'Core'", "codex", {}, {"area": "Other"}),
            ("reviewer_effort is 'high', the source says 'medium'", "codex", {}, {"reviewer_effort": "high"}),
            ("recipe_version 'aaaaaaaa' does not fit the recipe", "codex", {}, {"recipe_version": "aaaaaaaa"}),
            ("the state partial of recipe_version", "codex", {"recipe_version": "partial"}, {}),
            ("the state not_observed, the source says not_supported", "vibe", {"reviewer_effort": "not_observed"}, {}),
        ):
            with self.subTest(part=part):
                self.rebook(seat, states, **changes)
                done = self.audit()
                self.assert_rules(done, R2=1)
                self.assertIn(part, done[1])
            self.ledger_file("Demo").write_bytes(whole)

    def test_r3_a_tool_without_a_connection(self):
        self.ready()
        self.as_tool(ONE, "codex", "other", "1")
        code, out = self.import_cli(ONE)
        self.assertEqual((code, self.counted(out)), (3, {"R3": 1}), out)
        self.assertIn("reviewer_effort is empty with the state not_connected", out)
        self.assert_rules(self.audit(), R3=1)

    def test_r3_procedure_from_its_time_on_and_only_the_accepted_run_is_excepted(self):
        for name, change in (
            ("missing", lambda p: p.clear()),
            ("seats", lambda p: p["seats"].clear()),
            ("null", lambda p: [s.update(timeout_ms=None) for s in p["seats"].values()]),
        ):
            with self.subTest(case=name):
                self.setUp()
                self.ready()
                procedure = json.loads(json.dumps(PROCEDURE))
                change(procedure)
                self.edit_json(self.rounds / f"{ONE}-runde.json", lambda d, p=procedure: d.update(procedure=p))
                code, out = self.import_cli(ONE)
                self.assertEqual((code, self.counted(out)), (3, {"R3": 2}), out)
                self.assertIn("timeout_ms; correct the house runner", out)
                self.configure(audit_accepted=[[self.seat(ONE, "vibe"), "old runner"]])
                done = self.audit()
                self.assert_rules(done, R3=1)
                self.assertIn(f"accepted: R3 Demo {self.seat(ONE, 'vibe')}: old runner\n", done[1])
                self.configure(procedure_since="2026-12-10T00:00:00Z")
                self.assert_rules(self.audit())

    def test_an_accepted_run_is_excepted_from_nothing_else(self):
        self.ready()
        self.book(ONE)
        self.configure(audit_accepted=[[self.seat(ONE, "codex"), "x"]], areas={})
        self.rebook(area=None, states={"area": "not_connected"})
        self.assert_rules(self.audit(), R2=2, R3=1)

    def test_r4_a_value_the_table_calls_not_supported(self):
        self.ready()
        self.edit_log(
            self.seat(ONE, "vibe"), lambda d: d["run"].update(thinking_effective={"state": "observed", "value": "low"})
        )
        code, out = self.import_cli(ONE)
        self.assertEqual((code, self.counted(out)), (3, {"R4": 1}), out)
        self.assertIn("correct the table SOURCE_FIELDS", out)
        self.assert_rules(self.audit(), R4=1)

    def test_r5_only_the_latest_run_with_a_version(self):
        self.round(TWO, "2", src=R15)  # two days older
        self.ready()
        self.procedure(TWO)
        self.edit_log(self.seat(TWO, "vibe"), lambda d: d.update(version="9.9"))
        self.book(TWO)
        self.book(ONE)
        self.assert_rules(self.audit())
        self.edit_log(self.seat(ONE, "vibe"), lambda d: d.update(version=None))
        self.refresh("--apply")
        done = self.audit()
        self.assert_rules(done, R5=1)
        self.assertIn(f"note: vibe: the latest run {self.seat(ONE, 'vibe')} names no version\n", done[1])
        self.assertIn("audit: R5 vibe 9.9: ", done[1])
        self.assertIn("enter the version in checked_versions", done[1])
        self.configure(checked_versions={"vibe": ["9.9"]})
        self.assert_rules(self.audit())

    def test_r6_a_confirmed_finding_without_its_class(self):
        must, may, _ = self.ready()
        twin = self.ready(TWO, "2")[0]
        self.edit_log(self.seat(ONE, "vibe"), lambda d: d["run"]["started_at"].update(value="2026-12-09T01:00:00.000Z"))
        self.book(ONE)
        self.book(TWO)
        self.assess_cli(self.judge(must), self.judge(may))
        done = self.audit()
        self.assert_rules(done, R6=1)
        self.assertIn(f"audit: R6 Demo {must}: defect class missing; book the class with house-assess\n", done[1])
        self.assess_cli(self.judge(twin, duplicate_of=may))  # the MAY is now the original of a MUST
        self.assert_rules(self.audit(), R6=3)
        self.assess_cli(*(self.judge(f) | {"defect_class": "DC-1"} for f in (must, may)))
        self.assert_rules(self.audit())
        self.catalog("DC-2")
        self.assert_rules(self.audit(), R6=3)
        self.edit_json(self.home / hr.SETTINGS_FILE, lambda d: d.pop("defect_classes"))
        self.assert_rules(self.audit())

    def test_r6_names_the_findings_in_the_order_of_the_ledger(self):
        row = {"assessment": "confirmed", "level": "MUST", "duplicate_of": None, "defect_class": None}
        latest = {f"f{n}": row for n in range(40)}
        self.assertEqual(list(hr._class_gaps(latest, {"DC-1"})), list(latest))

    def test_r7_a_changed_file_without_an_area(self):
        self.configure(areas={})
        self.ready()
        self.assertEqual(self.import_cli(ONE)[0], 0)  # R7 does not stop an import
        done = self.audit()
        self.assert_rules(done, R7=2)
        self.assertIn("the area is unassigned; correct the setting", done[1])

    def test_missing_evidence_is_named_and_is_no_finding(self):
        self.ready()
        self.book(ONE)
        codex = self.seat(ONE, "codex")
        (self.rounds / f"{ONE}-runde.json").unlink()
        done = self.audit()
        self.assert_rules(done)
        self.assertEqual(done[1].count("note: Demo: "), 1)
        self.edit_log(codex, lambda d: d.update(run_id="other", panel=None))
        self.assertIn("in the run log, the run is not checked\n", self.audit()[1])


class A5Booking(AuditBase):
    def cut(self, name):
        """Round 1 booked with the connection of ``name`` cut, and what the import printed."""
        self.setUp()
        self.ready()
        self.edit_json(
            self.ev / "panel" / ONE / "codex.ask.json", lambda d: d["findings"]["items"][0].update({"class": "DC-1"})
        )
        with self.without(name):
            return self.import_cli(ONE)

    def test_a_cut_connection_is_reported_and_stops_the_package(self):
        for name in SOURCE_FIELDS:
            with self.subTest(name=name):
                code, out = self.cut(name)
                self.assertEqual(code, 3, out)
                self.assertEqual(set(self.counted(out)), {"R2"}, out)
                self.assertIn(name, out)
                self.assertTrue(out.splitlines()[-1].startswith(f"{ONE}: booked, project Demo"), out)
                if name == "defect_class":
                    continue
                assignments, repairs = self.settled(*self.ids())
                assignments[0]["defect_class"] = "DC-1"
                for scope in (BEFORE_2, ()):
                    before = self.bytes()
                    self.assert_refused(3, "audit: R2 Demo ", self.settle(assignments, repairs, scope), before)
                self.assertEqual(self.refresh("--apply")[0], 0)  # the way out
                for scope in (BEFORE_2, ()):
                    self.assertEqual(self.settle(assignments, repairs, scope)[0], 0)

    def ids(self):
        return list(hr._latest(self.rows("Demo")))

    def test_a_settle_that_imports_the_round_itself_is_refused_too(self):
        for name in ("area", "defect_class"):
            with self.subTest(name=name):
                self.setUp()
                self.ready()
                self.edit_json(
                    self.ev / "panel" / ONE / "codex.ask.json",
                    lambda d: d["findings"]["items"][0].update({"class": "DC-1"}),
                )
                with self.without(name):
                    code, out = self.settle(scope=BEFORE_2)
                self.assertEqual((code, set(self.counted(out))), (3, {"R2"}), out)
                self.assertEqual(len(self.rows("Demo", "run")), 2)  # what was read in stays

    def test_the_way_out_for_a_lost_class(self):
        self.cut("defect_class")
        must, may, other = self.ids()
        assignments, repairs = self.settled(must, may, other)
        self.assertEqual(self.settle(assignments, repairs, BEFORE_2)[0], 3)
        self.assertEqual(self.assess_cli(self.judge(must) | {"defect_class": "DC-1"})[0], 0)
        self.assertEqual(self.settle(assignments, repairs, BEFORE_2)[0], 0)

    def test_a_given_class_that_does_not_arrive(self):
        must = self.ready()[0]
        self.book(ONE)
        self.assess_cli(self.judge(must) | {"defect_class": "DC-1"})
        real = hr._assessment_row

        def deaf(row, a, *rest):
            return real(row, {k: v for k, v in a.items() if k != "defect_class"}, *rest)

        with mock.patch.object(hr, "_assessment_row", deaf):
            code, out = self.assess_cli(self.judge(must) | {"defect_class": "DC-2"})  # no new row at all
            self.assertEqual((code, self.counted(out)), (3, {"R2": 1}), out)
            self.assertIn("defect_class is 'DC-1', given was 'DC-2'", out)
            self.assertIn("book the class with house-assess", out)
            before = self.bytes()
            assignments, repairs = self.settled(*self.ids())
            assignments[0]["defect_class"] = "DC-2"
            done = self.settle(assignments, repairs, BEFORE_2)
            self.assert_refused(3, "given was 'DC-2'", done, before)
        self.assertEqual(self.settle(assignments, repairs, BEFORE_2)[0], 0)

    def test_import_rounds_and_refresh_end_with_3(self):
        self.ready()
        folder = self.root / "some"
        folder.mkdir()
        shutil.copy(self.rounds / f"{ONE}-runde.json", folder)
        with self.without("area"):
            self.assertEqual(self.home_call("import-rounds", "--dir", folder)[0], 0)
            code, out = self.home_call("import-rounds", "--dir", folder, "--apply")
            self.assertEqual((code, self.counted(out)), (3, {"R2": 2}), out)
            self.assertIn("booked: new 1, ", out.splitlines()[-1])
        with self.without("reviewer_effort"):
            code, out = self.refresh("--apply")
        self.assertEqual((code, self.counted(out)), (3, {"R2": 2}), out)  # Codex: the value, Vibe: the state
        self.assertIn("Demo: runs 2, refreshed 2\n", out)
        self.assertEqual(self.refresh("--apply")[0], 0)

    def test_conflict_and_incomplete_evidence_go_first(self):
        self.ready()
        self.ready(TWO, "2", src=R15)
        self.book(TWO)
        self.edit_json(self.rounds / f"{TWO}-runde.json", lambda d: d.update(panel_state="other"))
        with self.without("area"):
            self.assertEqual(self.settle(scope=BEFORE_2)[0], 4)
        self.setUp()
        self.ready()
        self.ready(TWO, "2", src=R15)
        self.break_evidence(TWO)
        folder = self.root / "some"
        folder.mkdir()
        for stem in (ONE, TWO):
            shutil.copy(self.rounds / f"{stem}-runde.json", folder)
        with self.without("area"):
            code, out = self.home_call("import-rounds", "--dir", folder, "--apply")
        self.assertEqual((code, self.counted(out)), (5, {"R2": 2}), out)

    def test_r5_and_r7_stop_only_the_close(self):
        for rule, spoil, cure in (
            ("R7", {"areas": {}}, None),
            ("R5", None, {"checked_versions": {"vibe": ["9.9"]}}),
        ):
            with self.subTest(rule=rule):
                self.setUp()
                self.ready(src=R15)
                self.edit_log(
                    self.seat(ONE, "vibe"), lambda d, r=rule: d.update(version="9.9" if r == "R5" else "3.1.5")
                )
                areas = hr.load_home(self.home)["areas"]
                self.configure(**(spoil or {}))
                self.assertEqual(self.settle(scope=BEFORE_2)[0], 0)
                before = self.bytes()
                self.assert_refused(3, f"audit: {rule} ", self.settle(), before)
                self.configure(**(cure or {"areas": areas}))
                self.refresh("--apply")
                self.assertEqual(self.settle()[0], 0)

    def test_the_gap_of_another_package_does_not_stop_this_one(self):
        late = "late-code-r1-w1"
        self.ready(src=R15)
        self.ready(late, "2", src=R15, package="Late")
        self.book(ONE)
        with self.without("area"):
            self.import_cli(late)
        self.assertEqual(self.settle()[0], 0)
        self.assertEqual(self.settle(package="Late")[0], 3)

    def test_a_void_attempt_is_booked_without_a_run_log(self):
        self.ready()
        self.not_started(ONE, "codex")
        self.not_started(ONE, "vibe")
        (self.ev / "runs.jsonl").unlink()
        self.assertEqual(self.import_cli(ONE)[0], 0)
        for apply in ((), ("--apply",)):  # no run to look up, so no run log is needed
            code, out = self.refresh(*apply)
            self.assertEqual(code, 0, out)

    def test_an_unreadable_round_file_is_an_error_of_the_audit(self):
        self.ready(src=R15)
        self.book(ONE)
        self.assertEqual(self.audit()[0], 0)
        path = self.rounds / f"{ONE}-runde.json"
        whole = path.read_bytes()
        for raw in (whole[: len(whole) // 2], b"\xff" + whole):  # cut off, no UTF-8
            path.write_bytes(raw)
            code, out = self.audit()
            self.assertEqual((code, path.name in out, "findings: " in out), (2, True, False), out)

    def test_a_void_attempt_without_its_round_file_is_named(self):
        self.ready()
        self.not_started(ONE, "codex")
        self.not_started(ONE, "vibe")
        self.assertEqual(self.import_cli(ONE)[0], 0)
        self.assertNotIn("no round file", self.audit()[1])
        (self.rounds / f"{ONE}-runde.json").unlink()
        self.assertEqual(self.audit()[1].count(f"note: Demo: {ONE}: no round file of this attempt"), 1)

    def test_settle_shows_an_accepted_run(self):
        self.ready(src=R15)
        self.edit_json(self.rounds / f"{ONE}-runde.json", lambda d: d.pop("procedure"))
        self.assertEqual(self.settle(scope=BEFORE_2)[0], 3)
        self.configure(audit_accepted=[[self.seat(ONE, s), "old runner"] for s in ("codex", "vibe")])
        code, out = self.settle()
        self.assertEqual((code, out.count("accepted: R3 ")), (0, 2), out)


class A16Copy(AuditBase):
    def setUp(self):
        super().setUp()
        self.found = self.ready()
        self.copy = self.mirror / hr.LEDGER_DIR / "Demo.jsonl"

    def assert_same(self):
        self.assertEqual(self.copy.read_bytes(), self.bytes())
        settings = (self.home / hr.SETTINGS_FILE).read_bytes()
        self.assertEqual((self.mirror / hr.SETTINGS_FILE).read_bytes(), settings)
        self.assertEqual([p.name for p in self.mirror.rglob("*.tmp")], [])

    def repair_cli(self, fid):
        path = self.root / "repair.json"
        path.write_text(json.dumps(self.fix(fid)), encoding="utf-8")
        return self.home_call("house-repair", "--project", "Demo", "--repair", path, "--repo", self.repo)

    def commands(self):
        """Every booking command, in an order in which each has something to book."""
        must, may, other = self.found
        self.ready(TWO, "2", src=R15)
        rest, repairs = self.settled(may, other)
        return [
            ("import-round", lambda: self.import_cli(ONE)),
            ("import-rounds", lambda: self.home_call("import-rounds", "--dir", self.folder(TWO), "--apply")),
            ("house-assess", lambda: self.assess_cli(self.judge(must) | {"defect_class": "DC-1"})),
            ("house-repair", lambda: self.repair_cli(must)),
            ("house-settle", lambda: self.settle(rest, repairs)),
            ("house-refresh", lambda: (self.configure(areas={"Demo": []}), self.refresh("--apply"))[1]),
        ]

    def folder(self, stem):
        folder = self.root / f"only-{stem}"
        folder.mkdir(exist_ok=True)
        shutil.copy(self.rounds / f"{stem}-runde.json", folder)
        return folder

    def test_refresh_of_all_projects_names_a_lost_ledger(self):
        self.import_cli(ONE)
        (self.home / hr.LEDGER_DIR / "Demo.jsonl").unlink()
        code, out = self.refresh("--apply")
        self.assertEqual(code, 3, out)
        self.assertIn("audit: R8 Demo: the ledger is missing; ", out)
        self.assertEqual(self.refresh()[0], 0)  # only counted

    def test_the_copy_is_the_same_after_every_booking(self):
        size = 0
        for name, run in self.commands():
            with self.subTest(command=name):
                code, out = run()
                self.assertEqual((code, "mirror" in out), (0, False), out)
                self.assertGreater(len(self.bytes()), size)
                size = len(self.bytes())
                self.assert_same()

    def test_every_booking_command_refuses_after_a_loss(self):
        for name, run in self.commands():
            with self.subTest(command=name):
                if name != "import-round":
                    whole = self.bytes()
                    self.ledger_file("Demo").write_bytes(whole[: whole[:-1].rfind(b"\n") + 1])
                    copy = self.copy.read_bytes()
                    before = self.bytes()
                    code, out = run()
                    self.assertEqual((code, self.counted(out)), (3, {"R8": 1}), out)
                    self.assertEqual((self.bytes(), self.copy.read_bytes()), (before, copy))
                    self.assertIn("then copy the ledger back from the copy", out)
                    self.ledger_file("Demo").write_bytes(whole)
                self.assertEqual(run()[0], 0)

    def test_the_result_line_of_an_import_stays_the_last_one(self):
        self.import_cli(ONE)
        self.ledger_file("Demo").unlink()
        code, out = self.import_cli(ONE)
        self.assertEqual((code, self.counted(out)), (3, {"R8": 1}), out)
        self.assertIn("audit: R8 Demo: the ledger is missing; ", out)
        self.assertTrue(out.splitlines()[-1].startswith(f"{ONE}: not booked"), out)
        self.assertFalse(self.ledger_file("Demo").exists())

    def test_a_missing_ledger_is_r8_for_the_others_too(self):
        self.import_cli(ONE)
        self.ledger_file("Demo").unlink()
        for done in (
            self.assess_cli(self.judge(self.found[0])),
            self.repair_cli(self.found[0]),
            self.refresh("--project", "Demo", "--apply"),
            self.settle(),
        ):
            self.assertEqual((done[0], self.counted(done[1])), (3, {"R8": 1}), done[1])
            self.assertFalse(self.ledger_file("Demo").exists())
        self.assertEqual(self.counted(self.audit()[1])["R8"], 1)

    def test_a_missing_or_older_copy_is_no_finding_and_is_caught_up(self):
        self.import_cli(ONE)
        whole = self.bytes()
        for older in (None, b"", whole[: whole.index(b"\n") + 1]):
            entry = self.judge(self.found[1], "unclear", str(older))
            for name, run, argument in (
                ("a booking", self.assess_cli, entry),
                ("known", self.import_cli, ONE),
                ("unchanged", self.assess_cli, entry),
            ):
                with self.subTest(older=older, command=name):
                    self.copy.unlink() if older is None else self.copy.write_bytes(older)
                    self.assert_rules(self.audit())
                    self.assertEqual(run(argument)[0], 0)
                    self.assert_same()

    def test_rows_lost_and_new_ones_booked_after_it_and_the_whole_way_out(self):
        self.import_cli(ONE)
        whole = self.bytes()
        mirror = str(self.mirror)
        self.ledger_file("Demo").write_bytes(whole[: whole[:-1].rfind(b"\n") + 1])
        self.edit_json(self.home / hr.SETTINGS_FILE, lambda d: d.pop("mirror_dir"))
        self.assertEqual(self.assess_cli(self.judge(self.found[0], "unclear"))[0], 0)  # booked without the check
        self.configure(mirror_dir=mirror)
        line = whole.count(b"\n")
        self.assertEqual(ledger.verify(self.ledger_file("Demo")), [])  # the chain alone does not notice it
        done = self.audit()
        self.assert_rules(done, R8=1)
        self.assertIn(f"the ledger and its copy differ from line {line} on; ", done[1])
        self.assertEqual(self.import_cli(ONE)[0], 3)
        self.copy.rename(self.copy.with_name("Demo-old.saved"))
        code, out = self.import_cli(ONE)
        self.assertEqual((code, "completed" in out), (0, True), out)
        self.assertEqual(ledger.verify(self.ledger_file("Demo")), [])
        self.assert_rules(self.audit())
        self.assert_same()

    def test_the_way_out_by_copying_back(self):
        self.import_cli(ONE)
        self.ledger_file("Demo").write_bytes(b"")
        self.assertEqual(self.import_cli(ONE)[0], 3)
        shutil.copy(self.copy, self.ledger_file("Demo"))
        self.assertEqual(self.import_cli(ONE)[0], 0)
        self.assert_rules(self.audit())

    def test_a_copy_folder_that_takes_no_file(self):
        self.mirror.write_text("a file, no folder", encoding="utf-8")
        code, out = self.import_cli(ONE)
        self.assertEqual((code, out.count("mirror: not written: ")), (0, 1), out)
        self.assertIn(f"{ONE}: booked", out.splitlines()[-1])
        assignments, repairs = self.settled(*self.found)
        assignments[0]["defect_class"] = "DC-1"
        code, out = self.settle(assignments, repairs)
        self.assertEqual((code, out.count("mirror: not written: ")), (0, 1), out)
        self.mirror.unlink()
        self.assertEqual(self.settle()[0], 0)
        self.assert_same()

    def test_a_write_error_in_the_middle_keeps_the_old_copy(self):
        self.import_cli(ONE)
        old = self.copy.read_bytes()
        for step in ("fsync", "replace"):
            broken = mock.Mock(wraps=os)
            getattr(broken, step).side_effect = OSError(28, "No space left on device")
            with self.subTest(step=step), mock.patch.object(house_mirror, "os", broken):
                code, out = self.assess_cli(self.judge(self.found[1], "unclear", step))
                self.assertEqual(code, 0, out)
                self.assertIn("No space left on device\n", out)
                self.assertEqual(hr._latest(self.rows("Demo"))[self.found[1]]["assessment_reason"], step)
                self.assertEqual(self.copy.read_bytes(), old)
                self.assertEqual([*self.mirror.rglob("*.tmp")], [])
        self.assertEqual(self.import_cli(ONE)[0], 0)
        self.assert_same()

    def test_a_program_killed_while_copying(self):
        self.import_cli(ONE)
        old = self.copy.read_bytes()
        path = self.root / "a.json"
        path.write_text(json.dumps([self.judge(self.found[1], "unclear")]), encoding="utf-8")
        code = (
            "import os, sys\nfrom modelledger import house_mirror\nfrom modelledger.__main__ import main\n"
            "house_mirror.os.replace = lambda *a: os._exit(9)\nmain(sys.argv[1:])\n"
        )
        argv = ["house-assess", "--project", "Demo", "--assignments", str(path), "--home", str(self.home)]
        done = subprocess.run([sys.executable, "-B", "-c", code, *argv], capture_output=True)
        self.assertEqual(done.returncode, 9, done.stderr)
        self.assertEqual(hr._latest(self.rows("Demo"))[self.found[1]]["assessment"], "unclear")
        self.assertEqual(self.copy.read_bytes(), old)
        self.assertEqual(len([*self.mirror.rglob("*.tmp")]), 1)
        self.assertEqual(self.import_cli(ONE)[0], 0)
        self.assert_same()

    def test_reading_commands_copy_nothing(self):
        self.import_cli(ONE)
        shutil.rmtree(self.mirror)
        self.configure(projects=["Demo"])
        for argv in (
            ("import-rounds", "--dir", self.folder(ONE)),
            ("house-refresh",),
            ("house-check", "--project", "Demo", "--package", "P", "--gate", "code"),
            ("house-report", "--project", "Demo"),
            ("house-audit",),
        ):
            with self.subTest(command=argv[0]):
                self.assertEqual(self.home_call(*argv)[0], 0)
                self.assertFalse(self.mirror.exists())

    def test_without_the_setting_only_the_booking_commands_say_so(self):
        self.edit_json(self.home / hr.SETTINGS_FILE, lambda d: d.pop("mirror_dir"))
        self.configure(projects=["Demo"])
        hint = "note: mirror_dir is not set"
        for name, run in self.commands():
            with self.subTest(command=name):
                self.assertIn(hint, run()[1])
        self.assertFalse(self.mirror.exists())
        for argv in (("house-refresh",), ("import-rounds", "--dir", self.folder(ONE)), ("house-audit",)):
            self.assertNotIn(hint, self.home_call(*argv)[1])

    def test_a_torn_last_line_never_gets_into_the_copy(self):
        self.import_cli(ONE)
        self.copy.unlink()
        with open(self.ledger_file("Demo"), "ab") as handle:
            handle.write(b'{"torn')
        self.assertEqual(self.import_cli(ONE)[0], 0)
        self.assertTrue(self.copy.read_bytes().endswith(b"\n"))
        self.assertEqual(self.assess_cli(self.judge(self.found[1]))[0], 0)
        self.assert_same()

    def test_a_torn_last_line_stops_assess_and_repair(self):
        for name, run in self.commands():
            if name not in ("house-assess", "house-repair"):
                self.assertEqual(run()[0], 0)
                continue
            with self.subTest(command=name):
                whole, copy = self.bytes(), self.copy.read_bytes()
                torn = whole + b'{"torn'
                self.ledger_file("Demo").write_bytes(torn)
                code, out = run()[:2]
                self.assertEqual(code, 1, out)
                self.assertRegex(out, rf"line {whole.count(b'\n') + 1}\b")
                self.assertIn("incomplete", out)
                self.assertEqual((self.bytes(), self.copy.read_bytes()), (torn, copy))
                self.ledger_file("Demo").write_bytes(whole)
                self.assertEqual(run()[0], 0)  # the same call books once the line is gone
                self.assert_same()
