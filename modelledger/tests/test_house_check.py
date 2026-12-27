"""Tests for ``house-check`` and the setting ``projects`` (A2, A3, A5, A9, A10 and the exits).

The rounds are copies of the stored house rounds 14 and 15 under the project ``Demo``; every call names the temporary
home. No model, no network.
"""

import hashlib
import json
import unittest
from pathlib import Path
from unittest import mock

from modelledger import house_round as hr
from modelledger import ledger
from modelledger._vendor import prozesssperre
from modelledger.tests.test_house_round import R14, R15
from modelledger.tests.test_house_settle import NO_COPY, SettleBase

MISSING = object()
BAD_LISTS = (
    ("missing", MISSING, "not set"),
    ("null", None, "not set"),
    ("empty", [], "non-empty list"),
    ("text", "Demo", "non-empty list"),
    ("object", {"Demo": 1}, "non-empty list"),
    ("number in the list", ["Demo", 1], "1 is no plain name"),
    ("line end", ["Demo\n"], "'Demo\\n' is no plain name"),
    ("65 characters", ["Demo", "a" * 65], "is no plain name"),
    ("no ASCII letter", ["Pr\u00fcfung"], "is no plain name (1 to 64 ASCII letters"),
    ("double", ["Demo", "Demo"], "'Demo' and 'Demo' are the same name"),
    ("case", ["Demo", "demo"], "'Demo' and 'demo' are the same name"),
    ("unassigned", ["Demo", "unassigned"], "'unassigned' is reserved"),
    ("UnAssigned", ["Demo", "UnAssigned"], "'UnAssigned' is reserved"),
)


class CheckBase(SettleBase):
    def setUp(self):
        super().setUp()
        self.projects(["Other", "Demo"])
        self.catalog("DC-1")

    def projects(self, value):
        self.edit_json(
            self.home / hr.SETTINGS_FILE,
            lambda d: d.pop("projects", None) if value is MISSING else d.update(projects=value),
        )

    def check(self, project="Demo", package="P", gate="code"):
        return self.call(
            ["house-check", "--project", project, "--package", package, "--gate", gate, "--home", str(self.home)]
        )

    def booked(self, package, number=1, void=False):
        """One booked attempt of round ``number`` of the package, without findings unless it is void."""
        stem = f"pk-code-r{number}-w1"
        self.round(stem, str(number), src=R14 if void else R15, package=package)
        if void:
            self.not_started(stem, "codex")
        self.assertEqual(self.imp(stem)["state"], "void" if void else "new")

    def tear(self):
        with open(self.ledger_file("Demo"), "ab") as handle:
            handle.write(b'{"record_type": "experiment", "package": "torn')

    def assert_refused(self, part, done):
        self.assertEqual(done[0], 2, done[1])
        self.assertTrue(done[1].startswith("error: "), done[1])
        self.assertIn(part, done[1])

    def files(self):
        return {
            str(p.relative_to(self.home)): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "folder"
            for p in self.home.rglob("*")
        }


class A2Project(CheckBase):
    def test_an_unknown_project_names_the_known_ones(self):
        for name in ("demo", "DEMO", "Dem", "Demo\n", "unassigned", ""):
            with self.subTest(project=name):
                self.assert_refused(f"project {name!r} is unknown (known: Other, Demo)", self.check(project=name))


class A3Package(CheckBase):
    def test_a_new_package_is_named_and_a_booked_one_gives_no_line(self):
        self.assertEqual(self.check(), (0, "note: new package P in project Demo\n"))
        self.booked("P")
        self.assertEqual(self.check(), (0, ""))
        self.assertEqual(self.check(gate="plan"), (0, ""))
        self.assertEqual(self.check(package="Q"), (0, "note: new package Q in project Demo\n"))
        self.assertEqual(self.check(project="Other"), (0, "note: new package P in project Other\n"))

    def test_another_spelling_is_refused_until_both_are_booked(self):
        number = -1
        for void in (False, True):
            for torn in (False, True):
                number += 2  # every case has its own two rounds
                with self.subTest(void=void, torn=torn):
                    self.ledger_file("Demo").unlink(missing_ok=True)
                    self.booked("step-one", number, void)
                    if torn:
                        self.tear()
                    before = self.bytes()
                    self.assert_refused(
                        "package 'Step-One' is already booked in project Demo as step-one",
                        self.check(package="Step-One"),
                    )
                    self.assertEqual(self.check(package="step-one"), (0, ""))
                    self.assertEqual(self.bytes(), before)
                    self.booked("Step-One", number + 1, void)  # the import cuts the torn line
                    if torn:
                        self.tear()
                    before = self.bytes()
                    self.assertEqual(self.check(package="Step-One"), (0, ""))
                    self.assertEqual(self.check(package="step-one"), (0, ""))
                    self.assert_refused("as Step-One, step-one", self.check(package="STEP-ONE"))
                    self.assertEqual(self.bytes(), before)

    def test_the_form_of_package_and_gate(self):
        longest = "a" * 64
        self.assertEqual(
            self.check(package=longest, gate=longest), (0, f"note: new package {longest} in project Demo\n")
        )
        for name in ("", "a" * 65, ".a", "_a", "a b", "a/b", "ä", "code\n"):
            with self.subTest(name=name):
                self.assert_refused(f"package {name!r} is no plain name", self.check(package=name))
                self.assert_refused(f"gate {name!r} is no plain name", self.check(gate=name))


class A5Setting(CheckBase):
    def test_an_invalid_list_is_refused_with_its_reason(self):
        for name, value, reason in BAD_LISTS:
            with self.subTest(case=name):
                self.projects(value)
                done = self.check()
                self.assert_refused(reason, done)
                self.assertIn("projects: ", done[1])

    def test_booking_assessing_and_reporting_run_with_an_invalid_list(self):
        home = ("--home", str(self.home))
        for number, (name, value, _) in enumerate(BAD_LISTS):
            with self.subTest(case=name):
                self.projects(value)
                self.ledger_file("Demo").unlink(missing_ok=True)
                stem, package = f"pk{number}-code-r1-w1", f"P{number}"
                a, b, c = self.round(stem, "abcdef1234567"[number], package=package)
                code, out = self.call(["import-round", "--file", str(self.rounds / f"{stem}-runde.json"), *home])
                self.assertEqual((code, "booked, project Demo" in out), (0, True), out)
                code, out = self.call(["import-rounds", "--dir", str(self.root / "repo"), "--apply", *home])
                self.assertEqual(code, 0, out)
                given = self.root / "given.json"
                given.write_text(json.dumps([self.judge(a) | {"defect_class": "DC-1"}]), encoding="utf-8")
                code, out = self.call(["house-assess", "--project", "Demo", "--assignments", str(given), *home])
                self.assertEqual((code, out), (0, NO_COPY + "assessments: 1 written, 0 unchanged\n"))
                given.write_text(json.dumps(self.fix(a)), encoding="utf-8")
                code, out = self.call(
                    ["house-repair", "--project", "Demo", "--repair", str(given), "--repo", str(self.repo), *home]
                )
                self.assertEqual(code, 0, out)
                code, out = self.settle(*self.settled(b, c), package=package)
                self.assertEqual(code, 0, out)
                code, out = self.call(["house-report", "--project", "Demo", *home])
                self.assertEqual((code, stem in out), (0, True), out)


class A9ReadOnly(CheckBase):
    def test_nothing_is_written(self):
        def locks():
            return [p for p in self.home.rglob("*.lock")]

        for name in ("no ledger", "ledger", "torn"):
            with self.subTest(case=name):
                if name == "ledger":
                    self.booked("P")
                if name == "torn":
                    self.tear()
                for path in locks():
                    path.unlink()  # a lock taken by the check would leave its file again
                before = self.files()
                self.assertEqual(self.check()[0], 0)
                self.assertEqual(self.check(package="p")[0], 0 if name == "no ledger" else 2)
                self.assertEqual(self.check(project="demo")[0], 2)
                self.assertEqual(self.files(), before)

    def test_held_locks_are_neither_awaited_nor_taken(self):
        self.booked("P")
        with (
            prozesssperre.zielsperre(self.home / hr.LOCK_FILE),
            ledger.writer_lock(self.ledger_file("Demo")),
            mock.patch.object(prozesssperre, "zielsperre", side_effect=AssertionError("a lock was asked for")),
        ):
            self.assertEqual(self.check(), (0, ""))
            self.assert_refused("as P", self.check(package="p"))

    def test_a_ledger_that_grows_during_the_check_is_one_state(self):
        self.booked("P")
        whole = self.bytes()
        with mock.patch.object(Path, "read_bytes", side_effect=[whole, whole + b'{"record_type": "exp']):
            rows, torn = hr._ledger_rows(self.ledger_file("Demo"))
        self.assertEqual((len(rows), torn), (whole.count(b"\n"), False))


class A10Import(CheckBase):
    def test_a_round_of_an_unlisted_project_is_booked(self):
        self.projects(["Other"])
        self.round("pk-code-r1-w1", "1", src=R15)
        code, out = self.call(
            ["import-round", "--file", str(self.rounds / "pk-code-r1-w1-runde.json"), "--home", str(self.home)]
        )
        self.assertEqual(code, 0, out)
        self.assertEqual(self.rows("Demo", "experiment")[0]["package"], "P")
        self.assert_refused("project 'Demo' is unknown (known: Other)", self.check())


class Exits(CheckBase):
    def test_invalid_settings_are_exit_2(self):
        path = self.home / hr.SETTINGS_FILE
        good = json.loads(path.read_text(encoding="utf-8"))
        for name, text, reason in (
            ("no JSON", "{", "cannot read the settings"),
            ("list", "[]", "JSON object"),
            ("unknown", json.dumps(good | {"project": []}), "unknown setting"),
            ("panel_dir", json.dumps(good | {"panel_dir": "x"}), "absolute path"),
            ("stems", json.dumps(good | {"stems": [["a"]]}), "stems"),
            ("session_link", json.dumps(good | {"session_link": 1}), "session_link"),
        ):
            with self.subTest(case=name):
                path.write_text(text, encoding="utf-8")
                self.assert_refused(reason, self.check())
        path.unlink()
        self.assert_refused("no house-rounds.json in this folder", self.check())

    def test_a_damaged_ledger_is_exit_1(self):
        self.booked("P")
        good = self.bytes()
        for line, reason in ((b"no record\n", "not a JSON object"), (b"\xff\n", "not UTF-8")):
            with self.subTest(reason=reason):
                self.ledger_file("Demo").write_bytes(good + line)
                code, out = self.check()
                self.assertEqual((code, reason in out), (1, True), out)


if __name__ == "__main__":
    unittest.main()
