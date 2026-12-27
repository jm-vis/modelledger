"""Operation: stored reviews of the house as measured runs, and the assessment of their findings (P3c).

    python -m modelledger assess --project <folder> --experiment <op-id> --assignments <file>

The command ``review`` that made these experiments was removed in package D; its experiments stay readable. ``assess``
adds one finding row per finding with the assessment (addendum 1.2, no. 4); earlier rows stay. A review whose result
never arrived is closed as ``aborted`` by ``score``.
"""

import os
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from modelledger import ledger, pipeline
from modelledger import settings as cfg
from modelledger.contracts import FIELDS, new_record
from modelledger.findings import PARSER_VERSION, operation_verdict
from modelledger.matching import FURTHER, further_units, load_assignments
from modelledger.scoring import experiment_dir, job_state, latest_findings, ledger_rows, read_json
from modelledger.scoring import write_json_atomic as write_json  # every file here is a mark a resume relies on

ARM = "house_operation"
SLACK_S = 60  # added to the reviewer time limit before a result-less review counts as aborted
UNPLANNED_AGE_S = 3600  # minimum age of an experiment row without a readable plan (no time limit of its own is known)
PLAN_MISSING = "plan missing: reviewer, time limit and work tree of the run are unknown"
_COMMIT = re.compile(r"\b[0-9a-f]{7,40}\b", re.IGNORECASE)
_OP_ID = re.compile(r"op-\d{8}T\d{6}Z-[0-9a-f]{6}")


def _now() -> str:
    return pipeline._now()


def _readable(path):
    """The content of a JSON mark, or None when it is missing or cannot be read (a partly written file)."""
    try:
        return read_json(path)
    except (FileNotFoundError, ValueError):
        return None


def _check_commit(workdir, commit: str) -> bool:
    """``commit`` is a commit of the work tree (git reads only)."""
    return (
        not commit.startswith("-")
        and subprocess.run(
            ["git", "-C", str(workdir), "cat-file", "-e", f"{commit}^{{commit}}"], capture_output=True
        ).returncode
        == 0
    )


def is_operation(exp_dir: Path) -> bool:
    plan = _readable(Path(exp_dir) / "plan.json")
    return isinstance(plan, dict) and plan.get("comparison_kind") == "operation"


def _inside(path, root) -> bool:
    path, root = Path(os.path.realpath(path)), Path(os.path.realpath(root))
    return path == root or root in path.parents


_MARKS = ("plan.json", "ledger-lines.json", "ledger-lines.json.lock", "runs", "raw", "evidence", "reparse")


def _experiment_targets(exp_dir: Path) -> list:
    """What a closer or a reparse writes in an experiment folder, checked as resolved paths (a link in any
    parent counts): the fixed marks, the files derived from the op-id (``raw/<call_id>/call.json``,
    ``runs/<run_id>.json``, ``.p11.json``, ``reparse/<run_id>.json``) with their ``.broken`` names, and every entry
    that already lies in ``raw/``, ``runs/`` or ``reparse/`` (a link one level down)."""
    exp_dir = Path(exp_dir)
    run_id = f"{exp_dir.name}__{ARM}__r1"
    derived = [
        exp_dir / "raw" / f"{run_id}__general__t1",
        exp_dir / "raw" / f"{run_id}__general__t1" / "call.json",
        exp_dir / "runs" / f"{run_id}.json",
        exp_dir / "runs" / f"{run_id}.p11.json",
        exp_dir / "reparse" / f"{run_id}.json",
        exp_dir / "plan.json",
        exp_dir / "ledger-lines.json",
    ]
    present = [
        p for name in ("raw", "runs", "reparse") if (exp_dir / name).is_dir() for p in (exp_dir / name).iterdir()
    ]
    return (
        [exp_dir]
        + [exp_dir / name for name in _MARKS]
        + derived
        + present
        + [p.with_name(p.name + ".broken") for p in derived]
    )


def _ledger_targets(s: dict) -> list:
    return [s["out_dir"], s["ledger_path"], Path(str(s["ledger_path"]) + ".lock")]


def _job(op_id: str, area: str, input_hash) -> dict:
    return {
        "run_id": f"{op_id}__{ARM}__r1",
        "case_id": op_id,
        "arm": ARM,
        "repetition": 1,
        "pair_id": f"{op_id}__r1",
        "roles": [],
        "applicable": True,
        "reason": None,
        "input_hash": input_hash,
        "case_version": "1",
        "area": area,
        "reference_version": None,
    }


# --- the ledger lines of an experiment: one lock, rows first, the run file last ---------------------------------

LOCK_WAIT_S = 30


def _lock(exp_dir: Path):
    """The lock of the experiment's ``ledger-lines.json`` (the lock primitive of the ledger, one file per experiment):
    held around every read-append-write of that file, so that concurrent closers lose no line."""
    return ledger.prozesssperre.zielsperre(Path(exp_dir) / "ledger-lines.json.lock", LOCK_WAIT_S)


def _append_held(s: dict, exp_dir: Path, rec: dict) -> None:
    """Append ``rec`` to the ledger and its hash to ``ledger-lines.json`` (atomic replace); the lock is held."""
    path = Path(exp_dir) / "ledger-lines.json"
    lines = read_json(path) if path.exists() else []
    lines.append(ledger.append(s["ledger_path"], rec))
    write_json(path, lines)


def _set_aside(path: Path, notes: list) -> None:
    """An unreadable mark (a partly written file of an older writer) is moved aside as ``<name>.broken`` (kept as
    evidence) and counts as missing; the reason goes into ``notes``. The experiment lock is held."""
    if Path(path).is_file() and _readable(path) is None:
        os.replace(path, Path(path).with_name(Path(path).name + ".broken"))
        notes.append(f"{Path(path).name} was unreadable, kept as {Path(path).name}.broken")


def _belongs(row: dict, op_id: str) -> bool:
    """A ledger row of the operation experiment ``op_id``: every id of its rows starts with the op-id."""
    return op_id in (row.get("experiment_id"), row.get("case_id")) or str(row.get("run_id") or "").startswith(
        op_id + "__"
    )


def _repair_index(s: dict, exp_dir: Path, notes: list) -> None:
    """Bring ``ledger-lines.json`` up to the ledger before anything is appended (the lock is held): a row of this
    experiment that is in the ledger but not in the index (a stop between ``ledger.append`` and the index write) gets
    its entry; a missing or unreadable index is rebuilt from the ledger. So a resumed close finds every booked row."""
    path, ledger_file = Path(exp_dir) / "ledger-lines.json", Path(s["ledger_path"])
    _set_aside(path, notes)
    have = _readable(path) or []
    rows = ledger.read_records(ledger_file) if ledger_file.is_file() else []
    known = set(have)
    missing = [r["line_hash"] for r in rows if _belongs(r, Path(exp_dir).name) and r["line_hash"] not in known]
    if missing:
        write_json(path, have + missing)
        notes.append(f"ledger-lines.json: {len(missing)} booked row(s) added from the ledger")


def record(s: dict, exp_dir: Path, rec: dict) -> None:
    """Append one row of the experiment under its lock."""
    Path(exp_dir).mkdir(parents=True, exist_ok=True)
    with _lock(exp_dir):
        _append_held(s, exp_dir, rec)


def _key(rec: dict) -> tuple:
    return rec["record_type"], rec.get("finding_id") or rec.get("call_id") or rec.get("run_id")


def _book(s: dict, exp_dir: Path, plan: dict, calls: list, state: tuple, path: Path) -> None:
    """Append the run, finding and effort rows of a result that are not yet in the ledger lines of the experiment
    (so that a resumed booking adds only what is missing). The experiment lock is held."""
    job, rows = plan["jobs"][0], []
    ctx = {"exp_dir": exp_dir, "info": plan["reviewer"], "planned_at": plan["written_at"]}
    pipeline._put_run_row(
        rows.append,
        ctx,
        {"case_id": job["case_id"], "case_version": "1", "area": job["area"]},
        {"reference_version": None},
        job,
        calls,
        state,
    )
    if calls:
        pipeline._put_call_rows(rows.append, ctx, {}, job, calls, state, path, 1, with_context=False)
    have = {_key(r) for r in ledger_rows(s["ledger_path"], exp_dir)}
    for rec in rows:
        if _key(rec) not in have:
            _append_held(s, exp_dir, rec)


def _run_file(plan: dict, calls: list, state: tuple) -> dict:
    job = plan["jobs"][0]
    link = (
        {"status": "pending", "reason": "not yet linked", "calls": []}
        if calls
        else {"status": "skipped", "reason": "no call"}
    )
    return {
        "run_id": job["run_id"],
        "experiment_id": plan["experiment_id"],
        "case_id": job["case_id"],
        "arm": ARM,
        "repetition": 1,
        "pair_id": job["pair_id"],
        "attempt": 1,
        "run_status": state[0],
        "abort_reason": state[1],
        "partial": state[2],
        "parser_version": PARSER_VERSION,
        "calls": calls,
        "session_link": link,
    }


def _planless(exp: dict, rows: list) -> dict:
    """The stand-in plan of an experiment whose ``plan.json`` is missing or unreadable although its experiment row is in
    the ledger. Nothing of the original plan is known and nothing is taken from the current settings: no reviewer, no
    time limit, no work tree; the run is closed as ``aborted`` with ``PLAN_MISSING``."""
    case = next((r for r in rows if r["record_type"] == "case"), None) or {}
    op_id, given = exp["experiment_id"], exp["constraints"] or {}
    return {
        "experiment_id": op_id,
        "comparison_kind": "operation",
        "package": given.get("package"),
        "round": given.get("round"),
        "title": case.get("task") or op_id,
        "base_revision": case.get("base_revision"),
        "workdir": None,
        "timeout_s": None,
        "arms": [ARM],
        "repetitions": 1,
        "written_at": exp["written_at"],
        "case_classes": [],
        "reviewer": {"kind": None, "provider": None, "model": None, "effort": None},
        "cli_version": None,
        "isolation_hash": None,
        "recipes": {},
        "jobs": [_job(op_id, case.get("area") or "unassigned", None)],
        "reconstructed": True,
        "plan_missing": True,
    }


def _old_enough(plan: dict, min_age_s) -> bool:
    age = (datetime.now(UTC) - datetime.fromisoformat(plan["written_at"])).total_seconds()
    if min_age_s is not None:
        return age >= min_age_s
    return age >= (plan["timeout_s"] + SLACK_S if plan.get("timeout_s") is not None else UNPLANNED_AGE_S)


def _staged(exp_dir: Path, plan: dict, notes: list) -> tuple:
    """The calls and the state a close books: the staged ``call.json`` of the reviewer, else ``aborted``."""
    job = plan["jobs"][0]
    if plan.get("plan_missing"):
        return [], ("aborted", PLAN_MISSING, False)
    staged = exp_dir / "raw" / f"{job['run_id']}__general__t1" / "call.json"
    _set_aside(staged, notes)
    calls = [read_json(staged)] if staged.is_file() else []
    return calls, (
        job_state(job, calls, 1)
        if calls
        else ("aborted", "no result: the process ended before the reviewer returned", False)
    )


def _settle_one(s: dict, exp_dir: Path, min_age_s) -> bool:
    notes = []
    _repair_index(s, exp_dir, notes)
    rows = ledger_rows(s["ledger_path"], exp_dir) if (exp_dir / "ledger-lines.json").is_file() else []
    exp = next((r for r in rows if r["record_type"] == "experiment" and r["comparison_kind"] == "operation"), None)
    if exp is None:
        return False
    plan = _readable(exp_dir / "plan.json") or _planless(exp, rows)
    path = exp_dir / "runs" / f"{plan['jobs'][0]['run_id']}.json"
    if _readable(path) is not None or not _old_enough(plan, min_age_s):
        return False
    _set_aside(exp_dir / "plan.json", notes)
    _set_aside(path, notes)
    calls, state = _staged(exp_dir, plan, notes)
    if plan.get("plan_missing"):
        write_json(exp_dir / "plan.json", plan)
    _book(s, exp_dir, plan, calls, state, path)
    write_json(path, _run_file(plan, calls, state) | ({"repaired": notes} if notes else {}))
    return True


def _candidates(folder: Path) -> list:
    """Experiment folders a closer looks at: an operation plan without a readable run file, or no readable plan and an
    operation id as folder name (a review that stopped before or while writing its plan)."""
    out = []
    for exp_dir in sorted(p for p in folder.iterdir() if p.is_dir()) if folder.is_dir() else []:
        plan = _readable(exp_dir / "plan.json")
        if isinstance(plan, dict) and plan.get("comparison_kind") == "operation":
            if _readable(exp_dir / "runs" / f"{plan['jobs'][0]['run_id']}.json") is None:
                out.append(exp_dir)
        elif plan is None and _OP_ID.fullmatch(exp_dir.name):
            out.append(exp_dir)
    return out


def _check_closer_targets(s: dict, exp_dir: Path) -> None:
    """Before a closer takes the lock (which writes already): the files it may write and the ledger do not lie in the
    work tree the plan of the experiment names."""
    plan = _readable(exp_dir / "plan.json")
    root = plan.get("workdir") if isinstance(plan, dict) else None
    for target in (_experiment_targets(exp_dir) + _ledger_targets(s)) if root else []:
        if _inside(target, root):
            raise ValueError(f"{target} lies in {root}: closing {exp_dir.name} would write to the work tree")


def settle_aborted(s: dict, min_age_s=None) -> list:
    """The run file is written last, after the outstanding result rows are booked. Under the lock
    of the experiment, the index is first repaired from the ledger (rows booked before a stop count once).
    """
    out = []
    for exp_dir in _candidates(s["out_dir"]):
        _check_closer_targets(s, exp_dir)
        with _lock(exp_dir):
            if _settle_one(s, exp_dir, min_age_s):
                out.append(exp_dir.name)
    return out


def write_assessments(s: dict, exp_dir: Path, assignments: list) -> dict:
    """Append one finding row per assignment whose assessment differs from the latest row of that finding in this
    experiment; findings without a row are skipped. The row carries ``defect_id`` only: the further defects of an
    assignment (``further_defect_ids``) have no field in the ledger and are not written; their number is returned as
    ``further_not_written``. Returns ``written``, ``unchanged``, ``skipped``, ``further_not_written``."""
    latest = latest_findings(ledger_rows(s["ledger_path"], exp_dir))
    out, now = dict.fromkeys(("written", "unchanged", "skipped"), 0), _now()
    out["further_not_written"] = further_units(assignments)
    for a in assignments:
        row = latest.get(a["finding_id"])
        change = {
            "assessment": a["assessment"],
            "assessed_by": a["decided_by"],
            "assessment_reason": a["reason"],
            "duplicate_of": a["duplicate_of"],
            "defect_id": a["defect_id"],
        }
        if row is None:
            out["skipped"] += 1
        elif all(row[k] == v for k, v in change.items()):
            out["unchanged"] += 1
        else:
            body = {k: row[k] for k in FIELDS["finding"]} | change | {"assessed_at": now}
            record(s, exp_dir, new_record("finding", **body))
            out["written"] += 1
    return out


def _check_assignments(plan: dict, assignments: list, findings: dict) -> None:
    ids = [a["finding_id"] for a in assignments]
    errors = [f"{i}: more than one assignment" for i in sorted({i for i in ids if ids.count(i) > 1})]
    errors += [f"{i}: not a finding of this experiment" for i in sorted(set(ids) - set(findings))]
    errors += [f"{i}: no assignment" for i in sorted(set(findings) - set(ids))]
    by_id = {a["finding_id"]: a for a in assignments}
    for fid, a in by_id.items():
        if a["defect_id"] is not None:
            errors.append(f"{fid}: defect_id must be null (the reference is built later from annotations)")
        if FURTHER in a and a[FURTHER] != []:
            errors.append(f"{fid}: {FURTHER} must be empty (there is no reference to check it against)")
        if a["assessment"] == "confirmed":
            match = _COMMIT.search(a["reason"])
            if not match or not _check_commit(plan["workdir"], match.group()):
                errors.append(f"{fid}: confirmed needs a commit of the work tree in the reason")
        elif a["duplicate_of"] is not None:
            errors.append(f"{fid}: duplicate_of only for confirmed")
        dup = a["duplicate_of"]
        if dup is not None and a["assessment"] == "confirmed":
            target = by_id.get(dup)
            if (
                dup == fid
                or target is None
                or target["assessment"] != "confirmed"
                or target["duplicate_of"] is not None
            ):
                errors.append(f"{fid}: duplicate_of {dup!r} must be another confirmed original finding")
    if errors:
        raise ValueError("invalid assignments: " + "; ".join(errors))


def assess(project, experiment, assignments_path) -> dict:
    """Assess every finding of one operation experiment (a new row each; earlier rows stay)."""
    s = cfg.load_settings(project)
    exp_dir = experiment_dir(s, experiment)
    if not is_operation(exp_dir):
        raise ValueError(f"{exp_dir.name}: not an operation experiment")
    plan, assignments = read_json(exp_dir / "plan.json"), load_assignments(assignments_path)
    with _lock(exp_dir):  # rows booked before a stop are in the index before any assessment row is appended
        _repair_index(s, exp_dir, [])
    findings = latest_findings(ledger_rows(s["ledger_path"], exp_dir))
    _check_assignments(plan, assignments, findings)
    done = write_assessments(s, exp_dir, assignments)
    n = 0
    while (exp_dir / ("assignments.json" if n == 0 else f"assignments.{n}.json")).exists():
        n += 1
    shutil.copyfile(assignments_path, exp_dir / ("assignments.json" if n == 0 else f"assignments.{n}.json"))
    return done


def write_experiment_assessments(project, experiment, assignments: list) -> dict:
    """``score --write-assessments`` for an experiment of phase 2: the assignments of the experiment (the list read
    from its ``assignments.json``, read once by the caller) go into the finding rows by the same rule (no commit is
    demanded; the defect id stays)."""
    s = cfg.load_settings(project)
    return write_assessments(s, experiment_dir(s, experiment), assignments)


def package_row(s: dict, exp_dir: Path) -> dict:
    """The facts of one operation experiment for the package report. A missing run file shows as ``open`` (still
    running, not closed yet, or an unreadable run file the next close repairs); ``aborted`` only comes from a run file
    that was written. A plan without reviewer (``plan missing``) shows the reviewer as ``unknown``."""
    plan = read_json(exp_dir / "plan.json")
    job = plan["jobs"][0]
    data = _readable(exp_dir / "runs" / f"{job['run_id']}.json")
    result = data["calls"][0]["review_result"] if data and data["calls"] else {}
    record = result.get("start_record") or {}
    booked = (exp_dir / "ledger-lines.json").is_file()
    rows = latest_findings(ledger_rows(s["ledger_path"], exp_dir) if booked else []).values()
    kinds = [r["assessment"] for r in rows]
    who = plan["reviewer"]
    return {
        "experiment_id": plan["experiment_id"],
        "package": plan["package"],
        "round": plan["round"],
        "reviewer": "/".join(str(who.get(k)) for k in ("provider", "model", "effort"))
        if who.get("provider")
        else "unknown",
        "recipe": record.get("recipe_version"),
        "area": job["area"],
        "run_status": data["run_status"] if data else "open",
        "abort_reason": data["abort_reason"] if data else None,
        # no reviewer result, no observed start: the plan time is not a start (it stays under its own name)
        "started_at": result.get("started_at") or "not_observed",
        "planned_at": plan["written_at"],
        "finished_at": result.get("finished_at"),
        "severities": {k: sum(r["severity"] == k for r in rows) for k in ("high", "medium", "low")},
        "verdict": operation_verdict(result.get("text")),
        "assessment": {
            "total": len(kinds),
            **{k: kinds.count(k) for k in ("confirmed", "rejected", "unclear")},
            "open": kinds.count(None),
        },
        "usage": result.get("usage"),
        "tool_events": record.get("tool_events"),
        "read_events": record.get("read_events"),
        "session": ((data or {}).get("session_link") or {}).get("status"),
    }


def operation_rows(s: dict) -> list:
    """One row per operation experiment of the project, oldest first; a folder without ``ledger-lines.json`` (stopped
    before its first ledger row, or its index not yet repaired by the next close) is not listed."""
    folder = s["out_dir"]
    return (
        [
            package_row(s, p)
            for p in sorted(folder.iterdir())
            if p.is_dir() and is_operation(p) and (p / "ledger-lines.json").is_file()
        ]
        if folder.is_dir()
        else []
    )
