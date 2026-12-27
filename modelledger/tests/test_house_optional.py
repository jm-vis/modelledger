"""Tests for the settings of the house home that can be switched off (package N, N3): T3, T4 and the forms of
``house-rounds.json``. The evidence is that of ``test_house_round``."""

import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from modelledger import house_round as hr
from modelledger.__main__ import main
from modelledger.tests.test_house_round import R14, R14_CODEX, R14_VIBE, Base

NO_CLASSES = "note: defect_classes is not set in house-rounds.json: defect classes are neither checked nor required\n"
NO_MIRROR = "note: mirror_dir is not set in house-rounds.json: no copy of the ledgers, no check for lost rows\n"


class OptionalBase(Base):
    def settings_text(self, change=None) -> str:
        data = json.loads((self.home / hr.SETTINGS_FILE).read_text(encoding="utf-8-sig"))
        if change:
            change(data)
        return json.dumps(data)

    def write_settings(self, change=None, encoding="utf-8"):
        text = self.settings_text(change)
        (self.home / hr.SETTINGS_FILE).write_text(text, encoding=encoding)

    def call(self, *argv):
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = main([str(a) for a in argv] + ["--home", str(self.home)])
        return code, out.getvalue()

    def commands(self):
        """A command that books and one that reads, each once with its exit code."""
        self.write_settings(lambda d: d.update(session_link={"command": ["no-such-program-anywhere"]}))
        booking = self.call("import-round", "--file", self.rounds / f"{R14}-runde.json")
        reading = self.call("house-report", "--project", "House")
        self.assertEqual((booking[0], reading[0]), (0, 0), (booking, reading))
        return booking[1], reading[1]


class T3Hints(OptionalBase):
    def test_a_missing_entry_is_named(self):
        booking, reading = self.commands()
        self.assertEqual((booking.count(NO_CLASSES), booking.count(NO_MIRROR)), (1, 1), booking)
        self.assertEqual((reading.count(NO_CLASSES), reading.count("mirror_dir")), (1, 0), reading)

    def test_defect_classes_null_has_no_hint(self):
        self.write_settings(lambda d: d.update(defect_classes=None))
        booking, reading = self.commands()
        self.assertNotIn("defect_classes", booking + reading)
        self.assertIn(NO_MIRROR, booking)

    def test_mirror_dir_null_has_no_hint(self):
        self.write_settings(lambda d: d.update(mirror_dir=None))
        booking, reading = self.commands()
        self.assertNotIn("mirror_dir", booking + reading)
        self.assertIn(NO_CLASSES, booking)
        self.assertIn(NO_CLASSES, reading)

    def test_null_behaves_like_no_entry(self):
        self.write_settings(lambda d: d.update(defect_classes=None, mirror_dir=None))
        cfg = hr.load_home(self.home)
        self.assertEqual((cfg["classes"], cfg["mirror_dir"]), (None, None))


class T4SessionLinkOff(OptionalBase):
    def no_session(self, run_id):
        """The seat ran without a session id."""
        lines = []
        for line in (self.ev / "runs.jsonl").read_text(encoding="utf-8").splitlines():
            data = json.loads(line)
            if data["run_id"] == run_id:
                data["session_id"] = None
            lines.append(json.dumps(data))
        (self.ev / "runs.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_false_starts_no_program(self):
        def runner(argv, timeout, *extra):
            raise AssertionError(f"a program was called: {argv}")

        self.no_session(R14_VIBE)
        self.write_settings(lambda d: d.update(session_link=False))
        self.assertEqual(self.imp(R14, runner=runner)["state"], "new")
        self.assertEqual(self.one("run", run_id=R14_CODEX)["guest_state"], "not_supported")
        self.assertEqual(self.one("run", run_id=R14_VIBE)["guest_state"], "missing")

    def test_without_the_entry_the_same_run_calls_the_program(self):
        self.no_session(R14_VIBE)
        self.write_settings(lambda d: d.pop("session_link"))
        self.assertEqual(self.imp(R14)["state"], "new")
        self.assertTrue(self.calls)
        self.assertEqual(self.one("run", run_id=R14_CODEX)["guest_state"], "pending")


class SettingsForms(OptionalBase):
    def test_a_byte_order_mark_is_read(self):
        self.write_settings(encoding="utf-8-sig")
        self.assertTrue((self.home / hr.SETTINGS_FILE).read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertEqual(hr.load_home(self.home)["home"], self.home)

    def test_session_link_null_and_missing_keep_the_defaults(self):
        self.write_settings(lambda d: d.update(session_link=None))
        null = hr.load_home(self.home)["session_link"]
        self.write_settings(lambda d: d.pop("session_link"))
        self.assertEqual(null, hr.load_home(self.home)["session_link"])
        self.assertIsInstance(null, dict)

    def test_session_link_true_is_refused(self):
        self.write_settings(lambda d: d.update(session_link=True))
        with self.assertRaisesRegex(hr.HouseRoundError, "house-rounds.json: session_link"):
            hr.load_home(self.home)

    def test_the_folders_stay_required(self):
        for key in ("panel_dir", "runs_log", "rounds_dir"):
            text = self.settings_text(lambda d, key=key: d.update({key: None}))
            with self.subTest(key=key):
                (self.root / "other").mkdir(exist_ok=True)
                (self.root / "other" / hr.SETTINGS_FILE).write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(hr.HouseRoundError, f"{key}: must be an absolute path, got None"):
                    hr.load_home(self.root / "other")


if __name__ == "__main__":
    unittest.main()
