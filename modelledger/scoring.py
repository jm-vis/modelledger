"""Evaluation of an experiment: read the run files against the plan, count, write ``scores.json`` (P2c).

The pure parts (``usable``, ``counted``, ``job_state``, ``effort_sum``, ``start_context``) decide what
counts for quality; ``load_results`` reads every attempt of every plan entry; ``score_all`` counts both
counting modes per arm, case and repetition block. The folder helpers at the top are shared with
``pipeline.py``.
"""

import hashlib
import json
import math
import os
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path

from modelledger import ledger, probes
from modelledger.cases import load_references
from modelledger.contracts import (
    COUNTING_MODE,
    FINDING_FORM,
    REVIEW_RESULT_USAGE_FIELDS,
    RUN_STATUS,
    evidence_json,
    same,
)
from modelledger.matching import (
    FURTHER,
    counts,
    further_units,
    load_assignments,
    parse_assignments,
    read_assignments_bytes,
)
from modelledger.metrics import contract_metrics, course_metrics, operative_summary, spread
from modelledger.report import check_plan_jobs, render_report
from modelledger.settings import load_settings, resolve_reference_dir

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
ASSIGNMENT_RULE = "v3"
PARSER_VERSIONS = ("1.0", "1.1")
REVIEWER = {"provider": "replay", "model": "replay", "effort": "none"}
EXPERIMENT = {"comparison_kind": "course", "metric": "review_quality"}
PRIORITY = ("invalid", "aborted", "failed")  # worst first; completed only if nothing else applies
CALL_KEYS = {"role", "call_id", "reviewer_input", "status", "abort_reason", "findings"}
EFFORT_SUM_KEYS = REVIEW_RESULT_USAGE_FIELDS + ("cost",)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _shown(value, limit: int = 60) -> str:
    """A value from outside, safe to put into a message: the repr of a plain text (cut at ``limit`` characters), of a
    bool, null, float or an int of at most about ``limit`` digits; any other value (a container, an object, an int too
    long for the text conversion) as its type name. It never fails: no foreign ``__repr__`` runs, no container is walked
    and no int beyond the digit limit is converted."""
    kind = type(value)
    if kind is str:
        return repr(value[:limit]) + ("..." if len(value) > limit else "")
    if kind is int and value.bit_length() > 3 * limit:
        return f"<int of {value.bit_length()} bits>"
    if value is None or kind in (bool, int, float):
        return repr(value)
    return f"<{kind.__name__}>"


def _plain(value) -> str:
    """Text as it is, anything else as ``_shown`` (a message that names a version or an id in plain words)."""
    return value if isinstance(value, str) else _shown(value)


def finite_number(value) -> bool:
    """A number a consumer may count, sum, compare and format: an int or float (no bool) that is finite and can be
    converted to a float without overflow (``10**400`` cannot). No upper bound of its own for ints."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:  # an int beyond the float range
        return False


def checked_number(value, what: str):
    """``value`` if it is a ``finite_number``, else a ``ValueError`` naming ``what`` (the file, or the field of a direct
    caller). The result check of every value this module computes from numbers read from outside (F1R3-1)."""
    if finite_number(value):
        return value
    raise ValueError(f"{what}: {_shown(value)} is no finite number a float can hold")


def checked_sum(values, what: str):
    """The sum of ``values`` (each a ``finite_number``), checked: an int sum beyond the float range, a float sum that
    became infinite and an ``OverflowError`` of a mixed sum are a ``ValueError`` naming ``what``."""
    for value in values:
        checked_number(value, what)
    try:
        total = sum(values)
    except OverflowError as exc:  # an int sum beyond the float range plus a float
        raise ValueError(f"{what}: the sum cannot be computed ({exc})") from exc
    return checked_number(total, what)


def read_ledger_lines(exp_dir) -> list:
    """The checked index of an experiment, ``<exp_dir>/ledger-lines.json``: a JSON list of texts (the line hashes of
    its ledger rows). The one reader for every way of the evaluation, the comparison and the case build; a file that
    cannot be read, is not UTF-8, nests beyond the decoder or has another form is a ``ValueError`` naming the file."""
    path = Path(exp_dir) / "ledger-lines.json"
    try:
        data = read_json(path)
    except (OSError, ValueError, RecursionError) as exc:  # UnicodeDecodeError is a ValueError
        raise ValueError(f"{path}: cannot read the ledger index ({type(exc).__name__}: {str(exc)[:80]})") from exc
    if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
        raise ValueError(f"{path}: must be a JSON list of line hashes (text)")
    return data


def _text_or_null(value) -> bool:
    return value is None or isinstance(value, str)


def safe_file_name(name) -> bool:
    """A single file name that cannot leave its folder (F1R3-3): non-empty text, no path separator (``/``, ``\\``), no
    drive or stream separator (``:``), no NUL, not ``.`` or ``..``, and ``Path(name).name == name`` (the rule by which
    ``ReplayReviewer`` takes a name; ``pipeline`` builds ``run_id`` from the case folder name, so a space or an umlaut
    is fine). ``runs/<run_id>.json`` therefore stays inside ``runs``."""
    return (
        isinstance(name, str)
        and name not in ("", ".", "..")
        and not any(c in name for c in "/\\:\0")
        and Path(name).name == name
    )


def _whole(value) -> bool:
    """A whole number >= 1 that is a ``finite_number`` (fix round 4: ``10**400`` is none; no upper bound of its own)."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1 and finite_number(value)


def check_plan(name, plan, head: bool = True) -> None:
    """The form of ``plan.json`` as the evaluation reads it, checked before its first use; ``ValueError`` naming the
    file (``name``). ``head`` false: only what ``load_results`` reads (``experiment_id`` and the jobs), for callers that
    hand in a plan of their own; ``score`` and ``score --reevaluate`` check the whole form (``_build_scores``).

    On top of ``report.check_plan_jobs`` (root object, ``jobs`` objects with text ``case_id`` and ``run_id``):
    ``experiment_id`` text. Per job: ``run_id`` a single safe file name (``safe_file_name``, so ``runs/<run_id>.json``
    stays inside ``runs``) and unique, ``arm`` and ``pair_id`` text, ``repetition`` a whole number >= 1, ``roles`` a
    list of text, ``applicable`` a bool, ``reason`` (present if the job does not apply) text or null.
    ``case_version`` and ``reference_version`` have no form of their own: the writer takes them unchecked from
    ``case.json`` and the reference files, and the evaluation only compares them (F1R3-3). With ``head``: ``arms`` a
    list of text, ``repetitions`` a whole number >= 1, ``case_classes`` a list of text, ``reviewer`` (if present) an
    object with ``provider``, ``model`` and ``effort`` each text or null; every job's ``arm`` one of ``arms`` and every
    arm with a job. The plan of a course experiment and of an operation experiment have this form; ``area`` and
    ``case_version`` stay optional (plans of phase 2)."""
    check_plan_jobs(name, plan)
    if not isinstance(plan.get("experiment_id"), str):
        raise ValueError(f"{name}: experiment_id must be text")
    if head:
        _check_plan_head(name, plan)
    seen = set()
    for n, job in enumerate(plan["jobs"]):
        where = f"{name}: jobs[{n}]"
        if not safe_file_name(job["run_id"]) or job["run_id"] in seen:
            raise ValueError(f"{where}: run_id {_shown(job['run_id'])} is no single safe file name or is listed twice")
        seen.add(job["run_id"])
        if not (
            isinstance(job.get("arm"), str) and isinstance(job.get("pair_id"), str) and _whole(job.get("repetition"))
        ):
            raise ValueError(f"{where}: arm and pair_id must be text, repetition a whole number >= 1")
        if not isinstance(job.get("roles"), list) or not all(isinstance(r, str) for r in job["roles"]):
            raise ValueError(f"{where}: roles must be a list of text")
        if (
            not isinstance(job.get("applicable"), bool)
            or not _text_or_null(job.get("reason"))
            or (not job["applicable"] and "reason" not in job)
        ):  # job_state reads the reason of a job that does not apply
            raise ValueError(f"{where}: applicable must be a bool and reason text or null (present if not applicable)")
        if head and job["arm"] not in plan["arms"]:
            raise ValueError(f"{where}: arm {_shown(job['arm'])} is not one of the arms of the plan")
    empty = sorted(set(plan["arms"]) - {job["arm"] for job in plan["jobs"]}) if head else []
    if empty:  # every arm is scored over its jobs; an arm without one has nothing to sum
        raise ValueError(f"{name}: arm(s) {[_shown(a) for a in empty]} without a job")


def _check_plan_head(name, plan) -> None:
    """The head fields of ``plan.json`` that ``_build_scores`` and the report from ``scores.json`` read."""
    for key in ("arms", "case_classes"):
        if not isinstance(plan.get(key), list) or not all(isinstance(x, str) for x in plan[key]):
            raise ValueError(f"{name}: {key} must be a list of text")
    if not _whole(plan.get("repetitions")):
        raise ValueError(f"{name}: repetitions must be a whole number >= 1")
    reviewer = plan.get("reviewer", REVIEWER)
    # the whole object goes into scores.json per arm: every value in the form the writer gives it (fix round 4:
    # pipeline._reviewer_info writes kind, provider, model and effort as text, stored operation plans null)
    if (
        not isinstance(reviewer, dict)
        or not all(k in reviewer for k in ("provider", "model", "effort"))
        or not all(_text_or_null(v) for v in reviewer.values())
    ):
        raise ValueError(
            f"{name}: reviewer must be an object with provider, model and effort, every value text or null"
        )


def _hash_of(row: dict):
    """``line_hash`` of a ledger row if it is text, else None (a list there would be unhashable in a set lookup)."""
    value = row.get("line_hash")
    return value if isinstance(value, str) else None


def encoded(path, text: str) -> bytes:
    """The UTF-8 bytes of ``text`` that is to be written to ``path``, made before the file is opened (F1R4-1): a text
    that cannot be encoded (a lone surrogate read from a JSON file as ``\\ud800``) is a ``ValueError`` naming the file,
    and no file is opened, emptied or created."""
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(
            f"{Path(path).name}: not written, a text cannot be encoded as UTF-8 (position {exc.start}: {exc.reason})"
        ) from exc


def write_json(path: Path, data, allow_nan: bool = True, evidence: bool = False):
    """``allow_nan`` false (``scores.json``): a NaN or an infinity in ``data`` is a ``ValueError`` naming the file and
    nothing is written; a valid output is the same text either way. The text and its UTF-8 bytes are made before the
    file is opened (F1R4-1): a text that cannot be encoded is a ``ValueError`` naming the file, an existing file stays
    byte for byte as it was. ``evidence`` true (run files): such a text is written with JSON escapes instead
    (``contracts.evidence_json``, package M2d); a valid output is the same text either way."""
    try:
        text = (evidence_json if evidence else _plain_json)(data, indent=2, allow_nan=allow_nan)
    except ValueError as exc:  # with allow_nan false: "Out of range float values are not JSON compliant"
        if allow_nan:
            raise
        raise ValueError(f"{Path(path).name}: not written, a value is not a finite number ({exc})") from exc
    data_bytes = encoded(path, text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data_bytes)


def _plain_json(data, **options) -> str:
    return json.dumps(data, ensure_ascii=False, **options)


def _tmp_name(path: Path) -> Path:
    """A fresh temporary name next to ``path``: ``<name>.<pid>.<8 random hex>.tmp``."""
    return path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")


def stage_json(path: Path, data, evidence: bool = False) -> Path:
    """Write ``data`` to a temporary file next to ``path`` (flushed to disk) and return it; ``path`` is untouched. The
    file is created new and exclusively (``O_CREAT | O_EXCL``): a file or link already under that name is never opened,
    followed or truncated (``FileExistsError``). The text and its UTF-8 bytes are made first (F1R4-1): a text that
    cannot be encoded is a ``ValueError`` naming ``path``, and no temporary file is created; with ``evidence`` true it
    is written with JSON escapes (as ``write_json``)."""
    path = Path(path)
    data_bytes = encoded(path, (evidence_json if evidence else _plain_json)(data, indent=2))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_name(path)
    fd = os.open(
        tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0), 0o644
    )
    with os.fdopen(fd, "wb") as handle:
        handle.write(data_bytes)
        handle.flush()
        os.fsync(handle.fileno())
    return tmp


def write_json_atomic(path: Path, data, evidence: bool = False) -> None:
    """``write_json`` that never leaves a partly written target (P3c): the text goes to a new temporary file next to
    the target (``stage_json``) and replaces the target in one step (``os.replace``). Used for every mark a resumed
    close relies on (plan, staged call, run file, ``.p11.json``, ``ledger-lines.json``)."""
    os.replace(stage_json(path, data, evidence), path)


def reference_dir(settings: dict, references) -> Path:
    return Path(references) if references else resolve_reference_dir(settings)


def experiment_dir(settings: dict, experiment) -> Path:
    out = settings["out_dir"]
    if experiment:
        if not _ID.fullmatch(experiment):
            raise ValueError(f"experiment: not usable as a folder name: {_shown(experiment)}")
        return out / experiment
    found = sorted(p.name for p in out.iterdir() if (p / "plan.json").is_file()) if out.is_dir() else []
    if len(found) != 1:
        raise ValueError(f"{out}: expected exactly one experiment, found {found}; use --experiment")
    return out / found[0]


def check_reference_versions(plan: dict, refs: dict) -> None:
    for job in plan["jobs"]:
        now = refs.get(job["case_id"], {}).get("reference_version")
        if not same(now, job.get("reference_version")):  # the message names the file the version of the run stands in
            raise ValueError(
                f"plan.json: reference {_plain(job['case_id'])} changed from "
                f"{_plain(job.get('reference_version'))} to {_plain(now)}; score needs a new experiment"
            )


def historic_case(settings: dict, exp_dir: Path, job: dict) -> dict:
    """``case_version`` and ``area`` the run was made with: from the plan job, else (old plans) from the
    experiment's case row in the ledger. Never replaced by a current value; no evidence is a ``ValueError``."""
    found = {k: job[k] for k in ("case_version", "area") if k in job}
    if len(found) < 2:
        wanted = set(read_ledger_lines(exp_dir))
        for row in ledger.read_records(settings["ledger_path"]):
            if (
                _hash_of(row) in wanted
                and row.get("record_type") == "case"
                and row.get("case_id") == job["case_id"]
                and "case_version" in row
                and "area" in row
            ):
                found = {k: row[k] for k in ("case_version", "area")} | found
                break
    if len(found) < 2:
        raise ValueError(
            f"{Path(exp_dir) / 'plan.json'}: {job['run_id']}: no evidence of the case_version and area of "
            f"the run (neither in the plan nor as case row of the experiment, ledger-lines.json, in the "
            f"ledger {Path(settings['ledger_path']).name})"
        )
    return found


IMMUTABLE_FINDING_FIELDS = ("run_id", "raw_ref", "cause", "location", "severity", "defect_class")


def ledger_rows(ledger_path, exp_dir: Path) -> list:
    """The ledger rows named in ``<exp_dir>/ledger-lines.json``, in ledger order (the set of lines of one
    experiment)."""
    wanted = set(read_ledger_lines(exp_dir))
    return [row for row in ledger.read_records(ledger_path) if _hash_of(row) in wanted]


def latest_findings(rows: list, strict: bool = True) -> dict:
    """Finding id -> its latest row among ``rows`` (addendum 1.2, no. 4: a later row of the same experiment replaces
    the assessment fields). ``strict``: a later row that changes ``run_id``, ``raw_ref``, ``cause``, ``location``,
    ``severity`` or ``defect_class`` is a ``ValueError``."""
    latest = {}
    for row in rows:
        if row["record_type"] != "finding":
            continue
        old = latest.get(row["finding_id"])
        if strict and old and any(old[k] != row[k] for k in IMMUTABLE_FINDING_FIELDS):
            raise ValueError(f"{row['finding_id']}: a later row changes a field that must stay the same")
        latest[row["finding_id"]] = row
    return latest


def current_rows(rows: list) -> list:
    """``rows`` without the finding rows a later row of the same finding replaced."""
    keep = {id(row) for row in latest_findings(rows, strict=False).values()}
    return [row for row in rows if row["record_type"] != "finding" or id(row) in keep]


def run_state(statuses_by_call_id: dict, planned_call_ids: list) -> tuple[str, bool]:
    """Status of a run over its calls and whether a planned call is missing (counts as aborted).

    Priority: invalid > aborted > failed > completed; completed only if every planned call is.
    """
    missing = any(call_id not in statuses_by_call_id for call_id in planned_call_ids)
    pool = list(statuses_by_call_id.values()) + (["aborted"] if missing else [])
    for status in PRIORITY:
        if status in pool:
            return status, missing
    return ("completed" if all(s == "completed" for s in pool) else "invalid"), missing


def call_ids(job: dict, attempt: int = 1) -> dict:
    """Planned ``call_id`` -> role (None for arms without roles) of an applicable plan entry."""
    if not job["applicable"]:
        return {}
    return {f"{job['run_id']}__{role or 'general'}__t{attempt}": role for role in job["roles"] or [None]}


def usable(call: dict) -> bool:
    """A call counts for quality only with full isolation evidence: never invalid, never one the adapter
    reported as lacking evidence, and with a complete start record (completed or failed)."""
    if call["status"] == "invalid" or str(call.get("abort_reason") or "").startswith("no isolation evidence"):
        return False
    return probes.check_start_record(call.get("review_result") or {}) == (None, None)


def job_state(job: dict, calls: list, attempt: int = 1) -> tuple[str, str | None, bool]:
    """Status, reason and partial flag of a run; one rule for run and score.

    ``partial`` (a usable partial result) needs a usable call with findings in a failed or aborted
    run; an invalid run, or a call without isolation evidence, never delivers quality.
    """
    if not job["applicable"]:
        return "invalid", job["reason"], False
    status, missing = run_state({c["call_id"]: c["status"] for c in calls}, list(call_ids(job, attempt)))
    reasons = [c["abort_reason"] for c in calls if c["status"] == status and c["abort_reason"]]
    reason = reasons[0] if reasons else ("missing call" if missing else None)
    return status, reason, status in ("failed", "aborted") and any(c["findings"] and usable(c) for c in calls)


def counted(status: str, calls: list) -> list:
    """The findings that count for quality: none of an invalid run, only usable calls otherwise."""
    return [] if status == "invalid" else [f for c in calls if usable(c) for f in c["findings"]]


def effort_sum(calls: list, where: str = "effort") -> dict:
    """Sum of the consumption fields over calls; a field nobody observed stays ``None``. Every sum is checked
    (``checked_sum``): a sum that is no finite number a float can hold (two costs of ``1e308``, two ints of ``10**308``)
    is a ``ValueError`` naming ``where`` (the run file) and the field."""
    out = {"calls": len(calls)}
    for key in EFFORT_SUM_KEYS:
        values = [
            (c["review_result"].get("cost") if key == "cost" else (c["review_result"].get("usage") or {}).get(key))
            for c in calls
            if c.get("review_result")
        ]
        values = [v for v in values if v is not None]
        out[key] = checked_sum(values, f"{where}: the sum of {key}") if values else None
    return out


def _sum(items: list[dict]) -> dict:
    return {key: sum(item[key] for item in items) for key in items[0]}


def check_result(path: Path, data, job: dict, experiment_id: str, attempt: int = 1) -> list:
    """Calls of a run file whose identity matches the plan entry; the plan is the yardstick."""
    if not isinstance(data, dict) or not isinstance(data.get("calls"), list):
        raise ValueError(f"{path.name}: not a run file (object with a list 'calls')")
    for key, want in (
        ("experiment_id", experiment_id),
        ("run_id", job["run_id"]),
        ("case_id", job["case_id"]),
        ("arm", job["arm"]),
        ("repetition", job["repetition"]),
        ("pair_id", job["pair_id"]),
        ("attempt", attempt),
    ):
        if not same(data.get(key), want):
            raise ValueError(f"{path.name}: {key} is {_shown(data.get(key))}, the plan says {_shown(want)}")
    planned, seen, finding_ids = call_ids(job, attempt), set(), set()
    for call in data["calls"]:
        if not isinstance(call, dict) or not set(call) >= CALL_KEYS:
            raise ValueError(f"{path.name}: every call needs the keys {sorted(CALL_KEYS)}")
        call_id = call["call_id"]
        if not isinstance(call_id, str):
            raise ValueError(f"{path.name}: call_id must be text, not {type(call_id).__name__}")
        if call_id not in planned or call_id in seen:
            raise ValueError(
                f"{path.name}: call {_shown(call_id)} is {'repeated' if call_id in seen else 'not planned'}"
            )
        seen.add(call_id)
        rin = call["reviewer_input"] if isinstance(call["reviewer_input"], dict) else {}
        if (call["role"], rin.get("case_id"), rin.get("arm")) != (planned[call_id], job["case_id"], job["arm"]):
            raise ValueError(f"{path.name}: call {_shown(call_id)}: role, case_id or arm differ from the plan")
        _check_findings(path, call, call_id, job, finding_ids)
        _check_call_form(path, call, call_id)
    _check_link_form(path, data.get("session_link"))
    return data["calls"]


def _number_or_none(value) -> bool:
    """Null, or a number the consumers can sum, compare and format (``finite_number``: finite, no bool, convertible to a
    float without overflow)."""
    return value is None or finite_number(value)


LINK_STATUS = ("linked", "missing", "ambiguous", "skipped")  # per call; the file level adds ``pending``


def _check_call_form(path: Path, call: dict, call_id: str) -> None:
    """The fields of a call that ``job_state``, ``usable``, ``effort_sum``, ``start_context`` and ``session_coverage``
    read, in the form they need; a field that is absent is optional (older run files carry fewer): ``status`` one of
    ``RUN_STATUS``, ``abort_reason`` text or null, ``review_result`` an object or null with ``usage`` an object or null
    (each of the five usage fields a number or null), ``cost`` a number or null, ``start_record`` an object or null
    whose ``start_context_chars`` is a number or null and whose ``evidence_gaps``, if a list, holds text only
    (``usable`` shows its first item). A number is finite and convertible to a float (``finite_number``)."""
    where = f"{path.name}: call {_shown(call_id)}"
    if not isinstance(call["status"], str) or call["status"] not in RUN_STATUS:
        raise ValueError(f"{where}: status {_shown(call['status'])} is not one of {list(RUN_STATUS)}")
    if call["abort_reason"] is not None and not isinstance(call["abort_reason"], str):
        raise ValueError(f"{where}: abort_reason must be text or null")
    result = call.get("review_result")
    if result is None:
        return
    if not isinstance(result, dict):
        raise ValueError(f"{where}: review_result must be an object or null")
    if not _number_or_none(result.get("cost")):
        raise ValueError(f"{where}: review_result.cost must be a number or null")
    usage = result.get("usage")
    if usage is not None:
        if not isinstance(usage, dict):
            raise ValueError(f"{where}: review_result.usage must be an object or null")
        for key in REVIEW_RESULT_USAGE_FIELDS:
            if not _number_or_none(usage.get(key)):
                raise ValueError(f"{where}: review_result.usage.{key} must be a number or null")
    record = result.get("start_record")
    if record is not None:
        if not isinstance(record, dict):
            raise ValueError(f"{where}: review_result.start_record must be an object or null")
        if not _number_or_none(record.get("start_context_chars")):
            raise ValueError(f"{where}: review_result.start_record.start_context_chars must be a number or null")
        gaps = record.get("evidence_gaps")
        if isinstance(gaps, list) and not all(isinstance(gap, str) for gap in gaps):
            raise ValueError(f"{where}: review_result.start_record.evidence_gaps must hold text only")


def _check_link_form(path: Path, link) -> None:
    """``session_link`` of a run file as ``session_coverage`` reads it: null, or an object whose ``calls`` (if present)
    is a list of objects with a text ``call_id`` and a ``status`` of ``LINK_STATUS``."""
    if link is None:
        return
    if not isinstance(link, dict):
        raise ValueError(f"{path.name}: session_link must be an object or null")
    calls = link.get("calls", [])
    if not isinstance(calls, list):
        raise ValueError(f"{path.name}: session_link.calls must be a list")
    for n, entry in enumerate(calls):
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("call_id"), str)
            or entry.get("status") not in LINK_STATUS
            or not isinstance(entry.get("status"), str)
        ):
            raise ValueError(
                f"{path.name}: session_link.calls[{n}] needs a text call_id and a status of {list(LINK_STATUS)}"
            )


def _check_findings(path: Path, call: dict, call_id: str, job: dict, finding_ids: set) -> None:
    """The findings of one call, before anything counts them: a list of objects with the keys of the finding form,
    ``finding_id`` text that starts with ``<call_id>-f`` (how the parser assigns it; the ``__p11`` ending of a re-read
    stays allowed), ``run_id`` the run's own, and no ``finding_id`` twice in the file (``finding_ids`` carries the ids
    of the calls before)."""
    where = f"{path.name}: call {_shown(call_id)}"
    if not isinstance(call["findings"], list):
        raise ValueError(f"{where}: findings must be a list")
    for n, finding in enumerate(call["findings"]):
        if not isinstance(finding, dict) or not set(FINDING_FORM) <= set(finding):
            raise ValueError(f"{where}: finding {n} must be an object with the keys {list(FINDING_FORM)}")
        fid = finding["finding_id"]
        if not isinstance(fid, str) or not fid.startswith(f"{call_id}-f"):
            raise ValueError(f"{where}: finding {n}: finding_id {_shown(fid)} must be text starting with '{call_id}-f'")
        if finding["run_id"] != job["run_id"]:
            raise ValueError(
                f"{where}: finding {_shown(fid)}: run_id is {_shown(finding['run_id'])}, the run is {_shown(job['run_id'])}"
            )
        if fid in finding_ids:
            raise ValueError(f"{where}: finding_id {_shown(fid)} occurs twice in the file")
        finding_ids.add(fid)


def _read_checked(path: Path):
    """``read_json`` whose failure is a ``ValueError`` that names the file."""
    try:
        return read_json(path)
    except (
        ValueError,
        RecursionError,
    ) as exc:  # RecursionError: JSON nested beyond the decoder; UnicodeDecodeError is a ValueError
        raise ValueError(f"{path.name}: cannot read JSON ({type(exc).__name__}: {str(exc)[:80]})") from exc


def read_retries(exp_dir: Path, plan: dict) -> dict:
    """run_id -> entry of ``retries.json`` (empty without the file); entries must name planned runs once."""
    path = exp_dir / "retries.json"
    if not path.is_file():
        return {}
    data = _read_checked(path)
    if not isinstance(data, dict) or not isinstance(data.get("runs"), list):
        raise ValueError(f"{path.name}: must be an object with a list 'runs'")
    ids, out = {job["run_id"] for job in plan["jobs"]}, {}
    for entry in data["runs"]:
        run_id = entry.get("run_id") if isinstance(entry, dict) else None
        if not isinstance(run_id, str) or run_id not in ids or run_id in out:  # text first: a list is unhashable
            raise ValueError(f"{path.name}: run {_shown(run_id)} is not planned or listed twice")
        out[run_id] = entry
    return out


def _attempt(exp_dir: Path, plan: dict, job: dict, attempt: int, parser: str = "1.0", strict: bool = False) -> dict:
    """State of one attempt of a run; a missing file is ``aborted``.

    With ``parser`` 1.1 the re-read ``<file>.p11.json`` replaces the file of the attempt if it exists;
    ``file`` names the run file that was read (``None`` without one).
    """
    run_id = job["run_id"]
    path = exp_dir / "runs" / (f"{run_id}.json" if attempt == 1 else f"{run_id}.t{attempt}.json")
    reread = path.with_name(f"{path.stem}.p11.json")
    if parser == "1.1" and reread.is_file():
        path = reread
    if not path.is_file():
        return {
            "attempt": attempt,
            "status": "aborted",
            "partial": False,
            "calls": [],
            "reason": "no result file" if attempt == 1 else "no retry file",
            "effort": effort_sum([]),
            "session_link": None,
            "file": None,
        }
    data = _read_checked(path)
    if not isinstance(data, dict):  # before the first field is read (a list has no .get)
        raise ValueError(f"{path.name}: not a run file (object with a list 'calls')")
    if strict and parser == "1.0" and data.get("parser_version") == "1.1":
        raise ValueError(
            f"{path.name}: read with parser 1.1, an evaluation under parser 1.0 would relabel it; "
            f"evaluate with --parser 1.1"
        )
    calls = check_result(path, data, job, plan["experiment_id"], attempt)
    status, reason, partial = job_state(job, calls, attempt)
    effort = effort_sum(calls, path.name)  # each sum checked: a ValueError names the run file
    return {
        "attempt": attempt,
        "status": status,
        "reason": reason,
        "partial": partial,
        "calls": calls,
        "effort": effort,
        "session_link": data.get("session_link"),
        "file": f"runs/{path.name}",
    }


def load_results(exp_dir: Path, plan: dict, parser: str = "1.0", strict: bool = False) -> dict:
    """run_id -> state of every plan entry: effective status, reason, partial, counted and all findings, attempts.

    The last attempt decides; a missing first file is ``aborted``; a ``.t2.json`` needs its entry in
    ``retries.json`` and a ``failed`` first attempt. A ``<run>.p11.json`` is allowed beside the run file
    and read only with ``parser`` 1.1. The plan is checked first (``check_plan``; callers that read it themselves).
    """
    check_plan("plan.json", plan, head=False)
    retries = read_retries(exp_dir, plan)
    ids = {job["run_id"] for job in plan["jobs"]}
    known = ids | {f"{r}.t2" for r in retries} | {f"{r}.p11" for r in ids} | {f"{r}.t2.p11" for r in retries}
    stray = sorted(p.name for p in (exp_dir / "runs").glob("*.json") if p.stem not in known)
    if stray:  # named by their file names (fix round 4); a retry file needs its entry in retries.json
        raise ValueError(f"{exp_dir}: run files that are not in plan.json or retries.json: {stray}")
    results, owner = {}, {}
    for job in plan["jobs"]:
        run_id = job["run_id"]
        attempts = [_attempt(exp_dir, plan, job, n, parser, strict) for n in ((1, 2) if run_id in retries else (1,))]
        if len(attempts) == 2 and attempts[0]["status"] != "failed":
            raise ValueError(
                f"retries.json: {run_id}: retried, but the first attempt ({attempts[0]['file']}) was "
                f"{attempts[0]['status']}, not failed"
            )
        for a in attempts:  # the chosen files of one run are versions of one run; two runs share no finding_id
            for c in a["calls"]:
                for f in c["findings"]:
                    other = owner.setdefault(f["finding_id"], (run_id, a["file"]))
                    if other[0] != run_id:
                        raise ValueError(
                            f"{a['file']}: finding_id {_shown(f['finding_id'])} is also in {other[1]} "
                            f"(run {other[0]}); the ids of two runs must differ"
                        )
        last = attempts[-1]
        results[run_id] = {
            "status": last["status"],
            "reason": last["reason"],
            "partial": last["partial"],
            "counted": counted(last["status"], last["calls"]),
            "attempts": attempts,
            "findings": [f for a in attempts for c in a["calls"] for f in c["findings"]],
        }
    return results


def start_context(results: dict, jobs: list):
    """Start context of an arm over the calls of the last attempts: sizes, measured and unmeasured calls."""
    sizes = [
        c["review_result"]["start_record"].get("start_context_chars")
        for job in jobs
        for c in results[job["run_id"]]["attempts"][-1]["calls"]
        if (c.get("review_result") or {}).get("start_record")
    ]
    if not sizes:
        return None
    seen = [x for x in sizes if x is not None]
    return {
        "chars_min": min(seen) if seen else None,
        "chars_max": max(seen) if seen else None,
        "calls_measured": len(seen),
        "calls_unmeasured": len(sizes) - len(seen),
    }


def _check_probes_form(path: Path, data) -> None:
    """The part of ``probes.json`` that ``probe_summary`` and the report read, before anything indexes it: an object
    with ``applicable`` a bool and ``passed`` a bool or null; not applicable: ``reason`` text or null; applicable:
    ``isolation_hash`` text or null and ``isolation`` and ``bait`` objects whose ``passed`` is a bool or null and whose
    ``reason`` is text or null (the form ``probes.not_applicable`` and ``probes.run_probes`` write)."""

    def flag(value):
        return value is None or isinstance(value, bool)

    def text(owner, key):
        return key in owner and (owner[key] is None or isinstance(owner[key], str))

    if (
        not isinstance(data, dict)
        or not isinstance(data.get("applicable"), bool)
        or "passed" not in data
        or not flag(data["passed"])
    ):
        raise ValueError(f"{path.name}: must be an object with a bool 'applicable' and 'passed' a bool or null")
    if not data["applicable"]:
        if not text(data, "reason"):
            raise ValueError(f"{path.name}: reason must be text or null")
        return
    if not text(data, "isolation_hash"):
        raise ValueError(f"{path.name}: isolation_hash must be text or null")
    for key in ("isolation", "bait"):
        part = data.get(key)
        if not isinstance(part, dict) or "passed" not in part or not flag(part["passed"]) or not text(part, "reason"):
            raise ValueError(
                f"{path.name}: {key} must be an object with 'passed' a bool or null and 'reason' text or null"
            )


def probe_summary(exp_dir: Path):
    """The part of ``probes.json`` the report shows (``None`` without the file)."""
    path = exp_dir / "probes.json"
    if not path.is_file():
        return None
    data = _read_checked(path)
    _check_probes_form(path, data)
    if not data["applicable"]:
        return {k: data[k] for k in ("applicable", "passed", "reason")}
    return {
        "applicable": True,
        "passed": data["passed"],
        "isolation_hash": data["isolation_hash"],
        "isolation": {k: data["isolation"][k] for k in ("passed", "reason")},
        "bait": {k: data["bait"][k] for k in ("passed", "reason")},
    }


def session_coverage(results: dict) -> dict:
    """Session links over all attempts: every call with a start record expects one, whatever its guest tool.

    A call without link data (linking not done or interrupted) counts as ``unlinked`` in the
    denominator; ``expected`` 0 means that no call has a start record.
    """
    out = dict.fromkeys(("expected", "linked", "missing", "ambiguous", "skipped", "unlinked"), 0)
    for r in results.values():
        for a in r["attempts"]:
            stored = {c["call_id"]: c["status"] for c in (a["session_link"] or {}).get("calls", [])}
            for call in a["calls"]:
                if isinstance((call.get("review_result") or {}).get("start_record"), dict):
                    out["expected"] += 1
                    out[stored.get(call["call_id"], "unlinked")] += 1
    return out


def check_further_defects(asg_name: str, assignments: list, plan: dict, results: dict, refs: dict) -> None:
    """Every further defect (``further_defect_ids``) of every submitted assignment is a defect of the reference of the
    case its finding belongs to, also for a finding of a replaced first attempt that is not counted (``_score_job``
    only sees the assignments of counted findings). A refusal is a ``ValueError`` naming the file ``asg_name``, the
    finding, the field and the case; so is a case without a reference (there is nothing to check against)."""
    case_of = {f["finding_id"]: job["case_id"] for job in plan["jobs"] for f in results[job["run_id"]]["findings"]}
    for a in assignments:
        if not a.get(FURTHER):
            continue
        reference = refs.get(case_of[a["finding_id"]])
        if reference is None:
            raise ValueError(
                f"{asg_name}: {a['finding_id']}: cannot check {FURTHER} without a reference for case "
                f"{_shown(case_of[a['finding_id']])}"
            )
        known = {d["defect_id"] for d in reference["defects"]}
        for defect in a[FURTHER]:
            if defect not in known:
                raise ValueError(
                    f"{asg_name}: {a['finding_id']}: {FURTHER} names {_shown(defect)}, which is no "
                    f"defect of the reference of case {_shown(case_of[a['finding_id']])}"
                )


def _score_job(
    job: dict, r: dict, refs: dict, assignments: list, asg_name: str = "assignments.json"
) -> tuple[dict, dict, dict]:
    """Case entry, operative entry and run entry (all attempts) of one plan job. ``further_units`` of the case entry
    is the number of further defects its counted findings name. A refusal of the counting names the assignments file
    ``asg_name`` (the findings and the reference were checked before)."""
    ids = {f["finding_id"] for f in r["counted"]}
    mine = [a for a in assignments if a["finding_id"] in ids]
    try:
        per_mode = {m: counts(r["counted"], refs[job["case_id"]], mine, m) for m in COUNTING_MODE}
    except KeyError as exc:  # the key is the case id of the plan: shown safely, never by its own repr
        raise ValueError(f"plan.json: {job['run_id']}: no reference for case {_shown(job['case_id'])}") from exc
    except ValueError as exc:  # our own message (text): its repr is safe
        raise ValueError(f"{asg_name}: {job['run_id']}: {exc!r}") from exc
    quality = r["status"] == "completed" or r["partial"]
    case = {
        "case_id": job["case_id"],
        "run_id": job["run_id"],
        "repetition": job["repetition"],
        "reference_version": refs[job["case_id"]]["reference_version"],
        "run_status": r["status"],
        "quality_counted": quality,
        **per_mode,
        "further_units": further_units(mine),
    }
    planned = {
        "run_id": job["run_id"],
        "case_id": job["case_id"],
        "variant": job["arm"],
        "run_status": r["status"],
        "expected": per_mode["course"]["expected"],
        "hits": per_mode["course"]["hits"] if quality else None,
        "partial": r["partial"],
    }
    run = {
        "run_id": job["run_id"],
        "case_id": job["case_id"],
        "repetition": job["repetition"],
        "pair_id": job["pair_id"],
        "status": r["status"],
        "attempts": [{k: a[k] for k in ("attempt", "status", "reason", "effort")} for a in r["attempts"]],
    }
    return case, planned, run


def _score_arm(
    arm: str, plan: dict, results: dict, refs: dict, assignments: list, asg_name: str = "assignments.json"
) -> tuple[dict, list]:
    """Scores of one arm and its gaps (runs without ``completed``)."""
    jobs = [j for j in plan["jobs"] if j["arm"] == arm]
    parts = [_score_job(j, results[j["run_id"]], refs, assignments, asg_name) for j in jobs]
    cases, planned, runs = ([p[i] for p in parts] for i in range(3))
    gaps = [
        {
            "case_id": j["case_id"],
            "arm": arm,
            "repetition": j["repetition"],
            "run_id": j["run_id"],
            "status": results[j["run_id"]]["status"],
            "reason": results[j["run_id"]]["reason"],
        }
        for j in jobs
        if results[j["run_id"]]["status"] != "completed"
    ]
    blocks = [
        {
            "repetition": n,
            "course": _sum([k["course"] for k in cases if k["repetition"] == n]),
            "contract": _sum([k["contract"] for k in cases if k["repetition"] == n]),
        }
        for n in sorted({k["repetition"] for k in cases})
    ]
    first = [results[j["run_id"]]["attempts"][0]["status"] for j in jobs if j["applicable"]]
    retried = [results[j["run_id"]] for j in jobs if len(results[j["run_id"]]["attempts"]) == 2]
    return {
        "variant": arm,
        "reviewer": plan.get("reviewer", REVIEWER),
        "operative": operative_summary(planned),
        "course": course_metrics(_sum([k["course"] for k in cases])),
        "further_units": sum(k["further_units"] for k in cases),
        "contract": contract_metrics(_sum([k["contract"] for k in cases])),
        "spread": spread(blocks),
        "retries": {
            "first_failures": sum(x != "completed" for x in first),
            "retried": len(retried),
            "recovered": sum(r["status"] == "completed" for r in retried),
        },
        "start_context": start_context(results, jobs),
        "runs": runs,
        "cases": cases,
    }, gaps


def score_all(project_root, experiment=None, references=None, assignments=None) -> dict:
    """Count both counting modes per arm and case against the plan; write ``scores.json``. ``assignments``: the list of
    the file ``assignments.json`` of the experiment, if the caller has read it already (it is then not read again)."""
    s = load_settings(project_root)
    exp_dir = experiment_dir(s, experiment)
    scores = _build_scores(
        s, exp_dir, reference_dir(s, references), exp_dir / "assignments.json", assignments=assignments
    )[0]
    write_json(exp_dir / "scores.json", scores, allow_nan=False)  # nothing infinite or NaN reaches the file
    return scores


def _build_scores(
    s: dict,
    exp_dir: Path,
    ref_dir: Path,
    assignments_file,
    parser: str = "1.0",
    reevaluate: bool = False,
    assignments=None,
) -> tuple[dict, dict, dict, dict]:
    """Scores, plan, references and results. ``reevaluate``: another reference version is allowed, but the
    assignments must decide every finding of the selected run files (addendum 1.2, no. 3). ``assignments``: the list
    already read from ``assignments_file`` (the file is then not read here; the name is only for messages)."""
    plan = _read_checked(exp_dir / "plan.json")
    check_plan("plan.json", plan)  # before the first use (reference versions, results, arms)
    refs = load_references(ref_dir)
    if reevaluate:
        absent = sorted({j["case_id"] for j in plan["jobs"]} - set(refs))
        if absent:
            raise ValueError(f"plan.json: no reference in {ref_dir} for case(s) {absent}")
    else:
        check_reference_versions(plan, refs)
    if assignments is None:
        assignments = load_assignments(assignments_file)
    results = load_results(exp_dir, plan, parser, strict=reevaluate)  # a package never relabels the parser version
    known = {f["finding_id"] for r in results.values() for f in r["findings"]}
    unknown = sorted({a["finding_id"] for a in assignments} - known)
    if unknown:
        raise ValueError(f"{Path(assignments_file).name}: assignments for unknown findings {unknown}")
    check_further_defects(Path(assignments_file).name, assignments, plan, results, refs)
    if reevaluate:
        chosen = {f["finding_id"] for r in results.values() for c in r["attempts"][-1]["calls"] for f in c["findings"]}
        undecided = sorted(chosen - {a["finding_id"] for a in assignments})
        if undecided:
            raise ValueError(f"{Path(assignments_file).name}: no assignment for finding(s) {undecided}")
    scored = [_score_arm(arm, plan, results, refs, assignments, Path(assignments_file).name) for arm in plan["arms"]]
    gaps = [g for _, arm_gaps in scored for g in arm_gaps]
    scores = {
        "experiment": {
            "experiment_id": plan["experiment_id"],
            **EXPERIMENT,
            "repetitions": plan["repetitions"],
            "case_count": len({j["case_id"] for j in plan["jobs"]}),
            "case_classes": plan["case_classes"],
            "complete": not gaps,
            "gaps": gaps,
            "probes": probe_summary(exp_dir),
            "session_coverage": session_coverage(results),
        },
        "arms": [arm for arm, _ in scored],
    }
    return scores, plan, refs, results


def _reference_hash(ref_dir: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(ref_dir.glob("*.json")):
        digest.update(path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def _canonical(where, value) -> str:
    """The canonical JSON text of a version (keys sorted); a value that cannot be written as JSON (nested beyond the
    encoder) is a ``ValueError`` naming ``where``."""
    try:
        return json.dumps(value, sort_keys=True)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError(f"{where}: reference_version cannot be compared ({type(exc).__name__})") from exc


def _version_key(where, value):
    """A version as a key of a set: a list or an object by its canonical JSON text, any other value by itself (so the
    versions of every package written before F1R4-3 compare as they did)."""
    return ("json", _canonical(where, value)) if isinstance(value, (list, dict)) else value


def evaluate(project_root, experiment, references, assignments, eval_id: str, parser: str = "1.0") -> dict:
    """Write the immutable evaluation package ``evaluations/<eval_id>.json`` (+ ``.scores.json``, ``.report.md``).

    No model call. The package names reference folder, version and hash, assignment file and hash, rule,
    parser and the selected run file per run (addendum 1.2, no. 3 and 7). ``scores.json`` and ``report.md``
    of the experiment stay as they are; an existing ``eval_id`` is a ``ValueError``.
    """
    if not isinstance(eval_id, str) or not _ID.fullmatch(eval_id):
        raise ValueError(f"eval: not usable as a file name: {_shown(eval_id)}")
    if parser not in PARSER_VERSIONS:
        raise ValueError(f"parser: must be one of {list(PARSER_VERSIONS)}, got {_shown(parser)}")
    s = load_settings(project_root)
    exp_dir = experiment_dir(s, experiment)
    folder = exp_dir / "evaluations"
    paths = [folder / f"{eval_id}{ext}" for ext in (".json", ".scores.json", ".report.md")]
    if any(p.exists() for p in paths):
        raise ValueError(f"evaluation {_shown(eval_id)} exists already in {folder}, it is never overwritten")
    ref_dir, asg = reference_dir(s, references).resolve(), Path(assignments).resolve()
    asg_bytes = read_assignments_bytes(asg)  # one read: the assignments that are scored are the bytes that are hashed
    scores, plan, refs, results = _build_scores(
        s, exp_dir, ref_dir, asg, parser, True, assignments=parse_assignments(asg_bytes, asg)
    )
    # one version over the references of the experiment (F1R4-3): the writer takes reference_version unchecked from the
    # reference files, so a list or an object is a valid version as well; it is compared by its canonical JSON text,
    # every other value by itself as before
    versions = {}
    for job in plan["jobs"]:
        value = refs[job["case_id"]]["reference_version"]
        versions.setdefault(_version_key(ref_dir, value), value)
    if len(versions) != 1:
        shown = sorted(_canonical(ref_dir, v) for v in versions.values())
        raise ValueError(f"{ref_dir}: the references of the experiment carry several versions {shown}")
    version, asg_hash = next(iter(versions.values())), hashlib.sha256(asg_bytes).hexdigest()
    label = f"{exp_dir.name}, evaluation {eval_id}: reference {version}, assignments {asg_hash[:8]}, parser {parser}"
    scores["evaluation"] = {"evaluation_id": eval_id, "label": label}
    from modelledger.pipeline import coverage  # late: pipeline imports this module

    report = f"{label}\n\n" + render_report({**scores, "coverage": coverage(s["ledger_path"], exp_dir)})
    package = {
        "evaluation_id": eval_id,
        "experiment_id": plan["experiment_id"],
        "label": label,
        "written_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "reference_dir": str(ref_dir),
        "reference_version": version,
        "reference_hash": _reference_hash(ref_dir),
        "assignments_file": str(asg),
        "assignments_hash": asg_hash,
        "assignment_rule": ASSIGNMENT_RULE,
        "parser": parser,
        "runs": [{"run_id": j["run_id"], "file": results[j["run_id"]]["attempts"][-1]["file"]} for j in plan["jobs"]],
        "scores_file": paths[1].name,
        "report_file": paths[2].name,
    }
    texts = {}  # the package last
    for path, data in ((paths[1], scores), (paths[2], report), (paths[0], package)):
        try:  # nothing infinite or NaN reaches a package file
            texts[path] = (
                data if isinstance(data, str) else json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)
            )
        except ValueError as exc:
            raise ValueError(f"{path.name}: not written, a value is not a finite number ({exc})") from exc
    # every text and its UTF-8 bytes are made before the folder is made and the first file is opened (F1R4-1): a text
    # that cannot be encoded is a ValueError naming its file, no package file and no folder comes into being
    blobs = {path: encoded(path, text if text.endswith("\n") else text + "\n") for path, text in texts.items()}
    folder.mkdir(exist_ok=True)
    for path, data in blobs.items():
        with open(path, "xb") as handle:
            handle.write(data)
    return package
