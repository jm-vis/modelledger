"""Tests for modelledger.session_link: ingest and look up the session of every call (P2c)."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from modelledger import session_link as sl
from modelledger.tests.scripted_reviewer import claude_result, codex_result, make_result

FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_sitzungsbeleg.py"
RIN = {"case_id": "x", "arm": "x", "title": "t", "diff": "d", "instructions": "i"}


class Linked(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / "log.jsonl"

    def spec(self, **table):
        (self.root / "table.json").write_text(json.dumps(table), encoding="utf-8")
        command = [sys.executable, str(FAKE), "--table", str(self.root / "table.json"), "--log", str(self.log)]
        return sl.normalize({"command": command})

    def logged(self):
        if not self.log.is_file():
            return []
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()]

    def run_file(self, name, calls):
        path = self.root / name
        path.write_text(json.dumps({"run_id": name, "calls": calls}), encoding="utf-8")
        return path

    @staticmethod
    def call(call_id, session, transcript="T/a.jsonl", **changes):
        result = claude_result(RIN, session=session, record={"transcript_path": transcript}, **changes)
        return {"call_id": call_id, "review_result": result}


class NormalizeTests(unittest.TestCase):
    def test_defaults_follow_the_agreed_command(self):
        """Unit: without a value, program, host, channel cli-print and time limit of the default apply."""
        spec = sl.normalize(None)
        self.assertEqual(spec["command"], ["python", "-m", "sitzungsbeleg"])
        self.assertEqual((spec["host"], spec["kanal"]), ("pc", "cli-print"))
        self.assertEqual(sl.normalize({"host": "h"})["host"], "h")

    def test_wrong_settings_are_value_errors(self):
        """Unit: unknown key, empty command list, wrong type and time limit zero are ValueError."""
        for bad in (
            {"colour": 1},
            {"command": []},
            {"command": "python"},
            {"command": [1]},
            {"host": ""},
            {"timeout_s": 0},
            {"timeout_s": True},
            "python",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sl.normalize(bad)

    def test_workdir_setting_defaults_to_null_with_five_keys(self):
        """Unit: without a value and with ``workdir`` null the setting has exactly five keys, ``workdir`` is null."""
        keys = {"command", "host", "kanal", "timeout_s", "workdir"}
        for given in (None, {"workdir": None}):
            with self.subTest(given=given):
                spec = sl.normalize(given)
                self.assertEqual(set(spec), keys)
                self.assertIsNone(spec["workdir"])

    def test_workdir_accepts_an_absolute_path_and_rejects_everything_else(self):
        """Unit: an absolute path is accepted; empty, relative, absolute with a null character and a number are
        ValueError."""
        with tempfile.TemporaryDirectory() as tmp:
            absolute = str(Path(tmp) / "a")
            self.assertEqual(sl.normalize({"workdir": absolute})["workdir"], absolute)
            for bad in ("", "relative/dir", absolute + "\0b", 1):
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError) as caught:
                        sl.normalize({"workdir": bad})
                    self.assertIn("session_link.workdir", str(caught.exception))

    def test_argument_lists(self):
        """Unit: the argument lists follow the contract of the session record word for word."""
        spec = sl.normalize({"command": ["prog"], "host": "pc"})
        self.assertEqual(
            sl.ingest_argv(spec, "T/a.jsonl"),
            [
                "prog",
                "ingest",
                "--quelle",
                "claude",
                "--datei",
                "T/a.jsonl",
                "--db",
                "--host",
                "pc",
                "--kanal",
                "cli-print",
            ],
        )
        self.assertEqual(
            sl.lookup_argv(spec, "s-1"), ["prog", "nachschlagen", "--uuid", "s-1", "--host", "pc", "--quelle", "claude"]
        )
        self.assertEqual(sl.ingest_argv(sl.normalize(None), "t")[0], sys.executable)


class LinkCallTests(Linked):
    def test_found_session_is_linked(self):
        """Integration: ingest, then lookup with id, host and source; exit 0 is linked."""
        result = sl.link_call(self.spec(lookup={"s-1": 0}), "s-1", "T/a.jsonl")
        self.assertEqual(result["status"], "linked")
        self.assertEqual([c["command"] for c in self.logged()], ["ingest", "nachschlagen"])
        self.assertEqual(self.logged()[1]["args"], ["--uuid", "s-1", "--host", "pc", "--quelle", "claude"])

    def test_lookup_exit_codes(self):
        """Integration: exit 1 is missing, exit 2 ambiguous, any other exit missing with the reason."""
        for code, status in ((1, "missing"), (2, "ambiguous"), (3, "missing")):
            with self.subTest(code=code):
                result = sl.link_call(self.spec(lookup={"s-1": code}), "s-1", "T/a.jsonl")
                self.assertEqual(result["status"], status)
                self.assertIn(str(code), result["reason"])

    def test_lookup_is_mandatory_even_when_ingest_reports_ok(self):
        """Integration: the ingest reports exit 0, the lookup finds nothing: missing (a storage error only as a
        warning)."""
        result = sl.link_call(self.spec(ingest={"a.jsonl": 0}, lookup={"s-1": 1}), "s-1", "T/a.jsonl")
        self.assertEqual(result["status"], "missing")

    def test_failed_ingest_does_not_stop_the_lookup(self):
        """Integration: an ingest with exit 1 is noted; if the lookup finds the session, it is linked."""
        result = sl.link_call(self.spec(ingest={"a.jsonl": 1}, lookup={"s-1": 0}), "s-1", "T/a.jsonl")
        self.assertEqual(result["status"], "linked")
        self.assertIn("ingest exit 1", result["reason"])
        self.assertEqual(len(self.logged()), 2)

    def test_missing_p2d_is_a_gap_not_a_false_ambiguity(self):
        """Integration: with an older program (no option for the channel, no lookup command) the usage error exit 2 is a
        missing, never ambiguous."""
        result = sl.link_call(self.spec(p2d_missing=True), "s-1", "T/a.jsonl")
        self.assertEqual(result["status"], "missing")
        self.assertIn("not available", result["reason"])

    def test_no_transcript_means_skipped_without_a_process(self):
        """Unit: without a transcript path or an id no subprocess is started: skipped with the reason."""
        spec = self.spec()
        for session, transcript in (("s-1", None), (None, "T/a.jsonl")):
            with self.subTest(session=session):
                result = sl.link_call(spec, session, transcript)
                self.assertEqual(result["status"], "skipped")
                self.assertTrue(result["reason"])
        self.assertEqual(self.logged(), [])

    def test_timeout_and_unstartable_program_are_missing(self):
        """Integration: a timeout and a program that cannot be started are missing with the reason."""
        slow = sl.normalize({**self.spec(sleep=3), "timeout_s": 1})
        self.assertEqual(sl.link_call(slow, "s-1", "T/a.jsonl")["status"], "missing")
        absent = sl.normalize({"command": [str(self.root / "no-such-program")]})
        result = sl.link_call(absent, "s-1", "T/a.jsonl")
        self.assertEqual(result["status"], "missing")
        self.assertIn("cannot start", result["reason"])


class WorkdirTests(Linked):
    """``session_link.workdir``: the session program starts in that directory, else in ``WORKDIR``; the calling process
    runs in a third directory, so only the setting or the default can explain what the program reports."""

    PROGRAM = (
        "import json, pathlib, sys\n"
        "with open(sys.argv[1], 'a', encoding='utf-8') as handle:\n"
        "    handle.write(json.dumps([sys.argv[2], str(pathlib.Path.cwd())]) + '\\n')\n"
    )

    def setUp(self):
        super().setUp()
        self.proc, self.work = self.root / "proc", self.root / "work"
        self.proc.mkdir()
        self.work.mkdir()
        self.protocol = self.root / "protocol.jsonl"
        self.command = [sys.executable, "-c", self.PROGRAM, str(self.protocol)]
        before = Path.cwd()
        os.chdir(self.proc)
        self.addCleanup(os.chdir, before)

    def protocol_dirs(self):
        lines = self.protocol.read_text(encoding="utf-8").splitlines()
        return [(name, Path(where).resolve()) for name, where in (json.loads(x) for x in lines)]

    def test_set_workdir_is_the_directory_of_ingest_and_lookup(self):
        """Integration: with ``workdir`` set, ingest and lookup each run in the test folder, not in the folder of the
        process or of the clone."""
        spec = sl.normalize({"command": self.command, "workdir": str(self.work)})
        self.assertEqual(sl.link_call(spec, "s-1", "T/a.jsonl")["status"], "linked")
        self.assertEqual(self.protocol_dirs(), [("ingest", self.work.resolve()), ("nachschlagen", self.work.resolve())])
        self.assertNotEqual(self.work.resolve(), sl.WORKDIR.resolve())

    def test_without_workdir_both_calls_start_in_the_default_directory(self):
        """Integration: without the key, ingest and lookup run in ``WORKDIR``, not in the folder of the calling
        process."""
        spec = sl.normalize({"command": self.command})
        self.assertEqual(sl.link_call(spec, "s-1", "T/a.jsonl")["status"], "linked")
        self.assertEqual(
            self.protocol_dirs(), [("ingest", sl.WORKDIR.resolve()), ("nachschlagen", sl.WORKDIR.resolve())]
        )
        self.assertNotEqual(Path.cwd().resolve(), sl.WORKDIR.resolve())

    def test_absent_workdir_is_a_start_failure_not_an_abort(self):
        """Integration: the same call with an absolute ``workdir`` that does not exist is missing, reason ``cannot start
        the ingest program``."""
        spec = sl.normalize({"command": self.command, "workdir": str(self.work)})
        self.assertEqual(sl.link_call(spec, "s-1", "T/a.jsonl")["status"], "linked")
        absent = sl.normalize({"command": self.command, "workdir": str(self.root / "no-such-dir")})
        result = sl.link_call(absent, "s-1", "T/a.jsonl")
        self.assertEqual(result["status"], "missing")
        self.assertTrue(result["reason"].startswith("cannot start the ingest program: "), result["reason"])

    def test_runner_with_two_parameters_stays_valid_without_workdir(self):
        """Unit: without ``workdir`` the stand-in gets exactly two arguments; with ``workdir`` also the folder."""
        seen = []

        def two(argv, timeout_s):
            seen.append((len(argv), timeout_s))
            return 0, "", ""

        self.assertEqual(sl.link_call(sl.normalize({"command": ["prog"]}), "s-1", "T/a.jsonl", two)["status"], "linked")
        self.assertEqual(len(seen), 2)
        got = []
        spec = sl.normalize({"command": ["prog"], "workdir": str(self.work)})
        sl.link_call(spec, "s-1", "T/a.jsonl", lambda argv, timeout_s, workdir: got.append(workdir) or (0, "", ""))
        self.assertEqual(got, [str(self.work), str(self.work)])


class LinkRunFileTests(Linked):
    def test_run_file_gets_session_link_per_call(self):
        """Integration: one entry per call with a start record; the run is linked when all are linked."""
        path = self.run_file("r.json", [self.call("c1", "s-1"), self.call("c2", "s-2", "T/b.jsonl")])
        link = sl.link_run_file(path, self.spec(lookup={"s-1": 0, "s-2": 0}))
        self.assertEqual(link["status"], "linked")
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored["session_link"], link)
        self.assertEqual(
            [(c["call_id"], c["status"], c["expected"]) for c in link["calls"]],
            [("c1", "linked", True), ("c2", "linked", True)],
        )
        self.assertEqual(stored["run_id"], "r.json")

    def test_worst_call_decides_the_run(self):
        """Unit: one missing call makes the run missing, ambiguous comes before linked."""
        path = self.run_file("r.json", [self.call("c1", "s-1"), self.call("c2", "s-2")])
        self.assertEqual(sl.link_run_file(path, self.spec(lookup={"s-1": 0, "s-2": 1}))["status"], "missing")
        self.assertEqual(sl.link_run_file(path, self.spec(lookup={"s-1": 0, "s-2": 2}))["status"], "ambiguous")

    def test_call_without_start_record_expects_no_session(self):
        """Unit: a replay call without a start record expects no session: run skipped, no subprocess."""
        replay = make_result(RIN, start_record=None)
        path = self.run_file("r.json", [{"call_id": "c1", "review_result": replay}])
        link = sl.link_run_file(path, self.spec())
        self.assertEqual(link["status"], "skipped")
        self.assertFalse(link["calls"][0]["expected"])
        self.assertEqual(self.logged(), [])

    def test_call_without_transcript_is_expected_but_skipped(self):
        """Unit: a Claude call without a transcript path stays expected and counts as a gap (skipped)."""
        path = self.run_file("r.json", [self.call("c1", "s-1", transcript=None)])
        link = sl.link_run_file(path, self.spec())
        self.assertEqual((link["status"], link["calls"][0]["expected"]), ("skipped", True))


class SourcePerReviewerTests(Linked):
    """P3a: the source of the session record follows the reviewer (claude: transcript, codex: rollout file)."""

    @staticmethod
    def codex_call(call_id, session, rollout="R/rollout-1.jsonl"):
        result = codex_result(RIN, session=session, record={"transcript_path": rollout, "rollout_path": rollout})
        return {"call_id": call_id, "review_result": result}

    def test_codex_argument_lists_name_the_source(self):
        """Unit: ingest and nachschlagen build --quelle codex with the rollout path; without a value it stays claude."""
        spec = sl.normalize({"command": ["prog"], "host": "pc"})
        self.assertEqual(
            sl.ingest_argv(spec, "R/rollout-1.jsonl", "codex"),
            [
                "prog",
                "ingest",
                "--quelle",
                "codex",
                "--datei",
                "R/rollout-1.jsonl",
                "--db",
                "--host",
                "pc",
                "--kanal",
                "cli-print",
            ],
        )
        self.assertEqual(
            sl.lookup_argv(spec, "t-1", "codex"),
            ["prog", "nachschlagen", "--uuid", "t-1", "--host", "pc", "--quelle", "codex"],
        )
        self.assertEqual(sl.ingest_argv(spec, "T")[3], "claude")
        self.assertEqual(sl.lookup_argv(spec, "s")[-1], "claude")

    def test_codex_call_is_linked_through_the_staged_program_with_the_codex_source(self):
        """Integration: a Codex call is linked with --quelle codex and the rollout path from the start record; a Claude
        call in the same run stays with claude."""
        path = self.run_file("r.json", [self.codex_call("c1", "t-1"), self.call("c2", "s-2")])
        link = sl.link_run_file(path, self.spec(lookup={"t-1": 0, "s-2": 0}))
        self.assertEqual(link["status"], "linked")
        logged = self.logged()
        self.assertEqual(
            [(x["command"], x["args"][x["args"].index("--quelle") + 1]) for x in logged],
            [("ingest", "codex"), ("nachschlagen", "codex"), ("ingest", "claude"), ("nachschlagen", "claude")],
        )
        self.assertEqual(logged[0]["args"][logged[0]["args"].index("--datei") + 1], "R/rollout-1.jsonl")
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored["session_link"]["calls"][0]["transcript"], "R/rollout-1.jsonl")

    def test_modelquorum_calls_follow_the_guest_tool(self):
        """Integration (D): a call through ModelQuorum takes the source from the guest tool: codex gives ``--quelle
        codex``, claude ``--quelle claude`` (each with the path of the session file from the start record), vibe has no
        source and stays without a subprocess."""
        for provider, source in (("modelquorum-codex", "codex"), ("modelquorum-claude", "claude")):
            with self.subTest(provider=provider):
                self.log.unlink(missing_ok=True)
                result = make_result(RIN, session="t-1", provider=provider)
                path = self.run_file("r.json", [{"call_id": "c1", "review_result": result}])
                self.assertEqual(sl.link_run_file(path, self.spec(lookup={"t-1": 0}))["status"], "linked")
                logged = self.logged()
                self.assertEqual(
                    [(x["command"], x["args"][x["args"].index("--quelle") + 1]) for x in logged],
                    [("ingest", source), ("nachschlagen", source)],
                )
                self.assertEqual(logged[0]["args"][logged[0]["args"].index("--datei") + 1], "R/rollout.jsonl")
        self.log.unlink(missing_ok=True)
        vibe = make_result(RIN, session="t-1", provider="modelquorum-vibe")
        path = self.run_file("r.json", [{"call_id": "c1", "review_result": vibe}])
        link = sl.link_run_file(path, self.spec())
        self.assertEqual((link["status"], link["calls"][0]["expected"]), ("skipped", False))
        self.assertEqual(self.logged(), [])

    def test_missing_codex_session_is_missing(self):
        """Integration: if the lookup does not find the Codex session, the run is missing."""
        path = self.run_file("r.json", [self.codex_call("c1", "t-1")])
        self.assertEqual(sl.link_run_file(path, self.spec(lookup={"t-1": 1}))["status"], "missing")

    def test_model_interface_has_no_session_source(self):
        """Unit: a call of the model interface expects no session (skipped: no session source), no subprocess."""
        result = make_result(RIN, record={"transcript_path": None}, provider="openai-compat")
        path = self.run_file("r.json", [{"call_id": "c1", "review_result": result}])
        link = sl.link_run_file(path, self.spec())
        self.assertEqual(link["status"], "skipped")
        self.assertFalse(link["calls"][0]["expected"])
        self.assertIn("no session source", link["calls"][0]["reason"])
        self.assertEqual(self.logged(), [])

    def test_codex_call_without_rollout_is_expected_but_skipped(self):
        """Unit: a Codex call without a rollout path stays expected and counts as a gap."""
        path = self.run_file("r.json", [self.codex_call("c1", "t-1", rollout=None)])
        link = sl.link_run_file(path, self.spec())
        self.assertEqual((link["status"], link["calls"][0]["expected"]), ("skipped", True))


class ModelQuorumSourceTests(Linked):
    """M2b: a call over ``modelquorum`` with codex has the session source ``codex``; with vibe it has none."""

    @staticmethod
    def mq_call(provider, transcript="R/session.jsonl"):
        result = make_result(RIN, session="t-1", record={"transcript_path": transcript}, provider=provider)
        return {"call_id": "c1", "review_result": result}

    def link(self, provider, transcript="R/session.jsonl"):
        calls = []

        def runner(argv, timeout_s):
            calls.append(argv)
            return 0, "", ""

        path = self.run_file("r.json", [self.mq_call(provider, transcript)])
        return sl.link_run_file(path, sl.normalize({"command": ["prog"]}), runner), calls

    def test_d8_modelquorum_codex_is_linked_with_the_codex_source(self):
        """D8: the provider ``modelquorum-codex`` with start record, session and path is expected and linked; both calls
        carry ``--quelle codex``, the first ``--datei`` with the path."""
        link, calls = self.link("modelquorum-codex")
        self.assertEqual((link["calls"][0]["expected"], link["calls"][0]["status"]), (True, "linked"))
        self.assertEqual(len(calls), 2)
        self.assertEqual([argv[argv.index("--quelle") + 1] for argv in calls], ["codex", "codex"])
        self.assertEqual(calls[0][calls[0].index("--datei") + 1], "R/session.jsonl")

    def test_d8_modelquorum_codex_without_a_path_is_expected_but_skipped(self):
        """D8: the same call without ``transcript_path`` is expected, ``skipped`` with ``no transcript path``, without a
        call of the program."""
        link, calls = self.link("modelquorum-codex", None)
        self.assertEqual(
            (link["calls"][0]["expected"], link["calls"][0]["status"], link["calls"][0]["reason"]),
            (True, "skipped", "no transcript path"),
        )
        self.assertEqual(calls, [])

    def test_d8_modelquorum_vibe_has_no_session_source(self):
        """D8: the provider ``modelquorum-vibe`` with a start record is not expected, ``skipped`` with ``no session
        source``, without a call of the program."""
        link, calls = self.link("modelquorum-vibe")
        self.assertEqual(
            (link["calls"][0]["expected"], link["calls"][0]["status"], link["calls"][0]["reason"]),
            (False, "skipped", "no session source"),
        )
        self.assertEqual(calls, [])

    def test_cl10_modelquorum_claude_is_linked_with_the_claude_source(self):
        """CL10: the provider ``modelquorum-claude`` with start record, session and path is expected and linked; both
        calls carry ``--quelle claude``, the first ``--datei`` with the path."""
        link, calls = self.link("modelquorum-claude")
        self.assertEqual((link["calls"][0]["expected"], link["calls"][0]["status"]), (True, "linked"))
        self.assertEqual(len(calls), 2)
        self.assertEqual([argv[argv.index("--quelle") + 1] for argv in calls], ["claude", "claude"])
        self.assertEqual(calls[0][calls[0].index("--datei") + 1], "R/session.jsonl")

    def test_cl10_modelquorum_claude_without_a_path_is_expected_but_skipped(self):
        """CL10: the same call without ``transcript_path`` is expected, ``skipped`` with ``no transcript path``, without
        a call of the program."""
        link, calls = self.link("modelquorum-claude", None)
        self.assertEqual(
            (link["calls"][0]["expected"], link["calls"][0]["status"], link["calls"][0]["reason"]),
            (True, "skipped", "no transcript path"),
        )
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
