"""Tests of package M2d, version 7 of the work order ("ModelLedger M2d: material in the question"): one way for the
material (always the question), the pre-check of what only the ledger can check (UTF-8), the interface contract of
``--version --json`` (``protocol`` "1"), the recipe and plans from before M2d, the isolation of the working folder and
the exit code of ``run`` (B1-B6 of the work order; B7 is the red proof against the earlier state, B8 the documents and
the text search, B9 a live run outside the suite).

Nothing here starts ModelQuorum, a model or the network: the runner is an in-process stand-in that answers the version
call and the ``ask`` call and keeps a log of both.
"""

import contextlib
import hashlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modelledger import __main__ as cli
from modelledger import ledger, pipeline, recheck
from modelledger import settings as cfg
from modelledger.reviewer_modelquorum import ModelQuorumReviewer
from modelledger.scoring import load_results
from modelledger.session_logs import input_text
from modelledger.tests.fixtures import TESTS_DIR, session_file
from modelledger.tests.test_findings import parse_house_findings_v10
from modelledger.tests.test_integration import REFS, demo_tree, edit_json, hash_tree, read_json

FIXTURES = TESTS_DIR / "fixtures" / "modelquorum"
PLAIN = (FIXTURES / "ask-f6-codex-plain.json").read_text(encoding="utf-8")
ERROR = (FIXTURES / "ask-f6-codex-error.json").read_text(encoding="utf-8")
VERSION = "0.167.0-alpha.3.2"  # the guest version in PLAIN
RIN = {
    "case_id": "c1",
    "arm": "house_diff_only",
    "title": "cache: evict the oldest entry",
    "diff": "--- a/x\n+++ b/x\n",
    "instructions": "Review the change. Answer with findings or NONE.",
}
VERSION_ARGS = ["--version", "--json"]
# the interface contract as ModelQuorum 0.4.2 reports it (environment record of the work order, shortened)
LIMITS = {"max_question_length": 100000, "max_request_bytes": 262144, "max_paths": 50, "max_answer_length": 200000}
BUILD = {"version": "0.4.2", "commit": "54c8b0d", "protocol": "1", "limits": LIMITS}
OLD_041 = {"version": "0.4.1", "commit": "3adb1fd"}  # the real output of 0.4.1: no protocol
NO_PROTOCOL = "modelquorum version: no protocol (installation older than the interface contract of 0.4.2)"
REFUSAL_REASON = "request refused: question: exceeds limit of 100000 characters"
OLD_PLAN = (
    "plan.json: written before package M2d (material in the question); retry is not supported, "
    "start a new experiment with the same cases"
)
# recipe_version of the default modelquorum settings, guest version VERSION and the instructions "instr" on the way
# ``question`` of version 6: SHA-256 over the isolation fields, the instructions and material_transport "question"
QUESTION_RECIPE = "42f97f36"


def refusal(abort_reason=None) -> str:
    """The ``ask`` output of ModelQuorum 0.4.2 refusing a request (environment record): exit 12, state ``error``, no
    answer file, no session; ``abort_reason`` observed only when given."""
    data = json.loads(ERROR)
    data.update(
        state="error",
        exit_code=12,
        verdict=None,
        reason=REFUSAL_REASON,
        answer_file="none",
        session_id=None,
        request_type="plain_question",
        abort_reason={"state": "observed", "value": abort_reason}
        if abort_reason
        else {"state": "not_observed", "value": None},
    )
    return json.dumps(data)


def question_of(instructions, material):
    # literal on purpose (not the adapter's constants): a changed marker must turn the tests red
    return (
        f"{instructions}\n\nThe material for this task follows between the two marker lines below.\n"
        f"=== BEGIN MATERIAL ===\n{material}\n=== END MATERIAL ==="
    )


def units(text):
    return len(text.encode("utf-16-le")) // 2


def request_bytes(rin) -> int:
    body = {
        "type": "plain_question",
        "tool": "codex",
        "question": question_of(rin["instructions"], input_text(rin)),
        "paths": [],
    }
    return len(json.dumps(body, ensure_ascii=False).encode("utf-8"))


def pre_m2d_recipe(settings: dict, cli_version, instructions: str) -> str:
    """``recipe_version`` of a modelquorum reviewer by the formula of ledger ``9d20dab`` (no transport part)."""
    body = {
        "command": settings["command"],
        "model": settings["model"],
        "effort": settings["effort"],
        "cli_version": cli_version,
        "tool": settings["tool"],
        "max_turns": settings["max_turns"],
        "instructions": instructions,
    }
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:8]


class Stand:
    """The in-process stand-in for ModelQuorum. ``builds`` are the answers of the version calls in order (the last one
    repeats): a dict is written as JSON with exit 0, a tuple ``(text, exit code)`` as given, an exception is raised.
    ``answers`` maps a needle of the question to ``(ask text, answer or None)``; the default is PLAIN with ``NONE``;
    the exit code of ``ask`` is the ``exit_code`` of the ask text. ``log`` keeps every call: its argument list, and
    for ``ask`` the request as read at the entry and the names in ``root`` before and after. ``touch`` names a file
    the guest creates in ``root``."""

    def __init__(self, builds=(BUILD,), answers=None, touch=None):
        self.builds, self.answers, self.touch, self.log, self.version_calls = list(builds), answers or {}, touch, [], 0

    def __call__(self, argv, cwd, text, stdout_path, stderr_path, timeout_s):
        if argv[-2:] == VERSION_ARGS:
            build = self.builds[min(self.version_calls, len(self.builds) - 1)]
            self.version_calls += 1
            self.log.append({"argv": list(argv)})
            if timeout_s != 30:
                raise AssertionError(f"version timeout: {timeout_s!r}, expected 30")
            if isinstance(build, BaseException):
                raise build
            out, code = (json.dumps(build), 0) if isinstance(build, dict) else build
            Path(stdout_path).write_bytes(out.encode("utf-8"))
            Path(stderr_path).write_bytes(b"")
            return code
        request_path = Path(argv[argv.index("--request") + 1])
        root = Path(argv[argv.index("--root") + 1])
        entry = {
            "argv": list(argv),
            "request": json.loads(request_path.read_bytes().decode("utf-8")),
            "root_before": sorted(p.name for p in root.iterdir()),
        }
        if self.touch:
            (root / self.touch).write_bytes(b"stray")
        question = entry["request"]["question"]
        ask, answer = next((v for k, v in self.answers.items() if k in question), (PLAIN, "NONE\n"))
        Path(stdout_path).write_bytes(ask.encode("utf-8"))
        Path(stderr_path).write_bytes(b"")
        if answer is not None:
            Path(argv[argv.index("--answer") + 1]).write_bytes(answer.encode("utf-8"))
        entry["root_after"] = sorted(p.name for p in root.iterdir())
        self.log.append(entry)
        try:
            return json.loads(ask)["exit_code"]
        except (ValueError, RecursionError):  # an unreadable ask output: the guest ended with 0
            return 0

    def asks(self):
        return [e for e in self.log if "request" in e]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.found = str(self.root / "tools" / "node.exe")
        self.session = session_file(self.root / "sess")
        patcher = mock.patch("modelledger.reviewer_modelquorum.shutil.which", return_value=self.found)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.runs = 0

    def settings(self, **changes):
        return {"kind": "modelquorum", "command": ["node", "mq.mjs"]} | changes

    def reviewer(self, stand, **changes):
        return ModelQuorumReviewer(self.settings(**changes), runner=stand, session_finder=lambda sid: self.session)

    def review(self, stand, rin=RIN, **changes):
        self.runs += 1
        self.rd = self.root / f"run-{self.runs}"
        return self.reviewer(stand, **changes).review(rin, run_dir=self.rd)

    def written(self):
        return json.loads((self.rd / "start-record.json").read_text(encoding="utf-8"))

    def assert_refused(self, result, stand, reason):
        """Refused: ``failed``, the reason in the written ``start-record.json`` as ``preflight_error``, ``mq_build``
        ``None``, no ``ask`` call."""
        record = self.written()
        self.assertEqual(result["run_status"], "failed")
        self.assertEqual(record["preflight_error"], reason)
        self.assertEqual(result["abort_reason"], reason)
        self.assertIsNone(record["mq_build"])
        self.assertEqual(stand.asks(), [])

    def assert_started(self, result, stand):
        """Started: version call and ``ask`` in this order, no ``preflight_error``."""
        self.assertEqual([e["argv"][-2:] == VERSION_ARGS for e in stand.log], [True, False])
        self.assertIsNone(self.written()["preflight_error"])
        self.assertEqual(result["run_status"], "completed")


class QuestionTests(Base):
    """B1: the material goes into the question."""

    def test_b1_large_material_stands_complete_in_the_question_and_root_stays_empty(self):
        """B1: 71,600 ASCII characters of material; ``question`` at the input of the runner is exactly instruction,
        empty line, introductory sentence, markers and the complete material; ``paths`` empty, ``type``
        ``plain_question``, ``root`` empty before and after; start record ``material_transport`` ``question``."""
        rin = RIN | {"diff": "x" * (71600 - len(input_text(RIN | {"diff": ""})))}
        self.assertEqual((len(input_text(rin)), input_text(rin).isascii()), (71600, True))
        stand = Stand()
        result = self.review(stand, rin=rin)
        self.assertEqual(result["run_status"], "completed")
        (entry,) = stand.asks()
        self.assertEqual(entry["request"]["question"], question_of(RIN["instructions"], input_text(rin)))
        self.assertEqual((entry["request"]["type"], entry["request"]["paths"]), ("plain_question", []))
        self.assertEqual((entry["root_before"], entry["root_after"]), ([], []))
        record = self.written()
        self.assertEqual(
            (record["material_transport"], record["cwd_after"], record["preflight_error"]), ("question", [], None)
        )
        self.assertEqual(sorted(p.name for p in (self.rd / "root").iterdir()), [])


class PreCheckTests(Base):
    """B2: the ledger checks only UTF-8; everything else about the request is ModelQuorum's."""

    def test_b2_a_lone_surrogate_is_refused_before_any_call(self):
        """B2: a single surrogate in the instruction or in the material gives ``failed`` with the reason in
        ``preflight_error``, ``mq_build`` ``null`` and zero runner calls."""
        for into, name in (("instructions", "instructions"), ("diff", "material")):
            with self.subTest(into=into):
                stand = Stand()
                result = self.review(stand, rin=RIN | {into: RIN[into] + "\ud800"})
                self.assert_refused(result, stand, f"{name}: a lone surrogate cannot be encoded as UTF-8")
                self.assertEqual(stand.log, [])

    def test_b2_length_size_and_characters_are_left_to_modelquorum(self):
        """B2: a question of 100,001 UTF-16 units, U+0001 in the instruction, U+007F in the material and a request over
        262,144 bytes all start: version query and ``ask``."""
        long = RIN | {"instructions": RIN["instructions"] + "\U0001f600"}
        long = long | {
            "instructions": long["instructions"]
            + "a" * (100001 - units(question_of(long["instructions"], input_text(long))))
        }
        self.assertEqual(units(question_of(long["instructions"], input_text(long))), 100001)
        big = RIN | {"diff": "€" * 90000}
        self.assertGreater(request_bytes(big), 262144)
        cases = {
            "100001 units": long,
            "U+0001 in the instructions": RIN | {"instructions": "Review\x01 it."},
            "U+007F in the material": RIN | {"diff": RIN["diff"] + "\x7f"},
            "request over 262144 bytes": big,
        }
        for name, rin in cases.items():
            with self.subTest(case=name):
                stand = Stand()
                result = self.review(stand, rin=rin)
                self.assert_started(result, stand)
                self.assertEqual(
                    stand.asks()[0]["request"]["question"], question_of(rin["instructions"], input_text(rin))
                )
        self.assertGreater(len((self.rd / "request.json").read_bytes()), 262144)

    def test_b2_a_refusal_of_modelquorum_is_read_as_failed_with_its_reason(self):
        """B2: a stand-in program that refuses like ModelQuorum 0.4.2 (exit 12, ``state`` ``error``, ``answer_file``
        ``none``, ``session_id`` ``null``): without an observed ``abort_reason``, ``reason`` applies; with an observed
        ``abort_reason`` that differs from it, the latter; ``preflight_error`` ``null``, ``cwd_after`` empty."""
        observed = "the stand-in refuses this request"
        for ask, expected in (
            (refusal(), f"modelquorum error: {REFUSAL_REASON}"),
            (refusal(observed), f"modelquorum error: {observed}"),
        ):
            with self.subTest(expected=expected):
                stand = Stand(answers={"": (ask, None)})
                result = self.review(stand)
                self.assertEqual((result["run_status"], result["abort_reason"]), ("failed", expected))
                record = self.written()
                self.assertEqual((record["preflight_error"], record["cwd_after"], record["exit_code"]), (None, [], 12))
                self.assertEqual(record["mq_build"], BUILD)
                self.assertEqual(len(stand.asks()), 1)


class ContractTests(Base):
    """B3: the interface contract of ``--version --json`` before each ``ask``."""

    def test_b3_protocol_one_starts_whatever_the_version_and_commit(self):
        """B3: ``protocol`` "1" starts with version 0.4.2, 9.0.0, 0.4.0 and dev, with commit unknown and 54c8b0d+dirty,
        with and without ``limits`` and with ``limits`` as a number; ``mq_build`` carries exactly the reported values
        (``limits`` ``null`` when it is no object); recipe hash and isolation hash are equal over all cases."""
        base = {"version": "0.4.2", "commit": "54c8b0d", "protocol": "1"}
        builds = [
            base | {"limits": LIMITS},
            base,
            base | {"limits": 100000},
            base | {"version": "9.0.0"},
            base | {"version": "0.4.0"},
            base | {"version": "dev"},
            base | {"commit": "unknown"},
            base | {"commit": "54c8b0d+dirty"},
        ]
        hashes = set()
        for build in builds:
            with self.subTest(build=build):
                stand = Stand(builds=[build])
                result = self.review(stand)
                self.assert_started(result, stand)
                limits = build.get("limits")
                record = self.written()
                self.assertEqual(
                    record["mq_build"],
                    {
                        "version": build["version"],
                        "commit": build["commit"],
                        "protocol": "1",
                        "limits": limits if isinstance(limits, dict) else None,
                    },
                )
                hashes.add((record["recipe_version"], record["isolation_hash"]))
        self.assertEqual(len(hashes), 1)

    def test_b3_refusals_of_the_version_answer(self):
        """B3: refused (``failed``, reason in ``preflight_error``, ``mq_build`` ``null``, no ``ask``): the real output
        of 0.4.1 without ``protocol``, ``protocol`` "2", ``protocol`` as the number 1, exit 2 with a usage line, exit
        other than 0 with otherwise valid output, no answer until the time limit, unreadable JSON, JSON without an
        object, missing ``version``, missing ``commit``, only ``version`` as a number, only ``commit`` as a number."""
        good = {"version": "0.4.2", "commit": "54c8b0d", "protocol": "1"}
        cases = [
            ("0.4.1 without protocol", (json.dumps(OLD_041), 0), NO_PROTOCOL),
            (
                "protocol 2",
                good | {"protocol": "2"},
                "modelquorum version: protocol '2' is not supported (supported: '1')",
            ),
            (
                "protocol as number",
                good | {"protocol": 1},
                "modelquorum version: protocol 1 is not supported (supported: '1')",
            ),
            (
                "exit 2 with usage",
                ("Usage: modelquorum ask --request <file> ...\n", 2),
                "modelquorum version: exit code 2",
            ),
            ("exit 3 with valid output", (json.dumps(good), 3), "modelquorum version: exit code 3"),
            ("time limit", TimeoutError("limit"), "modelquorum version: no answer within 30s"),
            ("unreadable JSON", ("{not json", 0), "modelquorum version: output unreadable"),
            ("deeply nested", ("[" * 100000, 0), "modelquorum version: output unreadable"),
            (
                "number beyond float",
                ('{"version":"dev","commit":"x","protocol":"1","limits":{"n":1e309}}', 0),
                "modelquorum version: output unreadable",
            ),
            (
                "NaN is no JSON",
                ('{"version":"dev","commit":"x","protocol":"1","limits":NaN}', 0),
                "modelquorum version: output unreadable",
            ),
            ("JSON without object", ('["0.4.2"]', 0), "modelquorum version: output is not an object"),
            ("no version", {"commit": "54c8b0d", "protocol": "1"}, "modelquorum version: no version"),
            ("no commit", {"version": "0.4.2", "protocol": "1"}, "modelquorum version: no commit"),
            ("version as number", good | {"version": 42}, "modelquorum version: no version"),
            ("commit as number", good | {"commit": 54}, "modelquorum version: no commit"),
        ]
        for name, build, reason in cases:
            with self.subTest(case=name):
                stand = Stand(builds=[build])
                result = self.review(stand)
                self.assert_refused(result, stand, reason)
                self.assertEqual([e["argv"][-2:] for e in stand.log], [VERSION_ARGS])

    def test_b3_a_lone_surrogate_in_reported_limits_still_writes_the_start_record(self):
        """B3: ``limits`` is taken over as reported; a single surrogate in it does not break the writing of the start
        record (JSON escaping)."""
        stand = Stand(builds=[('{"version":"dev","commit":"x","protocol":"1","limits":{"label":"\\ud800"}}', 0)])
        result = self.review(stand)
        self.assertEqual(result["run_status"], "completed", result["abort_reason"])
        self.assertEqual(self.written()["mq_build"]["limits"], {"label": "\ud800"})

    def test_b3_a_deeply_nested_ask_output_is_failed_as_unreadable(self):
        """B3: a deeply nested ``ask`` output ends, like the version answer, as ``failed`` with ``modelquorum output
        unreadable``, not as an unhandled exception."""
        stand = Stand(answers={"": ("[" * 100000 + "]" * 100000, None)})
        result = self.review(stand)
        self.assertEqual(result["run_status"], "failed")
        self.assertTrue(result["abort_reason"].startswith("modelquorum output unreadable: "), result["abort_reason"])

    def test_b3_the_version_is_asked_again_before_each_ask(self):
        """B3: the same reviewer, two requests; the prefix of several parts first reports ``protocol`` "1", then the
        output of 0.4.1. The log shows exactly ``--version --json``, ``ask``, ``--version --json`` after the same
        resolved prefix; the second request is refused."""
        stand = Stand(builds=[BUILD, OLD_041])
        reviewer = self.reviewer(stand)
        first = reviewer.review(RIN, run_dir=self.root / "one")
        self.rd = self.root / "two"
        second = reviewer.review(RIN, run_dir=self.rd)
        self.assertEqual(first["run_status"], "completed")
        prefix = [self.found, "mq.mjs"]
        self.assertEqual([e["argv"][:2] for e in stand.log], [prefix] * 3)
        self.assertEqual([e["argv"][2:] for e in stand.log][0::2], [VERSION_ARGS, VERSION_ARGS])
        self.assertEqual(stand.log[1]["argv"][2], "ask")
        self.assertEqual(len(stand.log), 3)
        self.assertEqual(
            (second["run_status"], self.written()["preflight_error"], self.written()["mq_build"]),
            ("failed", NO_PROTOCOL, None),
        )

    def test_b3_removed_settings_are_errors_before_any_call(self):
        """B3: ``material_transport`` (``question`` and ``file``) and ``min_version`` (0.4.1) in the settings are a
        settings error (unknown key) before any call; the call log stays empty."""
        allowed = "['command', 'effort', 'kind', 'max_turns', 'model', 'timeout_s', 'tool']"
        for key, value in (
            ("material_transport", "question"),
            ("material_transport", "file"),
            ("min_version", "0.4.1"),
        ):
            with self.subTest(key=key, value=value):
                stand = Stand()
                with self.assertRaises(ValueError) as caught:
                    self.reviewer(stand, **{key: value})
                self.assertEqual(
                    str(caught.exception), f"reviewer.{key}: unknown setting for modelquorum (allowed: {allowed})"
                )
                with self.assertRaises(ValueError):
                    cfg.normalize_reviewer(self.settings(**{key: value}))
                self.assertEqual(stand.log, [])


class RecipeTests(unittest.TestCase):
    """B4: the recipe carries the way ``question``, the isolation hash does not."""

    def test_b4_the_recipe_is_the_question_recipe_of_version_6_and_differs_from_pre_m2d(self):
        """B4: with the same settings, CLI version and instruction, ``recipe_version`` equals the fixed value of the way
        ``question`` and differs from the recipe before package M2d (formula of ``9d20dab``); ``isolation_hash`` is the
        hash without the part for the transport."""
        # the fixed value was recorded with this model, so it is named here and does not follow the default
        s = cfg.normalize_reviewer({"kind": "modelquorum", "model": "gpt-6.2-astra"})
        self.assertEqual(cfg.recipe_version(s, VERSION, "instr"), QUESTION_RECIPE)
        self.assertNotEqual(pre_m2d_recipe(s, VERSION, "instr"), QUESTION_RECIPE)
        body = {
            "command": s["command"],
            "model": s["model"],
            "effort": s["effort"],
            "cli_version": VERSION,
            "tool": s["tool"],
            "max_turns": s["max_turns"],
        }
        raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertEqual(cfg.isolation_hash(s, VERSION), hashlib.sha256(raw).hexdigest())
        with_way = json.dumps(
            body | {"instructions": "instr", "material_transport": "question"},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        self.assertEqual(hashlib.sha256(with_way).hexdigest()[:8], QUESTION_RECIPE)


class ProjectBase(Base):
    def project(self, name, arms):
        """A copy of the demo project with the modelquorum reviewer and ``arms``, and a copy of its references."""
        root = demo_tree(self.root / name)
        refs = self.root / f"{name}-refs"
        shutil.copytree(REFS, refs)
        edit_json(root / "review-metrics.json", lambda d: d.update(reviewer=self.settings(), arms=arms))
        return root, refs


class ExperimentTests(ProjectBase):
    """B4: the plan of a new experiment, plans from before M2d."""

    def test_b4_a_new_plan_and_every_call_carry_the_way_question(self):
        """B4: an experiment with two arms and probes: ``plan.json`` carries ``material_transport`` ``question``;
        request and start record of every call and of both probes show the way ``question``; every call carries the
        planned recipe version of its arm and its role."""
        root, refs = self.project("std", ["l4_diff_only", "l6_ensemble"])
        stand = Stand()
        reviewer = ModelQuorumReviewer(self.settings(), runner=stand, session_finder=lambda sid: self.session)
        seen, review = {}, reviewer.review

        def spy(rin, role=None, run_dir=None, run_context=None):  # keeps the input per run folder name (probes too)
            if run_dir is not None:
                seen[Path(run_dir).name] = rin
            return review(rin, role=role, run_dir=run_dir, run_context=run_context)

        reviewer.review = spy
        plan = pipeline.run_all(root, references=refs, experiment="exp", reviewer=reviewer)
        exp = root / "out" / "exp"
        self.assertEqual(read_json(exp / "plan.json")["material_transport"], "question")
        self.assertEqual(
            plan["recipes"], pipeline._recipes(plan["arms"], cfg.normalize_reviewer(self.settings()), VERSION)
        )
        for probe in ("isolation", "bait"):
            request = read_json(exp / "probes" / probe / "request.json")
            record = read_json(exp / "probes" / probe / "start-record.json")
            self.assertEqual((request["paths"], record["material_transport"]), ([], "question"))
            probe_input = seen[probe]
            self.assertEqual(request["question"], question_of(probe_input["instructions"], input_text(probe_input)))
        calls = 0
        for job in plan["jobs"]:
            run = read_json(exp / "runs" / f"{job['run_id']}.json")
            if job["applicable"]:
                self.assertCountEqual([c["role"] for c in run["calls"]], job["roles"] or [None])
            for call in run["calls"]:
                rec = call["review_result"]["start_record"]
                request = read_json(Path(rec["cwd"]).parent / "request.json")
                self.assertEqual((rec["material_transport"], request["paths"]), ("question", []))
                rin = call["reviewer_input"]
                self.assertEqual(request["question"], question_of(rin["instructions"], input_text(rin)))
                key = pipeline._instruction_key(job["arm"], call["role"])
                self.assertEqual(rec["recipe_version"], plan["recipes"][key])
                calls += 1
        self.assertEqual(calls, len(stand.asks()) - 2)
        cast = [
            (j["arm"], c["role"])
            for j in plan["jobs"]
            for c in read_json(exp / "runs" / f"{j['run_id']}.json")["calls"]
        ]
        self.assertCountEqual(
            cast, [("l4_diff_only", None)] * 3 + [("l6_ensemble", "security"), ("l6_ensemble", "pattern")] * 2
        )

    def test_b2_a_lone_surrogate_in_a_case_does_not_break_the_plan_hash(self):
        """B2: a single surrogate in the case does not stop the building of the plan (it is meant to reach the pre-check
        of the adapter); for valid UTF-8 the hash stays the former one."""
        with (
            mock.patch.object(pipeline, "_applies", return_value=True),
            mock.patch.object(pipeline, "reviewer_input", side_effect=lambda case, arm, role: dict(case)),
        ):
            odd = pipeline._input_hash({"title": "a\ud800"}, "l4_diff_only")
            plain = pipeline._input_hash({"title": "aä"}, "l4_diff_only")
        self.assertEqual(len(odd), 64)
        text = json.dumps({"general": {"title": "aä"}}, sort_keys=True, ensure_ascii=False)
        self.assertEqual(plain, hashlib.sha256(text.encode("utf-8")).hexdigest())

    def old_experiment(self, name="old", answers=None):
        """A project whose experiment is turned into a plan from before M2d: no ``material_transport``, the recipes
        by the formula of ``9d20dab``. By default demo-01 failed (product error) and demo-02 has an answer parser 1.0
        could not read (``unparsable answer``)."""
        root, refs = self.project(name, ["house_diff_only"])
        if answers is None:
            answers = {
                "Add clamp_percent": (ERROR, None),
                "Add call_with_retry": (PLAIN, "MUSS | - | boundary | loop is one short\n"),
            }
        stand = Stand(answers=answers)
        with (
            mock.patch.dict(pipeline.PARSERS, {"house": parse_house_findings_v10}),
            mock.patch.object(pipeline, "PARSER_VERSION", "1.0"),
        ):
            pipeline.run_all(
                root,
                references=refs,
                experiment="exp",
                reviewer=ModelQuorumReviewer(self.settings(), runner=stand, session_finder=lambda sid: self.session),
            )
        exp = root / "out" / "exp"
        normalized = cfg.normalize_reviewer(self.settings())

        def age(plan):
            plan.pop("material_transport")
            plan["recipes"] = {
                key: pre_m2d_recipe(normalized, plan["cli_version"], pipeline.INSTRUCTIONS[key])
                for key in plan["recipes"]
            }

        edit_json(exp / "plan.json", age)

        def age_records(run):  # the start records of a pre-M2d answer have none of the three M2d fields
            for call in run["calls"]:
                record = call["review_result"]["start_record"]
                for key in ("mq_build", "material_transport", "preflight_error"):
                    record.pop(key)
                if record.get("recipe_version"):  # and the recipe of the old formula (the plan is bound to the records)
                    record["recipe_version"] = pre_m2d_recipe(
                        normalized, record["cli_version"], pipeline.INSTRUCTIONS[call["reviewer_input"]["arm"]]
                    )

        for path in sorted((exp / "runs").iterdir()):
            edit_json(path, age_records)
        self.age_ledger(root, exp, normalized)
        return root, refs, exp

    @staticmethod
    def age_ledger(root, exp, normalized):
        """Book the rows again with the recipe of the old formula: an old archive agrees with itself."""
        book, cli_version = Path(cfg.load_settings(root)["ledger_path"]), read_json(exp / "plan.json")["cli_version"]
        rows, hashes = ledger.read_records(book), {}
        book.unlink()
        for row in rows:
            if row["record_type"] == "run" and row["recipe_version"]:
                row["recipe_version"] = pre_m2d_recipe(normalized, cli_version, pipeline.INSTRUCTIONS[row["variant"]])
            body = {key: value for key, value in row.items() if key not in ("prev_hash", "line_hash")}
            hashes[row["line_hash"]] = ledger.append(book, body)
        (exp / "ledger-lines.json").write_text(
            json.dumps([hashes[line] for line in read_json(exp / "ledger-lines.json")]), encoding="utf-8"
        )

    def assert_retry_refused(self, root, refs, exp):
        """The retry ends with the text of the work order, without a runner call and without a changed file."""
        before = hash_tree(exp)
        stand = Stand()
        with (
            mock.patch("modelledger.reviewer_modelquorum.run_process", stand),
            mock.patch("modelledger.reviewer_modelquorum.find_rollout", lambda sid: self.session),
            self.assertRaises(ValueError) as caught,
        ):
            pipeline.retry_failed(root, "exp", references=refs)
        self.assertEqual(str(caught.exception), OLD_PLAN)
        self.assertEqual(stand.log, [])
        self.assertEqual(hash_tree(exp), before)

    def test_b4_a_plan_from_before_m2d_is_not_retried_but_can_be_reparsed(self):
        """B4: fixture from before package M2d with one applicable ``failed`` job and an old answer with ``unparsable
        answer``: ``retry_failed`` stops with the fixed text for old plans, zero runner calls, ``plan.json`` and result
        files byte-identical; ``recheck --reparse`` creates the ``.p11.json`` without a model call."""
        root, refs, exp = self.old_experiment()
        self.assertEqual(read_json(exp / "runs" / "demo-01__house_diff_only__r1.json")["run_status"], "failed")
        self.assertNotIn("material_transport", read_json(exp / "plan.json"))
        self.assert_retry_refused(root, refs, exp)
        plan_bytes = (exp / "plan.json").read_bytes()
        stand = Stand()
        with mock.patch("modelledger.reviewer_modelquorum.run_process", stand):
            self.assertEqual(recheck.reparse_experiment(root, "exp")["reparsed"], 1)
        self.assertEqual(stand.log, [])
        self.assertTrue((exp / "runs" / "demo-02__house_diff_only__r1.p11.json").is_file())
        self.assertEqual((exp / "plan.json").read_bytes(), plan_bytes)

    def test_b4_an_old_plan_without_a_run_to_retry_is_refused_alike(self):
        """B4: the same message without a call and without a change of a file for a copy of the old plan without a run
        to retry."""
        root, refs, exp = self.old_experiment("done", answers={})
        plan = read_json(exp / "plan.json")
        results = load_results(exp, plan)
        self.assertFalse(
            [job for job in plan["jobs"] if job["applicable"] and results[job["run_id"]]["status"] == "failed"]
        )
        self.assert_retry_refused(root, refs, exp)

    def test_b4_an_old_plan_with_retries_json_is_refused_with_the_m2d_text(self):
        """B4: the same message (not that of ``retries.json``) for a copy of the old plan with an existing
        ``retries.json``."""
        root, refs, exp = self.old_experiment()
        (exp / "retries.json").write_text('{"retried_at": "2026-12-01T00:00:00+00:00", "runs": []}\n', encoding="utf-8")
        self.assert_retry_refused(root, refs, exp)

    def test_b4_the_old_plan_check_comes_before_the_results_are_loaded(self):
        """B4: the same message for a copy of the old plan in which the only run file of the applicable ``failed`` job
        has the content ``[]``; loading the results fails there because an object is required."""
        root, refs, exp = self.old_experiment()
        run_file = exp / "runs" / "demo-01__house_diff_only__r1.json"
        self.assertFalse((exp / "runs" / "demo-01__house_diff_only__r1.t2.json").exists())
        run_file.write_text("[]", encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            load_results(exp, read_json(exp / "plan.json"))
        self.assertIn("not a run file", str(caught.exception))
        self.assert_retry_refused(root, refs, exp)


class IsolationTests(Base):
    """B5: the working folder stays empty."""

    def test_b5_an_input_md_of_the_guest_is_a_foreign_file(self):
        """B5: if the runner creates ``root/input.md``, the result is ``invalid`` with ``isolation:foreign file in the
        working folder``."""
        result = self.review(Stand(touch="input.md"))
        self.assertEqual(
            (result["run_status"], result["abort_reason"]), ("invalid", "isolation:foreign file in the working folder")
        )
        self.assertEqual(self.written()["cwd_after"], ["input.md"])

    def test_b5_an_empty_root_with_a_tool_event_is_no_violation(self):
        """B5: with an empty ``root`` and a tool event in the session file there is no violation."""
        self.session = session_file(
            self.root / "sess-tools",
            [
                {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "input": "ls"}},
                {
                    "type": "response_item",
                    "payload": {"type": "custom_tool_call_output", "output": [{"type": "output_text", "text": "x"}]},
                },
            ],
        )
        result = self.review(Stand())
        self.assertEqual(result["run_status"], "completed")
        self.assertEqual((self.written()["tool_calls"], self.written()["cwd_after"]), (1, []))


class Shaped:
    """A ModelQuorum reviewer whose result for a case with a given title gets another status and reason (the way a
    run of the command line ends ``failed``, ``aborted`` or ``invalid``); everything else is the inner reviewer."""

    def __init__(self, inner, shapes):
        self.inner, self.shapes = inner, shapes

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def review(self, reviewer_input, *args, **kwargs):
        result = self.inner.review(reviewer_input, *args, **kwargs)
        for title, (status, reason) in self.shapes.items():
            if reviewer_input.get("title") == title:
                result = result | {"run_status": status, "abort_reason": reason}
        return result


class LoudRunTests(ProjectBase):
    """B6: ``run`` and ``run --retry-failed`` name failed, aborted and invalid runs and end with exit 6."""

    ONE, TWO = "demo-01__house_context__r1", "demo-02__house_context__r1"

    def cli(self, root, refs, shapes, *args, stand=None):
        """``modelledger run`` with the reviewer of the settings over the stand-in; returns exit, stdout, stderr."""
        stand = stand or Stand()

        def make(settings):
            return Shaped(ModelQuorumReviewer(settings, runner=stand, session_finder=lambda sid: self.session), shapes)

        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch("modelledger.pipeline.make_reviewer", make),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = cli.main(["run", "--project", str(root), "--references", str(refs), *args])
        return code, out.getvalue(), err.getvalue()

    def stored(self, root, name):
        run = read_json(root / "out" / "exp" / "runs" / name)
        return run["run_status"], run["abort_reason"]

    def first_run(self, name, shapes):
        root, refs = self.project(name, ["house_context"])  # demo-03 has no task: not applicable for this arm
        return (root, refs, *self.cli(root, refs, shapes, "--experiment", "exp"))

    def test_b6_run_names_each_unfinished_status_and_exits_6(self):
        """B6: ``run`` with one run each ``failed``, ``aborted`` or ``invalid``: stdout counts only it (the job that is
        not applicable never counts), stderr is exactly ``<run_id>: <status> (<stored reason>)``, exit 6."""
        for status in ("failed", "aborted", "invalid"):
            with self.subTest(status=status):
                root, refs, code, out, err = self.first_run(status, {"Add clamp_percent": (status, f"stand {status}")})
                plan = read_json(root / "out" / "exp" / "plan.json")
                self.assertEqual([job["applicable"] for job in plan["jobs"]], [True, True, False])
                self.assertEqual(self.stored(root, f"{self.ONE}.json"), (status, f"stand {status}"))
                self.assertEqual(code, 6)
                self.assertIn("3 runs written, 1 not applicable, 1 failed, aborted or invalid", out.splitlines())
                self.assertEqual(err, f"{self.ONE}: {status} (stand {status})\n")

    def test_b6_a_reason_with_line_breaks_stays_one_stderr_line(self):
        """B6: a stored reason with a line break gives exactly one stderr line per run."""
        err = io.StringIO()
        with (
            mock.patch.object(
                pipeline, "unfinished_runs", return_value=[("r1", "failed", "a\nb\rc d\x85e"), ("r2", "aborted", None)]
            ),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(cli._unfinished("p", "exp"), 2)
        self.assertEqual(err.getvalue().splitlines(), ["r1: failed (a\\nb\\rc\\u2028d\\x85e)", "r2: aborted (None)"])

    def test_b2_b6_lone_surrogates_in_cases_and_limits_end_as_failed_runs_with_exit_6(self):
        """B2/B3/B6, whole run: a single surrogate in the material of demo-01 (diff), in the title of demo-02 and in the
        reported ``limits``: ``probes.json`` is written and carries ``limits`` as reported, both applicable runs are
        stored as ``failed`` with the reason of the pre-check, stderr names exactly them, exit 6; without an ``ask``
        call for the two cases."""
        root, refs = self.project("odd", ["house_context"])
        cases = root / "cases"
        edit_json(cases / "demo-01" / "case.json", lambda d: d.update(diff=d["diff"] + "\ud800"))
        edit_json(cases / "demo-02" / "case.json", lambda d: d.update(title=d["title"] + "\ud800"))
        stand = Stand(builds=[BUILD | {"limits": LIMITS | {"label": "\ud800"}}])
        code, out, err = self.cli(root, refs, {}, "--experiment", "exp", stand=stand)
        exp = root / "out" / "exp"
        self.assertEqual(code, 6, err)
        reason = "material: a lone surrogate cannot be encoded as UTF-8"
        self.assertEqual(
            read_json(exp / "probes.json")["isolation"]["start_record"]["mq_build"]["limits"]["label"], "\ud800"
        )
        self.assertEqual([self.stored(root, f"{run}.json") for run in (self.ONE, self.TWO)], [("failed", reason)] * 2)
        self.assertEqual(err, f"{self.ONE}: failed ({reason})\n{self.TWO}: failed ({reason})\n")
        self.assertEqual(code, 6)
        self.assertIn("3 runs written, 1 not applicable, 2 failed, aborted or invalid", out.splitlines())
        self.assertFalse(
            any(
                "Add clamp_percent" in e["request"]["question"] or "Add call_with_retry" in e["request"]["question"]
                for e in stand.asks()
            )
        )

    def test_b2_a_lone_surrogate_in_a_ledger_field_of_a_case_stays_a_ledger_error(self):
        """B2, limit: if the surrogate stands in a field that the case row of the ledger carries (``task``), the
        contract of the ledger applies (no text in the ledger that cannot be encoded): error line with the field name,
        exit 1, only the two probes asked, no run file."""
        root, refs = self.project("task", ["house_context"])
        edit_json(root / "cases" / "demo-01" / "case.json", lambda d: d.update(task=d["task"] + "\ud800"))
        stand = Stand()
        code, _, err = self.cli(root, refs, {}, "--experiment", "exp", stand=stand)
        self.assertEqual(code, 1)
        self.assertIn("record.task: text that UTF-8 cannot encode (a lone surrogate)", err)
        self.assertEqual(
            [Path(e["argv"][e["argv"].index("--root") + 1]).parent.name for e in stand.asks()], ["isolation", "bait"]
        )
        self.assertFalse((root / "out" / "exp" / "runs").exists())

    def test_b6_run_with_all_applicable_runs_completed_exits_0(self):
        """B6: all applicable runs ``completed``: number 0, empty stderr, exit 0, although the job that is not
        applicable is stored as ``invalid``."""
        root, refs, code, out, err = self.first_run("clean", {})
        self.assertEqual(self.stored(root, "demo-03__house_context__r1.json")[0], "invalid")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("3 runs written, 1 not applicable, 0 failed, aborted or invalid", out.splitlines())

    def test_b6_retry_names_each_unfinished_status_of_the_retried_run_and_exits_6(self):
        """B6: ``run --retry-failed``, the retried run ends ``failed`` (it fails again), ``aborted`` or ``invalid``:
        exactly its line with the reason of the second attempt, exit 6."""
        for status in ("failed", "aborted", "invalid"):
            with self.subTest(status=status):
                root, refs, code, _, _ = self.first_run(f"retry-{status}", {"Add clamp_percent": ("failed", "first")})
                self.assertEqual(code, 6)
                code, out, err = self.cli(
                    root, refs, {"Add clamp_percent": (status, f"again {status}")}, "--retry-failed", "exp"
                )
                self.assertEqual(self.stored(root, f"{self.ONE}.t2.json"), (status, f"again {status}"))
                self.assertEqual(code, 6)
                self.assertIn("1 runs retried, 0 completed, 1 failed, aborted or invalid", out.splitlines())
                self.assertEqual(err, f"{self.ONE}: {status} (again {status})\n")

    def test_b6_a_successful_retry_beside_an_earlier_invalid_run_exits_0(self):
        """B6: a successful retry beside an earlier ``invalid`` run that was not retried: number 0, empty stderr, exit
        0."""
        root, refs, code, _, err = self.first_run(
            "mixed", {"Add clamp_percent": ("failed", "first"), "Add call_with_retry": ("invalid", "bad answer")}
        )
        self.assertEqual(code, 6)
        self.assertEqual(err, f"{self.ONE}: failed (first)\n{self.TWO}: invalid (bad answer)\n")
        code, out, err = self.cli(root, refs, {}, "--retry-failed", "exp")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("1 runs retried, 1 completed, 0 failed, aborted or invalid", out.splitlines())
        self.assertEqual(self.stored(root, f"{self.TWO}.json"), ("invalid", "bad answer"))


if __name__ == "__main__":
    unittest.main()
