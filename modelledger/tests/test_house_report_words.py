"""Tests for the words of ``house-report`` for a value nobody gave (package N, N5, T13)."""

import json
import shutil
import unittest

from modelledger import house_round as hr
from modelledger.tests.test_house_round import PANEL_R14, R14, Base

FULL = f"- L4/code round 14 attempt 1 ({R14}, panel {PANEL_R14}, escalate): verdict REVISE"


class T13Words(Base):
    def booked(self, stem=R14, silent=False, **changes) -> str:
        """The report after the import of round 14 as ``stem`` with other values in its round file; ``silent``: its
        voting seat answered without a verdict."""
        if stem != R14:
            (self.ev / "panel" / R14).rename(self.ev / "panel" / stem)
            shutil.move(self.rounds / f"{R14}-runde.json", self.rounds / f"{stem}-runde.json")
        # no prefix of the setting stems fills in a package or gate
        self.edit_json(self.home / hr.SETTINGS_FILE, lambda d: d.pop("stems"))
        names = {"project": "House", "package": "L4", "gate": "code"}

        def change(data):
            data.update(names | {"stem": stem} | changes)
            if silent:  # as the house runner writes it: the panel was not conducted, the seat has no findings
                data["reviewers"][0].update(verdict=None, state="no_answer", exit_code=11)
                data.update(status="incomplete", reasons=["panel_not_conducted", "codex:no_verdict"])
                data.update(panel_state="not_conducted", panel_exit_code=15)
                data["baskets"] = [basket for basket in data["baskets"] if "codex" not in basket["seats"]]

        self.edit_json(self.rounds / f"{stem}-runde.json", change)
        if silent:
            self.silence(stem)
        self.assertEqual(self.imp(stem)["state"], "new")
        return hr.report(self.home, "House")

    def silence(self, stem):
        def change(data):
            data.update(verdict=None, state="no_answer", exit_code=11, reason="no verdict line")
            data["findings"].update(status="not_evaluable", items=[], open_items=[])

        self.edit_json(self.ev / "panel" / stem / "codex.ask.json", change)
        log, lines = self.ev / "runs.jsonl", []
        for line in log.read_text(encoding="utf-8").splitlines():
            data = json.loads(line)
            if (data.get("panel") or {}).get("id") == PANEL_R14 and data["tool"] == "codex":
                data.update(state="no_answer", reason="no verdict line", findings={"MUST": 0, "SHOULD": 0, "MAY": 0})
            lines.append(json.dumps(data, ensure_ascii=False))
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def assert_line(self, line, text):
        self.assertIn(line, text.splitlines())
        self.assertNotIn("None", text)

    def test_a_complete_round_has_the_line_of_before(self):
        text = self.booked()
        self.assertIn(FULL, text.splitlines())
        self.assertIn("  - seat codex (voting): REVISE, guest pending ", text)
        self.assertIn("\n- package L4: rounds code 1; ", text)

    def test_no_package(self):
        self.assert_line(FULL.replace("L4/", "not given/", 1), self.booked(package=None))

    def test_no_gate(self):
        self.assert_line(FULL.replace("/code", "/not given", 1), self.booked(gate=None))

    def test_no_panel_state(self):
        self.assert_line(FULL.replace("escalate", "state not observed"), self.booked(panel_state=None))

    def test_no_attempt_number(self):
        line = FULL.replace(" attempt 1", "").replace(R14, "demo-r14")
        self.assert_line(line, self.booked("demo-r14"))

    def test_no_round_number(self):
        line = FULL.replace(" round 14 attempt 1", "").replace(R14, "demo")
        self.assert_line(line, self.booked("demo"))

    def test_a_started_seat_without_a_verdict(self):
        text = self.booked(silent=True)
        self.assert_line(FULL.replace("escalate", "not_conducted").replace("verdict REVISE", "no verdict"), text)
        self.assertIn("  - seat codex (voting): no verdict, guest pending ", text)

    def test_the_whole_report_without_package_and_gate(self):
        text = self.booked("demo-r1", package=None, gate=None, panel_state=None)
        self.assertNotIn("None", text)
        trend = text.split("Trend by package", 1)[1]
        self.assertIn("\n- package not given: rounds not given 1; ", trend)

    def test_the_closing_line_of_a_package_without_gate(self):
        self.booked("demo-r1", package="X", gate=None)
        text = hr.report(self.home, "House", "X")
        self.assertNotIn("None", text)
        self.assertTrue(text.rstrip().splitlines()[-1].startswith("package X: rounds not given 1; "), text)


if __name__ == "__main__":
    unittest.main()
