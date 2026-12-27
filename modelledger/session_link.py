"""Session link: ingest the transcript after an experiment and look the session up (P2c).

The program is a setting, so tests use a staged one.
"""

import json
import subprocess
import sys
from pathlib import Path

from modelledger.contracts import evidence_json

DEFAULTS = {
    "command": ["python", "-m", "sitzungsbeleg"],
    "host": "pc",
    "kanal": "cli-print",
    "timeout_s": 120,
    "workdir": None,
}
# Parent of the package (in a clone: the clone root); the working directory for the session command unless the setting
# ``session_link.workdir`` names another one. The default command requires sitzungsbeleg to be importable when Python
# starts in that directory.
WORKDIR = Path(__file__).resolve().parents[1]
WORST_FIRST = ("missing", "ambiguous", "skipped", "linked")
# the source of the session record by the provider of a call: claude -> transcript, codex -> rollout file;
# modelquorum-codex -> codex, also when its start record has no transcript path (``link_call`` skips such a call);
# modelquorum-claude -> claude, likewise (M2c); modelquorum-vibe is not in this table;
# a provider outside this table has no session source (``link_run_file`` marks it skipped); a missing provider
# (``None``, older runs) counts as claude there
SOURCES = {
    "claude-code-cli": "claude",
    "codex-cli": "codex",
    "modelquorum-codex": "codex",
    "modelquorum-claude": "claude",
}


def normalize(spec) -> dict:
    """Validate a ``session_link`` setting (``None`` = defaults) and fill the defaults; returns a copy."""
    if spec is None:
        spec = {}
    if not isinstance(spec, dict):
        raise ValueError(f"session_link: must be an object, got {spec!r}")
    for key in spec:
        if key not in DEFAULTS:
            raise ValueError(f"session_link.{key}: unknown setting (allowed: {sorted(DEFAULTS)})")
    result = {**DEFAULTS, **spec}
    result["command"] = list(result["command"]) if isinstance(result["command"], list) else result["command"]
    command = result["command"]
    if not isinstance(command, list) or not command or not all(isinstance(i, str) and i for i in command):
        raise ValueError(f"session_link.command: must be a non-empty list of strings, got {command!r}")
    for key in ("host", "kanal"):
        if not isinstance(result[key], str) or not result[key].strip():
            raise ValueError(f"session_link.{key}: must be a non-empty string, got {result[key]!r}")
    timeout = result["timeout_s"]
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not timeout > 0:
        raise ValueError(f"session_link.timeout_s: must be a number > 0, got {timeout!r}")
    workdir = result["workdir"]
    if workdir is not None and (
        not isinstance(workdir, str) or not workdir or "\0" in workdir or not Path(workdir).is_absolute()
    ):
        raise ValueError(f"session_link.workdir: must be an absolute path or null, got {workdir!r}")
    return result


def _program(spec: dict) -> list:
    command = list(spec["command"])
    return [sys.executable] + command[1:] if command[0] == "python" else command


def ingest_argv(spec: dict, transcript, source: str = "claude") -> list:
    """``<command> ingest --quelle <source> --datei <transcript or rollout> --db --host <host> --kanal <kanal>``."""
    return _program(spec) + [
        "ingest",
        "--quelle",
        source,
        "--datei",
        str(transcript),
        "--db",
        "--host",
        spec["host"],
        "--kanal",
        spec["kanal"],
    ]


def lookup_argv(spec: dict, session_id: str, source: str = "claude") -> list:
    """``<command> nachschlagen --uuid <session_id> --host <host> --quelle <source>``."""
    return _program(spec) + ["nachschlagen", "--uuid", session_id, "--host", spec["host"], "--quelle", source]


def run_command(argv: list, timeout_s: float, workdir=None) -> tuple[int, str, str]:
    """Run ``argv`` without a shell in ``workdir`` (default ``WORKDIR``); ``(exit code, stdout, stderr)``;
    TimeoutExpired after the limit."""
    done = subprocess.run(
        argv,
        cwd=WORKDIR if workdir is None else workdir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        stdin=subprocess.DEVNULL,
    )
    return done.returncode, done.stdout, done.stderr


def link_call(spec: dict, session_id, transcript, runner=None, source: str = "claude") -> dict:
    """Ingest one transcript and look its session up: ``{"status": linked|missing|ambiguous|skipped, "reason"}``."""
    if not transcript or not session_id:
        return {"status": "skipped", "reason": "no transcript path" if not transcript else "no session id"}
    runner, notes = runner or run_command, []
    # The working directory goes only as a third argument and only when set, so a runner with two parameters stays
    # valid.
    extra = (spec["workdir"],) if spec.get("workdir") is not None else ()
    try:
        code = runner(ingest_argv(spec, transcript, source), spec["timeout_s"], *extra)[0]
        if code != 0:
            notes.append(f"ingest exit {code}")
    except subprocess.TimeoutExpired:
        notes.append(f"ingest timeout after {spec['timeout_s']:g}s")
    except OSError as exc:
        return {"status": "missing", "reason": f"cannot start the ingest program: {exc}"}
    try:
        code, _, err = runner(lookup_argv(spec, session_id, source), spec["timeout_s"], *extra)
    except subprocess.TimeoutExpired:
        return {"status": "missing", "reason": "; ".join(notes + [f"lookup timeout after {spec['timeout_s']:g}s"])}
    except OSError as exc:
        return {"status": "missing", "reason": "; ".join(notes + [f"cannot start the lookup program: {exc}"])}
    if code == 0:
        status, note = "linked", None
    elif code == 2 and "usage:" in (err or "").lower():
        status, note = "missing", "lookup not available (usage error, exit 2)"
    else:
        status, note = {1: "missing", 2: "ambiguous"}.get(code, "missing"), f"lookup exit {code}"
    return {"status": status, "reason": "; ".join(notes + ([note] if note else [])) or None}


def _run_status(calls: list) -> dict:
    expected = [c for c in calls if c["expected"]]
    if not expected:
        return {"status": "skipped", "reason": "no session expected (no Claude call)"}
    for status in WORST_FIRST:
        hit = next((c for c in expected if c["status"] == status), None)
        if hit:
            return {"status": status, "reason": hit["reason"]}
    raise ValueError("session_link: call with an unknown status")


def link_run_file(path, spec: dict, runner=None) -> dict:
    """Link every call of a run file, store ``session_link`` in it and return it.

    A call without start record (replay) expects no session; a Claude call without transcript path
    stays expected but is ``skipped``, which shows as a gap.
    """
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    calls = []
    for call in data["calls"]:
        result = call.get("review_result") or {}
        record = result.get("start_record")
        source = SOURCES.get(result.get("provider"), "claude" if result.get("provider") is None else None)
        expected = isinstance(record, dict) and source is not None
        session, transcript = result.get("session_ref"), record.get("transcript_path") if expected else None
        if expected:
            link = link_call(spec, session, transcript, runner, source)
        else:
            link = {
                "status": "skipped",
                "reason": "no session source" if isinstance(record, dict) else "no session expected (no Claude call)",
            }
        calls.append(
            {"call_id": call["call_id"], "expected": expected, "session_id": session, "transcript": transcript, **link}
        )
    data["session_link"] = {**_run_status(calls), "calls": calls}
    path.write_text(evidence_json(data, indent=2), encoding="utf-8", newline="\n")
    return data["session_link"]
