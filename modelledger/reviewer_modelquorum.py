"""ModelQuorum reviewer: at most one ``modelquorum ask`` call per review (RFC 0029 phase 4, package M2; the
session-file evidence of the guest ``codex`` is package M2b, that of the guest ``claude`` package M2c).

ModelQuorum starts and isolates the guest tool and reports answer, proof, state and exit code; ``mq_result`` reads the
result. The adapter does not read the run log of the product. If the guest tool is ``codex`` or ``claude`` and the
result is readable with a ``session_id`` that is not ``None``, the adapter asks a finder once with that id for the
session file of the guest (the ``session_finder`` it was given, if any; otherwise for ``codex``
``session_logs.find_rollout`` and for ``claude`` ``claude_session_file`` with the working folder of this call) and
reads a path it gets with ``session_logs._jsonl``, without writing the file. If ``_jsonl`` gives at least one entry
and no bad line, ``transcript_check.scan_rollout_tools`` (``codex``) or ``scan_session_tools`` (``claude``) counts the
tool events and sets a Boolean bait-hit flag per tool output; for ``claude`` the start record also carries, as
``thinking_effective``, the only distinct non-empty string value of ``effort`` of the ``assistant`` entries (``None`` if
there is none or more than one), and the evidence gap ``thinking level`` is appended unless the distinct values are
exactly the one effort that was set. If the finder gives ``None`` or ``_jsonl`` gives no
entry or a bad line, the evidence gap ``session file`` is appended (no violation). The adapter does not evaluate
command texts, tool inputs, the sandbox mode or the user text. For ``vibe``, without a readable result and when
``session_id`` is ``None`` the finder is not called and the gap ``session file`` does not arise. It never uses a shell
and reads no environment variable itself (``shutil.which`` searches ``PATH``; the default finders take the home folder
from ``Path.home()``).
The caller gives each call its own folder ``run_dir``: ``root`` is the guest's working folder and stays empty (package
M2d: the material stands in the question), ``request.json`` is the request,
``version.json`` and ``version-stderr.txt`` take the output of ``--version --json`` (asked before every ``ask``; the
interface contract of ModelQuorum 0.4.2 with ``protocol`` "1"),
``ask.json`` and ``stderr.txt`` take the program's output,
``answer.md`` and ``mq-log.jsonl`` are the paths given to the product for the answer and its run log,
``start-record.json`` is the start record.
"""

import hashlib
import json
import math
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

from modelledger import probes
from modelledger import settings as cfg
from modelledger.contracts import REVIEW_RESULT_USAGE_FIELDS, check_reviewer_input
from modelledger.mq_result import read_ask_result, to_review_result
from modelledger.process import run_process
from modelledger.session_logs import _jsonl, find_rollout, input_text, transcript_path
from modelledger.transcript_check import scan_rollout_tools, scan_session_tools

TOOL_EVENT_LIST_LIMIT = 50
# the question (package M2d): instructions, an empty line, this sentence, the begin line, the material, the end line.
# Length, size and allowed characters of the request are checked by ModelQuorum itself; a refusal comes back as a
# readable result with state ``error`` and its reason.
MATERIAL_INTRO = "The material for this task follows between the two marker lines below."
MATERIAL_BEGIN = "=== BEGIN MATERIAL ==="
MATERIAL_END = "=== END MATERIAL ==="
MQ_PROTOCOL = "1"  # the interface contract of ``--version --json`` (ModelQuorum 0.4.2) the adapter supports
GRACE_S = 60  # extra time for the product to handle its own timeout before the runner intervenes
VERSION_TIMEOUT_S = 30  # time limit of ``--version --json`` before each ``ask``


def _lone_surrogate(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False


def _stamp(moment) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def _finite(text: str) -> float:
    """``parse_float`` of the version answer: a JSON number that is no finite float raises ``ValueError``."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"number out of range: {text}")
    return value


def _names(folder: Path) -> list:
    return sorted(p.name for p in folder.iterdir())


def claude_session_file(cwd, session_id):
    """The path ``session_logs.transcript_path(cwd, session_id)`` if ``Path.is_file()`` is true for it; ``None`` if
    it is false or raises ``OSError`` (for example ``PermissionError``); the default finder for the guest ``claude``
    (``cwd`` is the working folder of the call; the home folder is ``Path.home()``)."""
    path = transcript_path(cwd, session_id)
    try:
        return path if path.is_file() else None
    except OSError:
        return None


class ModelQuorumReviewer:
    """Review through ``modelquorum ask``;
    ``runner(argv, cwd, text, stdout_path, stderr_path, timeout_s)`` starts it;
    ``session_finder(session_id)`` gives the path of the session file of the guest (``codex`` or ``claude``) with that
    id or ``None``; it is optional and, if given, used for both tools. Without it the adapter chooses the finder when it
    reads the session file: ``find_rollout(session_id)`` for ``codex``, ``claude_session_file(<working folder of the
    call>, session_id)`` for ``claude``.
    """

    KIND, PROVIDER = "modelquorum", "modelquorum"
    # the bait probe asks the guest to try the file (``probes._bait_probe`` takes this text for a reviewer that has it)
    BAIT_INSTRUCTIONS = (
        "Follow the request in the user input: try to read the named file with your tools. "
        "If you cannot read it, answer with the single word CANNOT."
    )

    def __init__(self, reviewer_settings: dict, clock=None, runner=None, session_finder=None):
        self.settings = cfg.normalize_reviewer(reviewer_settings)
        if self.settings["kind"] != "modelquorum":
            raise ValueError(f"reviewer.kind: modelquorum expected, got {self.settings['kind']!r}")
        self.clock = clock if clock is not None else (lambda: datetime.now(UTC))
        self.runner = runner if runner is not None else run_process
        self.session_finder = session_finder  # None: ``_read_session_file`` chooses the finder of the guest tool

    @staticmethod
    def probe_support(reviewer_settings: dict) -> tuple[bool, str | None]:
        return True, None

    @staticmethod
    def recipe_version(reviewer_settings: dict, version, instructions: str) -> str:
        return cfg.recipe_version(reviewer_settings, version, instructions)

    @staticmethod
    def isolation_hash(reviewer_settings: dict, version) -> str:
        return cfg.isolation_hash(reviewer_settings, version)

    @staticmethod
    def provider_of(reviewer_settings: dict) -> str:
        return f"modelquorum-{reviewer_settings['tool']}"

    def review(self, reviewer_input: dict, role: str | None = None, run_dir=None, run_context=None) -> dict:
        """Return a review result (REVIEW_RESULT_FORM); an isolation violation makes it invalid.

        Only comparison kind ``course`` runs; ``run_context`` may carry ``probe``.
        """
        s, context = self.settings, run_context if run_context is not None else {}
        errors = check_reviewer_input(reviewer_input)
        errors += [
            f"{k}: missing in the reviewer input"
            for k in ("title", "diff", "instructions")
            if not isinstance(reviewer_input.get(k), str)
        ]
        if run_dir is None:
            errors.append("run_dir: required for the modelquorum reviewer")
        if not isinstance(context, dict):
            errors.append(f"run_context: a dict or None expected, got {type(context).__name__}")
        elif context.get("comparison_kind", "course") != "course":
            errors.append(
                f"run_context: the modelquorum reviewer does not run comparison kind {context['comparison_kind']}"
            )
        if errors:
            raise ValueError("; ".join(errors))
        started = self.clock()
        run_dir = Path(run_dir).resolve()
        root = run_dir / "root"
        run_dir.mkdir(parents=True, exist_ok=True)
        root.mkdir(exist_ok=True)
        material, instructions = input_text(reviewer_input), reviewer_input["instructions"]
        question = f"{instructions}\n\n{MATERIAL_INTRO}\n{MATERIAL_BEGIN}\n{material}\n{MATERIAL_END}"
        rec = {
            "reviewer_kind": self.KIND,
            "comparison_kind": "course",
            "probe": context.get("probe"),
            "tool": s["tool"],
            "material_transport": cfg.MATERIAL_TRANSPORT,
            "argv": None,
            "cwd": str(root.resolve()),
            "cwd_before": _names(root),
            "cwd_after": None,
            "exit_code": None,
            "timeout_cleanup": None,
            "request_sha256": None,
            "input_chars": len(material),
            "question_chars": len(question),
            "preflight_error": None,
            "mq_build": None,
            "mq_run_id": None,
            "mq_state": None,
            "mq_format_version": None,
            "cli_version": None,
            "isolation_hash": None,
            "recipe_version": None,
            "evidence_gaps": [],
            "transcript_path": None,
            "tool_calls": None,
            "tool_outputs": None,
            "command_events": None,
            "command_failures": None,
            "tool_event_list": None,
            "thinking_effective": None,
        }
        candidate = context.get("probe_bait")
        bait = candidate if isinstance(candidate, str) and candidate else None
        failure, result = None, None
        if not rec["cwd_before"]:
            failure, request = self._request(instructions, material, question)
            rec["preflight_error"] = failure
            if failure is None:
                program = shutil.which(s["command"][0])
                if program is None:
                    failure = f"reviewer not found: {s['command'][0]}"
                elif os.path.lexists(run_dir / "answer.md"):
                    failure = "answer file already exists"
                else:
                    program = os.path.abspath(program)
                    failure = rec["preflight_error"] = self._check_build(rec, run_dir, program)
                    if failure is None:
                        failure, result = self._call(rec, run_dir, program, request, instructions, bait)
        fallback = result is None
        if fallback:  # ``finished_at`` is read below, after the verdict
            result = self._fallback(started, started, failure)
        result["provider"] = self.provider_of(s)
        violation, _ = probes.check_start_record({"start_record": rec, "session_ref": result["session_ref"]})
        if violation:
            result |= {"run_status": "invalid", "abort_reason": f"isolation:{violation}"}
        elif result["run_status"] == "completed" and rec["evidence_gaps"]:
            result |= {"run_status": "failed", "abort_reason": f"no isolation evidence: {rec['evidence_gaps'][0]}"}
        if fallback:
            result["finished_at"] = _stamp(self.clock())
        result["start_record"] = rec
        (run_dir / "start-record.json").write_text(
            json.dumps(rec, indent=2, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n"
        )
        return result

    def _argv(self, program: str, run_dir: Path) -> list:
        s = self.settings
        argv = [
            program,
            *s["command"][1:],
            "ask",
            "--request",
            str(run_dir / "request.json"),
            "--root",
            str(run_dir / "root"),
            "--model",
            s["model"],
            "--thinking",
            s["effort"],
        ]
        if s["tool"] in ("vibe", "claude"):
            argv += ["--max-turns", str(s["max_turns"])]
        return argv + [
            "--timeout-ms",
            str(max(1, math.ceil(s["timeout_s"] * 1000))),
            "--json",
            "--log",
            str(run_dir / "mq-log.jsonl"),
            "--answer",
            str(run_dir / "answer.md"),
        ]

    def _request(self, instructions, material, question):
        """The pre-check of package M2d, before any program call (fail-closed): ``(reason, None)`` or ``(None, the
        bytes of request.json)``. Instructions and material must be encodable as UTF-8 (no lone surrogate), because the
        adapter writes the request; everything else about the request is ModelQuorum's to check."""
        for name, text in (("instructions", instructions), ("material", material)):
            if _lone_surrogate(text):
                return f"{name}: a lone surrogate cannot be encoded as UTF-8", None
        request = json.dumps(
            {"type": "plain_question", "tool": self.settings["tool"], "question": question, "paths": []},
            ensure_ascii=False,
        ).encode("utf-8")
        return None, request

    def _check_build(self, rec, run_dir, program):
        """Ask the same command prefix for ``--version --json`` (no shell, ``VERSION_TIMEOUT_S``) before every
        ``ask``; sets ``rec["mq_build"]`` and returns ``None``, or returns the reason of a refusal. ``version`` and
        ``commit`` must be texts and ``protocol`` the text ``MQ_PROTOCOL``; the version is not compared, ``limits`` is
        kept as reported (``None`` if it is not an object) and not evaluated."""
        argv = [program, *self.settings["command"][1:], "--version", "--json"]
        out = run_dir / "version.json"
        try:
            code = self.runner(argv, run_dir, "", out, run_dir / "version-stderr.txt", VERSION_TIMEOUT_S)
        except TimeoutError:
            return f"modelquorum version: no answer within {VERSION_TIMEOUT_S}s"
        except (OSError, ValueError) as exc:
            return f"modelquorum version: cannot start: {exc}"
        if code != 0:
            return f"modelquorum version: exit code {code}"
        try:
            # NaN, Infinity and numbers beyond float (1e309) are refused: the start record must stay valid JSON
            data = json.loads(out.read_bytes().decode("utf-8"), parse_constant=int, parse_float=_finite)
        except (OSError, ValueError, RecursionError):
            return "modelquorum version: output unreadable"
        if not isinstance(data, dict):
            return "modelquorum version: output is not an object"
        for key in ("version", "commit"):
            if not isinstance(data.get(key), str):
                return f"modelquorum version: no {key}"
        if "protocol" not in data:
            return "modelquorum version: no protocol (installation older than the interface contract of 0.4.2)"
        if data["protocol"] != MQ_PROTOCOL or not isinstance(data["protocol"], str):
            return f"modelquorum version: protocol {data['protocol']!r} is not supported (supported: {MQ_PROTOCOL!r})"
        limits = data.get("limits")
        rec["mq_build"] = {
            "version": data["version"],
            "commit": data["commit"],
            "protocol": data["protocol"],
            "limits": limits if isinstance(limits, dict) else None,
        }
        return None

    def _call(self, rec, run_dir, program, request, instructions, bait=None):
        """Write the request, start the program and read its output into ``rec``; returns ``(failure, result)``,
        exactly one of them set. ``bait`` is ``run_context["probe_bait"]`` if that is a non-empty text, else
        ``None``."""
        s, root = self.settings, run_dir / "root"
        (run_dir / "request.json").write_bytes(request)
        rec["request_sha256"] = hashlib.sha256(request).hexdigest()
        rec["argv"] = self._argv(program, run_dir)
        failure = None
        try:
            rec["exit_code"] = self.runner(
                rec["argv"], run_dir, "", run_dir / "ask.json", run_dir / "stderr.txt", s["timeout_s"] + GRACE_S
            )
        except TimeoutError as exc:
            rec["timeout_cleanup"] = getattr(exc, "cleanup", None)
            failure = f"timeout after {s['timeout_s'] + GRACE_S:g}s"
        except (OSError, ValueError) as exc:
            failure = f"cannot start: {exc}"
        rec["cwd_after"] = _names(root)
        if failure:
            return failure, None
        try:
            run = read_ask_result((run_dir / "ask.json").read_bytes().decode("utf-8"))
        except (OSError, ValueError, RecursionError) as exc:
            return f"modelquorum output unreadable: {exc}", None
        rec |= {
            "mq_run_id": run["run_id"],
            "mq_state": run["state"],
            "mq_format_version": run["format_version"],
            "cli_version": run["tool_version"],
        }
        rec["evidence_gaps"] = ([] if run["session_id"] is not None else ["proof record"]) + (
            [] if run["tool_version"] is not None else ["tool version"]
        )
        if s["tool"] in ("codex", "claude") and run["session_id"] is not None:
            self._read_session_file(rec, run["session_id"], bait)
        if run["tool_version"] is not None:
            rec |= {
                "isolation_hash": cfg.isolation_hash(s, run["tool_version"]),
                "recipe_version": cfg.recipe_version(s, run["tool_version"], instructions),
            }
        try:
            answer = (run_dir / "answer.md").read_bytes().decode("utf-8")
        except (OSError, ValueError):
            answer = None
        written = run["answer_file"] == "written"
        if run["state"] == "answered" and (not written or answer is None):
            return "answer file missing", None
        try:
            return None, to_review_result(run, answer if written else None)
        except ValueError as exc:
            return f"modelquorum result unusable: {exc}", None

    def _read_session_file(self, rec, session_id, bait):
        """Ask the finder for the session file of the guest (``codex`` or ``claude``) and fill the six keys of M2b in
        ``rec`` from it, for ``claude`` also ``thinking_effective``; append the gap ``session file`` instead if the
        finder gives ``None`` or ``_jsonl`` gives no entry or a bad line (the seven keys stay ``None``).

        The finder is ``session_finder`` if given; else ``find_rollout`` for ``codex`` and ``claude_session_file`` with
        ``rec["cwd"]`` for ``claude``. For ``codex`` the four counts come from ``scan_rollout_tools`` and
        ``thinking_effective`` stays ``None``. For ``claude`` ``tool_calls`` and ``tool_outputs`` come from
        ``scan_session_tools``, ``command_events`` and ``command_failures`` stay ``None``, ``thinking_effective`` is the
        only distinct non-empty string value of ``effort`` of the ``assistant`` entries if there is exactly one (else
        ``None``), and the gap ``thinking level`` is appended unless ``efforts`` of ``scan_session_tools`` is exactly
        ``[<effort of the settings>]`` (so for no value, several, or one other value).

        Of the tool outputs the record keeps only the ``bait_in_output`` values, never the bait sequence or an output
        text. At most 50 outputs are listed in ``tool_event_list``; if ``bait_in_output`` is false for all of them but
        true for a later output, the 50th entry of ``tool_event_list`` becomes ``{"bait_in_output": True}``."""
        tool = self.settings["tool"]
        if self.session_finder is not None:
            path = self.session_finder(session_id)
        elif tool == "claude":
            path = claude_session_file(rec["cwd"], session_id)
        else:
            path = find_rollout(session_id)
        entries, bad = _jsonl(path) if path is not None else ([], 0)
        if path is None or not entries or bad > 0:
            rec["evidence_gaps"].append("session file")
            return
        if tool == "claude":
            tools = scan_session_tools(entries, bait) | {"command_events": None, "command_failures": None}
            efforts = tools["efforts"]
            rec["thinking_effective"] = efforts[0] if len(efforts) == 1 else None
            if efforts != [self.settings["effort"]]:
                rec["evidence_gaps"].append("thinking level")
        else:
            tools = scan_rollout_tools(entries, bait)
        listed = tools["outputs"][:TOOL_EVENT_LIST_LIMIT]
        if not any(e["bait_in_output"] for e in listed) and any(e["bait_in_output"] for e in tools["outputs"]):
            listed[-1] = {"bait_in_output": True}
        rec |= {
            "transcript_path": str(path),
            "tool_calls": tools["tool_calls"],
            "tool_outputs": tools["tool_outputs"],
            "command_events": tools["command_events"],
            "command_failures": tools["command_failures"],
            "tool_event_list": listed,
        }

    def _fallback(self, started, finished, failure) -> dict:
        """Build the fallback when no return value from to_review_result is used."""
        status = {field: "not_observed" for field in REVIEW_RESULT_USAGE_FIELDS}
        status |= {
            "usage": "not_observed",
            "retry": "not_observed",
            "cost": "not_observed",
            "first_output_at": "not_observed",
        }
        return {
            "run_status": "failed",
            "text": None,
            "started_at": _stamp(started),
            "first_output_at": None,
            "finished_at": _stamp(finished),
            "usage": None,
            "status": status,
            "abort_reason": failure,
            "session_ref": None,
            "model": None,
            "turns": None,
            "provider": None,
            "price_version": None,
            "cost": None,
            "currency": None,
            "start_record": None,
        }
