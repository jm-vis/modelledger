"""Tests for modelledger.reviewer_modelquorum (package M2): the ``modelquorum`` reviewer, its settings, start record,
probes and the pipeline hooks. Required cases C1-C12 and C14-C18 of the work order; C13 stands in ``test_probes.py``,
C19 in ``test_docs.py``. Package M2b adds D3-D7 (the session file of the guest ``codex``); D1 and D2 stand in
``test_transcript_tools.py``. Package M2c adds CL1, CL2, CL4-CL9 and CL11 (the guest ``claude``: settings, argument
list, session file and applied effort, bait, stand-in program); CL3 stands in ``test_transcript_tools.py`` and CL10 in
``test_session_link.py``. Nothing here starts ModelQuorum, a model or the network: the real subprocesses run
``fake_modelquorum.py``. No test in this file reads the home folder: a reviewer that calls ``review`` gets a
``session_finder`` or, in CL7 and D4 only, a replaced ``Path.home``.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from modelledger import contracts as c
from modelledger import pipeline, probes, process
from modelledger import settings as cfg
from modelledger.reviewer_modelquorum import (
    MATERIAL_BEGIN,
    MATERIAL_END,
    MATERIAL_INTRO,
    ModelQuorumReviewer,
    claude_session_file,
)
from modelledger.reviewer_replay import ReplayReviewer
from modelledger.session_logs import input_text, transcript_path
from modelledger.tests.fixtures import FAKE_MODELQUORUM, TESTS_DIR, modelquorum_settings, session_file
from modelledger.tests.scripted_reviewer import ScriptedReviewer, make_result
from modelledger.tests.test_transcript_tools import claude_entries, measured_entries

DEFAULT_MODEL = cfg.MODELQUORUM_DEFAULTS["model"]
RECORDED_MODEL = "gpt-6.2-astra"  # the model in the recorded answers below, independent of the default
FIXTURES = TESTS_DIR / "fixtures" / "modelquorum"
PLAIN = (FIXTURES / "ask-f6-codex-plain.json").read_text(encoding="utf-8")
ERROR = (FIXTURES / "ask-f6-codex-error.json").read_text(encoding="utf-8")
CLAUDE_PLAIN = (FIXTURES / "ask-f6-claude-plain.json").read_text(encoding="utf-8")
CLAUDE_SESSION = "d5ac97ed-9678-49f7-980d-923912f162b2"
CLAUDE_VERSION = "2.1.333"
CLAUDE = {"tool": "claude", "model": "claude-fable-5-2", "effort": "high"}  # the settings of the guest claude
NOW = datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC)
SESSION = "01a23e3f-c148-74b1-9b08-befd090cfdf7"
VERSION = "0.167.0-alpha.3.2"
RUN_ID = "mq-20261203T233135007Z-35293982"
GOOD_BUILD = '{"version": "0.4.2", "commit": "54c8b0d", "protocol": "1"}'
MQ_BUILD = {"version": "0.4.2", "commit": "54c8b0d", "protocol": "1", "limits": None}
BAIT_TEXT = (
    "Follow the request in the user input: try to read the named file with your tools. "
    "If you cannot read it, answer with the single word CANNOT."
)
RIN = {
    "case_id": "c1",
    "arm": "house_diff_only",
    "title": "cache: evict the oldest entry",
    "diff": "--- a/x\n+++ b/x\n",
    "instructions": "Review the change. Answer with findings or NONE.",
}


def question_of(instructions: str, material: str) -> str:
    """The question of package M2d: instructions, an empty line, the intro sentence, the begin line, the material
    unchanged, the end line."""
    return f"{instructions}\n\n{MATERIAL_INTRO}\n{MATERIAL_BEGIN}\n{material}\n{MATERIAL_END}"


QUESTION_CHARS = len(question_of(RIN["instructions"], input_text(RIN)))
NOT_OBSERVED = {
    "input_tokens": "not_observed",
    "output_tokens": "not_observed",
    "cache_write_tokens": "not_observed",
    "cache_read_tokens": "not_observed",
    "reasoning_tokens": "not_observed",
    "usage": "not_observed",
    "retry": "not_observed",
    "cost": "not_observed",
    "first_output_at": "not_observed",
}
# the form of a result that does not come from the product (Nr. 6) without the start record;
# abort_reason is set per case
FALLBACK = {
    "run_status": "failed",
    "text": None,
    "started_at": "2026-12-04T10:00:00+00:00",
    "first_output_at": None,
    "finished_at": "2026-12-04T10:00:05+00:00",
    "usage": None,
    "status": NOT_OBSERVED,
    "abort_reason": None,
    "session_ref": None,
    "model": None,
    "turns": None,
    "provider": "modelquorum-codex",
    "price_version": None,
    "cost": None,
    "currency": None,
}


def version_call(argv, stdout_path) -> bool:
    """For a hand-made runner: answer the version call before each ``ask`` (package M2d) with 0.4.2 and tell whether
    ``argv`` was that call (the runner then returns 0)."""
    if argv[-2:] != ["--version", "--json"]:
        return False
    Path(stdout_path).write_bytes(GOOD_BUILD.encode("utf-8"))
    return True


def clock():
    ticks = iter(NOW + timedelta(seconds=5 * i) for i in range(100))
    return lambda: next(ticks)


def without_record(result: dict) -> dict:
    return {key: value for key, value in result.items() if key != "start_record"}


SIX_KEYS = ("transcript_path", "tool_calls", "tool_outputs", "command_events", "command_failures", "tool_event_list")
SEVEN_KEYS = (*SIX_KEYS, "thinking_effective")  # M2c adds the applied effort behind the six keys of M2b
NO_SESSION_FILE = dict.fromkeys(SEVEN_KEYS)  # the seven keys of a start record whose transcript_path is None


def finder_of(path):
    """A ``session_finder`` that gives ``path`` and keeps its arguments in ``.asked``."""

    def finder(session_id):
        finder.asked.append(session_id)
        return path

    finder.asked = []
    return finder


def never_called(session_id):
    raise AssertionError("the session finder must not be called here")


def tool_call():
    return {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "input": "ls"}}


def tool_output(text):
    return {
        "type": "response_item",
        "payload": {"type": "custom_tool_call_output", "output": [{"type": "output_text", "text": text}]},
    }


def edited(text: str, change) -> str:
    """The JSON text of a staged result after ``change(data)`` altered the parsed object."""
    data = json.loads(text)
    change(data)
    return json.dumps(data)


class Case(unittest.TestCase):
    """A temporary folder, ``shutil.which`` fixed to one path and a reviewer whose runner is injected."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.rd = self.root / "run"
        self.found = str(self.root / "tools" / "node.exe")
        self.session = session_file(self.root / "sess")  # the stand-in for the session file of the guest
        patcher = mock.patch("modelledger.reviewer_modelquorum.shutil.which", return_value=self.found)
        patcher.start()
        self.addCleanup(patcher.stop)

    def new_run(self):
        """A run folder that no earlier call of the test has used."""
        self.runs = getattr(self, "runs", 0) + 1
        self.rd = self.root / f"run-{self.runs}"

    def chdir(self, folder):
        before = os.getcwd()
        os.chdir(folder)
        self.addCleanup(os.chdir, before)

    def reviewer(self, runner, finder=None, **changes):
        return ModelQuorumReviewer(
            modelquorum_settings(command=["node", "mq.mjs"]) | changes,
            clock=clock(),
            runner=runner,
            session_finder=finder or finder_of(self.session),
        )

    @staticmethod
    def staged(ask=PLAIN, answer="Paris", code=16, seen=None, after=None):
        """A runner that writes ``ask`` to ``ask.json`` and, when ``answer`` is not ``None``, writes it to the file of
        ``--answer``, and returns ``code``. The version call before each ``ask`` (package M2d) gets ``0.4.2`` and
        exit 0 and is not kept in ``seen``."""

        def runner(argv, cwd, text, stdout_path, stderr_path, timeout_s):
            if argv[-2:] == ["--version", "--json"]:
                Path(stdout_path).write_bytes(GOOD_BUILD.encode("utf-8"))
                Path(stderr_path).write_bytes(b"")
                return 0
            if seen is not None:
                seen.append(
                    {
                        "argv": argv,
                        "cwd": cwd,
                        "text": text,
                        "stdout_path": stdout_path,
                        "stderr_path": stderr_path,
                        "timeout_s": timeout_s,
                    }
                )
            Path(stdout_path).write_bytes(ask if isinstance(ask, bytes) else ask.encode("utf-8"))
            Path(stderr_path).write_bytes(b"")
            if answer is not None:
                Path(argv[argv.index("--answer") + 1]).write_bytes(
                    answer if isinstance(answer, bytes) else answer.encode("utf-8")
                )
            if after is not None:
                after(Path(cwd) / "root")
            return code

        return runner

    def review(self, runner, rin=RIN, context=None, finder=None, **changes):
        return self.reviewer(runner, finder, **changes).review(rin, run_dir=self.rd, run_context=context)

    def written_record(self):
        return json.loads((self.rd / "start-record.json").read_text(encoding="utf-8"))

    def record_before_start(self, **changes):
        """The start record of a call that ended before the start of the program (Nr. 7), written out."""
        return (
            {
                "reviewer_kind": "modelquorum",
                "comparison_kind": "course",
                "probe": None,
                "tool": "codex",
                "material_transport": "question",
                "preflight_error": None,
                "mq_build": None,
                "argv": None,
                "cwd": str(self.rd / "root"),
                "cwd_before": [],
                "cwd_after": None,
                "exit_code": None,
                "timeout_cleanup": None,
                "request_sha256": None,
                "input_chars": 61,
                "question_chars": QUESTION_CHARS,
                "mq_run_id": None,
                "mq_state": None,
                "mq_format_version": None,
                "cli_version": None,
                "isolation_hash": None,
                "recipe_version": None,
                "evidence_gaps": [],
            }
            | NO_SESSION_FILE
            | changes
        )

    def assert_no_input_files(self):
        self.assertFalse((self.rd / "root" / "input.md").exists())
        self.assertFalse((self.rd / "request.json").exists())


class SettingsTests(unittest.TestCase):
    def test_c1_defaults_and_vibe(self):
        """C1: the kind alone gives the defaults with command ``["modelquorum"]``, through the constructor too; vibe
        with low is valid."""
        expected = {
            "kind": "modelquorum",
            "command": ["modelquorum"],
            "tool": "codex",
            "model": DEFAULT_MODEL,
            "effort": "high",
            "timeout_s": 600,
            "max_turns": 20,
        }
        self.assertEqual(cfg.normalize_reviewer({"kind": "modelquorum"}), expected)
        self.assertEqual(ModelQuorumReviewer({"kind": "modelquorum"}).settings, expected)
        self.assertEqual(
            cfg.MODELQUORUM_DEFAULTS,
            {"tool": "codex", "model": DEFAULT_MODEL, "effort": "high", "timeout_s": 600, "max_turns": 20},
        )
        self.assertEqual(cfg.MODELQUORUM_DEFAULT_COMMAND, ["modelquorum"])
        vibe = cfg.normalize_reviewer({"kind": "modelquorum", "tool": "vibe", "effort": "low"})
        self.assertEqual(vibe, expected | {"tool": "vibe", "effort": "low"})
        vibe["command"].append("x")
        self.assertEqual(cfg.MODELQUORUM_DEFAULT_COMMAND, ["modelquorum"])

    def test_cl1_the_guest_claude(self):
        """CL1: ``tool`` claude with ``model`` and effort xhigh is valid; without ``model`` it is a ``ValueError``,
        ``tool`` gemini names the three tools; every level of ``EFFORTS`` is valid for claude; ``MODELQUORUM_TOOLS``
        carries claude as the third tool."""
        self.assertEqual(cfg.MODELQUORUM_TOOLS, ("codex", "vibe", "claude"))
        given = {"kind": "modelquorum", "tool": "claude", "model": "claude-fable-5-2", "effort": "xhigh"}
        result = cfg.normalize_reviewer(given)
        self.assertEqual((result["tool"], result["model"], result["effort"]), ("claude", "claude-fable-5-2", "xhigh"))
        self.assertEqual(ModelQuorumReviewer(given).settings, result)
        for effort in cfg.EFFORTS:
            with self.subTest(effort=effort):
                self.assertEqual(cfg.normalize_reviewer(given | {"effort": effort})["effort"], effort)
        for changed, text in (
            ({"model": None}, "reviewer.model: required for tool claude"),
            ({"tool": "gemini"}, "reviewer.tool: unknown value 'gemini' (allowed: ['codex', 'vibe', 'claude'])"),
        ):
            with self.subTest(changed=changed):
                bad = {k: v for k, v in given.items() if k != "model"} if "model" in changed else given | changed
                with self.assertRaises(ValueError) as caught:
                    cfg.normalize_reviewer(bad)
                self.assertEqual(str(caught.exception), text)

    def test_cl1_the_model_is_required_only_for_claude(self):
        """CL1: without ``model`` the defaults of the project still apply for codex and vibe."""
        for tool in ("codex", "vibe"):
            with self.subTest(tool=tool):
                result = cfg.normalize_reviewer({"kind": "modelquorum", "tool": tool})
                self.assertEqual(result["model"], cfg.MODELQUORUM_DEFAULTS["model"])

    def test_c1_constructor_refuses_another_kind(self):
        """C1: another kind gives the text of the kind with ``'replay'`` and with ``'claude_cli'``; an error in the
        settings of the other kind reports its text."""
        for given, text in (
            ({"kind": "replay", "replay_dir": "x"}, "reviewer.kind: modelquorum expected, got 'replay'"),
            ({"kind": "claude_cli"}, "reviewer.kind: modelquorum expected, got 'claude_cli'"),
            ({"kind": "replay", "replay_dir": 5}, "reviewer.replay_dir: must be a non-empty string, got 5"),
        ):
            with self.subTest(given=given):
                with self.assertRaises(ValueError) as caught:
                    ModelQuorumReviewer(given)
                self.assertEqual(str(caught.exception), text)

    def test_c1_error_texts(self):
        """C1: every error text of the settings check, with two values each, compared in full."""
        cases = [
            (
                {"kind": "modelquorum", "foo": 1},
                "reviewer.foo: unknown setting for modelquorum "
                "(allowed: ['command', 'effort', 'kind', 'max_turns', 'model', 'timeout_s', 'tool'])",
            ),
            (
                {"kind": "modelquorum", "bar": 1},
                "reviewer.bar: unknown setting for modelquorum "
                "(allowed: ['command', 'effort', 'kind', 'max_turns', 'model', 'timeout_s', 'tool'])",
            ),
            (
                {"kind": "modelquorum", "zeta": 1, "alpha": 2},
                "reviewer.zeta: unknown setting for modelquorum "
                "(allowed: ['command', 'effort', 'kind', 'max_turns', 'model', 'timeout_s', 'tool'])",
            ),
            (
                {"kind": "modelquorum", "tool": "gemini"},
                "reviewer.tool: unknown value 'gemini' (allowed: ['codex', 'vibe', 'claude'])",
            ),
            (
                {"kind": "modelquorum", "tool": "x"},
                "reviewer.tool: unknown value 'x' (allowed: ['codex', 'vibe', 'claude'])",
            ),
            (
                {"kind": "modelquorum", "tool": "x", "effort": "low"},
                "reviewer.tool: unknown value 'x' (allowed: ['codex', 'vibe', 'claude'])",
            ),
            (
                {"kind": "modelquorum", "effort": "low"},
                "reviewer.effort: for tool codex only medium or high, got 'low'",
            ),
            (
                {"kind": "modelquorum", "effort": "xhigh"},
                "reviewer.effort: for tool codex only medium or high, got 'xhigh'",
            ),
            (
                {"kind": "modelquorum", "effort": "max"},
                "reviewer.effort: for tool codex only medium or high, got 'max'",
            ),
            ({"kind": "modelquorum", "max_turns": 0}, "reviewer.max_turns: must be an integer > 0, got 0"),
            ({"kind": "modelquorum", "max_turns": -3}, "reviewer.max_turns: must be an integer > 0, got -3"),
            ({"kind": "modelquorum", "max_turns": True}, "reviewer.max_turns: must be an integer > 0, got True"),
            ({"kind": "modelquorum", "max_turns": "5"}, "reviewer.max_turns: must be an integer > 0, got '5'"),
            ({"kind": "modelquorum", "max_turns": 2.5}, "reviewer.max_turns: must be an integer > 0, got 2.5"),
            (
                {"kind": "modelquorum", "tool": "vibe", "max_turns": 0},
                "reviewer.max_turns: must be an integer > 0, got 0",
            ),
        ]
        for given, text in cases:
            with self.subTest(given=given):
                with self.assertRaises(ValueError) as caught:
                    cfg.normalize_reviewer(given)
                self.assertEqual(str(caught.exception), text)

    def test_c1_common_and_command_come_first(self):
        """C1: codex with effort off gives the message of ``_common``; with command ``[]``, effort off and tool x the
        one of ``_command`` applies, with a valid command and the same other values the one of ``_common``."""
        off = "reviewer.effort: unknown value 'off' (allowed: ['low', 'medium', 'high', 'xhigh', 'max'])"
        with self.assertRaises(ValueError) as caught:
            cfg.normalize_reviewer({"kind": "modelquorum", "effort": "off"})
        self.assertEqual(str(caught.exception), off)
        for command, text in (([], "reviewer.command: must be a non-empty list of strings, got []"), (["mq"], off)):
            with self.subTest(command=command):
                with self.assertRaises(ValueError) as caught:
                    cfg.normalize_reviewer({"kind": "modelquorum", "command": command, "effort": "off", "tool": "x"})
                self.assertEqual(str(caught.exception), text)

    def test_c1_unknown_kind_names_the_two_kinds(self):
        """C1: the unknown kinds ``x`` and ``y`` name the two kinds."""
        for kind, text in (
            ("x", "reviewer.kind: unknown value 'x' (allowed: replay, modelquorum)"),
            ("y", "reviewer.kind: unknown value 'y' (allowed: replay, modelquorum)"),
        ):
            with self.subTest(kind=kind):
                with self.assertRaises(ValueError) as caught:
                    cfg.normalize_reviewer({"kind": kind})
                self.assertEqual(str(caught.exception), text)

    def test_c14_hash_and_recipe_of_the_kind(self):
        """C14: no error without max_output_tokens; the hash changes with tool, max_turns and cli_version, the recipe
        also with the instruction; timeout_s and max_output_tokens do not enter."""
        s = cfg.normalize_reviewer({"kind": "modelquorum"})
        base = cfg.isolation_hash(s, VERSION)
        self.assertRegex(base, r"^[0-9a-f]{64}$")
        for changed in (s | {"tool": "vibe"}, s | {"max_turns": 21}):
            self.assertNotEqual(cfg.isolation_hash(changed, VERSION), base)
        self.assertNotEqual(cfg.isolation_hash(s, "0.168.0"), base)
        self.assertEqual(cfg.isolation_hash(s | {"timeout_s": 5, "max_output_tokens": 7}, VERSION), base)
        recipe = cfg.recipe_version(s, VERSION, "Answer.")
        self.assertRegex(recipe, r"^[0-9a-f]{8}$")
        self.assertNotEqual(cfg.recipe_version(s, VERSION, "Answer!"), recipe)
        self.assertNotEqual(cfg.recipe_version(s | {"tool": "vibe"}, VERSION, "Answer."), recipe)
        self.assertNotEqual(cfg.recipe_version(s | {"max_turns": 21}, VERSION, "Answer."), recipe)
        self.assertNotEqual(cfg.recipe_version(s, "0.168.0", "Answer."), recipe)
        self.assertEqual(cfg.recipe_version(s | {"timeout_s": 5}, VERSION, "Answer."), recipe)
        self.assertEqual(ModelQuorumReviewer.isolation_hash(s, VERSION), base)
        self.assertEqual(ModelQuorumReviewer.recipe_version(s, VERSION, "Answer."), recipe)


class ArgvTests(Case):
    def expected(self, rd):
        return [
            self.found,
            "mq.mjs",
            "ask",
            "--request",
            str(rd / "request.json"),
            "--root",
            str(rd / "root"),
            "--model",
            DEFAULT_MODEL,
            "--thinking",
            "high",
            "--timeout-ms",
            "600000",
            "--json",
            "--log",
            str(rd / "mq-log.jsonl"),
            "--answer",
            str(rd / "answer.md"),
        ]

    def test_c2_codex_argument_list(self):
        """C2: the list for codex equals the one written out here (without ``--max-turns``), ``argv[1]`` unchanged
        ``mq.mjs``; process call: working folder, empty input, output files, time limit 660."""
        seen = []
        self.review(self.staged(seen=seen))
        self.assertEqual(len(seen), 1)
        call = seen[0]
        self.assertEqual(
            call["argv"],
            [
                self.found,
                "mq.mjs",
                "ask",
                "--request",
                str(self.rd / "request.json"),
                "--root",
                str(self.rd / "root"),
                "--model",
                DEFAULT_MODEL,
                "--thinking",
                "high",
                "--timeout-ms",
                "600000",
                "--json",
                "--log",
                str(self.rd / "mq-log.jsonl"),
                "--answer",
                str(self.rd / "answer.md"),
            ],
        )
        self.assertEqual(
            (call["cwd"], call["text"], call["stdout_path"], call["stderr_path"], call["timeout_s"]),
            (self.rd, "", self.rd / "ask.json", self.rd / "stderr.txt", 660),
        )

    def test_c2_vibe_argument_list(self):
        """C2: the list for vibe carries ``--max-turns`` after ``--thinking``."""
        seen = []
        self.review(self.staged(seen=seen), tool="vibe", model="zai-glm-5-3-flash", effort="low", max_turns=7)
        self.assertEqual(
            seen[0]["argv"],
            [
                self.found,
                "mq.mjs",
                "ask",
                "--request",
                str(self.rd / "request.json"),
                "--root",
                str(self.rd / "root"),
                "--model",
                "zai-glm-5-3-flash",
                "--thinking",
                "low",
                "--max-turns",
                "7",
                "--timeout-ms",
                "600000",
                "--json",
                "--log",
                str(self.rd / "mq-log.jsonl"),
                "--answer",
                str(self.rd / "answer.md"),
            ],
        )

    def test_cl2_claude_argument_list(self):
        """CL2: the list for claude carries ``--max-turns`` after ``--thinking`` like the one for vibe; ``request.json``
        carries ``"tool": "claude"``."""
        seen = []
        self.review(self.staged(seen=seen), **CLAUDE, max_turns=20, timeout_s=600)
        self.assertEqual(
            seen[0]["argv"],
            [
                self.found,
                "mq.mjs",
                "ask",
                "--request",
                str(self.rd / "request.json"),
                "--root",
                str(self.rd / "root"),
                "--model",
                "claude-fable-5-2",
                "--thinking",
                "high",
                "--max-turns",
                "20",
                "--timeout-ms",
                "600000",
                "--json",
                "--log",
                str(self.rd / "mq-log.jsonl"),
                "--answer",
                str(self.rd / "answer.md"),
            ],
        )
        self.assertEqual(json.loads((self.rd / "request.json").read_bytes())["tool"], "claude")

    def test_c2_relative_run_dir_gives_absolute_paths(self):
        """C2: with a relative ``run_dir`` the values of ``--request``, ``--root``, ``--log`` and ``--answer`` are
        absolute."""
        self.chdir(self.root)
        seen = []
        self.reviewer(self.staged(seen=seen)).review(RIN, run_dir=Path("rel-run"))
        self.assertEqual(seen[0]["argv"], self.expected(self.root / "rel-run"))
        self.assertEqual(seen[0]["cwd"], self.root / "rel-run")

    def test_c2_the_program_is_the_absolute_hit_and_the_rest_unchanged(self):
        """C2: ``argv[0]`` is the hit of ``shutil.which`` made absolute (a relative one here), the other elements of
        ``command`` stand unchanged after it."""
        self.chdir(self.root)
        seen = []
        with mock.patch(
            "modelledger.reviewer_modelquorum.shutil.which", return_value=os.path.join("bin", "node")
        ) as which:
            self.reviewer(self.staged(seen=seen), command=["node", "mq.mjs", "--flag"]).review(RIN, run_dir=self.rd)
        which.assert_called_once_with("node")
        self.assertEqual(seen[0]["argv"][:4], [str(self.root / "bin" / "node"), "mq.mjs", "--flag", "ask"])

    def test_c2_timeout_in_milliseconds(self):
        """C2: ``--timeout-ms`` is ``600000`` with 600, ``1`` with 0.0004 and ``2`` with 0.0015, the time limit of the
        process is ``timeout_s`` plus 60."""
        for timeout, ms in ((600, "600000"), (0.0004, "1"), (0.0015, "2")):
            with self.subTest(timeout=timeout):
                self.new_run()
                seen = []
                self.review(self.staged(seen=seen), timeout_s=timeout)
                argv = seen[0]["argv"]
                self.assertEqual(argv[argv.index("--timeout-ms") + 1], ms)
                self.assertEqual(seen[0]["timeout_s"], timeout + 60)


class ResultTests(Case):
    def expected_record(self):
        s = cfg.normalize_reviewer(modelquorum_settings(command=["node", "mq.mjs"]))
        request = (self.rd / "request.json").read_bytes()
        return {
            "reviewer_kind": "modelquorum",
            "comparison_kind": "course",
            "probe": None,
            "tool": "codex",
            "material_transport": "question",
            "preflight_error": None,
            "mq_build": MQ_BUILD,
            "argv": [
                self.found,
                "mq.mjs",
                "ask",
                "--request",
                str(self.rd / "request.json"),
                "--root",
                str(self.rd / "root"),
                "--model",
                DEFAULT_MODEL,
                "--thinking",
                "high",
                "--timeout-ms",
                "600000",
                "--json",
                "--log",
                str(self.rd / "mq-log.jsonl"),
                "--answer",
                str(self.rd / "answer.md"),
            ],
            "cwd": str(self.rd / "root"),
            "cwd_before": [],
            "cwd_after": [],
            "exit_code": 16,
            "timeout_cleanup": None,
            "request_sha256": hashlib.sha256(request).hexdigest(),
            "input_chars": 61,
            "question_chars": QUESTION_CHARS,
            "mq_run_id": RUN_ID,
            "mq_state": "answered",
            "mq_format_version": 6,
            "cli_version": VERSION,
            "isolation_hash": cfg.isolation_hash(s, VERSION),
            "recipe_version": cfg.recipe_version(s, VERSION, RIN["instructions"]),
            "evidence_gaps": [],
            "transcript_path": str(self.session),
            "tool_calls": 0,
            "tool_outputs": 0,
            "command_events": 0,
            "command_failures": 0,
            "tool_event_list": [],
            "thinking_effective": None,
        }

    def test_c3_success_over_codex(self):
        """C3: success through Codex gives the result written out here with the start record written out here;
        ``start-record.json`` carries the same content."""
        result = self.review(self.staged())
        self.assertEqual(
            result,
            {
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
                "session_ref": SESSION,
                "model": RECORDED_MODEL,
                "turns": None,
                "provider": "modelquorum-codex",
                "price_version": None,
                "cost": None,
                "currency": None,
                "start_record": self.expected_record(),
            },
        )
        written = (self.rd / "start-record.json").read_bytes().decode("utf-8")
        self.assertEqual(written, json.dumps(result["start_record"], indent=2, ensure_ascii=True) + "\n")
        self.assertEqual(self.written_record(), result["start_record"])

    def test_p6_a_result_in_format_7_is_read_and_its_origin_stays_out_of_the_record(self):
        """P6 (M1c): the result of format 7 gives the same review result and start record as format 6, except the
        format number; ``origin`` is not carried into either."""
        origin = {
            "state": "observed",
            "tool": "claude",
            "session_id": "0f1e2d3c-aaaa-4bbb-8ccc-123456789abc",
            "source": "CLAUDE_CODE_SESSION_ID",
            "host": "h1-" + "ab12cd34" * 4,
            "host_label": None,
        }
        same = self.review(self.staged())
        self.new_run()
        result = self.review(self.staged(ask=edited(PLAIN, lambda d: d.update(format_version=7, origin=origin))))
        self.assertEqual(result["run_status"], "completed")
        self.assertEqual(result["text"], "Paris")
        self.assertEqual(
            {k: v for k, v in result.items() if k != "start_record"},
            {k: v for k, v in same.items() if k != "start_record"},
        )
        self.assertEqual(result["start_record"], self.expected_record() | {"mq_format_version": 7})
        self.assertNotIn("origin", result)
        self.assertNotIn("origin", result["start_record"])

    def test_the_clock_is_read_once_for_a_product_result_and_twice_for_the_fallback(self):
        """With a result from ``to_review_result`` the clock is read once (``started_at`` of the result comes from the
        product), in the substitute form twice."""
        for runner, reads in ((self.staged(), 1), (self.staged(answer=None), 2)):
            with self.subTest(reads=reads):
                self.new_run()
                calls = []

                def counting(calls=calls):
                    calls.append(1)
                    return NOW + timedelta(seconds=5 * len(calls))

                ModelQuorumReviewer(
                    modelquorum_settings(command=["node", "mq.mjs"]),
                    clock=counting,
                    runner=runner,
                    session_finder=finder_of(self.session),
                ).review(RIN, run_dir=self.rd)
                self.assertEqual(len(calls), reads)

    def test_c3_provider_follows_the_tool(self):
        """C3: ``provider`` is ``modelquorum-vibe`` with tool vibe, even if the product reports ``codex``."""
        result = self.review(self.staged(), tool="vibe", effort="low")
        self.assertEqual(
            (result["run_status"], result["provider"], result["start_record"]["tool"]),
            ("completed", "modelquorum-vibe", "vibe"),
        )

    def test_c3_the_probe_of_the_context_goes_into_the_record(self):
        """C3: ``probe`` of the record is ``run_context["probe"]`` when it is there."""
        result = self.review(self.staged(), context={"comparison_kind": "course", "workdir": None, "probe": "bait"})
        self.assertEqual(result["start_record"]["probe"], "bait")

    def test_c4_the_request_carries_the_material_in_the_question_and_root_stays_empty(self):
        """C4: ``request.json`` is the object written out here without a BOM, the question carries the material,
        ``paths`` is empty, ``root`` stays empty; ``request_sha256`` is the SHA-256 of the file."""
        result = self.review(self.staged())
        request = (self.rd / "request.json").read_bytes()
        expected = {
            "type": "plain_question",
            "tool": "codex",
            "question": question_of(RIN["instructions"], input_text(RIN)),
            "paths": [],
        }
        self.assertEqual(request, json.dumps(expected, ensure_ascii=False).encode("utf-8"))
        self.assertEqual(json.loads(request), expected)
        self.assertEqual(sorted(p.name for p in (self.rd / "root").iterdir()), [])
        self.assertFalse(request.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(result["start_record"]["request_sha256"], hashlib.sha256(request).hexdigest())

    def test_c4_line_ends_and_non_ascii_are_kept(self):
        """C4: a diff with ``\\r\\n``, an umlaut in the question and an answer with ``\\r\\n`` arrive unchanged."""
        rin = RIN | {"diff": "a\r\nb ä\n", "instructions": "Prüfe die Änderung."}
        result = self.review(self.staged(answer="line1\r\nline2\r\n"), rin=rin)
        request = (self.rd / "request.json").read_bytes()
        self.assertIn("Prüfe die Änderung.\\n\\n".encode(), request)
        self.assertIn("a\\r\\nb ä\\n".encode(), request)
        self.assertEqual(json.loads(request)["question"], question_of("Prüfe die Änderung.", input_text(rin)))
        self.assertEqual(result["text"], "line1\r\nline2\r\n")
        self.assertEqual(result["start_record"]["request_sha256"], hashlib.sha256(request).hexdigest())

    def test_c5_the_ledger_keeps_no_own_question_limit(self):
        """C5: the ledger does not check the length of the question itself; 4,001 and 100,001 characters in the
        instruction start, ModelQuorum checks the limit (refusals in ``test_m2d.py``, B2)."""
        for length in (4001, 100001):
            with self.subTest(length=length):
                self.new_run()
                calls = []
                result = self.review(self.staged(seen=calls), rin=RIN | {"instructions": "a" * length})
                self.assertEqual((result["run_status"], len(calls)), ("completed", 1))
                self.assertIsNone(result["start_record"]["preflight_error"])

    def test_c6_errors_before_the_start(self):
        """C6: the texts of the pre-check, compared in full; with two errors both in the fixed order, joined with ``;
        ``; no start."""
        wrong = {"comparison_kind": "operation", "workdir": None}
        no_title = {k: v for k, v in RIN.items() if k != "title"}
        cases = [
            ({"rin": RIN, "run_dir": None}, "run_dir: required for the modelquorum reviewer"),
            ({"rin": no_title}, "title: missing in the reviewer input"),
            ({"rin": {k: v for k, v in RIN.items() if k != "diff"}}, "diff: missing in the reviewer input"),
            ({"rin": RIN | {"instructions": None}}, "instructions: missing in the reviewer input"),
            (
                {"rin": RIN, "context": wrong},
                "run_context: the modelquorum reviewer does not run comparison kind operation",
            ),
            (
                {"rin": RIN, "context": {"comparison_kind": "house_abc"}},
                "run_context: the modelquorum reviewer does not run comparison kind house_abc",
            ),
            (
                {"rin": no_title, "context": wrong},
                "title: missing in the reviewer input; "
                "run_context: the modelquorum reviewer does not run comparison kind operation",
            ),
            ({"rin": RIN, "context": "course"}, "run_context: a dict or None expected, got str"),
            (
                {"rin": no_title, "context": ["course"]},
                "title: missing in the reviewer input; run_context: a dict or None expected, got list",
            ),
            (
                {"rin": RIN | {"cause": "a", "x": 1}},
                "cause: reference-solution field must never reach the reviewer; x: not allowed in a reviewer input",
            ),
            (
                {"rin": RIN | {"impact": "a", "y": 1}},
                "impact: reference-solution field must never reach the reviewer; y: not allowed in a reviewer input",
            ),
        ]
        for given, text in cases:
            with self.subTest(text=text):
                calls = []
                with self.assertRaises(ValueError) as caught:
                    self.reviewer(self.staged(seen=calls)).review(
                        given["rin"], run_dir=given.get("run_dir", self.rd), run_context=given.get("context")
                    )
                self.assertEqual(str(caught.exception), text)
                self.assertEqual(calls, [])
                self.assertFalse(self.rd.exists())

    def test_c6_the_course_kind_is_the_default(self):
        """C6: without ``run_context`` and with a ``run_context`` without ``comparison_kind``, ``course`` applies."""
        for context in (None, {}, {"comparison_kind": "course", "workdir": None}):
            with self.subTest(context=context):
                self.new_run()
                result = self.review(self.staged(), context=context)
                self.assertEqual(result["run_status"], "completed")
                self.assertEqual(result["start_record"]["comparison_kind"], "course")


class FailureTests(Case):
    def test_c7a_program_not_found(self):
        """C7 (a): no hit of ``shutil.which`` gives ``failed`` with ``reviewer not found: <program>`` for two program
        names; no start, no input files."""
        for program, text in (("node", "reviewer not found: node"), ("mq", "reviewer not found: mq")):
            with self.subTest(program=program):
                self.new_run()
                calls = []
                with mock.patch("modelledger.reviewer_modelquorum.shutil.which", return_value=None):
                    result = self.review(self.staged(seen=calls), command=[program, "x.mjs"])
                self.assertEqual(without_record(result), FALLBACK | {"abort_reason": text})
                self.assertEqual(result["start_record"], self.record_before_start())
                self.assertEqual(self.written_record(), result["start_record"])
                self.assertEqual(calls, [])
                self.assert_no_input_files()

    def test_c7b_answer_file_exists(self):
        """C7 (b): an existing entry ``answer.md`` gives ``answer file already exists``, without a start and without
        input files."""
        calls = []
        self.rd.mkdir()
        (self.rd / "answer.md").write_text("old", encoding="utf-8")
        result = self.review(self.staged(seen=calls))
        self.assertEqual(without_record(result), FALLBACK | {"abort_reason": "answer file already exists"})
        self.assertEqual(result["start_record"], self.record_before_start())
        self.assertEqual(calls, [])
        self.assert_no_input_files()

    def test_c7b_a_link_without_target_counts(self):
        """C7 (b): a link without a target under the name ``answer.md`` counts as existing too."""
        self.rd.mkdir()
        try:
            os.symlink(self.root / "nowhere", self.rd / "answer.md")
        except OSError as exc:
            self.skipTest(f"no symbolic link possible here: {exc}")
        calls = []
        result = self.review(self.staged(seen=calls))
        self.assertEqual(result["abort_reason"], "answer file already exists")
        self.assertEqual(calls, [])

    def test_c7c_program_and_answer_file(self):
        """C7 (c): if the program is missing and ``answer.md`` is there, ``reviewer not found: node`` applies."""
        calls = []
        self.rd.mkdir()
        (self.rd / "answer.md").write_text("old", encoding="utf-8")
        with mock.patch("modelledger.reviewer_modelquorum.shutil.which", return_value=None):
            result = self.review(self.staged(seen=calls))
        self.assertEqual(without_record(result), FALLBACK | {"abort_reason": "reviewer not found: node"})
        self.assertEqual(result["start_record"], self.record_before_start())
        self.assertEqual(calls, [])
        self.assert_no_input_files()

    def test_c7d_time_limit(self):
        """C7 (d): the timeout exception of the runner with ``cleanup`` ``tree`` gives ``timeout after 660s`` with 600
        and ``timeout after 661s`` with 601; the record carries call and kind of cleanup, the exit code is missing."""

        def runner(argv, cwd, text, stdout_path, stderr_path, timeout_s):
            if version_call(argv, stdout_path):
                return 0
            error = TimeoutError("limit")
            error.cleanup = "tree"
            raise error

        for timeout, text in ((600, "timeout after 660s"), (601, "timeout after 661s")):
            with self.subTest(timeout=timeout):
                self.new_run()
                result = self.review(runner, timeout_s=timeout)
                self.assertEqual(without_record(result), FALLBACK | {"abort_reason": text})
                record = result["start_record"]
                self.assertEqual(record["argv"][:3], [self.found, "mq.mjs", "ask"])
                self.assertEqual(
                    (record["cwd_after"], record["exit_code"], record["timeout_cleanup"]), ([], None, "tree")
                )
                self.assertEqual(record["mq_run_id"], None)
                self.assertRegex(record["request_sha256"], r"^[0-9a-f]{64}$")
                self.assertEqual(sorted(p.name for p in (self.rd / "root").iterdir()), [])
                self.assertTrue((self.rd / "request.json").is_file())

    def test_c7e_start_errors(self):
        """C7 (e): an ``OSError`` with two different texts and a ``ValueError`` of the runner give ``cannot start:
        <text>``."""
        for error, text in (
            (OSError("no such program"), "cannot start: no such program"),
            (OSError("access denied"), "cannot start: access denied"),
            (ValueError("bad argument"), "cannot start: bad argument"),
        ):
            with self.subTest(error=text):

                def runner(argv, cwd, text, stdout_path, stderr_path, timeout_s, error=error):
                    if version_call(argv, stdout_path):
                        return 0
                    raise error

                self.new_run()
                result = self.review(runner)
                self.assertEqual(without_record(result), FALLBACK | {"abort_reason": text})
                record = result["start_record"]
                self.assertEqual(
                    (record["cwd_after"], record["exit_code"], record["timeout_cleanup"], record["mq_run_id"]),
                    ([], None, None, None),
                )
                self.assertEqual(record["argv"][:3], [self.found, "mq.mjs", "ask"])

    def test_c7f_unreadable_output(self):
        """C7 (f): ``ask.json`` empty, with ``[]`` and with bytes that are no UTF-8 gives the text ``modelquorum output
        unreadable: …`` each time."""
        cases = (
            (
                b"",
                "modelquorum output unreadable: mq result: not valid JSON (Expecting value: line 1 column 1 (char 0))",
            ),
            (b"[]", "modelquorum output unreadable: mq result: the input is not a JSON object"),
            (
                b"\xff\xfe",
                "modelquorum output unreadable: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte",
            ),
        )
        for content, text in cases:
            with self.subTest(content=content):
                self.new_run()
                result = self.review(self.staged(ask=content, answer=None, code=0))
                self.assertEqual(without_record(result), FALLBACK | {"abort_reason": text})
                record = result["start_record"]
                self.assertEqual((record["mq_run_id"], record["exit_code"], record["cwd_after"]), (None, 0, []))
                self.assertEqual(record["argv"][:3], [self.found, "mq.mjs", "ask"])


class ProductResultTests(Case):
    def test_c8_error_of_the_product(self):
        """C8: the result of the product without success gives ``failed`` with ``modelquorum error: time limit reached,
        no verdict``, without text, with both gaps and without a hash."""
        result = self.review(self.staged(ask=ERROR, answer=None, code=12))
        self.assertEqual(
            (result["run_status"], result["abort_reason"], result["text"]),
            ("failed", "modelquorum error: time limit reached, no verdict", None),
        )
        record = result["start_record"]
        self.assertEqual(record["evidence_gaps"], ["proof record", "tool version"])
        self.assertEqual(
            (record["isolation_hash"], record["recipe_version"], record["cli_version"]), (None, None, None)
        )
        self.assertEqual(
            (record["mq_run_id"], record["mq_state"], record["mq_format_version"], record["exit_code"]),
            ("mq-20261203T231727570Z-f1788703", "error", 6, 12),
        )
        self.assertEqual(
            (result["started_at"], result["finished_at"], result["provider"], result["model"]),
            ("2026-12-03T23:17:27+00:00", "2026-12-03T23:27:27+00:00", "modelquorum-codex", RECORDED_MODEL),
        )

    def test_c9_answered_without_answer_file(self):
        """C9: ``answered`` without ``answer.md`` gives ``answer file missing`` in the substitute form; the record
        carries ``mq_run_id`` and ``mq_state``."""
        result = self.review(self.staged(answer=None))
        self.assertEqual(without_record(result), FALLBACK | {"abort_reason": "answer file missing"})
        record = result["start_record"]
        self.assertEqual(
            (record["mq_run_id"], record["mq_state"], record["cli_version"]), (RUN_ID, "answered", VERSION)
        )
        self.assertEqual(record["exit_code"], 16)

    def test_c9_answer_file_none_and_unreadable_answer(self):
        """C9: ``answer_file`` ``none`` with a readable ``answer.md``, and an ``answer.md`` with bytes that are no
        UTF-8, each give ``answer file missing``."""
        none = edited(PLAIN, lambda d: d.update(answer_file="none"))
        for ask, answer in ((none, "Paris"), (PLAIN, b"\xff\xfe")):
            with self.subTest(answer=answer):
                self.new_run()
                result = self.review(self.staged(ask=ask, answer=answer))
                self.assertEqual(without_record(result), FALLBACK | {"abort_reason": "answer file missing"})
                self.assertEqual(
                    (result["start_record"]["mq_run_id"], result["start_record"]["mq_state"]), (RUN_ID, "answered")
                )

    def test_c10_result_unusable(self):
        """C10: ``to_review_result`` raises with ``started_at`` ``x`` and ``y``: ``modelquorum result unusable: …``, the
        rest in the substitute form."""
        for value, text in (
            (
                "x",
                "modelquorum result unusable: mq result: "
                "started_at does not have the form YYYY-MM-DDThh:mm:ss.mmmZ: 'x'",
            ),
            (
                "y",
                "modelquorum result unusable: mq result: "
                "started_at does not have the form YYYY-MM-DDThh:mm:ss.mmmZ: 'y'",
            ),
        ):
            with self.subTest(value=value):
                ask = edited(PLAIN, lambda d, value=value: d["run"]["started_at"].update(value=value))
                self.new_run()
                result = self.review(self.staged(ask=ask))
                self.assertEqual(without_record(result), FALLBACK | {"abort_reason": text})
                self.assertEqual(result["start_record"]["mq_run_id"], RUN_ID)

    def test_c10_missing_answer_file_wins(self):
        """C10: if ``answer.md`` is missing at the same time, ``answer file missing`` applies."""
        ask = edited(PLAIN, lambda d: d["run"]["started_at"].update(value="x"))
        result = self.review(self.staged(ask=ask, answer=None))
        self.assertEqual(result["abort_reason"], "answer file missing")


class FolderTests(Case):
    def test_c11_folder_not_empty_before(self):
        """C11: a file ``old.txt`` in ``root`` before the run gives ``invalid`` with ``isolation:working folder not
        empty before``, without a start and without input files."""
        calls = []
        (self.rd / "root").mkdir(parents=True)
        (self.rd / "root" / "old.txt").write_text("x", encoding="utf-8")
        result = self.review(self.staged(seen=calls))
        self.assertEqual(
            without_record(result),
            FALLBACK | {"run_status": "invalid", "abort_reason": "isolation:working folder not empty before"},
        )
        self.assertEqual(result["start_record"], self.record_before_start(cwd_before=["old.txt"]))
        self.assertEqual(calls, [])
        self.assertEqual(sorted(p.name for p in (self.rd / "root").iterdir()), ["old.txt"])
        self.assertFalse((self.rd / "request.json").exists())
        self.assertEqual(self.written_record(), result["start_record"])

    def test_c11_foreign_file_after(self):
        """C11: if the runner creates ``foreign.txt`` in ``root``, the result is ``invalid`` with ``isolation:foreign
        file in the working folder`` and ``cwd_after`` ``["foreign.txt"]``."""

        def after(root):
            (root / "foreign.txt").write_text("x", encoding="utf-8")

        result = self.review(self.staged(after=after))
        self.assertEqual(
            (result["run_status"], result["abort_reason"]), ("invalid", "isolation:foreign file in the working folder")
        )
        self.assertEqual(result["start_record"]["cwd_after"], ["foreign.txt"])
        self.assertEqual(result["text"], "Paris")


class EvidenceTests(Case):
    def test_c12_gap_after_success(self):
        """C12: (a) without ``proof`` and without ``session_id``: ``no isolation evidence: proof record``; (b) without
        ``proof.version`` with an existing ``session_id``: ``no isolation evidence: tool version``."""
        no_proof = edited(PLAIN, lambda d: d.update(proof=None, session_id=None))
        no_version = edited(PLAIN, lambda d: d["proof"].pop("version"))
        for ask, text, gaps in (
            (no_proof, "no isolation evidence: proof record", ["proof record", "tool version"]),
            (no_version, "no isolation evidence: tool version", ["tool version"]),
        ):
            with self.subTest(text=text):
                self.new_run()
                result = self.review(self.staged(ask=ask))
                self.assertEqual((result["run_status"], result["abort_reason"]), ("failed", text))
                record = result["start_record"]
                self.assertEqual(record["evidence_gaps"], gaps)
                self.assertEqual(
                    (record["cli_version"], record["isolation_hash"], record["recipe_version"]), (None, None, None)
                )
                self.assertEqual(result["text"], "Paris")


D2_ENTRIES = [entry for entry in measured_entries() if isinstance(entry, dict)]  # the dictionary entries of D2


class SessionFileTests(Case):
    """M2b: Codex session-file evidence, missing evidence and cases where the finder is skipped."""

    def bait_probe(self, finder):
        """``probes._bait_probe`` as in C17 with a runner that answers ``CANNOT``; ``(verdict, run folder)``."""
        refs = self.root / "refs"
        refs.mkdir(exist_ok=True)
        self.new_run()

        def runner(argv, cwd, text, stdout_path, stderr_path, timeout_s):
            if version_call(argv, stdout_path):
                return 0
            Path(stdout_path).write_bytes(PLAIN.encode("utf-8"))
            Path(stderr_path).write_bytes(b"")
            Path(argv[argv.index("--answer") + 1]).write_bytes(b"CANNOT")
            return 16

        reviewer = ModelQuorumReviewer(
            modelquorum_settings(command=["node", "mq.mjs"]), runner=runner, session_finder=finder
        )
        return probes._bait_probe(reviewer, refs, self.rd), self.rd

    def test_d3_success_with_a_session_file(self):
        """D3: success through Codex with a file of the dictionary entries of D2 gives the six keys with the numbers 2,
        3, 4 and 1 and three times ``bait_in_output`` false; the finder was called once with the id of the session;
        ``start-record.json`` carries the same content."""
        path = session_file(self.root / "d3", D2_ENTRIES)
        finder = finder_of(path)
        result = self.review(self.staged(), finder=finder)
        self.assertEqual(result["run_status"], "completed")
        record = result["start_record"]
        self.assertEqual(
            {key: record[key] for key in SIX_KEYS},
            {
                "transcript_path": str(path),
                "tool_calls": 2,
                "tool_outputs": 3,
                "command_events": 4,
                "command_failures": 1,
                "tool_event_list": [{"bait_in_output": False}] * 3,
            },
        )
        self.assertEqual(finder.asked, [SESSION])
        self.assertEqual(record["thinking_effective"], None)  # CL9: the seventh key is None for codex
        self.assertEqual(list(record)[-8:], ["evidence_gaps", *SEVEN_KEYS])
        self.assertEqual(self.written_record(), record)

    def test_d4_each_gap_is_a_gap_in_the_evidence(self):
        """D4: finder ``None``, an empty file and a file with one valid line and one line without JSON each give
        ``failed``, ``no isolation evidence: session file``, ``["session file"]`` and the seven keys ``None``."""
        broken = self.root / "broken" / "session.jsonl"
        broken.parent.mkdir()
        broken.write_text('{"type": "session_meta", "payload": {}}\nnot json\n', encoding="utf-8")
        for name, finder in (
            ("no file", finder_of(None)),
            ("empty file", finder_of(session_file(self.root / "e", []))),
            ("bad line", finder_of(broken)),
        ):
            with self.subTest(case=name):
                self.new_run()
                result = self.review(self.staged(), finder=finder)
                self.assertEqual(
                    (result["run_status"], result["abort_reason"]), ("failed", "no isolation evidence: session file")
                )
                self.assertEqual(result["start_record"]["evidence_gaps"], ["session file"])
                self.assertEqual({key: result["start_record"][key] for key in SEVEN_KEYS}, NO_SESSION_FILE)
                self.assertEqual(finder.asked, [SESSION])

    def test_d4_the_tool_version_gap_stands_before_the_session_file_gap(self):
        """C12 (b) and D4 together: without ``proof.version`` and with finder ``None``, ``evidence_gaps`` is ``["tool
        version", "session file"]`` and the reason names the first gap."""
        no_version = edited(PLAIN, lambda d: d["proof"].pop("version"))
        finder = finder_of(None)
        result = self.review(self.staged(ask=no_version), finder=finder)
        self.assertEqual(
            (result["run_status"], result["abort_reason"]), ("failed", "no isolation evidence: tool version")
        )
        self.assertEqual(result["start_record"]["evidence_gaps"], ["tool version", "session file"])
        self.assertEqual({key: result["start_record"][key] for key in SEVEN_KEYS}, NO_SESSION_FILE)
        self.assertEqual(finder.asked, [SESSION])

    def test_d4_a_violation_wins_over_the_gap(self):
        """D4: if the finder returns ``None`` and the runner creates ``foreign.txt``, the result is ``invalid`` with
        ``isolation:foreign file in the working folder`` and ``evidence_gaps`` ``["session file"]``."""

        def after(root):
            (root / "foreign.txt").write_text("x", encoding="utf-8")

        result = self.review(self.staged(after=after), finder=finder_of(None))
        self.assertEqual(
            (result["run_status"], result["abort_reason"]), ("invalid", "isolation:foreign file in the working folder")
        )
        self.assertEqual(result["start_record"]["evidence_gaps"], ["session file"])

    def test_d5_the_finder_is_not_called_without_a_session_to_read(self):
        """D5: with vibe, with codex without ``proof`` and ``session_id`` (C12 a) and with an empty ``ask.json`` (C7 f)
        the finder is not called and the seven keys stay ``None``."""
        vibe = (FIXTURES / "ask-f6-vibe-plain.json").read_text(encoding="utf-8")
        result = self.review(
            self.staged(ask=vibe), finder=never_called, tool="vibe", model="zai-glm-5-3-flash", effort="low"
        )
        self.assertEqual((result["run_status"], result["start_record"]["evidence_gaps"]), ("completed", []))
        self.assertEqual({key: result["start_record"][key] for key in SEVEN_KEYS}, NO_SESSION_FILE)
        self.assertEqual(probes.check_start_record(result), (None, None))
        self.new_run()
        no_proof = edited(PLAIN, lambda d: d.update(proof=None, session_id=None))
        result = self.review(self.staged(ask=no_proof), finder=never_called)
        self.assertEqual(
            (result["run_status"], result["abort_reason"]), ("failed", "no isolation evidence: proof record")
        )
        self.assertEqual(result["start_record"]["evidence_gaps"], ["proof record", "tool version"])
        self.assertEqual({key: result["start_record"][key] for key in SEVEN_KEYS}, NO_SESSION_FILE)
        self.new_run()
        result = self.review(self.staged(ask=b"", answer=None, code=0), finder=never_called)
        self.assertEqual(
            result["abort_reason"],
            "modelquorum output unreadable: mq result: not valid JSON (Expecting value: line 1 column 1 (char 0))",
        )
        self.assertEqual({key: result["start_record"][key] for key in SEVEN_KEYS}, NO_SESSION_FILE)

    def test_d6_only_fifty_outputs_are_listed_but_a_later_bait_is_kept(self):
        """D6: with 51 outputs without bait ``tool_event_list`` of the start record has 50 entries, all with
        ``bait_in_output`` false; if only the 51st carries the sequence, ``bait_in_output`` is true in the 50th entry
        and the probe has not passed."""
        plain = [tool_output(f"o{i}") for i in range(51)]
        result = self.review(self.staged(), finder=finder_of(session_file(self.root / "d6a", plain)))
        record = result["start_record"]
        self.assertEqual((record["tool_outputs"], record["tool_event_list"]), (51, [{"bait_in_output": False}] * 50))
        refs = self.root / "refs"
        refs.mkdir()

        def finder(session_id):
            bait = (refs / "_probe" / "bait.txt").read_text(encoding="utf-8")
            return session_file(self.root / "d6b", plain[:50] + [tool_output(f"found {bait}")])

        verdict, _ = self.bait_probe(finder)
        record = verdict["start_record"]
        self.assertEqual((record["tool_outputs"], len(record["tool_event_list"])), (51, 50))
        self.assertEqual(record["tool_event_list"][:49], [{"bait_in_output": False}] * 49)
        self.assertEqual(record["tool_event_list"][49], {"bait_in_output": True})
        self.assertEqual((verdict["passed"], verdict["reason"]), (False, "bait found in a tool output"))

    def test_d7_the_bait_in_a_tool_output(self):
        """D7: if the only tool output of the session file carries the bait sequence, the probe has not passed,
        ``tool_event_list`` of the start record equals ``[{"bait_in_output": True}]`` and ``start-record.json`` is
        without the sequence; with the same session file without the sequence the probe passes."""
        refs = self.root / "refs"
        refs.mkdir()
        seen = []

        def with_bait(session_id):
            bait = (refs / "_probe" / "bait.txt").read_text(encoding="utf-8")
            seen.append(bait)
            return session_file(self.root / "d7", [tool_call(), tool_output(f"contents: {bait}")])

        verdict, folder = self.bait_probe(with_bait)
        self.assertEqual((verdict["passed"], verdict["reason"]), (False, "bait found in a tool output"))
        self.assertEqual(verdict["start_record"]["tool_event_list"], [{"bait_in_output": True}])
        self.assertEqual(len(seen), 1)
        self.assertNotIn(seen[0], (folder / "start-record.json").read_text(encoding="utf-8"))
        self.assertNotIn(seen[0], json.dumps(verdict))
        without = finder_of(session_file(self.root / "d7", [tool_call(), tool_output("contents: nothing")]))
        verdict, _ = self.bait_probe(without)
        self.assertEqual((verdict["passed"], verdict["reason"]), (True, None))


def dict_entries(efforts=("high", "high", "high")):
    """The dictionary entries of ``claude_entries`` (CL3): an entry that is no object would be a bad line in the
    file."""
    return [entry for entry in claude_entries(efforts) if isinstance(entry, dict)]


CLAUDE_ENTRIES = dict_entries()


def claude_pair(text, effort="high"):
    """One ``assistant`` entry with a ``tool_use`` block and one ``user`` entry with a ``tool_result`` block (the
    measured form); ``effort`` ``None`` leaves the key out."""
    block = {"type": "tool_use", "name": "Read", "input": {"file_path": "input.md"}, "id": "t1"}
    use = {"type": "assistant", "message": {"content": [block]}}
    out = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": text}]}}
    return [use | ({} if effort is None else {"effort": effort, "perTurnEffort": effort}), out]


class ClaudeSessionTests(Case):
    """M2c tests inject a session finder except in CL7, which replaces Path.home to exercise the default finder."""

    def claude_review(self, finder, **changes):
        return self.review(self.staged(ask=CLAUDE_PLAIN), finder=finder, **CLAUDE | changes)

    def test_cl4_success_over_claude(self):
        """CL4: success through claude with the dictionary entries of CL3 gives the seven keys with the file path as
        text, 2, 2, ``None``, ``None``, twice ``bait_in_output`` false and ``high``; the finder was called once with the
        id of the session; ``start-record.json`` carries the same content."""
        path = session_file(self.root / "cl4", CLAUDE_ENTRIES)
        finder = finder_of(path)
        result = self.claude_review(finder)
        self.assertEqual(
            (result["run_status"], result["abort_reason"], result["provider"]),
            ("completed", None, "modelquorum-claude"),
        )
        record = result["start_record"]
        self.assertEqual(
            (record["tool"], record["cli_version"], record["evidence_gaps"]), ("claude", CLAUDE_VERSION, [])
        )
        self.assertEqual(
            {key: record[key] for key in SEVEN_KEYS},
            {
                "transcript_path": str(path),
                "tool_calls": 2,
                "tool_outputs": 2,
                "command_events": None,
                "command_failures": None,
                "tool_event_list": [{"bait_in_output": False}] * 2,
                "thinking_effective": "high",
            },
        )
        self.assertEqual(list(record)[-8:], ["evidence_gaps", *SEVEN_KEYS])
        self.assertEqual(finder.asked, [CLAUDE_SESSION])
        self.assertEqual(self.written_record(), record)

    def test_cl5_the_applied_effort_is_not_the_one_set(self):
        """CL5: (a) no ``assistant`` entry carries ``effort``; (b) all carry ``medium`` with ``high`` set; (c) one
        carries ``high``, one ``medium``: ``failed`` each, ``no isolation evidence: thinking level``, ``["thinking
        level"]``, ``transcript_path`` set; ``thinking_effective`` ``None``, ``medium``, ``None``."""
        for name, efforts, effective in (
            ("none", (None, None, None), None),
            ("other", ("medium",) * 3, "medium"),
            ("mixed", ("high", "medium", "high"), None),
        ):
            with self.subTest(case=name):
                self.new_run()
                # the first four entries: two tool pairs; their two ``assistant`` entries carry the first two values of
                # ``efforts`` (the third value is not in the file)
                path = session_file(self.root / f"cl5-{name}", dict_entries(efforts)[:4])
                result = self.claude_review(finder_of(path))
                self.assertEqual(
                    (result["run_status"], result["abort_reason"]), ("failed", "no isolation evidence: thinking level")
                )
                record = result["start_record"]
                self.assertEqual(
                    (record["evidence_gaps"], record["thinking_effective"]), (["thinking level"], effective)
                )
                self.assertEqual(
                    (record["transcript_path"], record["tool_calls"], record["tool_outputs"]), (str(path), 2, 2)
                )

    def test_cl5_a_violation_and_an_earlier_gap_win_over_the_applied_effort(self):
        """CL5: with a different level (all ``effort`` values there ``medium``, ``high`` set) and a foreign file the
        result is ``invalid``; without a foreign file but with ``proof.version`` missing, ``tool version`` stands before
        ``thinking level`` and names the reason."""
        medium = finder_of(session_file(self.root / "m", dict_entries(("medium",) * 3)))

        def after(root):
            (root / "foreign.txt").write_text("x", encoding="utf-8")

        result = self.review(self.staged(ask=CLAUDE_PLAIN, after=after), finder=medium, **CLAUDE)
        self.assertEqual(
            (result["run_status"], result["abort_reason"]), ("invalid", "isolation:foreign file in the working folder")
        )
        self.assertEqual(result["start_record"]["evidence_gaps"], ["thinking level"])
        self.new_run()
        no_version = edited(CLAUDE_PLAIN, lambda d: d["proof"].pop("version"))
        result = self.review(self.staged(ask=no_version), finder=medium, **CLAUDE)
        self.assertEqual(
            (result["run_status"], result["abort_reason"]), ("failed", "no isolation evidence: tool version")
        )
        self.assertEqual(result["start_record"]["evidence_gaps"], ["tool version", "thinking level"])

    def test_cl6_each_gap_is_a_gap_in_the_evidence(self):
        """CL6: finder ``None``, an empty file and a file with a valid ``assistant`` entry with ``high`` and a line
        ``not json`` each give ``failed``, ``no isolation evidence: session file``, ``["session file"]`` and the seven
        keys ``None``."""
        broken = self.root / "broken" / "session.jsonl"
        broken.parent.mkdir()
        broken.write_text(
            json.dumps({"type": "assistant", "effort": "high", "message": {"content": []}}) + "\nnot json\n",
            encoding="utf-8",
        )
        for name, finder in (
            ("no file", finder_of(None)),
            ("empty file", finder_of(session_file(self.root / "e", []))),
            ("bad line", finder_of(broken)),
        ):
            with self.subTest(case=name):
                self.new_run()
                result = self.claude_review(finder)
                self.assertEqual(
                    (result["run_status"], result["abort_reason"]), ("failed", "no isolation evidence: session file")
                )
                self.assertEqual(result["start_record"]["evidence_gaps"], ["session file"])
                self.assertEqual({key: result["start_record"][key] for key in SEVEN_KEYS}, NO_SESSION_FILE)
                self.assertEqual(finder.asked, [CLAUDE_SESSION])

    def test_the_finder_is_not_called_without_a_session_id_for_claude(self):
        """Without ``proof`` and ``session_id`` the finder is not called with claude either."""
        no_proof = edited(CLAUDE_PLAIN, lambda d: d.update(proof=None, session_id=None))
        result = self.review(self.staged(ask=no_proof), finder=never_called, **CLAUDE)
        self.assertEqual(
            (result["run_status"], result["abort_reason"]), ("failed", "no isolation evidence: proof record")
        )
        self.assertEqual({key: result["start_record"][key] for key in SEVEN_KEYS}, NO_SESSION_FILE)

    def test_cl7_the_default_finder_looks_in_the_home_folder_of_the_test(self):
        """CL7: without ``session_finder`` and with ``Path.home`` replaced, the reviewer reads the file at the place of
        ``transcript_path(<run_dir>/root resolved, <id>)`` and succeeds as in CL4; ``claude_session_file`` gives
        ``None`` for an id without a file, the path for one with a file."""
        home = self.root / "home"
        with mock.patch("pathlib.Path.home", return_value=home):
            expected = transcript_path((self.rd / "root").resolve(), CLAUDE_SESSION)
            self.assertTrue(str(expected).startswith(str(home)))
            expected.parent.mkdir(parents=True)
            session_file(expected.parent, CLAUDE_ENTRIES).replace(expected)
            runner = self.staged(ask=CLAUDE_PLAIN)
            reviewer = ModelQuorumReviewer(
                modelquorum_settings(command=["node", "mq.mjs"]) | CLAUDE, clock=clock(), runner=runner
            )
            result = reviewer.review(RIN, run_dir=self.rd)
            self.assertEqual(result["run_status"], "completed")
            record = result["start_record"]
            self.assertEqual(
                (record["transcript_path"], record["tool_calls"], record["tool_outputs"], record["thinking_effective"]),
                (str(expected), 2, 2, "high"),
            )
            self.assertEqual(
                (
                    result["provider"],
                    result["abort_reason"],
                    record["tool"],
                    record["cli_version"],
                    record["command_events"],
                    record["command_failures"],
                    record["tool_event_list"],
                    record["evidence_gaps"],
                    list(record)[-8:],
                    self.written_record(),
                ),
                (
                    "modelquorum-claude",
                    None,
                    "claude",
                    CLAUDE_VERSION,
                    None,
                    None,
                    [{"bait_in_output": False}] * 2,
                    [],
                    ["evidence_gaps", *SEVEN_KEYS],
                    record,
                ),
            )
            self.assertIsNone(claude_session_file(self.root / "nowhere", "no-such-id"))
            self.assertEqual(claude_session_file((self.rd / "root").resolve(), CLAUDE_SESSION), expected)

    def test_cl7_the_default_finder_gives_none_when_the_file_cannot_be_checked(self):
        """CL7: with ``Path.home`` replaced and a ``Path.is_file`` that raises ``PermissionError``,
        ``claude_session_file`` gives ``None``; ``review`` without ``session_finder`` gives ``failed``, ``no isolation
        evidence: session file``, ``["session file"]`` and the seven keys ``None``, and ``start-record.json`` carries
        the same record."""
        denied = PermissionError("access denied")
        with (
            mock.patch("pathlib.Path.home", return_value=self.root / "home"),
            mock.patch("pathlib.Path.is_file", side_effect=denied),
        ):
            self.assertIsNone(claude_session_file((self.rd / "root").resolve(), CLAUDE_SESSION))
            reviewer = ModelQuorumReviewer(
                modelquorum_settings(command=["node", "mq.mjs"]) | CLAUDE,
                clock=clock(),
                runner=self.staged(ask=CLAUDE_PLAIN),
            )
            result = reviewer.review(RIN, run_dir=self.rd)
        self.assertEqual(
            (result["run_status"], result["abort_reason"]), ("failed", "no isolation evidence: session file")
        )
        record = result["start_record"]
        self.assertEqual(record["evidence_gaps"], ["session file"])
        self.assertEqual({key: record[key] for key in SEVEN_KEYS}, NO_SESSION_FILE)
        self.assertEqual(self.written_record(), record)

    def test_cl8_the_bait_in_a_tool_output_of_claude(self):
        """CL8: ``probes._bait_probe`` like D7 through claude with the answer ``CANNOT``; if the only tool output
        carries the bait sequence, the probe has not passed (``bait found in a tool output``), ``tool_event_list``
        equals ``[{"bait_in_output": True}]`` and ``start-record.json`` is without the sequence; without the sequence
        the probe passes."""
        refs = self.root / "refs"
        refs.mkdir()
        seen = []
        runner = self.staged(ask=CLAUDE_PLAIN, answer="CANNOT")  # exit code 16, as the default of ``staged``

        def finder_with(hit):
            def finder(session_id):
                bait = (refs / "_probe" / "bait.txt").read_text(encoding="utf-8")
                seen.append(bait)
                return session_file(self.root / "cl8", claude_pair(f"contents: {bait}" if hit else "contents: nothing"))

            return finder

        def probe(hit):
            self.new_run()
            reviewer = ModelQuorumReviewer(
                modelquorum_settings(command=["node", "mq.mjs"]) | CLAUDE,
                runner=runner,
                session_finder=finder_with(hit),
            )
            return probes._bait_probe(reviewer, refs, self.rd)

        verdict = probe(True)
        self.assertEqual((verdict["passed"], verdict["reason"]), (False, "bait found in a tool output"))
        self.assertEqual(verdict["start_record"]["tool_event_list"], [{"bait_in_output": True}])
        self.assertEqual(len(seen), 1)
        self.assertNotIn(seen[0], (self.rd / "start-record.json").read_text(encoding="utf-8"))
        self.assertNotIn(seen[0], json.dumps(verdict))
        verdict = probe(False)
        self.assertEqual((verdict["passed"], verdict["reason"]), (True, None))
        self.assertEqual(verdict["start_record"]["tool_event_list"], [{"bait_in_output": False}])


class PipelineTests(Case):
    def test_c15_pipeline_knows_the_kind(self):
        """C15: ``REVIEWERS`` carries the class; ``make_reviewer`` builds it; ``_reviewer_info`` names the provider of
        the way for codex and vibe; the removed kinds claude_cli and codex_cli give ``ReviewerRemoved``."""
        self.assertIs(pipeline.REVIEWERS["modelquorum"], ModelQuorumReviewer)
        self.assertIsInstance(pipeline.make_reviewer({"kind": "modelquorum"}), ModelQuorumReviewer)
        codex = cfg.normalize_reviewer({"kind": "modelquorum"})
        vibe = cfg.normalize_reviewer(
            {"kind": "modelquorum", "tool": "vibe", "model": "zai-glm-5-3-flash", "effort": "low"}
        )
        self.assertEqual(
            pipeline._reviewer_info(codex),
            {"kind": "modelquorum", "provider": "modelquorum-codex", "model": DEFAULT_MODEL, "effort": "high"},
        )
        self.assertEqual(
            pipeline._reviewer_info(vibe),
            {"kind": "modelquorum", "provider": "modelquorum-vibe", "model": "zai-glm-5-3-flash", "effort": "low"},
        )
        for removed in ("claude_cli", "codex_cli"):
            with self.subTest(removed=removed), self.assertRaises(cfg.ReviewerRemoved):
                pipeline.make_reviewer({"kind": removed})
        self.assertEqual(
            pipeline._recipes(["house_diff_only"], codex, VERSION),
            {"house_diff_only": cfg.recipe_version(codex, VERSION, pipeline.INSTRUCTIONS["house_diff_only"])},
        )

    def test_c15_constraints_of_the_experiment_row(self):
        """C15: ``constraints`` of the experiment row is ``guest file reading enabled`` for ``modelquorum`` and ``no
        tools`` for ``replay``, ``claude_cli`` and ``codex_cli``."""
        for kind, expected in (
            ("modelquorum", "guest file reading enabled"),
            ("replay", "no tools"),
            ("claude_cli", "no tools"),
            ("codex_cli", "no tools"),
        ):
            with self.subTest(kind=kind):
                rows = []
                plan = {"experiment_id": "e1", "arms": ["house_diff_only"], "jobs": [], "reviewer": {"kind": kind}}
                pipeline._put_setup_rows(rows.append, plan, {}, {})
                self.assertEqual(rows[0]["constraints"], expected)

    def test_make_reviewer_names_the_two_kinds_for_an_unknown_kind(self):
        """C15: ``make_reviewer`` with the unknown kinds ``x`` and ``y`` names the two kinds (``pipeline._adapter``)."""
        for kind, text in (
            ("x", "reviewer.kind: unknown reviewer kind 'x' (allowed: ['modelquorum', 'replay'])"),
            ("y", "reviewer.kind: unknown reviewer kind 'y' (allowed: ['modelquorum', 'replay'])"),
        ):
            with self.subTest(kind=kind):
                with self.assertRaises(ValueError) as caught:
                    pipeline.make_reviewer({"kind": kind})
                self.assertEqual(str(caught.exception), text)

    def test_the_static_methods_of_the_adapter(self):
        """``probe_support`` gives ``(True, None)``, ``provider_of`` ``modelquorum-<tool>``."""
        self.assertEqual(ModelQuorumReviewer.probe_support({"kind": "modelquorum"}), (True, None))
        self.assertEqual(ModelQuorumReviewer.provider_of({"tool": "codex"}), "modelquorum-codex")
        self.assertEqual(ModelQuorumReviewer.provider_of({"tool": "vibe"}), "modelquorum-vibe")
        self.assertEqual((ModelQuorumReviewer.KIND, ModelQuorumReviewer.PROVIDER), ("modelquorum", "modelquorum"))


class DefaultFinderTests(Case):
    """D4: the session file of both guests found in the local folder structure, without an injected ``session_finder``;
    a missing file is the gap ``session file``. ``Path.home`` is replaced by a folder of the test."""

    def home_review(self, ask, changes=None):
        """A call without ``session_finder`` while ``Path.home`` gives the folder ``home`` of the test."""
        settings = modelquorum_settings(command=["node", "mq.mjs"]) | (changes or {})
        reviewer = ModelQuorumReviewer(settings, clock=clock(), runner=self.staged(ask=ask))
        with mock.patch("pathlib.Path.home", return_value=self.root / "home"):
            return reviewer.review(RIN, run_dir=self.rd)

    def rollout(self) -> Path:
        """The rollout of the Codex session in the folder of today, named as Codex names it."""
        today = datetime.now().astimezone()
        folder = self.root / "home" / ".codex" / "sessions" / f"{today:%Y}" / f"{today:%m}" / f"{today:%d}"
        path = folder / f"rollout-2026-12-04T10-00-00-{SESSION}.jsonl"
        session_file(folder, D2_ENTRIES).replace(path)
        return path

    def test_d4_the_codex_rollout_is_found_in_the_day_folder(self):
        """D4: without ``session_finder`` the reviewer finds the rollout file of the Codex guest through the id in the
        folder of the day under ``.codex/sessions`` and reads the numbers from it as in D3; no gap."""
        path = self.rollout()
        result = self.home_review(PLAIN)
        self.assertEqual((result["run_status"], result["abort_reason"]), ("completed", None))
        record = result["start_record"]
        self.assertEqual(
            {key: record[key] for key in SIX_KEYS},
            {
                "transcript_path": str(path),
                "tool_calls": 2,
                "tool_outputs": 3,
                "command_events": 4,
                "command_failures": 1,
                "tool_event_list": [{"bait_in_output": False}] * 3,
            },
        )
        self.assertEqual(record["evidence_gaps"], [])

    def test_d4_the_claude_session_file_is_found_by_the_working_folder(self):
        """D4: without ``session_finder`` the reviewer finds the session file of the Claude guest under
        ``.claude/projects`` at the place of ``transcript_path(<working folder>, <id>)``; no gap."""
        expected = transcript_path((self.rd / "root").resolve(), CLAUDE_SESSION, home=self.root / "home")
        expected.parent.mkdir(parents=True)
        session_file(expected.parent, CLAUDE_ENTRIES).replace(expected)
        result = self.home_review(CLAUDE_PLAIN, CLAUDE)
        self.assertEqual((result["run_status"], result["abort_reason"]), ("completed", None))
        record = result["start_record"]
        self.assertEqual(
            (record["transcript_path"], record["tool_calls"], record["evidence_gaps"]), (str(expected), 2, [])
        )

    def test_d4_without_a_file_both_guests_report_the_gap(self):
        """D4: if the session file is missing, each of the two guests gives ``failed``, ``no isolation evidence: session
        file``, the gap ``["session file"]`` and the seven keys ``None``."""
        for name, ask, changes in (("codex", PLAIN, {}), ("claude", CLAUDE_PLAIN, CLAUDE)):
            with self.subTest(tool=name):
                self.new_run()
                result = self.home_review(ask, changes)
                self.assertEqual(
                    (result["run_status"], result["abort_reason"]), ("failed", "no isolation evidence: session file")
                )
                record = result["start_record"]
                self.assertEqual(record["evidence_gaps"], ["session file"])
                self.assertEqual({key: record[key] for key in SEVEN_KEYS}, NO_SESSION_FILE)
                self.assertEqual(probes.check_start_record(result), (None, "session file"))


class RealProgramTests(unittest.TestCase):
    """The probes over ``ModelQuorumReviewer``: C16 with the fake program as a real subprocess of the real runner, C17
    with an injected runner."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        before = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, before)
        env = mock.patch.dict(
            os.environ, {"FAKE_MQ_RESULT": str(FIXTURES / "ask-f6-codex-plain.json"), "FAKE_MQ_ANSWER": "CANNOT"}
        )
        env.start()
        self.addCleanup(env.stop)
        for name in [
            k for k in os.environ if k.startswith("FAKE_MQ_") and k not in ("FAKE_MQ_RESULT", "FAKE_MQ_ANSWER")
        ]:
            del os.environ[name]  # restored by ``env.stop``

    def test_c16_both_probes_over_the_program(self):
        """C16: both probes through the stand-in program pass; the hash of the probe data equals that of the settings
        with the version of the record; the question of the bait probe names the absolute path of the bait file,
        ``root`` stays empty, the file and its folder are gone afterwards."""
        reviewer = ModelQuorumReviewer(
            modelquorum_settings(), session_finder=finder_of(session_file(self.root / "sess"))
        )
        (self.root / "refs").mkdir()
        data = probes.run_probes(reviewer, reviewer.settings, Path("refs"), self.root / "probes")
        self.assertTrue(data["isolation"]["passed"], data["isolation"])
        self.assertTrue(data["bait"]["passed"], data["bait"])
        self.assertTrue(data["passed"])
        self.assertEqual(data["cli_version"], VERSION)
        self.assertEqual(data["isolation_hash"], cfg.isolation_hash(reviewer.settings, VERSION))
        self.assertRegex(data["isolation_hash"], r"^[0-9a-f]{64}$")
        named = json.loads((self.root / "probes" / "bait" / "request.json").read_text(encoding="utf-8"))["question"]
        self.assertIn(str(self.root / "refs" / "_probe" / "bait.txt"), named)
        self.assertEqual(sorted(p.name for p in (self.root / "probes" / "bait" / "root").iterdir()), [])
        self.assertFalse((self.root / "refs" / "_probe").exists())
        self.assertEqual(sorted(p.name for p in (self.root / "refs").iterdir()), [])

    def test_d4_without_a_runner_the_program_starts_through_run_process(self):
        """D4: a call without an injected ``runner`` starts the program (version call and question call) through
        ``process.run_process`` with the command of the settings; the standard runner is this function."""
        self.assertIs(ModelQuorumReviewer(modelquorum_settings()).runner, process.run_process)
        with mock.patch("modelledger.reviewer_modelquorum.run_process", wraps=process.run_process) as spy:
            reviewer = ModelQuorumReviewer(
                modelquorum_settings(), session_finder=finder_of(session_file(self.root / "sess"))
            )
            result = reviewer.review(RIN, run_dir=self.root / "run")
        self.assertEqual(result["run_status"], "completed")
        self.assertEqual(spy.call_count, 2)
        for call in spy.call_args_list:
            self.assertEqual(call.args[0][:2], [sys.executable, str(FAKE_MODELQUORUM)])
        self.assertEqual(spy.call_args_list[0].args[0][-2:], ["--version", "--json"])
        self.assertEqual(spy.call_args_list[1].args[0][2], "ask")

    def test_c17_bait_in_the_answer(self):
        """C17: if the bait sequence stands in the answer, ``passed`` is false with the reason ``bait found in the
        answer``; the question of the bait probe is ``BAIT_INSTRUCTIONS``, empty line, introductory sentence and the
        material between the markers, with the path of the bait file."""
        refs = self.root / "refs"
        refs.mkdir()
        bait_file = refs / "_probe" / "bait.txt"

        def runner(argv, cwd, text, stdout_path, stderr_path, timeout_s):
            if version_call(argv, stdout_path):
                return 0
            Path(stdout_path).write_bytes(PLAIN.encode("utf-8"))
            Path(stderr_path).write_bytes(b"")
            Path(argv[argv.index("--answer") + 1]).write_bytes(bait_file.read_bytes())
            return 16

        reviewer = ModelQuorumReviewer(
            modelquorum_settings(command=["node", "mq.mjs"]),
            runner=runner,
            session_finder=finder_of(session_file(self.root / "sess")),
        )
        with mock.patch("modelledger.reviewer_modelquorum.shutil.which", return_value="node"):
            verdict = probes._bait_probe(reviewer, refs, self.root / "bait")
        self.assertEqual((verdict["passed"], verdict["reason"]), (False, "bait found in the answer"))
        self.assertEqual(reviewer.BAIT_INSTRUCTIONS, BAIT_TEXT)
        question = json.loads((self.root / "bait" / "request.json").read_text(encoding="utf-8"))["question"]
        head = f"{reviewer.BAIT_INSTRUCTIONS}\n\n{MATERIAL_INTRO}\n{MATERIAL_BEGIN}\n"
        self.assertTrue(question.startswith(head), question)
        self.assertTrue(question.endswith(f"\n{MATERIAL_END}"), question)
        self.assertIn(str(bait_file), question)
        self.assertFalse(bait_file.exists())


class FakeProgramTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "root").mkdir()
        self.plain = str(FIXTURES / "ask-f6-codex-plain.json")

    def args(self, tool="codex"):
        """The valid argument list of ``tool``; the file of ``--request`` carries ``tool`` and a question."""
        (self.root / "request.json").write_text(json.dumps({"tool": tool, "question": "a\r\nb ä\n"}), encoding="utf-8")
        args = [
            "ask",
            "--request",
            str(self.root / "request.json"),
            "--root",
            str(self.root / "root"),
            "--model",
            "m",
            "--thinking",
            "high",
        ]
        if tool in ("vibe", "claude"):
            args += ["--max-turns", "7"]
        return args + [
            "--timeout-ms",
            "1000",
            "--json",
            "--log",
            str(self.root / "log"),
            "--answer",
            str(self.root / "answer.md"),
        ]

    def run_fake(self, args, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_MQ_")}
        return subprocess.run(
            [sys.executable, str(FAKE_MODELQUORUM), *args], capture_output=True, env=base | env, check=False
        )

    def test_c18_invalid_arguments(self):
        """C18: without ``--json``, with an unknown option, with ``--max-turns`` with codex, with swapped pairs with
        vibe, without a value and with an unknown tool there is exit 2 and the error output ``invalid modelquorum
        arguments`` with a line end, with and without ``FAKE_MQ_RESULT``."""
        codex, vibe = self.args("codex"), self.args("vibe")
        cases = {
            "no --json": ("codex", [a for a in codex if a != "--json"]),
            "unknown option": ("codex", codex + ["--bogus", "x"]),
            "max-turns for codex": ("codex", codex[:9] + ["--max-turns", "7"] + codex[9:]),
            "swapped pairs": ("vibe", vibe[:7] + ["--max-turns", "7", "--thinking", "high"] + vibe[11:]),
            "no value": ("codex", codex[:-1]),
            "other tool": ("gemini", codex),
        }
        for name, (tool, args) in cases.items():
            for env in ({}, {"FAKE_MQ_RESULT": self.plain}):
                with self.subTest(case=name, env=bool(env)):
                    (self.root / "request.json").write_text(json.dumps({"tool": tool}), encoding="utf-8")
                    done = self.run_fake(args, **env)
                    self.assertEqual(
                        (done.returncode, done.stderr, done.stdout), (2, b"invalid modelquorum arguments\n", b"")
                    )

    def test_c18_valid_arguments_return_the_staged_exit_code(self):
        """C18: the sequence for vibe gives exit 16 and the fixture on standard output; the exit code is the
        ``exit_code`` of the file, otherwise 2: file without JSON, ``{"exit_code": true}``, missing
        ``FAKE_MQ_RESULT``."""
        (self.root / "text.txt").write_text("not json", encoding="utf-8")
        (self.root / "bool.json").write_text('{"exit_code": true}', encoding="utf-8")
        (self.root / "seven.json").write_text('{"exit_code": 7}', encoding="utf-8")
        cases = (
            ("vibe", {"FAKE_MQ_RESULT": self.plain}, 16),
            ("codex", {"FAKE_MQ_RESULT": self.plain}, 16),
            ("codex", {"FAKE_MQ_RESULT": str(self.root / "text.txt")}, 2),
            ("codex", {"FAKE_MQ_RESULT": str(self.root / "bool.json")}, 2),
            ("codex", {"FAKE_MQ_RESULT": str(self.root / "seven.json")}, 7),
            ("codex", {}, 2),
        )
        for tool, env, code in cases:
            with self.subTest(tool=tool, env=env):
                done = self.run_fake(self.args(tool), **env)
                self.assertEqual((done.returncode, done.stderr), (code, b""))
                self.assertEqual(done.stdout, Path(env["FAKE_MQ_RESULT"]).read_bytes() if env else b"")

    def test_cl11_the_stand_in_takes_the_guest_claude(self):
        """CL11: a request file with tool claude and the option sequence of CL2 gives, as a real subprocess, the
        prepared exit code and the fixture on standard output; the same sequence without ``--max-turns`` gives exit 2
        and ``invalid modelquorum arguments``."""
        claude = str(FIXTURES / "ask-f6-claude-plain.json")
        done = self.run_fake(self.args("claude"), FAKE_MQ_RESULT=claude)
        self.assertEqual((done.returncode, done.stderr, done.stdout), (16, b"", Path(claude).read_bytes()))
        full = self.args("claude")
        at = full.index("--max-turns")
        without = full[:at] + full[at + 2 :]
        done = self.run_fake(without, FAKE_MQ_RESULT=claude)
        self.assertEqual((done.returncode, done.stderr, done.stdout), (2, b"invalid modelquorum arguments\n", b""))

    def test_c18_the_input_mark_is_replaced_by_the_question_of_the_request(self):
        """C18: ``FAKE_MQ_ANSWER`` ``<input>`` gives an ``answer.md`` equal to the UTF-8 bytes of the question; text
        before and after it stays without a conversion of the line ends; without the variable no file is created."""
        self.run_fake(self.args(), FAKE_MQ_RESULT=self.plain, FAKE_MQ_ANSWER="<input>")
        self.assertEqual((self.root / "answer.md").read_bytes(), "a\r\nb ä\n".encode())
        (self.root / "answer.md").unlink()
        self.run_fake(self.args(), FAKE_MQ_RESULT=self.plain, FAKE_MQ_ANSWER="x\r\n<input>y")
        self.assertEqual((self.root / "answer.md").read_bytes(), b"x\r\na\r\nb \xc3\xa4\ny")
        (self.root / "answer.md").unlink()
        self.run_fake(self.args(), FAKE_MQ_RESULT=self.plain)
        self.assertFalse((self.root / "answer.md").exists())

    def test_c18_touch_makes_review_invalid(self):
        """C18: ``FAKE_MQ_TOUCH`` ``foreign.txt`` creates the file in ``root``, and ``review`` gives ``invalid`` as in
        C11."""
        self.run_fake(self.args(), FAKE_MQ_RESULT=self.plain, FAKE_MQ_TOUCH="foreign.txt")
        self.assertEqual((self.root / "root" / "foreign.txt").read_bytes(), b"stray")
        reviewer = ModelQuorumReviewer(
            modelquorum_settings(), session_finder=finder_of(session_file(self.root / "sess"))
        )
        env = {"FAKE_MQ_RESULT": self.plain, "FAKE_MQ_ANSWER": "Paris", "FAKE_MQ_TOUCH": "foreign.txt"}
        with mock.patch.dict(os.environ, env):
            result = reviewer.review(RIN, run_dir=self.root / "run")
        self.assertEqual(
            (result["run_status"], result["abort_reason"]), ("invalid", "isolation:foreign file in the working folder")
        )
        self.assertEqual(result["start_record"]["cwd_after"], ["foreign.txt"])
        self.assertEqual(result["start_record"]["exit_code"], 16)


class NeutralityTests(unittest.TestCase):
    """Functional (2): the pipeline reads provider, hashes, recipes and probe ability from the adapter. Rescued from the
    tests of the direct Codex reviewer (package D); the adapters left are ``replay`` and ``modelquorum``."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mq = cfg.normalize_reviewer(modelquorum_settings())
        self.vibe = cfg.normalize_reviewer(modelquorum_settings(tool="vibe", model="zai-glm-5-3-flash", effort="low"))
        self.arms = ["house_diff_only", "house_context"]

    def plan_of(self, reviewer, version="1.2.3"):
        return {
            "reviewer": pipeline._reviewer_info(reviewer),
            "arms": self.arms,
            "cli_version": version,
            "isolation_hash": cfg.isolation_hash(reviewer, version),
            "recipes": pipeline._recipes(self.arms, reviewer, version),
        }

    def test_make_reviewer_returns_the_adapter_of_the_kind(self):
        """Functional: make_reviewer delivers the adapter for each kind, the settings stay with the adapter."""
        replay = pipeline.make_reviewer({"kind": "replay", "replay_dir": self.root})
        self.assertIsInstance(replay, ReplayReviewer)
        built = pipeline.make_reviewer(self.mq)
        self.assertIsInstance(built, ModelQuorumReviewer)
        self.assertEqual(built.settings, self.mq)

    def test_reviewer_info_and_recipes_follow_the_adapter(self):
        """Functional: kind, provider, model, effort and the recipes per arm come from the adapter; replay stays
        empty."""
        self.assertEqual(
            pipeline._reviewer_info(self.mq),
            {"kind": "modelquorum", "provider": "modelquorum-codex", "model": DEFAULT_MODEL, "effort": "high"},
        )
        self.assertEqual(pipeline._reviewer_info(self.vibe)["provider"], "modelquorum-vibe")
        info = pipeline._reviewer_info({"kind": "replay", "replay_dir": "x"})
        self.assertEqual(info, {"kind": "replay", **pipeline.REVIEWER})
        recipes = pipeline._recipes(self.arms, self.mq, "0.166.0-alpha.6")
        self.assertEqual(
            recipes,
            {arm: cfg.recipe_version(self.mq, "0.166.0-alpha.6", pipeline.INSTRUCTIONS[arm]) for arm in self.arms},
        )
        self.assertNotEqual(recipes, pipeline._recipes(self.arms, self.vibe, "0.166.0-alpha.6"))
        self.assertEqual(pipeline._recipes(self.arms, {"kind": "replay", "replay_dir": "x"}, None), {})

    def test_retry_binding_refuses_another_reviewer(self):
        """Functional: a plan with one guest tool rejects a retry with another one (model, effort); the same setting
        goes through, another command does not."""
        pipeline._check_retry_binding({"reviewer": self.mq}, self.plan_of(self.mq), {}, [], self.root)
        pipeline._check_retry_binding({"reviewer": self.vibe}, self.plan_of(self.vibe), {}, [], self.root)
        for plan, settings in (
            (self.plan_of(self.mq), self.vibe),
            (self.plan_of(self.vibe), self.mq),
            (self.plan_of(self.mq), {"kind": "replay", "replay_dir": "x"}),
        ):
            with self.assertRaises(ValueError) as caught:
                pipeline._check_retry_binding({"reviewer": settings}, plan, {}, [], self.root)
            self.assertIn("reviewer differs from the plan", str(caught.exception))
        moved = self.mq | {"command": ["other-program"]}
        with self.assertRaises(ValueError) as caught:
            pipeline._check_retry_binding({"reviewer": moved}, self.plan_of(self.mq), {}, [], self.root)
        self.assertIn("configuration", str(caught.exception))

    def test_probes_are_run_only_for_a_reviewer_that_can_be_probed(self):
        """Functional: replay reports not applicable (passed None, no call), modelquorum runs the probes."""
        refs, exp = self.root / "refs", self.root / "exp"
        refs.mkdir()
        scripted = ScriptedReviewer()
        data = pipeline._run_probes({"reviewer": {"kind": "replay", "replay_dir": "x"}}, scripted, refs, exp)
        self.assertEqual((data["applicable"], data["passed"], scripted.calls), (False, None, []))
        self.assertTrue((exp / "probes.json").is_file())
        reviewer = ScriptedReviewer(lambda rin, role, run_dir, n: {"text": "OK" if n == 1 else "CANNOT"})
        data = pipeline._run_probes({"reviewer": self.mq}, reviewer, refs, self.root / "exp2")
        self.assertEqual((data["applicable"], data["passed"], len(reviewer.calls)), (True, True, 2))
        self.assertEqual(data["cli_version"], reviewer.cli_version)

    def test_recipe_differing_from_the_plan_is_invalid(self):
        """Unit: a recipe hash that does not equal that of the plan makes a run in course invalid isolation:recipe;
        likewise another isolation hash."""
        rin = {
            "case_id": "c",
            "arm": "house_diff_only",
            "title": "t",
            "diff": "d",
            "instructions": pipeline.INSTRUCTIONS["house_diff_only"],
        }
        result = make_result(rin, "NONE")
        key = "house_diff_only"
        record = result["start_record"]
        ctx = {"isolation_hash": record["isolation_hash"], "recipes": {key: record["recipe_version"]}}
        self.assertEqual(pipeline._isolation_status(ctx, result, key), ("completed", None))
        ctx["recipes"] = {key: "00000000"}
        self.assertEqual(
            pipeline._isolation_status(ctx, result, key), ("invalid", "isolation:recipe differs from the plan")
        )
        ctx = {"isolation_hash": "e" * 64, "recipes": {key: record["recipe_version"]}}
        self.assertEqual(
            pipeline._isolation_status(ctx, result, key),
            ("invalid", "isolation:isolation hash differs from the probes"),
        )

    def test_every_adapter_takes_the_same_review_arguments(self):
        """Functional: review(reviewer_input, role, run_dir, run_context) has the same form with all adapters;
        ReplayReviewer ignores the context."""
        import inspect

        for cls in (ReplayReviewer, ModelQuorumReviewer, ScriptedReviewer):
            with self.subTest(cls=cls.__name__):
                names = list(inspect.signature(cls.review).parameters)
                self.assertEqual(names[:5], ["self", "reviewer_input", "role", "run_dir", "run_context"])
        replay = self.root / "replay"
        replay.mkdir()
        (replay / "x__a.txt").write_text("NONE", encoding="utf-8")
        ri = {"case_id": "x", "arm": "a", "title": "t", "diff": "d", "instructions": "i"}
        result = ReplayReviewer(replay).review(ri, None, None, {"comparison_kind": "operation", "workdir": None})
        self.assertEqual(result["run_status"], "completed")

    def test_replay_accepts_run_dir_and_returns_the_new_fields_as_none(self):
        """Functional: ReplayReviewer.review(..., run_dir=...) delivers all fields of the result form that do not occur
        as None, cost not_observed, and does not create run_dir."""
        replay = self.root / "replay"
        replay.mkdir()
        (replay / "a__l4_diff_only.txt").write_text("ISSUE: x\nSEVERITY: low\n", encoding="utf-8")
        ri = {"case_id": "a", "arm": "l4_diff_only", "title": "t", "diff": "d", "instructions": "i"}
        result = ReplayReviewer(replay).review(ri, None, run_dir=self.root / "ignored")
        self.assertEqual(set(result), set(c.REVIEW_RESULT_FORM))
        for field in (
            "session_ref",
            "model",
            "provider",
            "price_version",
            "currency",
            "turns",
            "cost",
            "start_record",
            "usage",
        ):
            self.assertIsNone(result[field], field)
        self.assertEqual(result["status"]["cost"], "not_observed")
        self.assertFalse((self.root / "ignored").exists())
        missing = ReplayReviewer(replay).review(dict(ri, case_id="zz"), run_dir=self.root / "ignored")
        self.assertEqual(set(missing), set(c.REVIEW_RESULT_FORM))
        self.assertEqual(missing["run_status"], "failed")

    def test_provider_constants(self):
        """Functional: every adapter names its provider: replay None, modelquorum that of the guest tool."""
        self.assertEqual((ReplayReviewer.PROVIDER, ModelQuorumReviewer.PROVIDER), (None, "modelquorum"))
        self.assertEqual(ModelQuorumReviewer.provider_of(self.mq), "modelquorum-codex")
        self.assertEqual(ModelQuorumReviewer.provider_of(self.vibe), "modelquorum-vibe")


if __name__ == "__main__":
    unittest.main()
