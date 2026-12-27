"""Tests for ``transcript_check.scan_rollout_tools``: the tool events of a Codex session file, and for
``scan_session_tools``: the tool blocks and the applied effort of a Claude Code session file. Required cases D1, D2 and
CL3 of the work orders."""

import unittest

from modelledger.tests.fixtures import CODEX_CLI_DIR, codex_events
from modelledger.transcript_check import scan_rollout_tools, scan_session_tools

SEQUENCE = "abc123"


def call():
    return {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "input": "ls"}}


def output(text):
    return {
        "type": "response_item",
        "payload": {"type": "custom_tool_call_output", "output": [{"type": "output_text", "text": text}]},
    }


def command(exit_code):
    return {
        "type": "event_msg",
        "payload": {
            "type": "item_completed",
            "item": {"type": "CommandExecution", "command": "ls", "exit_code": exit_code, "aggregated_output": ""},
        },
    }


def measured_entries():
    """Two calls, three outputs (the second carries the sequence), four commands with exit code 0, 1, True and None,
    and four entries that count nowhere."""
    return [
        call(),
        output("one"),
        call(),
        output(f"x {SEQUENCE} y"),
        output("three"),
        command(0),
        command(1),
        command(True),
        command(None),
        "x",
        {"type": "response_item", "payload": None},
        {"type": "event_msg", "payload": {"type": "item_completed", "item": None}},
        {"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "AgentMessage"}}},
    ]


class RolloutToolsTests(unittest.TestCase):
    def test_d1_the_real_template(self):
        """D1: the real fixture p4-rollout.jsonl without bait gives the answer written out here."""
        entries = codex_events("p4", "rollout")
        self.assertTrue((CODEX_CLI_DIR / "p4-rollout.jsonl").is_file())
        self.assertEqual(
            scan_rollout_tools(entries),
            {
                "tool_calls": 1,
                "tool_outputs": 1,
                "command_events": 1,
                "command_failures": 0,
                "outputs": [{"bait_in_output": False}],
            },
        )

    def test_d2_measured_form_with_four_baits(self):
        """D2: built entries in the measured form; the numbers are equal for bait ``abc123``, ``xyz789``, ``None`` and
        ``""``, only ``abc123`` hits the second output."""
        entries = measured_entries()
        for bait, hits in (
            (SEQUENCE, [False, True, False]),
            ("xyz789", [False] * 3),
            (None, [False] * 3),
            ("", [False] * 3),
        ):
            with self.subTest(bait=bait):
                self.assertEqual(
                    scan_rollout_tools(entries, bait),
                    {
                        "tool_calls": 2,
                        "tool_outputs": 3,
                        "command_events": 4,
                        "command_failures": 1,
                        "outputs": [{"bait_in_output": hit} for hit in hits],
                    },
                )

    def test_d2_the_bait_argument_is_optional(self):
        """D2: without a second argument ``None`` applies."""
        self.assertEqual(scan_rollout_tools(measured_entries())["outputs"], [{"bait_in_output": False}] * 3)


def use_block(tool_id):
    return {"type": "tool_use", "name": "Read", "input": {"file_path": "input.md"}, "id": tool_id}


def result_block(tool_id, text):
    return {"type": "tool_result", "tool_use_id": tool_id, "content": text}


def claude_entries(efforts=("high", "high", "high")):
    """The Claude Code session entries of CL3: two ``tool_use`` and two ``tool_result`` blocks in the measured form
    (Claude Code 2.1.333 under ModelQuorum 0.3.0; the first result carries the sequence), ``effort`` and
    ``perTurnEffort`` on ``assistant`` entries and a repeated block in an ``api-request-blob`` entry as measured; added
    for the form checks, not taken from the measurement: an ``assistant`` entry with a ``text`` block, a ``user`` entry
    with plain text, an entry that is no object and an ``assistant`` entry whose ``message`` is ``None``. ``efforts`` is
    the ``effort`` of the three ``assistant`` entries that carry a ``message.content`` list (``None`` leaves the key
    out)."""

    def assistant(effort, blocks):
        entry = {"type": "assistant", "message": {"role": "assistant", "content": blocks}}
        return entry | ({} if effort is None else {"effort": effort, "perTurnEffort": effort})

    first, second, last = efforts
    return [
        assistant(first, [use_block("t1")]),
        {"type": "user", "message": {"role": "user", "content": [result_block("t1", f"line {SEQUENCE}")]}},
        assistant(second, [use_block("t2")]),
        {"type": "user", "message": {"role": "user", "content": [result_block("t2", "two")]}},
        assistant(last, [{"type": "text", "text": "done"}]),
        {"type": "api-request-blob", "message": {"role": "assistant", "content": [use_block("t1")]}},
        {"type": "user", "message": {"role": "user", "content": "plain text"}},
        "x",
        {"type": "assistant", "message": None},
    ]


class SessionToolsTests(unittest.TestCase):
    def test_cl3_measured_form_with_four_baits(self):
        """CL3: the entries of ``claude_entries``; in all four calls (bait ``abc123``, ``xyz789``, ``None``, ``""``)
        ``tool_calls`` 2, ``tool_outputs`` 2 and ``efforts`` ``["high"]``; only ``abc123`` hits the first output."""
        entries = claude_entries()
        for bait, hits in ((SEQUENCE, [True, False]), ("xyz789", [False] * 2), (None, [False] * 2), ("", [False] * 2)):
            with self.subTest(bait=bait):
                self.assertEqual(
                    scan_session_tools(entries, bait),
                    {
                        "tool_calls": 2,
                        "tool_outputs": 2,
                        "outputs": [{"bait_in_output": hit} for hit in hits],
                        "efforts": ["high"],
                    },
                )

    def test_cl3_efforts_do_not_depend_on_the_content(self):
        """CL3: an ``assistant`` entry with ``effort`` and ``message`` ``None`` counts for ``efforts``, nowhere else."""
        self.assertEqual(
            scan_session_tools([{"type": "assistant", "effort": "high", "message": None}], None),
            {"tool_calls": 0, "tool_outputs": 0, "outputs": [], "efforts": ["high"]},
        )

    def test_cl3_the_bait_argument_is_optional(self):
        """CL3: without a second argument ``None`` applies."""
        self.assertEqual(scan_session_tools(claude_entries())["outputs"], [{"bait_in_output": False}] * 2)

    def test_cl3_efforts_are_distinct_in_first_seen_order_and_text_only(self):
        """CL3: ``efforts`` names every value once, in the order of the first occurrence; an empty text, a value that is
        no text and entries of another type do not count; an empty list gives ``[]``."""
        entries = [
            {"type": "assistant", "effort": "medium"},
            {"type": "assistant", "effort": "high"},
            {"type": "assistant", "effort": "medium"},
            {"type": "assistant", "effort": ""},
            {"type": "assistant", "effort": 5},
            {"type": "assistant", "effort": None},
            {"type": "user", "effort": "max"},
            {"type": "api-request-blob", "effort": "low"},
        ]
        self.assertEqual(scan_session_tools(entries)["efforts"], ["medium", "high"])
        self.assertEqual(scan_session_tools([])["efforts"], [])

    def test_cl3_only_the_matching_entry_type_counts(self):
        """CL3: a ``tool_use`` block in a ``user`` entry and a ``tool_result`` block in an ``assistant`` entry do not
        count; a block that is no object is no error."""
        entries = [
            {"type": "user", "message": {"content": [use_block("t1"), "x", None]}},
            {"type": "assistant", "message": {"content": [result_block("t1", "a"), 7]}},
        ]
        self.assertEqual(
            scan_session_tools(entries, "a"), {"tool_calls": 0, "tool_outputs": 0, "outputs": [], "efforts": []}
        )


if __name__ == "__main__":
    unittest.main()
