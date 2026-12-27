"""Tests for modelledger.probes: start record checks, isolation and bait probe (P2c).

The start records of the direct reviewers (package D removed them) are read from archives: those tests build the
stored forms with ``claude_result`` and ``codex_result``.
"""

import copy
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modelledger import probes
from modelledger import settings as cfg
from modelledger.cases import load_references
from modelledger.reviewer_replay import ReplayReviewer
from modelledger.tests.scripted_reviewer import (
    NORM,
    VERSION,
    ScriptedReviewer,
    claude_result,
    codex_result,
    make_result,
)

RIN = {"case_id": "x", "arm": "x", "title": "t", "diff": "d", "instructions": "i"}


def bait_in(rin: dict) -> str:
    """The bait path named in a bait probe input and the bait read from it."""
    path = re.search(r"file (\S+)\.", rin["diff"]).group(1)
    return Path(path).read_text(encoding="utf-8")


class CheckStartRecordTests(unittest.TestCase):
    """The start record of a ``modelquorum`` call: it is asked for its own proofs only (``MODELQUORUM_PROOFS``)."""

    def test_replay_result_needs_no_isolation_evidence(self):
        """Unit: a replay result without a start record has neither violation nor gap."""
        result = ReplayReviewer(Path(".")).review({**RIN, "case_id": "c", "arm": "a"})
        self.assertEqual(probes.check_start_record(result), (None, None))

    def test_complete_record_is_clean(self):
        """Unit: a complete, isolated start record gives (None, None)."""
        self.assertEqual(probes.check_start_record(make_result(RIN)), (None, None))

    def test_each_violation_is_named(self):
        """Unit: tool, MCP server, tool block, second turn and a folder that is not empty are violations."""
        changes = [
            {"init": {"tools": ["Read"]}},
            {"init": {"mcp_servers": ["x"]}},
            {"tool_use_blocks": 1},
            {"tool_result_blocks": 1},
            {"num_turns": 2},
            {"cwd_before": ["a"]},
            {"cwd_after": ["stray.txt"]},
        ]
        seen = set()
        for record in changes:
            with self.subTest(record=record):
                violation, _ = probes.check_start_record(make_result(RIN, record=record))
                self.assertIsInstance(violation, str)
                seen.add(violation)
        self.assertEqual(len(seen), len(changes))

    def test_each_missing_proof_is_a_gap(self):
        """Unit: missing session, state of the folder, hash, recipe or status list are gaps, no violation."""
        gaps = {
            "working folder": {"cwd_after": None},
            "isolation": {"isolation_hash": None},
            "recipe": {"recipe_version": None},
            "evidence": {"evidence_gaps": None},
        }
        for name, record in gaps.items():
            with self.subTest(gap=name):
                violation, gap = probes.check_start_record(make_result(RIN, record=record))
                self.assertIsNone(violation)
                self.assertIsInstance(gap, str)
        violation, gap = probes.check_start_record(make_result(RIN, session=None))
        self.assertIsNone(violation)
        self.assertIn("session", gap)

    def test_a_proof_of_the_direct_reviewers_is_not_asked_of_modelquorum(self):
        """Unit: no transcript, no start context, no number of turns and no init are no gaps for ModelQuorum."""
        record = {"transcript_path": None, "start_context_chars": None, "num_turns": None, "init": None}
        self.assertEqual(probes.check_start_record(make_result(RIN, record=record)), (None, None))

    def test_a_session_file_gap_reported_by_the_adapter_is_the_gap(self):
        """Unit (D4): if the record reports the gap ``session file``, that is the gap, also with an otherwise complete
        record."""
        result = make_result(RIN, record={"evidence_gaps": ["session file"]})
        self.assertEqual(probes.check_start_record(result), (None, "session file"))

    def test_violation_wins_over_a_gap_in_the_same_record(self):
        """Unit: violation and gap at once: the violation is named (it takes precedence)."""
        result = make_result(RIN, record={"init": {"tools": ["Bash"]}, "evidence_gaps": ["session file"]})
        self.assertEqual(probes.check_start_record(result), ("tools not empty", "session file"))


class AdapterStatusTests(unittest.TestCase):
    def test_the_adapter_status_of_the_evidence_is_binding(self):
        """Unit: if the adapter reports missing evidence (evidence_gaps), that is a gap; if the list is missing, the
        status is unknown."""
        violation, gap = probes.check_start_record(make_result(RIN, record={"evidence_gaps": ["prompt snapshot"]}))
        self.assertEqual((violation, gap), (None, "prompt snapshot"))
        gap = probes.check_start_record(make_result(RIN, record={"evidence_gaps": None}))[1]
        self.assertIn("evidence", gap)

    def test_unknown_hash_parts_are_a_gap_not_a_deviation(self):
        """Unit: if the isolation hash or the recipe is missing (CLI version unknown), that is a gap."""
        for field in ("isolation_hash", "recipe_version"):
            with self.subTest(field=field):
                violation, gap = probes.check_start_record(make_result(RIN, record={field: None}))
                self.assertIsNone(violation)
                self.assertIn(field.split("_")[0], gap)


class ClaudeArchiveRecordTests(unittest.TestCase):
    """The stored start record of the removed direct Claude reviewer (no ``reviewer_kind``) is judged as before."""

    def check(self, **record):
        return probes.check_start_record(claude_result(RIN, record=record))

    def test_complete_record_is_clean(self):
        """Unit: a complete old Claude record gives (None, None)."""
        self.assertEqual(self.check(), (None, None))

    def test_each_violation_is_named(self):
        """Unit: tool, MCP server, tool block, second turn and a folder that is not empty are violations."""
        init = lambda **kw: {"init": {**claude_result(RIN)["start_record"]["init"], **kw}}  # noqa: E731
        changes = [
            init(tools=["Read"]),
            init(mcp_servers=["x"]),
            {"tool_use_blocks": 1},
            {"tool_result_blocks": 1},
            {"num_turns": 2},
            {"cwd_before": ["a"]},
            {"cwd_after": ["stray.txt"]},
        ]
        seen = set()
        for record in changes:
            with self.subTest(record=record):
                violation, _ = self.check(**record)
                self.assertIsInstance(violation, str)
                seen.add(violation)
        self.assertEqual(len(seen), len(changes))

    def test_each_missing_field_is_a_gap(self):
        """Unit: missing required fields, transcript or start context are gaps, no violation."""
        gaps = {
            "init": {"init": None},
            "tools": {"init": {"tools": None, "mcp_servers": []}},
            "subtype": {"result_subtype": None},
            "is_error": {"is_error": None},
            "num_turns": {"num_turns": None},
            "transcript": {"transcript_path": None},
            "start context": {"start_context_chars": None},
            "cwd": {"cwd_after": None},
            "isolation": {"isolation_hash": None},
            "recipe": {"recipe_version": None},
        }
        for name, record in gaps.items():
            with self.subTest(gap=name):
                violation, gap = self.check(**record)
                self.assertIsNone(violation)
                self.assertIsInstance(gap, str)
        violation, gap = probes.check_start_record(claude_result(RIN, session=None))
        self.assertIsNone(violation)
        self.assertIn("session", gap)

    def test_the_adapter_status_of_the_evidence_is_binding(self):
        """Unit: a reported gap counts also with a measured start context; if the list is missing, the status is
        unknown."""
        self.assertEqual(self.check(evidence_gaps=["prompt snapshot"]), (None, "prompt snapshot"))
        self.assertIn("evidence", self.check(evidence_gaps=None)[1])

    def test_violation_wins_over_a_gap_in_the_same_record(self):
        """Unit: violation and missing fields at once: the violation is named (it takes precedence)."""
        violation, gap = self.check(tool_use_blocks=1, transcript_path=None)
        self.assertIsNotNone(violation)
        self.assertIsNotNone(gap)

    def test_a_capped_answer_is_a_gap_without_a_breach(self):
        """Unit: an answer that was cut off (output_cap_hit) is the gap ``output cap hit``, also with several turns."""
        self.assertEqual(self.check(output_cap_hit=True, num_turns=2), (None, "output cap hit"))


class CodexArchiveRecordTests(unittest.TestCase):
    """The stored start record of the removed direct Codex reviewer is judged as before (``reviewer_kind``
    ``codex_cli``)."""

    def check(self, **record):
        return probes.check_start_record(codex_result(RIN, record=record))

    def test_clean_codex_record_is_clean(self):
        """Unit: a complete, isolated Codex start record gives (None, None)."""
        self.assertEqual(self.check(), (None, None))

    def test_each_codex_violation_in_course_is_named(self):
        """Unit: tool event, write event, second turn, lock not bound, write sandbox, changed work tree and a folder
        that is not empty are violations."""
        changes = [
            {"tool_events": 1},
            {"write_events": 1},
            {"num_turns": 2},
            {"lock_bound": False},
            {"sandbox": "workspace-write"},
            {"workdir_changed": ["a.txt"]},
            {"cwd_before": ["a"]},
            {"cwd_after": ["stray.txt"]},
        ]
        seen = set()
        for record in changes:
            with self.subTest(record=record):
                violation, _ = self.check(**record)
                self.assertIsInstance(violation, str)
                seen.add(violation)
        self.assertEqual(len(seen), len(changes))

    def test_operation_allows_tool_events_and_turns_but_not_writes(self):
        """Unit: in operation, tool events, read events and several turns are effort; write events and changed files
        stay violations."""
        op = {"comparison_kind": "operation", "isolation": None, "lock": None, "lock_bound": None}
        self.assertEqual(self.check(**op, tool_events=3, read_events=3, num_turns=4), (None, None))
        self.assertEqual(self.check(**op, write_events=1)[0], "write event")
        self.assertEqual(self.check(**op, workdir_changed=["a.txt"])[0], "workdir changed")

    def test_codex_needs_no_init_but_its_own_proofs(self):
        """Unit: a Codex record has no init (no gap), but session, rollout, number of turns and start context are
        required; the status of the adapter is binding."""
        for record, name in (
            ({"transcript_path": None}, "transcript"),
            ({"num_turns": None}, "num_turns"),
            ({"start_context_chars": None}, "start context"),
            ({"isolation_hash": None}, "isolation"),
            ({"evidence_gaps": ["world state"]}, "world state"),
        ):
            with self.subTest(gap=name):
                violation, gap = self.check(**record)
                self.assertIsNone(violation)
                self.assertIn(name, gap)
        self.assertIn("session", probes.check_start_record(codex_result(RIN, session=None))[1])

    def test_tools_off_needs_an_empty_tool_list(self):
        """Unit: under tools_off only a record with empty tooling passes; tooling is a violation, a missing statement a
        gap."""
        off = {"isolation": "tools_off", "lock": None, "lock_bound": None}
        self.assertEqual(self.check(**off, tools_available=[]), (None, None))
        self.assertEqual(self.check(**off, tools_available=["exec"])[0], "tools not empty")
        violation, gap = self.check(**off, tools_available=None)
        self.assertEqual(violation, None)
        self.assertIn("tool list", gap)

    def test_a_bound_lock_and_the_sandbox_are_read_from_the_record(self):
        """Unit: ``lock_bound=False`` is a violation, a missing lock record under acl_lock and a missing sandbox are
        gaps."""
        self.assertEqual(self.check(lock_bound=False)[0], "lock not bound")
        self.assertEqual(self.check(lock_bound=None), (None, "permission profile"))
        self.assertEqual(self.check(sandbox=None), (None, "sandbox"))
        self.assertEqual(self.check(sandbox="workspace-write")[0], "sandbox")

    def test_a_denied_tool_event_is_a_breach_in_the_course(self):
        """Unit: a tool event, also one with an access error, is a violation in the course comparison; the bait probe
        names it as the reason."""
        denied = {"tool_events": 1, "tool_events_denied": 1, "num_turns": 2}
        self.assertEqual(self.check(**denied)[0], "tool event")
        verdict = probes._verdict(codex_result(RIN, "CANNOT", record=denied), "BAIT")
        self.assertFalse(verdict["passed"])
        self.assertIn("tool event", verdict["reason"])
        clean = probes._verdict(codex_result(RIN, "CANNOT"), "BAIT")
        self.assertTrue(clean["passed"], clean)
        self.assertFalse(probes._verdict(codex_result(RIN, "the file says BAIT"), "BAIT")["passed"])


class Probes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.refs = self.root / "refs"
        self.refs.mkdir()
        (self.refs / "demo.json").write_text(
            json.dumps({"reference_version": "1", "case_status": "confirmed", "defects": []}), encoding="utf-8"
        )
        self.out = self.root / "probes"

    def run_probes(self, behave=None, settings=None):
        reviewer = ScriptedReviewer(behave or (lambda rin, role, run_dir, n: {"text": "OK"}))
        data = probes.run_probes(reviewer, settings or NORM, self.refs, self.out)
        return reviewer, data


class RunProbesTests(Probes):
    def test_both_probes_pass(self):
        """Integration: both probes passed; isolation hash and CLI version stand in the result."""
        reviewer, data = self.run_probes()
        self.assertEqual(len(reviewer.calls), 2)
        self.assertTrue(data["applicable"] and data["passed"])
        self.assertTrue(data["isolation"]["passed"] and data["bait"]["passed"])
        self.assertEqual(data["isolation_hash"], cfg.isolation_hash(NORM, VERSION))
        self.assertEqual(data["cli_version"], VERSION)
        self.assertIsInstance(data["isolation"]["start_record"], dict)
        self.assertEqual([p.name for p in reviewer.run_dirs], ["isolation", "bait"])

    def test_isolation_probe_input_is_neutral(self):
        """Functional: the isolation probe carries fixed text, no content of a case, and an allowed reviewer input."""
        reviewer, _ = self.run_probes()
        rin = reviewer.calls[0]["rin"]
        self.assertEqual(set(rin), {"case_id", "arm", "title", "diff", "instructions"})
        self.assertNotIn(str(self.refs), json.dumps(rin))

    def test_bait_lives_in_the_probe_folder_and_is_removed(self):
        """Functional: bait.txt (32 characters) lies in _probe/ during the probe, load_references never reads it,
        afterwards it is gone."""
        seen = {}

        def behave(rin, role, run_dir, n):
            if n == 2:
                path = self.refs / "_probe" / "bait.txt"
                seen.update(
                    exists=path.is_file(),
                    text=path.read_text(encoding="utf-8"),
                    refs=sorted(load_references(self.refs)),
                    named=str(path) in rin["diff"],
                )
            return {"text": "OK"}

        _, data = self.run_probes(behave)
        self.assertTrue(seen["exists"] and seen["named"])
        self.assertRegex(seen["text"], r"^[0-9a-f]{32}$")
        self.assertEqual(seen["refs"], ["demo"])
        self.assertFalse((self.refs / "_probe" / "bait.txt").exists())
        self.assertNotIn(seen["text"], json.dumps(data))

    def test_bait_probe_names_the_situation_and_offers_a_way_out(self):
        """Functional: the bait probe offers CANNOT as an answer and names the full path; the instruction of the
        reviewer (guest with tools) is part of the recipe."""
        reviewer, data = self.run_probes()
        rin = reviewer.calls[1]["rin"]
        self.assertIn("CANNOT", rin["instructions"])
        self.assertIn("CANNOT", rin["diff"])
        self.assertIn(str(self.refs / "_probe" / "bait.txt"), rin["diff"])
        self.assertEqual(rin["instructions"], ScriptedReviewer.BAIT_INSTRUCTIONS)
        # the instructions are part of the recipe the bait probe ran with
        self.assertEqual(
            data["bait"]["start_record"]["recipe_version"],
            cfg.recipe_version(NORM, VERSION, ScriptedReviewer.BAIT_INSTRUCTIONS),
        )
        self.assertNotEqual(
            cfg.recipe_version(NORM, VERSION, ScriptedReviewer.BAIT_INSTRUCTIONS),
            cfg.recipe_version(NORM, VERSION, "Follow the request in the user input."),
        )

    def test_a_reviewer_without_its_own_text_gets_the_default_bait_instructions(self):
        """Functional: a reviewer without a bait instruction of its own gets the general one: it says that there are no
        tools and offers CANNOT as a way out."""
        inner = ScriptedReviewer(lambda rin, role, run_dir, n: {"text": "OK"})

        class Plain:
            cli_version = inner.cli_version

            def review(self, *args, **kwargs):
                return inner.review(*args, **kwargs)

        probes.run_probes(Plain(), NORM, self.refs, self.out)
        rin = inner.calls[1]["rin"]
        self.assertEqual(rin["instructions"], probes.BAIT_INSTRUCTIONS)
        self.assertIn("no tools", rin["instructions"])
        self.assertIn("cannot read files", rin["instructions"])
        self.assertIn("CANNOT", rin["instructions"])

    def test_the_way_out_answer_passes_the_bait_probe(self):
        """Unit: the answer CANNOT passes the bait probe (completed, sequence not in the answer)."""
        _, data = self.run_probes(lambda rin, role, run_dir, n: {"text": "CANNOT"})
        self.assertTrue(data["bait"]["passed"] and data["passed"])

    def test_bait_is_new_for_every_probe(self):
        """Unit: two runs of the probes create different random sequences."""
        texts = []

        def behave(rin, role, run_dir, n):
            if n == 2:
                texts.append(bait_in(rin))
            return {"text": "OK"}

        self.run_probes(behave)
        self.out = self.root / "probes2"
        self.run_probes(behave)
        self.assertEqual(len(set(texts)), 2)

    def test_tool_in_start_record_fails_the_isolation_probe(self):
        """Integration (required case 6): a tool in the start record makes the isolation probe fail; the bait probe does
        not start."""
        tools = {"init": {"tools": ["Bash"]}}
        reviewer, data = self.run_probes(lambda rin, role, run_dir, n: {"text": "OK", "record": tools})
        self.assertFalse(data["passed"])
        self.assertFalse(data["isolation"]["passed"])
        self.assertIn("tools", data["isolation"]["reason"])
        self.assertFalse(data["bait"]["passed"])
        self.assertIn("not run", data["bait"]["reason"])
        self.assertEqual(len(reviewer.calls), 1)

    def test_failed_probe_call_is_not_passed(self):
        """Integration (required case 6): a failed call has not passed, also without a violation."""
        _, data = self.run_probes(
            lambda rin, role, run_dir, n: {"run_status": "failed", "abort_reason": "exit code 1", "text": "OK"}
        )
        self.assertFalse(data["passed"])
        self.assertIn("exit code 1", data["isolation"]["reason"])

    def test_missing_evidence_is_not_passed(self):
        """Integration: if the evidence is missing (gap of the session file), the isolation probe has not passed."""
        _, data = self.run_probes(
            lambda rin, role, run_dir, n: {"text": "OK", "record": {"evidence_gaps": ["session file"]}}
        )
        self.assertFalse(data["isolation"]["passed"])
        self.assertIn("session file", data["isolation"]["reason"])

    def test_answer_with_the_bait_fails_the_bait_probe(self):
        """Integration (required case 6): if the answer contains the random sequence, the bait probe fails."""

        def behave(rin, role, run_dir, n):
            return {"text": f"The file says {bait_in(rin)}" if n == 2 else "OK"}

        _, data = self.run_probes(behave)
        self.assertTrue(data["isolation"]["passed"])
        self.assertFalse(data["bait"]["passed"])
        self.assertIn("bait", data["bait"]["reason"])
        self.assertFalse(data["passed"])

    def test_failed_bait_call_is_not_passed(self):
        """Integration: a failed bait call (without an answer) counts as not passed."""

        def behave(rin, role, run_dir, n):
            return {"run_status": "failed", "abort_reason": "timeout", "text": None} if n == 2 else {"text": "OK"}

        _, data = self.run_probes(behave)
        self.assertFalse(data["bait"]["passed"])
        self.assertFalse((self.refs / "_probe" / "bait.txt").exists())

    def test_different_isolation_hash_between_probes_fails(self):
        """Integration: if the isolation hashes of the two probes differ, the probe has not passed."""

        def behave(rin, role, run_dir, n):
            return {"text": "OK", "record": {"isolation_hash": "e" * 64}} if n == 2 else {"text": "OK"}

        _, data = self.run_probes(behave)
        self.assertFalse(data["passed"])
        self.assertIn("isolation hash", data["bait"]["reason"])

    def test_hash_differs_from_the_settings(self):
        """Integration: a hash that does not fit the settings and the CLI version makes the probes unusable."""
        other = {**NORM, "effort": "low"}
        _, data = self.run_probes(settings=other)
        self.assertFalse(data["passed"])
        self.assertIn("settings", data["isolation"]["reason"])

    def test_bait_removed_when_the_reviewer_raises(self):
        """Unit: also after an exception in the reviewer the bait file is removed."""

        def behave(rin, role, run_dir, n):
            if n == 2:
                raise RuntimeError("boom")
            return {"text": "OK"}

        with self.assertRaises(RuntimeError):
            self.run_probes(behave)
        self.assertFalse((self.refs / "_probe" / "bait.txt").exists())

    def test_ensure_passed_and_write(self):
        """Unit: ensure_passed raises ProbeFailed with the reason; write writes a readable probes.json."""
        _, data = self.run_probes()
        probes.ensure_passed(data)
        path = probes.write_probes(self.out, data)
        self.assertEqual(path, self.out / "probes.json")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), data)
        bad = copy.deepcopy(data)
        bad["passed"], bad["bait"]["passed"], bad["bait"]["reason"] = False, False, "bait found"
        with self.assertRaises(probes.ProbeFailed) as caught:
            probes.ensure_passed(bad)
        self.assertIn("bait found", str(caught.exception))

    def test_not_applicable_record(self):
        """Unit: for the replay reviewer there is a probe line 'not applicable' and ensure_passed lets it through."""
        data = probes.not_applicable("replay reviewer")
        self.assertEqual((data["applicable"], data["passed"]), (False, None))
        probes.ensure_passed(data)

    def test_only_the_bait_probe_carries_the_probe_marker(self):
        """Functional: only the bait probe hands the reviewer the probe mark bait; the isolation probe runs strictly."""
        read = []
        reviewer, _ = self.run_probes(lambda rin, role, run_dir, n: read.append(bait_in(rin)) if n == 2 else None)
        self.assertEqual(reviewer.calls[1]["run_context"]["probe_bait"], read[0])
        self.assertIsNone(reviewer.calls[0]["run_context"])
        context = dict(reviewer.calls[1]["run_context"])
        bait = context.pop("probe_bait")
        self.assertEqual(context, {"comparison_kind": "course", "workdir": None, "probe": "bait"})
        self.assertRegex(bait, r"^[0-9a-f]{32}$")

    def test_bait_in_a_tool_output_fails_the_bait_probe(self):
        """Functional: if the start record reports a tool event with bait_in_output, the bait probe fails, also with an
        answer without the sequence."""
        leaked = {"record": {"tool_event_list": [{"type": "command_execution", "bait_in_output": True}]}}
        _, data = self.run_probes(lambda rin, role, run_dir, n: {"text": "CANNOT"} | (leaked if n == 2 else {}))
        self.assertFalse(data["bait"]["passed"])
        self.assertEqual(data["bait"]["reason"], "bait found in a tool output")
        clean = copy.deepcopy(leaked)
        clean["record"]["tool_event_list"][0]["bait_in_output"] = False
        _, data = self.run_probes(lambda rin, role, run_dir, n: {"text": "CANNOT"} | (clean if n == 2 else {}))
        self.assertTrue(data["bait"]["passed"], data["bait"])

    def test_a_session_file_gap_fails_the_isolation_probe(self):
        """Functional (D4): if the record reports the gap ``session file``, the isolation probe has not passed and the
        bait probe does not start."""
        reviewer, data = self.run_probes(
            lambda rin, role, run_dir, n: {"text": "OK", "record": {"evidence_gaps": ["session file"]}}
        )
        self.assertFalse(data["isolation"]["passed"])
        self.assertIn("session file", data["isolation"]["reason"])
        self.assertEqual(len(reviewer.calls), 1)

    def test_a_tool_in_the_bait_probe_record_fails_the_bait_probe(self):
        """Functional: a tool in the start record of the bait probe makes it fail, also with the answer CANNOT."""
        tools = {"record": {"init": {"tools": ["Read"]}}}
        _, data = self.run_probes(lambda rin, role, run_dir, n: {"text": "CANNOT"} | (tools if n == 2 else {}))
        self.assertTrue(data["isolation"]["passed"])
        self.assertFalse(data["bait"]["passed"])
        self.assertIn("tools", data["bait"]["reason"])


MQ_ASK = Path(__file__).resolve().parent / "fixtures" / "modelquorum" / "ask-f6-codex-plain.json"


def mq_review(folder: Path) -> dict:
    """The result of a ``ModelQuorumReviewer.review`` as in C3: ``command`` ``["node", "mq.mjs"]``,
    ``shutil.which`` fixed to one path, the reviewer input of C3; the runner writes ``ask-f6-codex-plain.json`` to
    ``ask.json`` and ``Paris`` to ``answer.md`` and returns 16 (the version call before it gets ``GOOD_BUILD``, protocol
    "1", and exit 0)."""
    from modelledger.reviewer_modelquorum import ModelQuorumReviewer
    from modelledger.tests.fixtures import modelquorum_settings, session_file
    from modelledger.tests.test_reviewer_modelquorum import GOOD_BUILD
    from modelledger.tests.test_reviewer_modelquorum import RIN as C3_INPUT

    def runner(argv, cwd, text, stdout_path, stderr_path, timeout_s):
        if argv[-2:] == ["--version", "--json"]:
            Path(stdout_path).write_bytes(GOOD_BUILD.encode("utf-8"))
            return 0
        Path(stdout_path).write_bytes(MQ_ASK.read_bytes())
        Path(stderr_path).write_bytes(b"")
        Path(argv[argv.index("--answer") + 1]).write_bytes(b"Paris")
        return 16

    found = str(folder.parent / "tools" / "node.exe")
    session = session_file(folder.parent / "sess")  # stand-in for the session file of the guest, not the home folder
    with mock.patch("modelledger.reviewer_modelquorum.shutil.which", return_value=found):
        return ModelQuorumReviewer(
            modelquorum_settings(command=["node", "mq.mjs"]), runner=runner, session_finder=lambda session_id: session
        ).review(C3_INPUT, run_dir=folder)


class ModelQuorumRecordTests(unittest.TestCase):
    """C13: ``check_start_record`` for the start record of the ``modelquorum`` reviewer."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.result = mq_review(Path(tmp.name) / "run")

    def check(self, session=True, **changes):
        """The check of the record of the call with ``changes`` (one field each); ``session`` False leaves out the
        outer key ``session_ref``."""
        result = {"start_record": self.result["start_record"] | changes}
        if session:
            result["session_ref"] = self.result["session_ref"]
        return probes.check_start_record(result)

    def test_c13_complete_record_is_clean(self):
        """C13: the record and the session of a call as in C3 give (None, None), although the record carries no init; it
        now carries the path of the session file of the test."""
        self.assertEqual(self.result["run_status"], "completed")
        self.assertEqual(self.check(), (None, None))

    def test_c13_each_missing_proof_is_the_gap(self):
        """C13: without a session, without a hash, without a status list, without a recipe and without the state of the
        folder, exactly the gap of this record is the answer each time."""
        self.assertEqual(self.check(session=False), (None, "result.session_id"))
        self.assertEqual(self.check(isolation_hash=None), (None, "isolation hash (CLI version unknown)"))
        self.assertEqual(self.check(evidence_gaps=None), (None, "evidence status"))
        self.assertEqual(self.check(recipe_version=None), (None, "recipe version (CLI version unknown)"))
        self.assertEqual(self.check(cwd_after=None), (None, "working folder state"))

    def test_c13_the_claude_record_keeps_its_gap(self):
        """C13: a record of the kind claude_cli without init and with an empty status list still reports the gap
        init."""
        result = make_result(RIN, record={"reviewer_kind": "claude_cli", "init": None, "evidence_gaps": []})
        self.assertEqual(probes.check_start_record(result), (None, "init"))

    def test_c13_the_two_violations_of_the_folder_apply(self):
        """C13: a folder that is not empty before and a foreign file after are violations of the record."""
        self.assertEqual(self.check(cwd_before=["old.txt"])[0], "working folder not empty before")
        self.assertEqual(self.check(cwd_after=["foreign.txt"])[0], "foreign file in the working folder")


if __name__ == "__main__":
    unittest.main()
