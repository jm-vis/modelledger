"""Tests for modelledger.mq_result (RFC 0029 Phase 4, packages M1, M1b and M1c): reader for results of ModelQuorum,
formats 4 to 7. The format 7 tests use both adapted format 6 templates (``origin`` added, invented identifiers and host
values) and sanitized format 7 fixtures of a live run (``test_p1_real_format_7_evidence``).

The expected fixture values are specified in this file. Format 5 expectations reuse the format 6 values with the
changes required by B6. The three real templates in format 4 are outputs of ModelQuorum 0.1.1 (two ``ask --json``
results and one run-log line), unchanged. Seven of the format 6 fixtures are outputs of the merged,
not yet published state 13415ef (four ``ask --json`` results and three run-log lines), unchanged. The cases for format
5 are derived from the real format 6 templates (there is no real result in format 5). Nothing here starts a process.
"""

import copy
import json
import unittest
from pathlib import Path

from modelledger import contracts, mq_result

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "modelquorum"
RUN_KEYS = (
    "started_at",
    "ended_at",
    "call_duration_ms",
    "guest_duration_ms",
    "model_requested",
    "model_reported",
    "route_provider",
    "model_provider",
    "thinking_requested",
    "thinking_effective",
    "input_tokens",
    "output_tokens",
    "cached_input_tokens",
    "cache_creation_input_tokens",
)
ASK_KEYS = (
    "state",
    "exit_code",
    "verdict",
    "reason",
    "proof",
    "findings",
    "session_id",
    "format_version",
    "rubric_id",
    "run",
)
LOG_KEYS = ("time", "tool", "state", "format_version", "run_id", "run")
RUBRIC = "sha256:65797bab661f587913c1a5618d4644ce98044fb39d633eafb9192b09b5e1517b"
CODEX_RUN_ID = "mq-20261203T190021068Z-428921b4"
CODEX_SESSION = "01a23d47-6f62-7c52-971a-4d7638c1655c"


def text_of(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def data_of(name: str) -> dict:
    return json.loads(text_of(name))


def codex_ask() -> dict:
    return data_of("ask-codex-approved.json")


def vibe_ask() -> dict:
    return data_of("ask-vibe-approved.json")


def vibe_log() -> dict:
    return data_of("log-line-vibe.json")


def dump(data) -> str:
    return json.dumps(data)


def cell(value, state="observed") -> dict:
    return {"state": state, "value": value}


def make_run(**values) -> dict:
    """A complete ``run`` block of the input (all fourteen keys) with defaults; ``values`` replace single values."""
    run = {
        "id": "mq-x",
        "started_at": cell("2026-12-03T19:00:21.068Z"),
        "ended_at": cell("2026-12-03T19:01:13.541Z"),
        "call_duration_ms": cell(1),
        "guest_duration_ms": cell(1),
        "model_requested": cell("m-req"),
        "model_reported": cell("m-rep"),
        "route_provider": cell("p"),
        "model_provider": cell("q"),
        "thinking_requested": cell("high"),
        "thinking_effective": cell("high"),
        "input_tokens": cell(10),
        "output_tokens": cell(5),
        "cached_input_tokens": cell(2),
        "cache_creation_input_tokens": cell(1),
    }
    for key, value in values.items():
        run[key] = value if isinstance(value, dict) else cell(value)
    return run


def read_with_run(**values) -> dict:
    """read_ask_result of the codex result with the run block replaced by ``make_run(**values)``."""
    data = codex_ask()
    data["run"] = make_run(**values)
    return mq_result.read_ask_result(dump(data))


EXPECTED_CODEX = {
    "run_id": CODEX_RUN_ID,
    "format_version": 4,
    "tool": "codex",
    "tool_version": "0.167.0-alpha.3.2",
    "request_type": None,
    "state": "approved",
    "exit_code": 0,
    "verdict": "APPROVED",
    "reason": "verdict line found",
    "abort_reason": None,
    "session_id": CODEX_SESSION,
    "started_at": "2026-12-03T19:00:21.068Z",
    "ended_at": "2026-12-03T19:01:13.541Z",
    "call_duration_ms": 52473,
    "guest_duration_ms": 49589,
    "model_requested": "gpt-6.2-astra",
    "model_reported": "gpt-6.2-astra",
    "route_provider": "openai",
    "model_provider": None,
    "thinking_requested": "high",
    "thinking_effective": "high",
    "input_tokens": 264800,
    "output_tokens": 1483,
    "cached_input_tokens": 216448,
    "cache_creation_input_tokens": None,
    "value_states": {
        "started_at": "observed",
        "ended_at": "observed",
        "call_duration_ms": "observed",
        "guest_duration_ms": "observed",
        "model_requested": "observed",
        "model_reported": "observed",
        "route_provider": "observed",
        "model_provider": "not_supported",
        "thinking_requested": "observed",
        "thinking_effective": "observed",
        "input_tokens": "observed",
        "output_tokens": "observed",
        "cached_input_tokens": "observed",
        "cache_creation_input_tokens": "not_supported",
    },
    "findings": [],
    "findings_status": "not_evaluable",
    "findings_notes": ["open_discarded", "findings_not_evaluable"],
    "open_items": [
        {
            "id": "PROBE-FILE",
            "file": "house_docs/30_Plans/2026-11-18-review-metrics-paketdokumentation-bauauftrag.md",
            "line_from": 1,
            "line_to": 1,
            "section": None,
            "text": "---",
        },
        {
            "id": "PROBE-EVIDENCE",
            "file": "_pruefung/pp15plan-r2-gesamt.patch",
            "line_from": 1,
            "line_to": 1,
            "section": None,
            "text": "diff --git a/house_docs/30_Plans/2026-11-06-rfc0029-messwerk-phasenplan.md "
            "b/house_docs/30_Plans/2026-11-06-rfc0029-messwerk-phasenplan.md",
        },
    ],
    "answer_file": "written",
    "rubric_id": RUBRIC,
    "origin": None,
}

EXPECTED_VIBE_RUN_ID = "mq-20261203T190021094Z-5e245d00"
EXPECTED_LOG = {
    "run_id": EXPECTED_VIBE_RUN_ID,
    "format_version": 4,
    "time": "2026-12-03T19:02:00.841Z",
    "tool": "vibe",
    "tool_version": "3.1.5",
    "model": "zai-glm-5-3-flash",
    "state": "approved",
    "request_type": None,
    "session_id": None,
    "reason": None,
    "abort_reason": None,
    "started_at": "2026-12-03T19:00:21.094Z",
    "ended_at": "2026-12-03T19:02:00.840Z",
    "call_duration_ms": 99746,
    "guest_duration_ms": 99552.877,
    "model_requested": "zai-glm-5-3-flash",
    "model_reported": "zai-glm-5-3-flash",
    "route_provider": "mistral",
    "model_provider": None,
    "thinking_requested": None,
    "thinking_effective": None,
    "input_tokens": 572314,
    "output_tokens": 12348,
    "cached_input_tokens": 324864,
    "cache_creation_input_tokens": None,
    "value_states": {
        "started_at": "observed",
        "ended_at": "observed",
        "call_duration_ms": "observed",
        "guest_duration_ms": "observed",
        "model_requested": "observed",
        "model_reported": "observed",
        "route_provider": "observed",
        "model_provider": "not_supported",
        "thinking_requested": "not_requested",
        "thinking_effective": "not_supported",
        "input_tokens": "observed",
        "output_tokens": "observed",
        "cached_input_tokens": "observed",
        "cache_creation_input_tokens": "not_supported",
    },
    "finding_counts": {"MUST": 0, "SHOULD": 0, "MAY": 0},
    "answer_file": "written",
    "rubric_id": RUBRIC,
    "panel": {"id": "mqp-20261203T190021065Z-ed540ca9", "seat": "vibe", "round": 2},
    "route": None,
    "origin": None,
}


class RealResultCodex(unittest.TestCase):
    def test_case_1_real_codex_result(self):
        """Required case 1: the real result of Codex gives exactly the expectation written out here with all keys."""
        result = mq_result.read_ask_result(text_of("ask-codex-approved.json"))
        self.assertEqual(result, EXPECTED_CODEX)
        self.assertEqual(set(result), set(mq_result.MQ_RUN_FORM))
        self.assertEqual(len(mq_result.MQ_RUN_FORM), len(set(mq_result.MQ_RUN_FORM)))

    def test_case_2_real_vibe_result(self):
        """Required case 2: the real result of Vibe (states ``not_supported`` and ``not_requested``)."""
        result = mq_result.read_ask_result(text_of("ask-vibe-approved.json"))
        self.assertIsNone(result["thinking_effective"])
        self.assertEqual(result["value_states"]["thinking_effective"], "not_supported")
        self.assertIsNone(result["thinking_requested"])
        self.assertEqual(result["value_states"]["thinking_requested"], "not_requested")
        self.assertEqual(result["guest_duration_ms"], 99552.877)
        self.assertEqual(result["open_items"], [])
        self.assertEqual(result["tool"], "vibe")
        self.assertEqual(result["tool_version"], "3.1.5")
        self.assertEqual(result["run_id"], EXPECTED_VIBE_RUN_ID)
        self.assertEqual(result["session_id"], "e3fed5cb-0511-f7d6-e207-fa2d4c5c0651")
        self.assertEqual(result["findings"], [])
        self.assertEqual(result["findings_status"], "not_evaluable")
        self.assertEqual(result["findings_notes"], ["findings_not_evaluable"])
        self.assertEqual(set(result), set(mq_result.MQ_RUN_FORM))

    def test_case_3_real_log_line(self):
        """Required case 3: the real log line gives exactly the expectation written out here with all keys."""
        result = mq_result.read_log_line(text_of("log-line-vibe.json"))
        self.assertEqual(result, EXPECTED_LOG)
        self.assertEqual(set(result), set(mq_result.MQ_LOG_FORM))
        self.assertEqual(len(mq_result.MQ_LOG_FORM), len(set(mq_result.MQ_LOG_FORM)))
        self.assertEqual(result["panel"], {"id": "mqp-20261203T190021065Z-ed540ca9", "seat": "vibe", "round": 2})


class FormatVersion(unittest.TestCase):
    BAD = (
        (3, "mq result: format_version 3 is not read (expected 4 to 7)"),
        (8, "mq result: format_version 8 is not read (expected 4 to 7)"),
        ("4", "mq result: format_version '4' is not read (expected 4 to 7)"),
        (4.0, "mq result: format_version 4.0 is not read (expected 4 to 7)"),
        (True, "mq result: format_version True is not read (expected 4 to 7)"),
    )

    def test_case_4_unsupported_formats_ask(self):
        """Case 4: the ask reader rejects 3, 8, "4", 4.0 and true and names the rejected value."""
        self.assertEqual(mq_result.SUPPORTED_FORMATS, (4, 5, 6, 7))
        for bad, expected in self.BAD:
            data = codex_ask()
            data["format_version"] = bad
            with self.assertRaises(ValueError, msg=repr(bad)) as ctx:
                mq_result.read_ask_result(dump(data))
            self.assertEqual(str(ctx.exception), expected)

    def test_case_4_unsupported_formats_log(self):
        """Required case 4: the same values at the reader of the log line."""
        for bad, expected in self.BAD:
            data = vibe_log()
            data["format_version"] = bad
            with self.assertRaises(ValueError, msg=repr(bad)) as ctx:
                mq_result.read_log_line(dump(data))
            self.assertEqual(str(ctx.exception), expected)

    def test_case_4_missing_format_version(self):
        """Required case 4: if the key is missing, the text reads ``mq result: format_version is missing`` (both
        readers)."""
        data = codex_ask()
        del data["format_version"]
        with self.assertRaises(ValueError) as ctx:
            mq_result.read_ask_result(dump(data))
        self.assertEqual(str(ctx.exception), "mq result: format_version is missing")
        data = vibe_log()
        del data["format_version"]
        with self.assertRaises(ValueError) as ctx:
            mq_result.read_log_line(dump(data))
        self.assertEqual(str(ctx.exception), "mq result: format_version is missing")


class MissingKeys(unittest.TestCase):
    def assert_message(self, reader, data, expected):
        """``reader`` raises ``ValueError`` with exactly the text ``expected``."""
        with self.assertRaises(ValueError, msg=expected) as ctx:
            reader(dump(data))
        self.assertEqual(str(ctx.exception), expected)

    def test_case_5_each_required_key_of_ask(self):
        """Required case 5: every required key of ``ask`` removed once, the text names it."""
        for key in ASK_KEYS:
            data = codex_ask()
            del data[key]
            self.assert_message(mq_result.read_ask_result, data, f"mq result: {key} is missing")

    def test_case_5_each_required_key_of_log(self):
        """Required case 5: every required key of the log line removed once."""
        for key in LOG_KEYS:
            data = vibe_log()
            del data[key]
            self.assert_message(mq_result.read_log_line, data, f"mq result: {key} is missing")

    def test_case_5_run_id_of_ask(self):
        """Required case 5: ``run.id`` is missing."""
        data = codex_ask()
        del data["run"]["id"]
        self.assert_message(mq_result.read_ask_result, data, "mq result: run.id is missing")

    def test_case_5_each_of_the_fourteen(self):
        """Required case 5: each of the fourteen keys of ``run`` removed once (both readers)."""
        for key in RUN_KEYS:
            data = codex_ask()
            del data["run"][key]
            self.assert_message(mq_result.read_ask_result, data, f"mq result: run.{key} is missing")
            data = vibe_log()
            del data["run"][key]
            self.assert_message(mq_result.read_log_line, data, f"mq result: run.{key} is missing")

    def test_case_5_entry_without_value(self):
        """Required case 5: an entry of ``run`` without ``value`` (both readers)."""
        data = codex_ask()
        del data["run"]["input_tokens"]["value"]
        self.assert_message(mq_result.read_ask_result, data, "mq result: run.input_tokens.value is missing")
        data = vibe_log()
        del data["run"]["input_tokens"]["value"]
        self.assert_message(mq_result.read_log_line, data, "mq result: run.input_tokens.value is missing")
        data = codex_ask()
        del data["run"]["output_tokens"]["value"]
        self.assert_message(mq_result.read_ask_result, data, "mq result: run.output_tokens.value is missing")

    def test_case_5_entry_without_state(self):
        """Required case 5: an entry of ``run`` without ``state``."""
        data = codex_ask()
        del data["run"]["output_tokens"]["state"]
        self.assert_message(mq_result.read_ask_result, data, "mq result: run.output_tokens.state is missing")
        data = codex_ask()
        del data["run"]["input_tokens"]["state"]
        self.assert_message(mq_result.read_ask_result, data, "mq result: run.input_tokens.state is missing")

    def test_case_5_run_as_list(self):
        """Required case 5: ``run`` as a list (both readers)."""
        data = codex_ask()
        data["run"] = []
        self.assert_message(mq_result.read_ask_result, data, "mq result: run is not an object")
        data = vibe_log()
        data["run"] = []
        self.assert_message(mq_result.read_log_line, data, "mq result: run is not an object")

    def test_case_5_proof_as_list(self):
        """Required case 5: ``proof`` as a list."""
        data = codex_ask()
        data["proof"] = []
        self.assert_message(mq_result.read_ask_result, data, "mq result: proof is neither null nor an object")

    def test_case_5_findings_as_number(self):
        """Required case 5: ``findings`` as a number."""
        data = codex_ask()
        data["findings"] = 3
        self.assert_message(mq_result.read_ask_result, data, "mq result: findings is neither null nor an object")

    def test_case_5_entry_as_number(self):
        """Required case 5: one of the fourteen entries as a number (both readers)."""
        data = codex_ask()
        data["run"]["call_duration_ms"] = 5
        self.assert_message(mq_result.read_ask_result, data, "mq result: run.call_duration_ms is not an object")
        data = vibe_log()
        data["run"]["call_duration_ms"] = 5
        self.assert_message(mq_result.read_log_line, data, "mq result: run.call_duration_ms is not an object")
        data = codex_ask()
        data["run"]["guest_duration_ms"] = 5
        self.assert_message(mq_result.read_ask_result, data, "mq result: run.guest_duration_ms is not an object")


class ValueStates(unittest.TestCase):
    def test_case_6_not_observed_value_is_dropped(self):
        """Required case 6: ``input_tokens`` with the state ``not_observed`` and the value 7 gives ``None`` (both
        readers)."""
        data = codex_ask()
        data["run"]["input_tokens"] = {"state": "not_observed", "value": 7}
        result = mq_result.read_ask_result(dump(data))
        self.assertIsNone(result["input_tokens"])
        self.assertEqual(result["value_states"]["input_tokens"], "not_observed")
        data = vibe_log()
        data["run"]["input_tokens"] = {"state": "not_observed", "value": 7}
        result = mq_result.read_log_line(dump(data))
        self.assertIsNone(result["input_tokens"])
        self.assertEqual(result["value_states"]["input_tokens"], "not_observed")


class ExtraKeys(unittest.TestCase):
    def test_case_7_extra_keys_are_ignored_ask(self):
        """Required case 7: one further key each at the top, in ``run`` and in an entry of ``open_items``."""
        data = codex_ask()
        data["extra_top"] = 1
        data["run"]["extra_run"] = {"x": 1}
        data["findings"]["open_items"][0]["extra_item"] = "y"
        self.assertEqual(mq_result.read_ask_result(dump(data)), EXPECTED_CODEX)

    def test_case_7_extra_key_is_ignored_log(self):
        """Required case 7: a further key at the top of the log line."""
        data = vibe_log()
        data["extra_top"] = [1, 2]
        self.assertEqual(mq_result.read_log_line(dump(data)), EXPECTED_LOG)


class Findings(unittest.TestCase):
    def with_findings(self, findings):
        data = codex_ask()
        data["findings"] = findings
        return mq_result.read_ask_result(dump(data))

    def test_case_8_line_range(self):
        """Required case 8: an entry with ``line`` from 3 to 9 carries ``line_from`` 3 and ``line_to`` 9."""
        entry = {
            "id": "F1",
            "level": "MUST",
            "file": "a.py",
            "line": {"from": 3, "to": 9},
            "section": None,
            "text": "t1",
            "class": "logic",
            "finding_id": CODEX_RUN_ID + "-f001",
        }
        result = self.with_findings({"status": "ok", "notes": ["n"], "items": [entry]})
        self.assertEqual(
            result["findings"],
            [
                {
                    "id": "F1",
                    "level": "MUST",
                    "file": "a.py",
                    "line_from": 3,
                    "line_to": 9,
                    "section": None,
                    "text": "t1",
                    "class": "logic",
                    "finding_id": CODEX_RUN_ID + "-f001",
                }
            ],
        )
        self.assertEqual(result["findings_status"], "ok")
        self.assertEqual(result["findings_notes"], ["n"])
        self.assertEqual(result["open_items"], [])

    def test_case_8_section_and_null_line(self):
        """Required case 8: an entry with ``section`` and ``line`` ``null`` has both line fields ``None``."""
        entry = {
            "id": "F2",
            "level": "SHOULD",
            "file": "b.md",
            "line": None,
            "section": "Section 4",
            "text": "t2",
            "class": None,
            "finding_id": CODEX_RUN_ID + "-f001",
        }
        result = self.with_findings({"status": "ok", "notes": [], "items": [entry]})
        self.assertEqual(
            result["findings"],
            [
                {
                    "id": "F2",
                    "level": "SHOULD",
                    "file": "b.md",
                    "line_from": None,
                    "line_to": None,
                    "section": "Section 4",
                    "text": "t2",
                    "class": None,
                    "finding_id": CODEX_RUN_ID + "-f001",
                }
            ],
        )

    def test_case_8_same_id_twice(self):
        """Required case 8: two entries with the same ``id`` stay at places 1 and 2 with their ``finding_id``."""
        first = {
            "id": "DUP",
            "level": "MUST",
            "file": "a.py",
            "line": {"from": 3, "to": 3},
            "section": None,
            "text": "first",
            "class": "logic",
            "finding_id": CODEX_RUN_ID + "-f001",
        }
        second = {
            "id": "DUP",
            "level": "MUST",
            "file": "a.py",
            "line": {"from": 2, "to": 2},
            "section": None,
            "text": "second",
            "finding_id": CODEX_RUN_ID + "-f002",
        }
        result = self.with_findings({"status": "ok", "notes": [], "items": [first, second]})
        items = result["findings"]
        self.assertEqual(len(items), 2)
        self.assertEqual([i["id"] for i in items], ["DUP", "DUP"])
        self.assertEqual([i["finding_id"] for i in items], [CODEX_RUN_ID + "-f001", CODEX_RUN_ID + "-f002"])
        self.assertEqual(items[0]["class"], "logic")
        self.assertIsNone(items[1]["class"])
        self.assertEqual([i["text"] for i in items], ["first", "second"])

    def test_case_8_entry_without_text(self):
        """Required case 8: an entry without ``text`` has ``text`` ``None`` (every missing field ``None``)."""
        entry = {"id": "F3", "level": "MAY", "file": "c.py", "line": {"from": 5, "to": 6}}
        result = self.with_findings({"status": "ok", "items": [entry]})
        self.assertEqual(
            result["findings"],
            [
                {
                    "id": "F3",
                    "level": "MAY",
                    "file": "c.py",
                    "line_from": 5,
                    "line_to": 6,
                    "section": None,
                    "text": None,
                    "class": None,
                    "finding_id": None,
                }
            ],
        )
        self.assertIsNone(result["findings_notes"])

    def test_case_8_findings_null(self):
        """Required case 8: ``findings`` ``null`` gives four fields ``None``."""
        result = self.with_findings(None)
        self.assertIsNone(result["findings"])
        self.assertIsNone(result["open_items"])
        self.assertIsNone(result["findings_status"])
        self.assertIsNone(result["findings_notes"])

    def test_missing_item_lists_are_empty(self):
        """If ``items`` or ``open_items`` is missing, the respective list is empty; ``discarded`` is not read."""
        result = self.with_findings({"status": "ok", "notes": [], "discarded": [{"line": 3, "reason": "x"}]})
        self.assertEqual(result["findings"], [])
        self.assertEqual(result["open_items"], [])


class SkippedWithoutProof(unittest.TestCase):
    def skipped(self, route=None):
        data = codex_ask()
        data.update(
            {
                "state": "skipped",
                "exit_code": 11,
                "verdict": None,
                "reason": "skip reason",
                "proof": None,
                "findings": None,
            }
        )
        if route is not None:
            data["route"] = route
        return mq_result.read_ask_result(dump(data))

    def test_case_9a_without_route(self):
        """Required case 9 (a): without ``proof`` and without ``route``, ``tool``, ``tool_version``, ``abort_reason``
        are ``None``."""
        result = self.skipped()
        self.assertIsNone(result["tool"])
        self.assertIsNone(result["tool_version"])
        self.assertIsNone(result["abort_reason"])
        self.assertEqual(result["state"], "skipped")

    def test_case_9b_with_route(self):
        """Required case 9 (b): with ``route`` and ``tool`` ``codex`` in it, ``tool`` is ``codex``."""
        result = self.skipped({"tool": "codex"})
        self.assertEqual(result["tool"], "codex")
        self.assertIsNone(result["tool_version"])
        self.assertIsNone(result["abort_reason"])


class ReviewResultStates(unittest.TestCase):
    def result_for(self, state, abort_reason="absent", proof=True, route=None, reason="reason text"):
        data = codex_ask()
        data["state"] = state
        data["reason"] = reason
        if not proof:
            data["proof"] = None
            data["findings"] = None
        elif abort_reason != "absent":
            data["proof"]["abort_reason"] = abort_reason
        if route is not None:
            data["route"] = route
        return mq_result.to_review_result(mq_result.read_ask_result(dump(data)), None)

    def test_case_10_completed_states(self):
        """Required case 10: ``approved`` and ``revise`` are ``completed`` without an abort reason."""
        for state in ("approved", "revise"):
            result = self.result_for(state)
            self.assertEqual(result["run_status"], "completed", state)
            self.assertIsNone(result["abort_reason"], state)

    def test_case_10_failed_states(self):
        """Required case 10: ``error`` and ``skipped`` are ``failed`` with the text ``modelquorum <state>:
        <reason>``."""
        for state in ("error", "skipped"):
            result = self.result_for(state, proof=False)
            self.assertEqual(result["run_status"], "failed", state)
            self.assertEqual(result["abort_reason"], f"modelquorum {state}: reason text")

    def test_case_10_no_answer_with_abort_reason(self):
        """Required case 10: ``no_answer`` with ``abort_reason`` ``max_turns`` in ``proof``."""
        result = self.result_for("no_answer", abort_reason="max_turns")
        self.assertEqual(result["run_status"], "failed")
        self.assertEqual(result["abort_reason"], "modelquorum no_answer: max_turns")

    def test_case_10_no_answer_without_abort_reason(self):
        """Required case 10: ``no_answer`` without ``abort_reason`` takes the text of ``reason``."""
        result = self.result_for("no_answer", abort_reason=None, reason="no verdict line")
        self.assertEqual(result["run_status"], "failed")
        self.assertEqual(result["abort_reason"], "modelquorum no_answer: no verdict line")

    def test_case_10_provider_without_and_with_tool(self):
        """Required case 10: case 9 (a) gives ``provider`` ``modelquorum``, case 9 (b) ``modelquorum-codex``."""
        self.assertEqual(self.result_for("skipped", proof=False)["provider"], "modelquorum")
        self.assertEqual(
            self.result_for("skipped", proof=False, route={"tool": "codex"})["provider"], "modelquorum-codex"
        )


EXPECTED_REVIEW = {
    "run_status": "completed",
    "text": "x",
    "started_at": "2026-12-03T19:00:21+00:00",
    "first_output_at": None,
    "finished_at": "2026-12-03T19:01:13+00:00",
    "usage": {
        "input_tokens": 264800,
        "output_tokens": 1483,
        "cache_write_tokens": None,
        "cache_read_tokens": 216448,
        "reasoning_tokens": None,
    },
    "status": {
        "input_tokens": "measured",
        "output_tokens": "measured",
        "cache_write_tokens": "not_observed",
        "cache_read_tokens": "measured",
        "reasoning_tokens": "not_observed",
        "usage": "measured",
        "retry": "not_observed",
        "cost": "not_observed",
        "first_output_at": "not_observed",
    },
    "abort_reason": None,
    "session_ref": CODEX_SESSION,
    "model": "gpt-6.2-astra",
    "turns": None,
    "provider": "modelquorum-codex",
    "price_version": None,
    "cost": None,
    "currency": None,
    "start_record": None,
}


class ReviewResult(unittest.TestCase):
    def test_case_11_real_codex_result(self):
        """Required case 11: ``to_review_result`` of the real result of Codex with the text ``x``."""
        result = mq_result.to_review_result(mq_result.read_ask_result(text_of("ask-codex-approved.json")), "x")
        self.assertEqual(result, EXPECTED_REVIEW)
        self.assertEqual(set(result), set(contracts.REVIEW_RESULT_FORM))
        self.assertEqual(set(result["usage"]), set(contracts.REVIEW_RESULT_USAGE_FIELDS))
        self.assertEqual(len(result["status"]), 9)

    def test_text_defaults_to_none(self):
        """Without a text, ``text`` is ``None``."""
        result = mq_result.to_review_result(mq_result.read_ask_result(text_of("ask-codex-approved.json")))
        self.assertIsNone(result["text"])

    def test_case_12_invalid_times_and_values(self):
        """Required case 12: invalid times and usage values are an error that begins with ``mq result: ``; per subcase
        the text that names exactly this field and this value."""
        cases = (
            ({"started_at": None}, "mq result: started_at does not have the form YYYY-MM-DDThh:mm:ss.mmmZ: None"),
            ({"ended_at": None}, "mq result: ended_at does not have the form YYYY-MM-DDThh:mm:ss.mmmZ: None"),
            (
                {"started_at": "2026-12-03 19:00:21"},
                "mq result: started_at does not have the form YYYY-MM-DDThh:mm:ss.mmmZ: '2026-12-03 19:00:21'",
            ),
            (
                {"ended_at": "2026-12-03T19:01:13Z"},
                "mq result: ended_at does not have the form YYYY-MM-DDThh:mm:ss.mmmZ: '2026-12-03T19:01:13Z'",
            ),
            (
                {"started_at": "2026-02-29T19:00:21.000Z"},
                "mq result: started_at is not a valid time: '2026-02-29T19:00:21.000Z'",
            ),
            (
                {"ended_at": "2026-04-31T12:00:00.000Z"},
                "mq result: ended_at is not a valid time: '2026-04-31T12:00:00.000Z'",
            ),
            ({"input_tokens": "7"}, "mq result: input_tokens is not a whole number of at least 0: '7'"),
            ({"input_tokens": True}, "mq result: input_tokens is not a whole number of at least 0: True"),
            ({"input_tokens": -1}, "mq result: input_tokens is not a whole number of at least 0: -1"),
            ({"output_tokens": -1}, "mq result: output_tokens is not a whole number of at least 0: -1"),
            ({"cached_input_tokens": 1.5}, "mq result: cached_input_tokens is not a whole number of at least 0: 1.5"),
            (
                {"cache_creation_input_tokens": "3"},
                "mq result: cache_creation_input_tokens is not a whole number of at least 0: '3'",
            ),
        )
        for change, expected in cases:
            run = read_with_run(**change)
            with self.assertRaises(ValueError, msg=expected) as ctx:
                mq_result.to_review_result(run, None)
            self.assertEqual(str(ctx.exception), expected)

    def test_case_12_model_reported_none_falls_back(self):
        """Required case 12: ``model_reported`` ``None`` gives ``model`` equal to ``model_requested``."""
        run = read_with_run(model_reported=cell(None, "not_supported"))
        self.assertEqual(mq_result.to_review_result(run, None)["model"], "m-req")
        self.assertEqual(mq_result.to_review_result(read_with_run())["model"], "m-rep")

    def test_times_drop_milliseconds_without_rounding(self):
        """``2026-12-03T19:01:13.999Z`` becomes ``2026-12-03T19:01:13+00:00``."""
        run = read_with_run(started_at="2026-12-03T19:01:13.541Z", ended_at="2026-12-03T19:01:13.999Z")
        result = mq_result.to_review_result(run, None)
        self.assertEqual(result["started_at"], "2026-12-03T19:01:13+00:00")
        self.assertEqual(result["finished_at"], "2026-12-03T19:01:13+00:00")

    def test_case_13_usage_both_present_with_zero(self):
        """Required case 13: ``input_tokens`` 7 and ``output_tokens`` 0: both ``measured``, ``usage`` ``measured``."""
        result = mq_result.to_review_result(read_with_run(input_tokens=7, output_tokens=0), None)
        self.assertEqual(result["usage"]["input_tokens"], 7)
        self.assertEqual(result["usage"]["output_tokens"], 0)
        self.assertEqual(result["status"]["input_tokens"], "measured")
        self.assertEqual(result["status"]["output_tokens"], "measured")
        self.assertEqual(result["status"]["usage"], "measured")

    def test_case_13_usage_partial(self):
        """Required case 13: only one of the two gives ``partial``."""
        for change in (
            {"input_tokens": 7, "output_tokens": cell(None, "not_observed")},
            {"input_tokens": cell(None, "not_observed"), "output_tokens": 3},
        ):
            result = mq_result.to_review_result(read_with_run(**change), None)
            self.assertEqual(result["status"]["usage"], "partial", change)

    def test_case_13_usage_none(self):
        """Required case 13: neither of the two gives ``not_observed``."""
        run = read_with_run(input_tokens=cell(None, "not_observed"), output_tokens=cell(None, "not_observed"))
        result = mq_result.to_review_result(run, None)
        self.assertEqual(result["status"]["usage"], "not_observed")
        self.assertEqual(result["status"]["input_tokens"], "not_observed")
        self.assertEqual(result["status"]["output_tokens"], "not_observed")

    def test_case_13_cache_fields(self):
        """Required case 13: ``cached_input_tokens`` 7 and ``cache_creation_input_tokens`` 3 give the read and the write
        value."""
        result = mq_result.to_review_result(read_with_run(cached_input_tokens=7, cache_creation_input_tokens=3), None)
        self.assertEqual(result["usage"]["cache_read_tokens"], 7)
        self.assertEqual(result["usage"]["cache_write_tokens"], 3)
        self.assertEqual(result["status"]["cache_read_tokens"], "measured")
        self.assertEqual(result["status"]["cache_write_tokens"], "measured")
        self.assertIsNone(result["usage"]["reasoning_tokens"])
        self.assertEqual(result["status"]["reasoning_tokens"], "not_observed")


class BadInput(unittest.TestCase):
    def test_case_14_empty_not_json_and_list(self):
        """Required case 14: empty text, no JSON and a JSON list are an error that begins with ``mq result: ``.

        With invalid JSON the text carries the message of the JSON library; the test produces it itself with
        ``json.loads`` from the same input and compares the full text; ``"{"`` gives another message of the library than
        the first two inputs, so a text put in as a constant is caught; ``"\\n{"`` reports line 2, so code that shortens
        the text before reading is caught."""
        for reader in (mq_result.read_ask_result, mq_result.read_log_line):
            for bad in ("", "this is not json", "{", "\n{"):
                with self.assertRaises(json.JSONDecodeError) as ref:
                    json.loads(bad)
                with self.assertRaises(ValueError, msg=f"{reader.__name__}: {bad!r}") as ctx:
                    reader(bad)
                self.assertEqual(str(ctx.exception), f"mq result: not valid JSON ({ref.exception})")
            with self.assertRaises(ValueError, msg=reader.__name__) as ctx:
                reader("[1, 2]")
            self.assertEqual(str(ctx.exception), "mq result: the input is not a JSON object")


class InputIsNotChanged(unittest.TestCase):
    def test_nothing_in_the_returned_dicts_aliases_a_shared_default(self):
        """Two calls deliver equal, independent results (no shared state between calls)."""
        first = mq_result.read_ask_result(text_of("ask-codex-approved.json"))
        snapshot = copy.deepcopy(first)
        first["open_items"].clear()
        second = mq_result.read_ask_result(text_of("ask-codex-approved.json"))
        self.assertEqual(second, snapshot)


F6_REVISE_SESSION = "01a23e30-66c1-7a50-b482-4370e4f06f55"
F6_PLAIN_SESSION = "01a23e3f-c148-74b1-9b08-befd090cfdf7"
F6_REVISE_RUN_ID = "mq-20261203T231448746Z-3f68dcb2"
F6_ERROR_RUN_ID = "mq-20261203T231727570Z-f1788703"
F6_PLAIN_RUN_ID = "mq-20261203T233135007Z-35293982"

# The fourteen values and their states of the three real runs in format 6 that have both an ask result and a log line,
# written out once and used by the ask and the log expectation of the same run.
F6_REVISE_RUN_VALUES = {
    "started_at": "2026-12-03T23:14:48.746Z",
    "ended_at": "2026-12-03T23:15:42.503Z",
    "call_duration_ms": 53757,
    "guest_duration_ms": 51358,
    "model_requested": "gpt-6.2-astra",
    "model_reported": "gpt-6.2-astra",
    "route_provider": "openai",
    "model_provider": None,
    "thinking_requested": "medium",
    "thinking_effective": "medium",
    "input_tokens": 297303,
    "output_tokens": 1235,
    "cached_input_tokens": 253952,
    "cache_creation_input_tokens": None,
    "value_states": {
        "started_at": "observed",
        "ended_at": "observed",
        "call_duration_ms": "observed",
        "guest_duration_ms": "observed",
        "model_requested": "observed",
        "model_reported": "observed",
        "route_provider": "observed",
        "model_provider": "not_supported",
        "thinking_requested": "observed",
        "thinking_effective": "observed",
        "input_tokens": "observed",
        "output_tokens": "observed",
        "cached_input_tokens": "observed",
        "cache_creation_input_tokens": "not_supported",
    },
}
F6_ERROR_RUN_VALUES = {
    "started_at": "2026-12-03T23:17:27.570Z",
    "ended_at": "2026-12-03T23:27:27.599Z",
    "call_duration_ms": 600029,
    "guest_duration_ms": None,
    "model_requested": "gpt-6.2-astra",
    "model_reported": None,
    "route_provider": None,
    "model_provider": None,
    "thinking_requested": "medium",
    "thinking_effective": None,
    "input_tokens": None,
    "output_tokens": None,
    "cached_input_tokens": None,
    "cache_creation_input_tokens": None,
    "value_states": {
        "started_at": "observed",
        "ended_at": "observed",
        "call_duration_ms": "observed",
        "guest_duration_ms": "not_observed",
        "model_requested": "observed",
        "model_reported": "not_observed",
        "route_provider": "not_observed",
        "model_provider": "not_supported",
        "thinking_requested": "observed",
        "thinking_effective": "not_observed",
        "input_tokens": "not_observed",
        "output_tokens": "not_observed",
        "cached_input_tokens": "not_observed",
        "cache_creation_input_tokens": "not_supported",
    },
}
F6_PLAIN_RUN_VALUES = {
    "started_at": "2026-12-03T23:31:35.007Z",
    "ended_at": "2026-12-03T23:31:39.702Z",
    "call_duration_ms": 4695,
    "guest_duration_ms": 2881,
    "model_requested": "gpt-6.2-astra",
    "model_reported": "gpt-6.2-astra",
    "route_provider": "openai",
    "model_provider": None,
    "thinking_requested": None,
    "thinking_effective": "medium",
    "input_tokens": 25486,
    "output_tokens": 5,
    "cached_input_tokens": 0,
    "cache_creation_input_tokens": None,
    "value_states": {
        "started_at": "observed",
        "ended_at": "observed",
        "call_duration_ms": "observed",
        "guest_duration_ms": "observed",
        "model_requested": "observed",
        "model_reported": "observed",
        "route_provider": "observed",
        "model_provider": "not_supported",
        "thinking_requested": "not_requested",
        "thinking_effective": "observed",
        "input_tokens": "observed",
        "output_tokens": "observed",
        "cached_input_tokens": "observed",
        "cache_creation_input_tokens": "not_supported",
    },
}

EXPECTED_F6_REVISE = {
    "run_id": F6_REVISE_RUN_ID,
    "format_version": 6,
    "tool": "codex",
    "tool_version": "0.167.0-alpha.3.2",
    "request_type": "review",
    "state": "revise",
    "exit_code": 10,
    "verdict": "REVISE",
    "reason": "verdict line found",
    "abort_reason": None,
    "session_id": F6_REVISE_SESSION,
    **F6_REVISE_RUN_VALUES,
    "findings": [
        {
            "id": "F1",
            "level": "MUST",
            "file": "tools/claude/README.md",
            "line_from": 107,
            "line_to": 108,
            "section": None,
            "text": "Der Satz nennt eine lesbare Antwort und einen vollständigen Nachweis als hinreichend für "
            "`answered`. Auch ein vollständiger Nachweis kann `is_error: true` enthalten. Dann liefert "
            "`protocol/validate.mjs`, Zeile 357, bei Gast-Exitcode 0 und lesbarer Antwort `error`. "
            "Ersatztext: `On success, the state is answered, without a verdict.`",
            "class": None,
            "finding_id": "mq-20261203T231448746Z-3f68dcb2-f001",
        },
        {
            "id": "F2",
            "level": "MUST",
            "file": "tools/codex/README.md",
            "line_from": 192,
            "line_to": 193,
            "section": None,
            "text": "Auch wenn die lesbare Antwort zur Runde gehört und der Nachweis vollständig ist, ergibt "
            "Gast-Exitcode 1 laut `protocol/validate.mjs`, Zeile 449, `error`. Der neue Satz sagt für diesen "
            "Fall `answered` zu. Ersatztext: `On success, the state is answered, without a verdict.`",
            "class": None,
            "finding_id": "mq-20261203T231448746Z-3f68dcb2-f002",
        },
        {
            "id": "F3",
            "level": "MUST",
            "file": "tools/vibe/README.md",
            "line_from": 190,
            "line_to": 191,
            "section": None,
            "text": "Auch wenn die lesbare Antwort zum Lauf gehört und der Nachweis vollständig ist, ergibt "
            "Gast-Exitcode 1 laut `protocol/validate.mjs`, Zeile 449, `error`. Der neue Satz sagt für diesen "
            "Fall `answered` zu. Ersatztext: `On success, the state is answered, without a verdict.`",
            "class": None,
            "finding_id": "mq-20261203T231448746Z-3f68dcb2-f003",
        },
    ],
    "open_items": [
        {
            "id": "PROBE-FILE",
            "file": "_plan/doku.diff",
            "line_from": 1,
            "line_to": 1,
            "section": None,
            "text": "diff --git a/README.md b/README.md",
        }
    ],
    "findings_status": "ok",
    "findings_notes": [],
    "answer_file": "written",
    "rubric_id": RUBRIC,
    "origin": None,
}

EXPECTED_F6_ERROR = {
    "run_id": F6_ERROR_RUN_ID,
    "format_version": 6,
    "tool": "codex",
    "tool_version": None,
    "request_type": "review",
    "state": "error",
    "exit_code": 12,
    "verdict": None,
    "reason": "time limit reached, no verdict",
    "abort_reason": None,
    "session_id": None,
    **F6_ERROR_RUN_VALUES,
    "findings": None,
    "open_items": None,
    "findings_status": None,
    "findings_notes": None,
    "answer_file": "none",
    "rubric_id": RUBRIC,
    "origin": None,
}

EXPECTED_F6_LOG_REVISE = {
    "run_id": F6_REVISE_RUN_ID,
    "format_version": 6,
    "time": "2026-12-03T23:15:42.505Z",
    "tool": "codex",
    "tool_version": "0.167.0-alpha.3.2",
    "model": "gpt-6.2-astra",
    "state": "revise",
    "request_type": "review",
    "session_id": F6_REVISE_SESSION,
    "reason": "verdict line found",
    "abort_reason": None,
    **F6_REVISE_RUN_VALUES,
    "finding_counts": {"MUST": 3, "SHOULD": 0, "MAY": 0},
    "answer_file": "written",
    "rubric_id": RUBRIC,
    "panel": {"id": "mqp-20261203T231448743Z-a22703a2", "seat": "codex", "round": 1},
    "route": None,
    "origin": None,
}

EXPECTED_F6_LOG_ERROR = {
    "run_id": F6_ERROR_RUN_ID,
    "format_version": 6,
    "time": "2026-12-03T23:27:27.599Z",
    "tool": "codex",
    "tool_version": None,
    "model": None,
    "state": "error",
    "request_type": "review",
    "session_id": None,
    "reason": "time limit reached, no verdict",
    "abort_reason": None,
    **F6_ERROR_RUN_VALUES,
    "finding_counts": None,
    "answer_file": "none",
    "rubric_id": RUBRIC,
    "panel": {"id": "mqp-20261203T231727566Z-c24f7d33", "seat": "codex", "round": 2},
    "route": None,
    "origin": None,
}

EXPECTED_F6_PLAIN = {
    "run_id": F6_PLAIN_RUN_ID,
    "format_version": 6,
    "tool": "codex",
    "tool_version": "0.167.0-alpha.3.2",
    "request_type": "plain_question",
    "state": "answered",
    "exit_code": 16,
    "verdict": None,
    "reason": "answer read, no verdict requested",
    "abort_reason": None,
    "session_id": F6_PLAIN_SESSION,
    **F6_PLAIN_RUN_VALUES,
    "findings": None,
    "open_items": None,
    "findings_status": None,
    "findings_notes": None,
    "answer_file": "written",
    "rubric_id": None,
    "origin": None,
}

EXPECTED_F6_LOG_PLAIN = {
    "run_id": F6_PLAIN_RUN_ID,
    "format_version": 6,
    "time": "2026-12-03T23:31:39.704Z",
    "tool": "codex",
    "tool_version": "0.167.0-alpha.3.2",
    "model": "gpt-6.2-astra",
    "state": "answered",
    "request_type": "plain_question",
    "session_id": F6_PLAIN_SESSION,
    "reason": "answer read, no verdict requested",
    "abort_reason": None,
    **F6_PLAIN_RUN_VALUES,
    "finding_counts": None,
    "answer_file": "written",
    "rubric_id": None,
    "panel": None,
    "route": None,
    "origin": None,
}

EXPECTED_F6_REVIEW_PLAIN = {
    "run_status": "completed",
    "text": "Paris",
    "started_at": "2026-12-03T23:31:35+00:00",
    "first_output_at": None,
    "finished_at": "2026-12-03T23:31:39+00:00",
    "usage": {
        "input_tokens": 25486,
        "output_tokens": 5,
        "cache_write_tokens": None,
        "cache_read_tokens": 0,
        "reasoning_tokens": None,
    },
    "status": {
        "input_tokens": "measured",
        "output_tokens": "measured",
        "cache_write_tokens": "not_observed",
        "cache_read_tokens": "measured",
        "reasoning_tokens": "not_observed",
        "usage": "measured",
        "retry": "not_observed",
        "cost": "not_observed",
        "first_output_at": "not_observed",
    },
    "abort_reason": None,
    "session_ref": F6_PLAIN_SESSION,
    "model": "gpt-6.2-astra",
    "turns": None,
    "provider": "modelquorum-codex",
    "price_version": None,
    "cost": None,
    "currency": None,
    "start_record": None,
}

ASK_READER = mq_result.read_ask_result
LOG_READER = mq_result.read_log_line


def f6(name: str, version=6) -> dict:
    """A real format 6 template, with ``format_version`` set to ``version``."""
    data = data_of(name)
    data["format_version"] = version
    return data


class Format6Templates(unittest.TestCase):
    def test_b2_real_review_result_with_verdict(self):
        """B2: the real result in format 6 with a verdict gives the expectation written out here with all keys; in
        ``MQ_RUN_FORM``, ``request_type`` stands directly after ``tool_version``."""
        result = mq_result.read_ask_result(text_of("ask-f6-codex-revise.json"))
        self.assertEqual(result, EXPECTED_F6_REVISE)
        self.assertEqual(set(result), set(mq_result.MQ_RUN_FORM))
        form = mq_result.MQ_RUN_FORM
        self.assertEqual(form.index("request_type"), form.index("tool_version") + 1)

    def test_b3_real_result_without_proof(self):
        """B3: the real result without evidence (``proof`` ``null``, ``error``) gives the expectation written out here
        with all keys."""
        result = mq_result.read_ask_result(text_of("ask-f6-codex-error.json"))
        self.assertEqual(result, EXPECTED_F6_ERROR)
        self.assertEqual(set(result), set(mq_result.MQ_RUN_FORM))

    def test_b4_real_log_lines(self):
        """B4: the two real log lines each give the expectation written out here with all keys; in ``MQ_LOG_FORM``,
        ``request_type``, ``session_id``, ``reason``, ``abort_reason`` follow directly after ``state``."""
        revise = mq_result.read_log_line(text_of("log-f6-codex-revise.json"))
        self.assertEqual(revise, EXPECTED_F6_LOG_REVISE)
        self.assertEqual(set(revise), set(mq_result.MQ_LOG_FORM))
        error = mq_result.read_log_line(text_of("log-f6-codex-error.json"))
        self.assertEqual(error, EXPECTED_F6_LOG_ERROR)
        self.assertEqual(set(error), set(mq_result.MQ_LOG_FORM))
        form = mq_result.MQ_LOG_FORM
        at = form.index("state")
        self.assertEqual(form[at + 1 : at + 5], ("request_type", "session_id", "reason", "abort_reason"))

    def test_b12_real_plain_question_codex(self):
        """B12: the real result of the request type ``plain_question`` through Codex gives the expectation written out
        here with all keys."""
        result = mq_result.read_ask_result(text_of("ask-f6-codex-plain.json"))
        self.assertEqual(result, EXPECTED_F6_PLAIN)
        self.assertEqual(set(result), set(mq_result.MQ_RUN_FORM))

    def test_b13_real_plain_question_vibe(self):
        """B13: the real result of the request type ``plain_question`` through Vibe gives the single values written out
        here and all keys of ``MQ_RUN_FORM``."""
        result = mq_result.read_ask_result(text_of("ask-f6-vibe-plain.json"))
        self.assertEqual(result["tool"], "vibe")
        self.assertEqual(result["tool_version"], "3.1.5")
        self.assertEqual(result["request_type"], "plain_question")
        self.assertEqual(result["state"], "answered")
        self.assertEqual(result["guest_duration_ms"], 8146.836)
        self.assertIsNone(result["thinking_effective"])
        self.assertEqual(result["value_states"]["thinking_effective"], "not_supported")
        self.assertIsNone(result["rubric_id"])
        self.assertEqual(set(result), set(mq_result.MQ_RUN_FORM))

    def test_b14_real_plain_question_log_line(self):
        """B14: the real log line for B12 gives the expectation written out here with all keys."""
        result = mq_result.read_log_line(text_of("log-f6-codex-plain.json"))
        self.assertEqual(result, EXPECTED_F6_LOG_PLAIN)
        self.assertEqual(set(result), set(mq_result.MQ_LOG_FORM))

    def test_b15_review_result_of_plain_question(self):
        """B15: ``to_review_result`` of the return value of B12 with the text ``Paris`` gives the expectation written
        out here with all keys."""
        result = mq_result.to_review_result(mq_result.read_ask_result(text_of("ask-f6-codex-plain.json")), "Paris")
        self.assertEqual(result, EXPECTED_F6_REVIEW_PLAIN)
        self.assertEqual(set(result), set(contracts.REVIEW_RESULT_FORM))


class Format5(unittest.TestCase):
    def test_b6_format_5_equals_format_6(self):
        """B6: the fixtures of B2 and of the first log line of B4 with ``format_version`` 5 give their expectation with
        ``format_version`` 5; ``tool`` changed to ``vibe`` or ``request_type`` to ``second_opinion`` changes exactly
        this field in the expectation (both readers)."""
        ask = f6("ask-f6-codex-revise.json", 5)
        log = f6("log-f6-codex-revise.json", 5)
        self.assertEqual(ASK_READER(dump(ask)), {**EXPECTED_F6_REVISE, "format_version": 5})
        self.assertEqual(LOG_READER(dump(log)), {**EXPECTED_F6_LOG_REVISE, "format_version": 5})
        for key, value in (("tool", "vibe"), ("request_type", "second_opinion")):
            ask[key] = value
            log[key] = value
            self.assertEqual(ASK_READER(dump(ask)), {**EXPECTED_F6_REVISE, "format_version": 5, key: value}, key)
            self.assertEqual(LOG_READER(dump(log)), {**EXPECTED_F6_LOG_REVISE, "format_version": 5, key: value}, key)
            ask = f6("ask-f6-codex-revise.json", 5)
            log = f6("log-f6-codex-revise.json", 5)

    def test_plain_question_in_format_5(self):
        """The fixtures of B12 and B14 with ``format_version`` 5 give their expectation with ``format_version`` 5."""
        ask = f6("ask-f6-codex-plain.json", 5)
        log = f6("log-f6-codex-plain.json", 5)
        self.assertEqual(ASK_READER(dump(ask)), {**EXPECTED_F6_PLAIN, "format_version": 5})
        self.assertEqual(LOG_READER(dump(log)), {**EXPECTED_F6_LOG_PLAIN, "format_version": 5})


class AbortReason(unittest.TestCase):
    def test_b5_value_follows_state(self):
        """B5: ``abort_reason`` is the value with ``observed``, otherwise ``None`` (both readers, formats 5 and 6)."""
        cases = (
            ({"state": "observed", "value": "max_turns"}, "max_turns"),
            ({"state": "not_observed", "value": "max_turns"}, None),
            ({"state": "observed", "value": "turn did not complete"}, "turn did not complete"),
        )
        for version in (5, 6):
            for given, expected in cases:
                ask = f6("ask-f6-codex-error.json", version)
                ask["abort_reason"] = given
                self.assertEqual(ASK_READER(dump(ask))["abort_reason"], expected, (version, given))
                log = f6("log-f6-codex-error.json", version)
                log["abort_reason"] = given
                self.assertEqual(LOG_READER(dump(log))["abort_reason"], expected, (version, given))

    def test_b5a_tool_and_abort_reason_do_not_come_from_proof_or_route(self):
        """B5a: from format 5, ``tool`` comes from the top, not from ``proof`` or ``route``, and ``abort_reason`` from
        the top, not from ``proof`` (only ``read_ask_result``)."""
        for version in (5, 6):
            ask = f6("ask-f6-codex-revise.json", version)
            ask["proof"]["tool"] = "vibe"
            ask["proof"]["abort_reason"] = "max_turns"
            result = ASK_READER(dump(ask))
            self.assertEqual(result["tool"], "codex", version)
            self.assertIsNone(result["abort_reason"], version)
            ask = f6("ask-f6-codex-error.json", version)
            ask["route"] = {"id": "r", "tool": "vibe", "model": "m", "data_class": "d"}
            self.assertEqual(ASK_READER(dump(ask))["tool"], "codex", version)

    def test_b7_format_4_does_not_read_the_new_keys(self):
        """B7: in format 4, ``read_ask_result`` does not read ``tool``, ``request_type`` and ``abort_reason`` at the
        top, and ``read_log_line`` does not read ``request_type``, ``session_id``, ``reason`` and ``abort_reason``; the
        return value stays that of required cases 1 and 3, also with ``abort_reason`` ``[]``."""
        for abort_reason in ({"state": "observed", "value": "max_turns"}, []):
            ask = codex_ask()
            ask.update({"tool": "vibe", "request_type": "review", "abort_reason": abort_reason})
            self.assertEqual(ASK_READER(dump(ask)), EXPECTED_CODEX)
            log = vibe_log()
            log.update({"request_type": "review", "session_id": "x", "reason": "y", "abort_reason": abort_reason})
            self.assertEqual(LOG_READER(dump(log)), EXPECTED_LOG)


class MissingKeysFormat5And6(unittest.TestCase):
    def assert_message(self, reader, data, expected):
        """``reader`` raises ``ValueError`` with exactly the text ``expected``."""
        with self.assertRaises(ValueError, msg=expected) as ctx:
            reader(dump(data))
        self.assertEqual(str(ctx.exception), expected)

    def test_b8_missing_keys(self):
        """B8: per missing new key an error that names it (both readers, formats 5 and 6)."""
        ask_cases = (
            ("tool", "mq result: tool is missing"),
            ("request_type", "mq result: request_type is missing"),
            ("abort_reason", "mq result: abort_reason is missing"),
        )
        log_cases = (
            ("request_type", "mq result: request_type is missing"),
            ("session_id", "mq result: session_id is missing"),
            ("reason", "mq result: reason is missing"),
            ("abort_reason", "mq result: abort_reason is missing"),
        )
        for version in (5, 6):
            for key, expected in ask_cases:
                data = f6("ask-f6-codex-error.json", version)
                del data[key]
                self.assert_message(ASK_READER, data, expected)
            for key, expected in log_cases:
                data = f6("log-f6-codex-error.json", version)
                del data[key]
                self.assert_message(LOG_READER, data, expected)

    def test_b8_request_type_null_is_read(self):
        """B8, counter check: ``request_type`` ``null`` succeeds and is ``None`` (both readers, formats 5 and 6)."""
        for version in (5, 6):
            data = f6("ask-f6-codex-error.json", version)
            data["request_type"] = None
            self.assertIsNone(ASK_READER(dump(data))["request_type"], version)
            data = f6("log-f6-codex-error.json", version)
            data["request_type"] = None
            self.assertIsNone(LOG_READER(dump(data))["request_type"], version)

    def test_b9_abort_reason_form(self):
        """B9: ``abort_reason`` as text, list, ``null``, without ``state``, without ``value`` gives one error each with
        the full text (both readers, formats 5 and 6)."""
        cases = (
            ("text", "mq result: abort_reason is not an object"),
            ([], "mq result: abort_reason is not an object"),
            (None, "mq result: abort_reason is not an object"),
            ({"value": None}, "mq result: abort_reason.state is missing"),
            ({"state": "observed"}, "mq result: abort_reason.value is missing"),
        )
        for version in (5, 6):
            for given, expected in cases:
                data = f6("ask-f6-codex-error.json", version)
                data["abort_reason"] = given
                self.assert_message(ASK_READER, data, expected)
                data = f6("log-f6-codex-error.json", version)
                data["abort_reason"] = given
                self.assert_message(LOG_READER, data, expected)

    def test_b10_unsupported_formats(self):
        """B10: check the exact error message from both readers for 3, 8, "6", 6.0 and true."""
        cases = (
            (3, "mq result: format_version 3 is not read (expected 4 to 7)"),
            (8, "mq result: format_version 8 is not read (expected 4 to 7)"),
            ("6", "mq result: format_version '6' is not read (expected 4 to 7)"),
            (6.0, "mq result: format_version 6.0 is not read (expected 4 to 7)"),
            (True, "mq result: format_version True is not read (expected 4 to 7)"),
        )
        for given, expected in cases:
            data = f6("ask-f6-codex-error.json", given)
            self.assert_message(ASK_READER, data, expected)
            data = f6("log-f6-codex-error.json", given)
            self.assert_message(LOG_READER, data, expected)


class ReviewResultAnswered(unittest.TestCase):
    def test_b11_error_without_proof(self):
        """B11: ``to_review_result`` of the return value of B3 is ``failed`` with the text from ``reason``, ``provider``
        ``modelquorum-codex``, ``model`` from ``model_requested`` and without observed usage values; with
        ``abort_reason`` ``observed`` ``max_turns`` in the input (and ``request_type`` ``plain_question``, ``rubric_id``
        ``null``) the text comes from the latter."""
        result = mq_result.to_review_result(mq_result.read_ask_result(text_of("ask-f6-codex-error.json")), None)
        self.assertEqual(result["run_status"], "failed")
        self.assertEqual(result["abort_reason"], "modelquorum error: time limit reached, no verdict")
        self.assertEqual(result["provider"], "modelquorum-codex")
        self.assertEqual(result["model"], "gpt-6.2-astra")
        self.assertEqual(
            result["usage"],
            {
                "input_tokens": None,
                "output_tokens": None,
                "cache_write_tokens": None,
                "cache_read_tokens": None,
                "reasoning_tokens": None,
            },
        )
        self.assertEqual(result["status"]["usage"], "not_observed")
        data = data_of("ask-f6-codex-error.json")
        data.update(
            {
                "request_type": "plain_question",
                "rubric_id": None,
                "abort_reason": {"state": "observed", "value": "max_turns"},
            }
        )
        result = mq_result.to_review_result(mq_result.read_ask_result(dump(data)), None)
        self.assertEqual(result["run_status"], "failed")
        self.assertEqual(result["abort_reason"], "modelquorum error: max_turns")


HOST = "h1-" + "ab12cd34" * 4
OBSERVED = {
    "state": "observed",
    "tool": "claude",
    "session_id": "0f1e2d3c-aaaa-4bbb-8ccc-123456789abc",
    "source": "CLAUDE_CODE_SESSION_ID",
    "host": HOST,
    "host_label": "build-a",
}
GIVEN = {
    "state": "given",
    "tool": "codex",
    "session_id": "01a2b3c4-d5e6-7f80-9a1b-2c3d4e5f6a7b",
    "source": "option",
    "host": None,
    "host_label": None,
}
HANDOFF = {
    "state": "observed",
    "tool": "vibe",
    "session_id": "sess.7_x-1",
    "source": "handoff:CODEX_THREAD_ID",
    "host": None,
    "host_label": "label 1",
}
UNKNOWN = {"state": "unknown", "tool": None, "session_id": None, "source": None, "host": None, "host_label": None}
UNKNOWN_WITH_HOST = {**UNKNOWN, "host": HOST, "host_label": "build-a"}


def f7_ask(origin=OBSERVED, name="ask-f6-codex-revise.json") -> dict:
    """A real format 6 result, read as format 7 with ``origin`` (the one field format 7 adds)."""
    data = f6(name, 7)
    data["origin"] = copy.deepcopy(origin)
    return data


def f7_log(origin=OBSERVED, name="log-f6-codex-revise.json") -> dict:
    """A real format 6 log line, read as format 7 with ``origin``."""
    data = f6(name, 7)
    data["origin"] = copy.deepcopy(origin)
    return data


class Format7Readable(unittest.TestCase):
    def test_p1_each_state_is_read_with_all_six_fields(self):
        """P1: ask result and log line in format 7 with ``observed``, ``given`` (host and label ``null``), a
        ``handoff:`` source and ``unknown``; the return carries ``origin`` with all six fields and
        format_version is 7; all remaining fields match the format 6 expectation."""
        for origin in (OBSERVED, GIVEN, HANDOFF, UNKNOWN, UNKNOWN_WITH_HOST):
            ask = ASK_READER(dump(f7_ask(origin)))
            self.assertEqual(ask, {**EXPECTED_F6_REVISE, "format_version": 7, "origin": origin}, origin)
            self.assertEqual(set(ask["origin"]), set(mq_result.ORIGIN_KEYS))
            log = LOG_READER(dump(f7_log(origin)))
            self.assertEqual(log, {**EXPECTED_F6_LOG_REVISE, "format_version": 7, "origin": origin}, origin)
            self.assertEqual(set(log["origin"]), set(mq_result.ORIGIN_KEYS))

    def test_p1_both_forms_carry_origin(self):
        self.assertIn("origin", mq_result.MQ_RUN_FORM)
        self.assertIn("origin", mq_result.MQ_LOG_FORM)

    def test_p1_other_templates_of_format_7(self):
        """The error result without proof and the plain question (also over another tool) are read in format 7."""
        for name in (
            "ask-f6-codex-error.json",
            "ask-f6-codex-plain.json",
            "ask-f6-vibe-plain.json",
            "ask-f6-claude-plain.json",
        ):
            self.assertEqual(ASK_READER(dump(f7_ask(GIVEN, name)))["origin"], GIVEN, name)
        for name in ("log-f6-codex-error.json", "log-f6-codex-plain.json"):
            self.assertEqual(LOG_READER(dump(f7_log(GIVEN, name)))["origin"], GIVEN, name)

    def test_p1_changing_one_result_does_not_affect_a_fresh_read(self):
        data = f7_ask()
        result = ASK_READER(dump(data))
        result["origin"]["state"] = "changed"
        self.assertEqual(ASK_READER(dump(data))["origin"], OBSERVED)

    def test_p1_formats_4_to_6_ignore_a_foreign_origin(self):
        """Formats 4 to 6: ``origin`` is ``None`` also when the input carries such a field."""
        for ask, log, expected_ask, expected_log in (
            (codex_ask(), vibe_log(), EXPECTED_CODEX, EXPECTED_LOG),
            (
                f6("ask-f6-codex-revise.json", 5),
                f6("log-f6-codex-revise.json", 5),
                {**EXPECTED_F6_REVISE, "format_version": 5},
                {**EXPECTED_F6_LOG_REVISE, "format_version": 5},
            ),
            (
                f6("ask-f6-codex-revise.json"),
                f6("log-f6-codex-revise.json"),
                EXPECTED_F6_REVISE,
                EXPECTED_F6_LOG_REVISE,
            ),
        ):
            for foreign in (OBSERVED, "not an origin", []):
                ask["origin"], log["origin"] = foreign, foreign
                self.assertEqual(ASK_READER(dump(ask)), expected_ask)
                self.assertEqual(LOG_READER(dump(log)), expected_log)
                self.assertIsNone(ASK_READER(dump(ask))["origin"])

    def test_p1_real_format_7_evidence(self):
        """Read a sanitized format 7 ask result and the corresponding log line from the same live run (identifiers,
        host, file names and finding and open-item texts replaced by invented values; structure and all other values as
        written)."""
        origin = {
            "state": "observed",
            "tool": "claude",
            "session_id": "00000000-1111-4222-8333-444444444444",
            "source": "CLAUDE_CODE_SESSION_ID",
            "host": "h1-" + "c0ffee00" * 4,
            "host_label": None,
        }
        ask = ASK_READER(text_of("ask-f7-codex-revise.json"))
        log = LOG_READER(text_of("log-f7-codex-revise.json"))
        for result in (ask, log):
            self.assertEqual(result["format_version"], 7)
            self.assertEqual(result["origin"], origin)
            self.assertEqual(set(result["origin"]), set(mq_result.ORIGIN_KEYS))
            self.assertEqual(
                (result["run_id"], result["state"], result["tool"], result["request_type"]),
                ("mq-20261208T195237779Z-1a2b3c4d", "revise", "codex", "review"),
            )
        self.assertEqual(set(ask), set(mq_result.MQ_RUN_FORM))
        self.assertEqual(set(log), set(mq_result.MQ_LOG_FORM))
        self.assertEqual(len(ask["findings"]), 9)
        self.assertEqual(log["finding_counts"], {"MUST": 9, "SHOULD": 0, "MAY": 0})


class Format7Unreadable(unittest.TestCase):
    def bad(self, change):
        """Return OBSERVED with the fields from change applied."""
        return {**OBSERVED, **change}

    def cases(self):
        five = {k: v for k, v in OBSERVED.items() if k != "host_label"}
        seven = {**OBSERVED, "extra": 1}
        return (
            ("origin", "not an object", None),
            ("origin", "a list", []),
            ("origin", "five fields", five),
            ("origin", "seven fields", seven),
            ("origin.state", "foreign state", self.bad({"state": "seen"})),
            ("origin.state", "state not text", self.bad({"state": 3})),
            ("origin.tool", "unknown with tool", {**UNKNOWN, "tool": "claude"}),
            ("origin.session_id", "unknown with session", {**UNKNOWN, "session_id": "s1"}),
            ("origin.source", "unknown with source", {**UNKNOWN, "source": "option"}),
            ("origin.session_id", "observed without session_id", self.bad({"session_id": None})),
            ("origin.session_id", "observed with empty session_id", self.bad({"session_id": ""})),
            ("origin.source", "observed without source", self.bad({"source": None})),
            ("origin.source", "given with empty source", {**GIVEN, "source": ""}),
            ("origin.tool", "foreign tool", self.bad({"tool": "gemini"})),
            ("origin.tool", "observed without tool", self.bad({"tool": None})),
            ("origin.host", "host not text", self.bad({"host": 5})),
            ("origin.host_label", "label not text", self.bad({"host_label": ["x"]})),
        )

    def test_p2_each_case_is_an_error_naming_the_field(self):
        for field, label, origin in self.cases():
            for reader, data in ((ASK_READER, f7_ask(origin)), (LOG_READER, f7_log(origin))):
                with self.assertRaises(ValueError, msg=(label, reader.__name__)) as ctx:
                    reader(dump(data))
                text = str(ctx.exception)
                self.assertTrue(text.startswith("mq result: " + field), (label, text))

    def test_p2_missing_origin_in_format_7(self):
        for reader, data in ((ASK_READER, f7_ask()), (LOG_READER, f7_log())):
            del data["origin"]
            with self.assertRaises(ValueError) as ctx:
                reader(dump(data))
            self.assertEqual(str(ctx.exception), "mq result: origin is missing")

    def test_p2_format_8_and_true(self):
        for given in (8, True):
            for reader, data in ((ASK_READER, f7_ask()), (LOG_READER, f7_log())):
                data["format_version"] = given
                with self.assertRaises(ValueError) as ctx:
                    reader(dump(data))
                self.assertEqual(
                    str(ctx.exception), f"mq result: format_version {given!r} is not read (expected 4 to 7)"
                )

    def test_check_origin_returns_the_checked_object(self):
        self.assertEqual(mq_result.check_origin(OBSERVED), OBSERVED)
        self.assertIsNot(mq_result.check_origin(OBSERVED), OBSERVED)
        self.assertEqual(mq_result.check_origin(UNKNOWN_WITH_HOST), UNKNOWN_WITH_HOST)


if __name__ == "__main__":
    unittest.main()
