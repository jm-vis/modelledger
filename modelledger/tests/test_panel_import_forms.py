"""The forms of the input of ``import-panel`` (package N), one test each.

A refused form always ends with a message that names file and field, without a traceback, and leaves the house home as
it was: no evidence, no trial folder. The forms of ``house-rounds.json`` without an import: ``test_house_optional``.
"""

import json
import shutil
import unittest

from modelledger import house_round as hr
from modelledger.tests.test_panel_import import CODEX, EXAMPLE, PANEL, REFUSED, STEM, VIBE, PanelBase


class FormsBase(PanelBase):
    def refused(self, *extra, code, says, **kw):
        return self.assert_untouched(*self.argv(*extra, **kw), code=code, says=says)


class LineupForms(FormsBase):
    def broken(self, raw: bytes, says=()):
        self.lineup.write_bytes(raw)
        self.refused(code=1, says=[str(self.lineup), *says])

    def seats(self, says, *seats):
        self.edit(self.lineup, lambda d: d.update(seats=list(seats)))
        self.refused(code=1, says=[str(self.lineup), says])

    def test_missing(self):
        self.lineup.unlink()
        self.refused(code=1, says=[str(self.lineup), "FileNotFoundError"])

    def test_empty(self):
        self.broken(b"", ["cannot read JSON"])

    def test_no_utf_8(self):
        self.broken(b'{"type": "\xff"}', ["UnicodeDecodeError"])

    def test_cut_off(self):
        self.broken(self.lineup.read_bytes()[:-20], ["JSONDecodeError"])

    def test_deeply_nested(self):
        self.broken(b"[" * 200_000, ["cannot read JSON"])

    def test_deeply_nested_question(self):
        raw = self.lineup.read_bytes()
        question = json.dumps(json.loads(raw)["question"]).encode("ascii")
        self.assertEqual(raw.count(question), 1)
        self.broken(raw.replace(question, b"[" * 200_000 + b"]" * 200_000), ["cannot read JSON"])

    def test_a_list(self):
        self.broken(b"[]", ["must be a JSON object"])

    def test_no_seats(self):
        self.edit(self.lineup, lambda d: d.pop("seats"))
        self.refused(code=1, says=[str(self.lineup), "seats: must be a list of 1 to 3 seats"])

    def test_empty_seats(self):
        self.seats("seats: must be a list of 1 to 3 seats")

    def test_four_seats(self):
        seats = [{"id": f"s{n}", "tool": "codex", "role": "voting"} for n in range(4)]
        self.seats("seats: must be a list of 1 to 3 seats", *seats)

    def test_a_seat_that_is_no_object(self):
        self.seats("seats[0]: must be an object", "codex")

    def test_id_missing(self):
        self.seats("seats[0].id: must be a plain name, got None", {"tool": "codex", "role": "voting"})

    def test_id_a_number(self):
        self.seats("seats[0].id: must be a plain name, got 7", {"id": 7, "tool": "codex", "role": "voting"})

    def test_id_empty(self):
        self.seats("seats[0].id: must be a plain name, got ''", {"id": "", "tool": "codex", "role": "voting"})

    def test_id_twice(self):
        self.seats("seats: an id is given more than once", *[{"id": "a", "tool": "codex", "role": "voting"}] * 2)

    def test_id_leading_out_of_the_folder(self):
        self.seats("seats[0].id: must be a plain name, got '../x'", {"id": "../x", "tool": "codex", "role": "voting"})

    def test_tool_missing(self):
        self.seats("seats[0].tool: must be the name of a tool, got None", {"id": "a", "role": "voting"})

    def test_unknown_role(self):
        self.seats("seats[0].role: must be one of", {"id": "a", "tool": "codex", "role": "chair"})

    def test_no_voting_seat(self):
        self.seats("seats: at least one role must be 'voting'", {"id": "a", "tool": "codex", "role": "advisory"})

    def test_another_type(self):
        self.edit(self.lineup, lambda d: d.update(type="plain_question"))
        self.refused(code=1, says=[str(self.lineup), "type: must be 'review', got 'plain_question'"])

    def test_with_a_byte_order_mark(self):
        self.lineup.write_bytes(b"\xef\xbb\xbf" + self.lineup.read_bytes())
        self.assertEqual(self.imp()[0], 0)

    def test_other_fields_are_ignored(self):
        self.edit(self.lineup, lambda d: d.update(later={"x": 1}))
        self.seat(0, later="x")
        self.assertEqual(self.imp()[0], 0)


class LimitForms(FormsBase):
    def recipes(self) -> list:
        code, out = self.imp()
        self.assertEqual(code, 0, out)
        return [r["recipe"] for r in self.rows(kind="run")]

    def test_missing(self):
        self.edit(self.lineup, lambda d: [s.pop(k, None) for s in d["seats"] for k in ("timeout_ms", "max_turns")])
        codex, vibe = self.recipes()
        self.assertEqual((codex["timeout_ms"], codex["max_turns"]), (None, "not_applicable"))
        self.assertEqual((vibe["timeout_ms"], vibe["max_turns"]), (None, None))
        data = json.loads((self.home / "rounds" / f"{STEM}-runde.json").read_text(encoding="utf-8"))
        self.assertEqual(data["procedure"], {"seats": {}})

    def written(self, number: str):
        text = self.lineup.read_text(encoding="utf-8").replace("600000", number).replace("40", number)
        self.lineup.write_text(text, encoding="utf-8")

    def test_every_way_to_write_a_whole_number_is_the_same_recipe(self):
        versions = set()
        for number in ("1000", "1e3", "1000.0"):
            with self.subTest(number=number):
                shutil.rmtree(self.home)
                self.setup_home()
                shutil.copy(EXAMPLE / "lineup.json", self.lineup)
                self.written(number)
                for recipe, limit in zip(self.recipes(), ("not_applicable", 1000), strict=True):
                    self.assertEqual((recipe["timeout_ms"], recipe["max_turns"]), (1000, limit))
                    self.assertEqual([type(recipe[k]) for k in ("timeout_ms", "max_turns")], [int, type(limit)])
                versions.add(tuple(r["recipe_version"] for r in self.rows(kind="run")))
        self.assertEqual(len(versions), 1, versions)

    def refused_value(self, value):
        for key in ("timeout_ms", "max_turns"):
            with self.subTest(key=key):
                shutil.copy(EXAMPLE / "lineup.json", self.lineup)
                self.seat(1, **{key: value})
                self.refused(code=1, says=[str(self.lineup), f"seats[1].{key}: must be a positive whole number"])

    def test_text(self):
        self.refused_value("1000")

    def test_true(self):
        self.refused_value(True)

    def test_null(self):
        self.refused_value(None)

    def test_zero(self):
        self.refused_value(0)

    def test_negative(self):
        self.refused_value(-5)

    def test_not_whole(self):
        self.refused_value(1.5)

    def test_infinite_and_no_number(self):
        self.refused_value(float("inf"))
        self.refused_value(float("nan"))


class PanelForms(FormsBase):
    def test_missing(self):
        self.refused(code=1, says=["--panel", "nowhere: no such folder"], panel=self.root / "nowhere")

    def test_a_file(self):
        self.refused(code=1, says=["--panel", "lineup.json: no such folder"], panel=self.lineup)

    def test_empty(self):
        (self.root / "empty").mkdir()
        self.refused(code=5, says=["codex.ask.json: missing"], panel=self.root / "empty")

    def test_a_result_of_another_seat(self):
        shutil.copy(self.panel / "vibe.ask.json", self.panel / "other.ask.json")
        self.refused(code=4, says=["other.ask.json: a seat that the lineup file"])

    def test_another_seat_that_was_refused(self):
        shutil.copy(self.panel / "vibe.request.json", self.panel / "other.request.json")
        (self.panel / "other.ask.txt").write_text(f"usage: x\n{REFUSED}\n", encoding="utf-8")
        self.refused(code=4, says="a seat that the lineup file")

    def request(self, key, value):
        self.edit(self.panel / "codex.request.json", lambda d: d.update({key: value}))
        self.refused(code=4, says=[f"codex.request.json: {key}: differs from the lineup file", str(self.lineup)])

    def test_another_question(self):
        self.request("question", "Is it fast?")

    def test_other_paths(self):
        self.request("paths", ["src/other.py"])

    def test_another_tool(self):
        self.request("tool", "claude")

    def test_another_type(self):
        self.request("type", "plain_question")

    def test_an_unreadable_request(self):
        (self.panel / "codex.request.json").write_bytes(b"{")
        self.refused(code=5, says=["codex.request.json: cannot read JSON"])

    def requested(self, key, value, says):
        self.edit(self.lineup, lambda d: d["seats"][0].update({key: value}) if value else d["seats"][0].pop(key))
        self.refused(code=4, says=[f"codex.ask.json: run.{key}_requested: is ", says])

    def test_another_model(self):
        self.requested("model", "example-other", "asks for 'example-other'")

    def test_another_thinking_level(self):
        self.requested("thinking", "high", "asks for 'high'")

    def test_a_model_only_in_the_result(self):
        self.requested("model", None, "is 'example-large-1', the lineup file")

    def test_a_thinking_level_only_in_the_result(self):
        self.requested("thinking", None, "asks for nothing")

    def test_a_model_only_in_the_lineup(self):
        self.seat(1, model="example-small-1")
        self.refused(code=4, says="vibe.ask.json: run.model_requested: is not_requested, the lineup file")

    def test_a_thinking_level_only_in_the_lineup(self):
        self.seat(1, thinking="low")
        self.refused(code=4, says="vibe.ask.json: run.thinking_requested: is not_requested, the lineup file")

    def test_a_tool_without_thinking_levels(self):
        """Where ModelQuorum had no such option for the tool of the seat, the result says ``not_supported``."""
        old = '"thinking_requested":{"state":"not_requested"'
        for path in (self.panel / "vibe.ask.json", self.log):
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count(old), 1)
            path.write_text(text.replace(old, old.replace("not_requested", "not_supported")), encoding="utf-8")
        code, out = self.imp()
        self.assertEqual(code, 0, out)

    def through(self, ran, **asked):
        """The first seat asks for ``asked``, a route or a fallback list, and ran through the route ``ran``."""
        shutil.copy(EXAMPLE / "lineup.json", self.lineup)
        self.edit(self.lineup, lambda d: d["seats"][0].pop("model") if asked else None)
        self.seat(0, **asked)
        self.edit_log(CODEX, lambda d: d.update(route=ran) if ran else d.pop("route", None) and None)
        whole = {"id": ran, "tool": "codex", "model": "example-large-1", "data_class": "example"}
        self.edit(self.panel / "codex.ask.json", lambda d: d.update(route=whole) if ran else d.pop("route", None))

    def test_a_seat_through_its_route(self):
        """The model comes from the route, so it is not compared; which entry of a fallback list ran is not known."""
        for ran, asked in (("local", {"route": "local"}), ("remote", {"fallback": "review"})):
            with self.subTest(asked=asked):
                shutil.rmtree(self.home)
                self.setup_home()
                self.through(ran, **asked)
                code, out = self.imp()
                self.assertEqual(code, 0, out)
        self.seat(0, thinking="high")
        self.refused(code=4, says="codex.ask.json: run.thinking_requested")

    def test_a_seat_through_another_route(self):
        cases = (
            ("local", {"route": "remote"}, "is 'local', the lineup file", "asks for route 'remote'"),
            (None, {"route": "local"}, "is None, the lineup file", "asks for route 'local'"),
            (None, {"fallback": "review"}, "is None, the lineup file", "asks for fallback 'review'"),
            ("local", {}, "is 'local', the lineup file", "asks for none"),
        )
        for ran, asked, there, wanted in cases:
            with self.subTest(ran=ran, asked=asked):
                self.through(ran, **asked)
                self.refused(code=4, says=[f"{self.log}: run {CODEX} of seat codex: route: {there}", wanted])


class ResultForms(FormsBase):
    def test_cut_off(self):
        file = self.panel / "codex.ask.json"
        file.write_bytes(file.read_bytes()[:-40])
        self.refused(code=5, says=[str(file), "cannot read JSON"])

    def test_deeply_nested(self):
        (self.panel / "codex.ask.json").write_bytes(b"[" * 200_000)
        self.refused(code=5, says=["codex.ask.json: cannot read JSON"])

    def test_no_result_of_modelquorum(self):
        (self.panel / "codex.ask.json").write_bytes(b"{}")
        self.refused(code=5, says="codex.ask.json: ")

    def test_a_run_without_a_log_line(self):
        self.edit_log(CODEX, lambda d: False)
        says = [
            f"{self.log}: run {CODEX} of seat codex: no line",
            "--log of modelquorum panel must point to",
            "runs_log",
        ]
        self.refused(code=5, says=says)

    def test_missing_without_a_text(self):
        for ending in (".ask.json", ".ask.txt"):
            (self.panel / f"vibe{ending}").unlink()
        self.refused(code=5, says="vibe.ask.json: missing, and vibe.ask.txt does not say that the seat was refused")

    def test_missing_with_the_text_of_a_result(self):
        (self.panel / "vibe.ask.json").unlink()
        self.refused(code=5, says="vibe.ask.json: missing, and vibe.ask.txt does not say that the seat was refused")

    def test_missing_with_a_refusal_and_a_log_line(self):
        line = next(x for x in self.log.read_text(encoding="utf-8").splitlines() if VIBE in x)
        self.refuse("vibe", VIBE)
        with open(self.log, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        self.refused(code=5, says=[str(self.log), "seat vibe has a line of this panel, but its result is missing"])


class LogForms(FormsBase):
    def test_missing(self):
        self.log.unlink()
        says = [f"{self.log}: cannot read the run log", "--log of modelquorum panel must point to", "runs_log"]
        self.refused(code=5, says=says)

    def test_missing_with_one_refused_seat(self):
        self.refuse("vibe", VIBE)
        self.log.unlink()
        self.refused(code=5, says=f"{self.log}: cannot read the run log")

    def test_a_line_without_a_panel(self):
        self.edit_log(CODEX, lambda d: d.pop("panel") and None)
        self.refused(code=5, says=[str(self.log), CODEX, "panel.id: the line names no panel"])

    def test_a_line_of_another_seat(self):
        self.edit_log(CODEX, lambda d: d["panel"].update(seat="vibe"))
        self.refused(code=4, says=[str(self.log), CODEX, "panel.seat: the line is that of seat 'vibe'"])

    def test_two_panels(self):
        self.edit_log(VIBE, lambda d: d["panel"].update(id=PANEL[:-1] + "2"))
        self.refused(code=4, says=[str(self.log), "panel.id: the seats name different ones"])

    def test_two_rounds(self):
        self.edit_log(VIBE, lambda d: d["panel"].update(round=2))
        self.refused(code=4, says=[str(self.log), "panel.round: the seats name different ones: [1, 2]"])

    def test_a_round_that_is_no_number(self):
        self.edit_log(VIBE, lambda d: d["panel"].update(round="1"))
        self.refused(code=5, says=[str(self.log), "panel.round: must be a round number, got '1'"])

    def test_two_different_lines_of_one_run(self):
        line = next(x for x in self.log.read_text(encoding="utf-8").splitlines() if CODEX in x)
        with open(self.log, "a", encoding="utf-8") as handle:
            handle.write(line.replace('"tokens"', '"other"') + "\n")
        self.refused(code=4, says=[str(self.log), f"conflicting log lines for {CODEX}"])


class NameForms(FormsBase):
    def bad(self, key, name):
        names = {"project": "Demo", key: name}
        extra = [x for k, v in names.items() if k != "project" for x in (f"--{k}", v)]
        self.refused(*extra, code=1, says=f"--{key}: {name!r} is no plain name", project=names["project"])

    def test_project_empty(self):
        self.bad("project", "")

    def test_project_with_a_slash(self):
        self.bad("project", "a/b")

    def test_project_with_an_umlaut(self):
        self.bad("project", "\u00dcbung")

    def test_package_empty(self):
        self.bad("package", "")

    def test_package_with_a_line_break(self):
        self.bad("package", "a\nb")
        self.bad("package", "a\n")

    def test_gate_empty(self):
        self.bad("gate", "")

    def test_gate_with_a_line_break(self):
        self.bad("gate", "a\nb")


class SettingsForms(FormsBase):
    def test_a_byte_order_mark(self):
        file = self.home / hr.SETTINGS_FILE
        file.write_bytes(b"\xef\xbb\xbf" + file.read_bytes())
        self.assertEqual(self.imp()[0], 0)

    def test_panel_dir_null(self):
        self.configure(panel_dir=None)
        self.refused(code=1, says=["house-rounds.json: panel_dir: must be an absolute path"])

    def test_session_link_true(self):
        self.configure(session_link=True)
        self.refused(code=1, says=["house-rounds.json: session_link"])

    def test_an_unreadable_catalog(self):
        self.configure(defect_classes=str(self.root / "none.json"))
        self.refused(code=2, says=["defect_classes", "none.json"])

    def test_no_settings(self):
        (self.home / hr.SETTINGS_FILE).unlink()
        self.refused(code=1, says=[str(self.home), "python -m modelledger init"])


if __name__ == "__main__":
    unittest.main()
