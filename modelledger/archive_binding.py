"""Binding of an archived plan to the evidence of its runs (recheck and reparse, package D).

A recheck or a reparse takes the reviewer data, the hashes and the recipes from ``plan.json``. The adapter that wrote
the plan may be gone, so nothing is computed again from the present settings. Every planned value is compared with what
the run left behind independently of the plan: the start record and the input in the run file, ``probes.json`` and the
ledger rows named in ``ledger-lines.json``. A difference, or a planned value without any evidence, is a ``ValueError``;
the callers check before their first write.
"""

import hashlib
import json
from pathlib import Path

from modelledger import pipeline
from modelledger.contracts import ARMS, REVIEW_RESULT_USAGE_FIELDS, same
from modelledger.scoring import REVIEWER, historic_case, ledger_rows, read_json

EFFORT_SETTING = "model_reasoning_effort="
PLAN_KEYS = ("cli_version", "isolation_hash", "recipes", "reviewer")
REVIEWER_KEYS = ("kind", "provider", "model", "effort")
JOB_KEYS = ("case_id", "arm", "repetition", "pair_id", "input_hash", "reference_version")
# what a new run row says about the run apart from its outcome and times
RUN_ROW_FIELDS = (
    "experiment_id",
    "case_id",
    "case_version",
    "area",
    "reference_version",
    "variant",
    "repetition",
    "pair_id",
    "reviewer_provider",
    "reviewer_model",
    "reviewer_effort",
    "recipe_version",
)
# the same for an effort row: which call it is, its session and what it used
EFFORT_ROW_FIELDS = (
    "run_id",
    "role",
    "session_ref",
    "provider",
    "retry",
    "price_version",
    "currency",
    "cost",
    *REVIEW_RESULT_USAGE_FIELDS,
)


def _bind(where: str, name: str, planned, evidence) -> None:
    """``planned`` equals every piece of evidence, and there is at least one; else ValueError."""
    seen = [value for value in evidence if value is not None]
    if not seen:
        raise ValueError(f"{where}: no archived evidence for {name} {planned!r} of the plan")
    for value in seen:
        if not same(value, planned):
            raise ValueError(f"{where}: {name} is {planned!r} in the plan, the archived evidence says {value!r}")


def _require(where: str, planned: dict, keys: tuple) -> None:
    """A missing key is not an empty planned value."""
    missing = [key for key in keys if key not in planned]
    if missing:
        raise ValueError(f"{where}: missing {', '.join(missing)}")


def require_planned_keys(plan: dict, jobs: list) -> None:
    """The keys a recheck or reparse reads from ``plan`` and the affected ``jobs`` exist; called before any use."""
    _require("plan.json", plan, PLAN_KEYS)
    _require("plan.json: reviewer", plan["reviewer"], REVIEWER_KEYS)
    for job in jobs:
        _require(f"plan.json: {job['run_id']}", job, JOB_KEYS)


def _split(argv) -> list:
    """An archived command line with every ``--option=value`` as two arguments."""
    out: list = []
    for a in argv or []:
        out += a.split("=", 1) if isinstance(a, str) and a.startswith("--") else [a]
    return out


def _argument(argv, names: tuple) -> list:
    """The values that follow one of the options ``names`` in an archived command line."""
    argv = _split(argv)
    return [value for option, value in zip(argv, argv[1:], strict=False) if option in names]


def _models(argv) -> list:
    """The model of a command line. ``-m`` counts only without ``--model``: it is the short form of codex, but the
    command ``python -m modelquorum`` names a module with it."""
    return _argument(argv, ("--model",)) or _argument(argv, ("-m",))


def _efforts(argv) -> list:
    settings = [
        a[len(EFFORT_SETTING) :].strip(" \"'")
        for a in _split(argv)
        if isinstance(a, str) and a.startswith(EFFORT_SETTING)
    ]
    return _argument(argv, ("--effort", "--thinking")) + settings


def _kind(record: dict):
    """The reviewer kind of a start record; the records of the first Claude adapter carry ``init`` but no kind."""
    return record.get("reviewer_kind") or ("claude_cli" if record.get("init") else None)


def _archived_input_hash(data: dict, job: dict, operation: bool):
    """The input hash of the plan, computed from the inputs in the run file; ``None`` if an input is missing."""
    inputs = {call["role"] or "general": call.get("reviewer_input") for call in data["calls"]}
    roles = [role or "general" for role in ARMS[job["arm"]]["roles"] or [None]] if not operation else ["general"]
    if set(inputs) != set(roles) or not all(inputs.values()):
        return None
    text = json.dumps(inputs["general"] if operation else inputs, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8", errors="backslashreplace")).hexdigest()


def _check_reviewer(where: str, plan: dict, calls: list, rows: list) -> None:
    info = plan["reviewer"]
    results = [call["review_result"] for call in calls]
    records = [result.get("start_record") for result in results]
    if info.get("kind") == "replay" and not any(records):  # replay files start nothing: the fixed data is the evidence
        _bind(where, "reviewer", info, [{"kind": "replay", **REVIEWER}])
        return
    for record in (record or {} for record in records):
        _bind(where, "reviewer kind", info["kind"], [_kind(record)])
        _bind(where, "reviewer model", info["model"], _models(record.get("argv")))
        _bind(where, "reviewer effort", info["effort"], _efforts(record.get("argv")))
    _bind(
        where,
        "reviewer provider",
        info["provider"],
        [result.get("provider") for result in results] + [row.get("reviewer_provider") for row in rows],
    )
    _bind(where, "reviewer effort", info["effort"], [row.get("reviewer_effort") for row in rows])


def _check_environment(where: str, plan: dict, arm: str, calls: list, probe: dict, may_be_empty: bool) -> None:
    """CLI version, isolation hash and recipes. Empty planned values are valid only where the run never had them
    (an operation, replay files)."""
    records = [call["review_result"].get("start_record") or {} for call in calls]
    versions = [
        (record.get("init") or {}).get("claude_code_version") or record.get("cli_version") for record in records
    ]
    if not (may_be_empty and plan["cli_version"] is None):
        _bind(where, "cli_version", plan["cli_version"], versions + [probe.get("cli_version")])
    if not (may_be_empty and plan["isolation_hash"] is None):
        _bind(
            where,
            "isolation_hash",
            plan["isolation_hash"],
            [record.get("isolation_hash") for record in records] + [probe.get("isolation_hash")],
        )
    _check_recipes(where, plan, arm, calls, may_be_empty)


def _recipe(call: dict):
    return ((call.get("review_result") or {}).get("start_record") or {}).get("recipe_version")


def _answered(call: dict) -> bool:
    """The guest completed the call under the planned recipe; its answer may be one that the parser could not read."""
    return call["status"] == "completed" or str(call.get("abort_reason") or "").startswith("unparsable answer")


def _check_recipes(where: str, plan: dict, arm: str, calls: list, may_be_empty: bool) -> None:
    if may_be_empty and not plan["recipes"]:
        return
    for call in calls:
        key = pipeline._instruction_key(arm, call["role"])
        _bind(where, f"recipe {key}", plan["recipes"].get(key), [_recipe(call)])


def _check_job(where: str, settings: dict, exp_dir: Path, job: dict, data: dict, rows: list, operation: bool) -> None:
    """Case version, area, input hash and reference version of one run. A run that stopped before its calls left no
    input; it has nothing to recheck or reparse, so only its input hash stays unchecked."""
    run_rows = [row for row in rows if row["record_type"] == "run" and row.get("run_id") == job["run_id"]]
    case_rows = [row for row in rows if row["record_type"] == "case" and row.get("case_id") == job["case_id"]]
    for field, planned in historic_case(settings, exp_dir, job).items():
        _bind(where, field, planned, [row.get(field) for row in run_rows + case_rows])
    if data["calls"]:
        _bind(where, "input_hash", job["input_hash"], [_archived_input_hash(data, job, operation)])
    reference_rows = [row for row in rows if row["record_type"] == "reference" and row.get("case_id") == job["case_id"]]
    versions = [row.get("reference_version") for row in run_rows + reference_rows]
    if not (operation and job.get("reference_version") is None and not any(versions)):
        _bind(where, "reference_version", job.get("reference_version"), versions)


def _check_run_row(where: str, settings: dict, plan: dict, exp_dir: Path, job: dict, data: dict, rows: list) -> None:
    """The run row that plan and run file give now equals the archived one, outcome and times apart. The recheck and the
    reparse book their row the same way, so a value changed in either file cannot reach the ledger. The archived row is
    the one of the same session: a retried run has one row per attempt."""
    built: list = []
    case = {"case_id": job["case_id"], **historic_case(settings, exp_dir, job)}
    pipeline._put_run_row(
        built.append,
        {"info": plan["reviewer"], "exp_dir": exp_dir},
        case,
        job,
        job,
        data["calls"],
        (data["run_status"], data["abort_reason"], data["partial"]),
    )
    _equal_rows(
        where,
        "run",
        built[0],
        [old for old in rows if old.get("session_ref") == built[0]["session_ref"]],
        RUN_ROW_FIELDS,
    )


def _check_effort_rows(where: str, plan: dict, job: dict, data: dict, calls: list, rows: list) -> None:
    """The same for the effort row of every call that is to change."""
    for call in calls:
        built: list = []
        pipeline._put_effort_row(built.append, {"info": plan["reviewer"]}, call, job["run_id"], data["attempt"])
        _equal_rows(
            f"{where}: {call['call_id']}",
            "effort",
            built[0],
            [old for old in rows if old["record_type"] == "effort" and old.get("call_id") == call["call_id"]],
            EFFORT_ROW_FIELDS,
        )


def _equal_rows(where: str, kind: str, row: dict, archived: list, fields: tuple) -> None:
    if not archived:
        raise ValueError(f"{where}: no archived {kind} row for the session {row['session_ref']!r} of the run file")
    for old in archived:
        for field in fields:
            if not same(old.get(field), row.get(field)):
                raise ValueError(
                    f"{where}: {field} would be booked as {row.get(field)!r}, the archived {kind} row says "
                    f"{old.get(field)!r}"
                )


def check_archive_binding(settings: dict, plan: dict, exp_dir: Path, affected: list) -> None:
    """Check the bindings of ``plan`` for ``affected``, a list of ``(job, run file data, calls to change)``. The job
    values are checked for every run of the plan that left a run file, the recipes for every answered call with a start
    record: a plan changed in one place is not trusted for the others."""
    if not affected:
        return
    operation = plan.get("comparison_kind") == "operation"
    may_be_empty = operation or plan["reviewer"].get("kind") == "replay"
    ledger_file, probes_file = Path(settings["ledger_path"]), exp_dir / "probes.json"
    rows = ledger_rows(ledger_file, exp_dir) if ledger_file.is_file() else []
    probe = read_json(probes_file) if probes_file.is_file() else {}
    for job in plan["jobs"]:
        for path in (exp_dir / "runs" / f"{job['run_id']}{attempt}.json" for attempt in ("", ".t2")):
            if path.is_file():
                where = f"plan.json: {job['run_id']}"
                _require(where, job, JOB_KEYS)
                data = read_json(path)
                _check_job(where, settings, exp_dir, job, data, rows, operation)
                _check_recipes(
                    where,
                    plan,
                    job["arm"],
                    [call for call in data["calls"] if _answered(call) and _recipe(call)],
                    may_be_empty,
                )
    for job, data, calls in affected:
        where = f"plan.json: {job['run_id']}"
        run_rows = [row for row in rows if row["record_type"] == "run" and row.get("run_id") == job["run_id"]]
        _check_reviewer(where, plan, calls, run_rows)
        _check_environment(where, plan, job["arm"], calls, probe, may_be_empty)
        _check_run_row(where, settings, plan, exp_dir, job, data, run_rows)
        _check_effort_rows(where, plan, job, data, calls, rows)
