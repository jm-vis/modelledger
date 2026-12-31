"""Reader for results of ModelQuorum, formats 4 to 7 (packages M1, M1b and M1c; ``CONTRACTS.md``, section 19).

Reads the result of ``modelquorum ask --json`` and one line of the run log and translates them into the forms of the
measuring system. ModelQuorum is an own, tested product of the house and the reader trusts it: it checks only that the
input is a JSON object of format number 4, 5, 6 or 7, that the keys it requires exist (``ASK_KEYS`` or ``LOG_KEYS``,
from format 5 also ``ASK_KEYS_FROM_5`` or ``LOG_KEYS_FROM_5``, from format 7 also ``origin``; in ``run`` the fourteen
keys, for ``ask`` also ``id``; in each of the fourteen run fields and, from format 5, in ``abort_reason`` the keys
``state`` and ``value``), that ``run``, each of those fourteen fields and, from format 5, ``abort_reason`` are dicts,
that ``proof`` and ``findings`` of ``ask`` are each ``null`` or a dict, that ``origin`` (format 7) is plausible
(``check_origin``), and, where the measuring system calculates with a value or puts it into its own form (times and
usage in ``to_review_result``), that the value is fit for that. It raises ``ValueError`` in no other case. Standard
library only; no process, no file, no environment.
"""

import json
import re
from datetime import datetime

SUPPORTED_FORMATS = (4, 5, 6, 7)

RUN_VALUE_KEYS = (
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
ASK_KEYS_FROM_5 = ("tool", "request_type", "abort_reason")
LOG_KEYS_FROM_5 = ("request_type", "session_id", "reason", "abort_reason")
ORIGIN_KEYS = ("state", "tool", "session_id", "source", "host", "host_label")
ORIGIN_STATES = ("observed", "given", "unknown")
ORIGIN_TOOLS = ("claude", "codex", "vibe")
FINDING_KEYS = ("id", "level", "file", "line_from", "line_to", "section", "text", "class", "finding_id")
OPEN_ITEM_KEYS = ("id", "file", "line_from", "line_to", "section", "text")

MQ_RUN_FORM = (
    "run_id",
    "format_version",
    "tool",
    "tool_version",
    "request_type",
    "state",
    "exit_code",
    "verdict",
    "reason",
    "abort_reason",
    "session_id",
    *RUN_VALUE_KEYS,
    "value_states",
    "findings",
    "open_items",
    "findings_status",
    "findings_notes",
    "answer_file",
    "rubric_id",
    "origin",
)
MQ_LOG_FORM = (
    "run_id",
    "format_version",
    "time",
    "tool",
    "tool_version",
    "model",
    "state",
    "request_type",
    "session_id",
    "reason",
    "abort_reason",
    *RUN_VALUE_KEYS,
    "value_states",
    "finding_counts",
    "answer_file",
    "rubric_id",
    "panel",
    "route",
    "origin",
)

_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")


def _fail(message: str):
    """Raise ValueError with the reader's error prefix."""
    raise ValueError(f"mq result: {message}")


def _load(text) -> dict:
    """Parse ``text`` with ``json.loads``; the root must be an object, else ``ValueError``."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError) as exc:
        _fail(f"not valid JSON ({exc})")
    if not isinstance(data, dict):
        _fail("the input is not a JSON object")
    return data


def _check_format(data: dict) -> None:
    """``format_version`` (formats 4 to 7) must be an ``int`` (no ``bool``) in ``SUPPORTED_FORMATS``."""
    if "format_version" not in data:
        _fail("format_version is missing")
    value = data["format_version"]
    if isinstance(value, bool) or not isinstance(value, int) or value not in SUPPORTED_FORMATS:
        _fail(f"format_version {value!r} is not read (expected 4 to 7)")


def check_origin(value) -> dict:
    """The ``origin`` of format 7, checked for plausibility only; returns a copy. It is an object with exactly the six
    keys of ``ORIGIN_KEYS``; ``state`` is ``observed``, ``given`` or ``unknown``; with ``unknown`` the fields ``tool``,
    ``session_id`` and ``source`` are ``null``, otherwise ``tool`` is ``claude``, ``codex`` or ``vibe`` and
    ``session_id`` and ``source`` are non-empty strings; ``host`` and ``host_label`` are ``null`` or strings. Anything
    else raises ``ValueError`` naming the field. How ModelQuorum derives the values is not checked."""
    if not isinstance(value, dict):
        _fail("origin is not an object")
    if set(value) != set(ORIGIN_KEYS):
        _fail(f"origin must have exactly the keys {list(ORIGIN_KEYS)}, got {sorted(value)}")
    state = value["state"]
    if not isinstance(state, str) or state not in ORIGIN_STATES:
        _fail(f"origin.state {state!r} is not one of {list(ORIGIN_STATES)}")
    if state == "unknown":
        for key in ("tool", "session_id", "source"):
            if value[key] is not None:
                _fail(f"origin.{key} must be null when origin.state is unknown, got {value[key]!r}")
    else:
        if not isinstance(value["tool"], str) or value["tool"] not in ORIGIN_TOOLS:
            _fail(f"origin.tool {value['tool']!r} is not one of {list(ORIGIN_TOOLS)}")
        for key in ("session_id", "source"):
            if not isinstance(value[key], str) or not value[key]:
                _fail(f"origin.{key} must be a non-empty string when origin.state is {state}, got {value[key]!r}")
    for key in ("host", "host_label"):
        if value[key] is not None and not isinstance(value[key], str):
            _fail(f"origin.{key} must be null or a string, got {value[key]!r}")
    return dict(value)


def _require(data: dict, keys, path: str = "") -> None:
    """Every key of ``keys`` must stand in ``data``; the error names the key."""
    for key in keys:
        if key not in data:
            _fail(f"{path}{key} is missing")


def _check_run(run, with_id: bool) -> None:
    """``run`` is a dict with the fourteen entries (and ``id`` for ``ask``), each of the fourteen entries an object
    with ``state`` and ``value``."""
    if not isinstance(run, dict):
        _fail("run is not an object")
    if with_id:
        _require(run, ("id",), "run.")
    for key in RUN_VALUE_KEYS:
        _require(run, (key,), "run.")
        if not isinstance(run[key], dict):
            _fail(f"run.{key} is not an object")
        _require(run[key], ("state", "value"), f"run.{key}.")


def _run_values(run: dict) -> dict:
    """The fourteen keys with their value (``None`` unless ``state`` is ``observed``) and ``value_states``."""
    out = {key: run[key]["value"] if run[key]["state"] == "observed" else None for key in RUN_VALUE_KEYS}
    out["value_states"] = {key: run[key]["state"] for key in RUN_VALUE_KEYS}
    return out


def _text_of(source, key):
    """``source[key]`` when ``source`` is a dict and the entry is a string, else ``None``."""
    if isinstance(source, dict) and isinstance(source.get(key), str):
        return source[key]
    return None


def _finding(entry: dict) -> dict:
    """One entry of ``findings.items`` in the location form; missing fields are ``None``."""
    line = entry.get("line")
    out = {key: entry.get(key) for key in FINDING_KEYS}
    out["line_from"] = line.get("from") if isinstance(line, dict) else None
    out["line_to"] = line.get("to") if isinstance(line, dict) else None
    return out


def _open_item(entry: dict) -> dict:
    """One entry of ``findings.open_items`` in the location form; missing fields are ``None``."""
    line = entry.get("line")
    out = {key: entry.get(key) for key in OPEN_ITEM_KEYS}
    out["line_from"] = line.get("from") if isinstance(line, dict) else None
    out["line_to"] = line.get("to") if isinstance(line, dict) else None
    return out


def read_ask_result(text) -> dict:
    """Read the result of ``ask --json`` (formats 4 to 7); return a dict with exactly the keys of ``MQ_RUN_FORM``.

    ``origin`` is the object of the input (checked by ``check_origin``) in format 7 and ``None`` in formats 4 to 6, also
    when the input carries such a key. From format 5 on, ``tool`` and ``request_type`` are the top-level values and
    ``abort_reason`` is ``abort_reason["value"]`` if ``abort_reason["state"]`` is ``observed``, else ``None``; ``proof``
    and ``route`` are not read for them. In format 4, ``tool`` is ``proof["tool"]`` if that is a string, else
    ``route["tool"]`` if that is a string, else ``None``; ``abort_reason`` is ``proof["abort_reason"]`` if that is a
    string, else ``None``; ``request_type`` is ``None``.
    """
    data = _load(text)
    _check_format(data)
    _require(data, ASK_KEYS)
    run, proof, findings = data["run"], data["proof"], data["findings"]
    _check_run(run, True)
    if proof is not None and not isinstance(proof, dict):
        _fail("proof is neither null nor an object")
    if findings is not None and not isinstance(findings, dict):
        _fail("findings is neither null nor an object")
    if data["format_version"] >= 5:
        _require(data, ASK_KEYS_FROM_5)
        abort = data["abort_reason"]
        if not isinstance(abort, dict):
            _fail("abort_reason is not an object")
        _require(abort, ("state", "value"), "abort_reason.")
        tool, request_type = data["tool"], data["request_type"]
        abort_reason = abort["value"] if abort["state"] == "observed" else None
    else:
        tool = _text_of(proof, "tool")
        if tool is None:
            tool = _text_of(data.get("route"), "tool")
        request_type, abort_reason = None, _text_of(proof, "abort_reason")
    origin = None
    if data["format_version"] >= 7:
        if "origin" not in data:
            _fail("origin is missing")
        origin = check_origin(data["origin"])
    out = {
        "run_id": run["id"],
        "format_version": data["format_version"],
        "tool": tool,
        "tool_version": _text_of(proof, "version"),
        "request_type": request_type,
        "state": data["state"],
        "exit_code": data["exit_code"],
        "verdict": data["verdict"],
        "reason": data["reason"],
        "abort_reason": abort_reason,
        "session_id": data["session_id"],
    }
    out |= _run_values(run)
    if findings is None:
        out |= {"findings": None, "open_items": None, "findings_status": None, "findings_notes": None}
    else:
        out |= {
            "findings": [_finding(e) for e in findings.get("items") or []],
            "open_items": [_open_item(e) for e in findings.get("open_items") or []],
            "findings_status": findings.get("status"),
            "findings_notes": findings.get("notes"),
        }
    out |= {"answer_file": data.get("answer_file"), "rubric_id": data["rubric_id"], "origin": origin}
    return {key: out[key] for key in MQ_RUN_FORM}


def read_log_line(text) -> dict:
    """Read one line of the run log (formats 4 to 7); return a dict with exactly the keys of ``MQ_LOG_FORM``.

    From format 5 on, ``request_type``, ``session_id`` and ``reason`` are the values of the line and ``abort_reason``
    is ``abort_reason["value"]`` if ``abort_reason["state"]`` is ``observed``, else ``None``; in format 4 all four are
    ``None``, also when the line carries such keys. ``origin`` is the object of the line (checked by ``check_origin``)
    in format 7 and ``None`` in formats 4 to 6, also when the line carries such a key.
    """
    data = _load(text)
    _check_format(data)
    _require(data, LOG_KEYS)
    _check_run(data["run"], False)
    extra = dict.fromkeys(LOG_KEYS_FROM_5)
    if data["format_version"] >= 5:
        _require(data, LOG_KEYS_FROM_5)
        abort = data["abort_reason"]
        if not isinstance(abort, dict):
            _fail("abort_reason is not an object")
        _require(abort, ("state", "value"), "abort_reason.")
        extra = {key: data[key] for key in LOG_KEYS_FROM_5}
        extra["abort_reason"] = abort["value"] if abort["state"] == "observed" else None
    origin = None
    if data["format_version"] >= 7:
        if "origin" not in data:
            _fail("origin is missing")
        origin = check_origin(data["origin"])
    out = {
        "run_id": data["run_id"],
        "format_version": data["format_version"],
        "time": data["time"],
        "tool": data["tool"],
        "tool_version": data.get("version"),
        "model": data.get("model"),
        "state": data["state"],
        **extra,
        "finding_counts": data.get("findings"),
        "answer_file": data.get("answer_file"),
        "rubric_id": data.get("rubric_id"),
        "panel": data.get("panel"),
        "route": data.get("route"),
        "origin": origin,
    }
    out |= _run_values(data["run"])
    return {key: out[key] for key in MQ_LOG_FORM}


def _stamp(value, name: str) -> str:
    """``YYYY-MM-DDThh:mm:ss.mmmZ`` (valid date and time) as the same second with offset ``+00:00``, else
    ``ValueError``."""
    if not isinstance(value, str) or _TIME.fullmatch(value) is None:
        _fail(f"{name} does not have the form YYYY-MM-DDThh:mm:ss.mmmZ: {value!r}")
    try:
        datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        _fail(f"{name} is not a valid time: {value!r}")
    return value[:19] + "+00:00"


def _count(value, name: str):
    """A usage value: ``None`` or an ``int`` >= 0 (no ``bool``), else ``ValueError``."""
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
        _fail(f"{name} is not a whole number of at least 0: {value!r}")
    return value


def to_review_result(run: dict, text=None) -> dict:
    """Translate the return of ``read_ask_result`` and the answer text into the form
    ``contracts.REVIEW_RESULT_FORM``."""
    started = _stamp(run["started_at"], "started_at")
    finished = _stamp(run["ended_at"], "ended_at")
    usage = {
        "input_tokens": _count(run["input_tokens"], "input_tokens"),
        "output_tokens": _count(run["output_tokens"], "output_tokens"),
        "cache_write_tokens": _count(run["cache_creation_input_tokens"], "cache_creation_input_tokens"),
        "cache_read_tokens": _count(run["cached_input_tokens"], "cached_input_tokens"),
        "reasoning_tokens": None,
    }
    status = {key: "not_observed" if value is None else "measured" for key, value in usage.items()}
    given = (usage["input_tokens"] is not None) + (usage["output_tokens"] is not None)
    status |= {
        "usage": ("measured", "partial", "not_observed")[2 - given],
        "retry": "not_observed",
        "cost": "not_observed",
        "first_output_at": "not_observed",
    }
    completed = run["state"] in ("approved", "revise", "answered")
    if completed:
        abort_reason = None
    else:
        detail = run["abort_reason"] if run["abort_reason"] is not None else run["reason"]
        abort_reason = f"modelquorum {run['state']}: {detail}"
    model = run["model_reported"] if run["model_reported"] is not None else run["model_requested"]
    return {
        "run_status": "completed" if completed else "failed",
        "text": text,
        "started_at": started,
        "first_output_at": None,
        "finished_at": finished,
        "usage": usage,
        "status": status,
        "abort_reason": abort_reason,
        "session_ref": run["session_id"],
        "model": model,
        "turns": None,
        "provider": "modelquorum" if run["tool"] is None else f"modelquorum-{run['tool']}",
        "price_version": None,
        "cost": None,
        "currency": None,
        "start_record": None,
    }
