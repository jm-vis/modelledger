"""Recheck: redo the transcript check of calls that failed for want of the transcript only (P2f).

Without a model call: for every call of an experiment that is ``failed`` with the reason
``no isolation evidence: transcript``, the transcript path is derived again, the entries are read and
the same check as in the adapter runs (start context, form, breaches). Start record and call status
are set anew, the run file is rewritten with a ``recheck`` note (time and old reason), and the changed
run, finding and effort rows are appended to the ledger (nothing is overwritten). Everything else
(timeouts, real breaches, other reasons) stays as it is; ``plan.json`` is never touched.
"""

import copy
import json
from datetime import datetime
from pathlib import Path

from modelledger import ledger, pipeline, probes
from modelledger.archive_binding import check_archive_binding, require_planned_keys
from modelledger.cases import load_cases
from modelledger.contracts import ARMS, SCHEMA_VERSION, new_record, same
from modelledger.findings import parse_operation_findings
from modelledger.operation import _check_closer_targets, _lock
from modelledger.scoring import (
    check_plan,
    check_reference_versions,
    check_result,
    experiment_dir,
    historic_case,
    job_state,
    read_json,
    read_retries,
    usable,
)
from modelledger.scoring import write_json_atomic as write_json  # run files and ledger-lines.json are marks
from modelledger.session_logs import _jsonl, check_transcript, input_text, transcript_path
from modelledger.settings import load_settings

REASON = "no isolation evidence: transcript"


def _candidate(call: dict) -> bool:
    result = call.get("review_result") or {}
    record = result.get("start_record")
    return (
        call["status"] == "failed"
        and call.get("abort_reason") == REASON
        and isinstance(record, dict)
        and bool(record.get("cwd"))
        and bool(result.get("session_ref"))
    )


def _recheck_call(call: dict, ctx: dict, arm: str, home) -> bool:
    """Redo the transcript check of one call in place; False if the transcript is still not there."""
    result = dict(call["review_result"])
    rec = dict(result["start_record"])
    path = transcript_path(rec["cwd"], result["session_ref"], home)
    entries, bad = _jsonl(path)
    if bad or not entries:
        return False
    rin, violations, failures = call["reviewer_input"], [], []
    check_transcript(rec, entries, input_text(rin), rin["instructions"], violations, failures)
    rec["transcript_path"] = str(path)
    rec["evidence_gaps"] = [f.split(": ", 1)[1] for f in failures if f.startswith("no isolation evidence: ")]
    result["start_record"] = rec
    result["run_status"] = "invalid" if violations else "failed" if failures else "completed"
    result["abort_reason"] = f"isolation:{violations[0]}" if violations else failures[0] if failures else None
    status, reason = pipeline._isolation_status(ctx, result, pipeline._instruction_key(arm, call["role"]))
    technical = result | {"run_status": status, "abort_reason": reason}  # the adapter side stays the technical status
    if status == "completed" and call["problems"]:  # the parser's failure belongs to the call, not to the adapter
        status, reason = "invalid", f"unparsable answer: {len(call['problems'])} problem line(s)"
    call.update(review_result=technical, status=status, abort_reason=reason)
    return True


def _recheck_file(data: dict, job: dict, ctx: dict, home) -> list:
    """Recheck the candidate calls of a run file; returns the changed calls (the file is not yet written)."""
    return [call for call in data["calls"] if _candidate(call) and _recheck_call(call, ctx, job["arm"], home)]


def recheck_experiment(project_root, experiment, references=None, home=None) -> dict:
    """Recheck the run files; returns ``checked``, ``completed``, ``invalid``, ``unchanged`` and ``retried``
    (first attempts retried already: left as they are, also counted as unchanged).

    The cases (input hash, case version, area) and the references must still be the planned ones, and every binding of
    the plan must agree with the archived evidence of the runs (``archive_binding``), else ``ValueError`` before
    anything is written. The reviewer of the present settings plays no part; appended rows carry the plan's reviewer.
    """
    s = load_settings(project_root)
    exp_dir = experiment_dir(s, experiment)
    plan = read_json(exp_dir / "plan.json")
    check_plan("plan.json", plan)
    found, out = _found(exp_dir, plan), dict.fromkeys(("checked", "completed", "invalid", "unchanged", "retried"), 0)
    out["checked"] = len(found)
    if not found:
        return out
    todo = [f for f in found if not f["retried"]]
    out["retried"] = out["unchanged"] = len(found) - len(todo)
    if not todo:
        return out
    require_planned_keys(plan, [f["job"] for f in todo])
    cases, refs = load_cases(s["case_dir"]), pipeline._references(s, references)
    check_reference_versions(plan, refs)
    pipeline._check_case_binding(s, cases, [f["job"] for f in todo], exp_dir)
    check_archive_binding(
        s, plan, exp_dir, [(f["job"], f["data"], [c for c in f["data"]["calls"] if _candidate(c)]) for f in todo]
    )
    now = pipeline._now()
    ctx = pipeline._context(None, exp_dir, plan, now)
    lines = read_json(exp_dir / "ledger-lines.json")

    def put(record):
        lines.append(ledger.append(s["ledger_path"], record))

    try:
        for f in todo:
            job, data = f["job"], f["data"]
            changed = _recheck_file(data, job, ctx, home)
            state = job_state(job, data["calls"], data["attempt"]) if changed else None
            if state:
                _store(
                    put,
                    ctx,
                    cases[job["case_id"]],
                    refs[job["case_id"]],
                    job,
                    f["path"],
                    data,
                    changed,
                    state,
                    f["before"],
                    now,
                )
            out[state[0] if state and state[0] in ("completed", "invalid") else "unchanged"] += 1
    finally:
        write_json(exp_dir / "ledger-lines.json", lines)
    return out


def _read_run(path, plan: dict, jobs: dict) -> dict:
    """A run file whose name, head and calls agree with its job in the plan (``check_result``), else ValueError."""
    data = read_json(path)
    retry = path.stem not in jobs and path.stem.endswith(".t2")  # a case id may hold ``.t2`` itself
    run_id = path.stem.removesuffix(".t2") if retry else path.stem
    if run_id not in jobs:
        raise ValueError(f"{path.name}: the plan has no job for this run file")
    check_result(path, data, jobs[run_id], plan["experiment_id"], 2 if retry else 1)
    return data


def _found(exp_dir, plan: dict) -> list:
    """Run files with a candidate call: path, data, job, the old reasons and whether a retry exists already."""
    jobs, retries, found = {j["run_id"]: j for j in plan["jobs"]}, read_retries(exp_dir, plan), []
    for path in sorted((exp_dir / "runs").glob("*.json")):
        if path.name.endswith(".p11.json"):  # a re-read file (reparse) is never rechecked
            continue
        data = _read_run(path, plan, jobs)
        before = [{"call_id": c["call_id"], "reason": c["abort_reason"]} for c in data["calls"] if _candidate(c)]
        if before:
            run_id = data["run_id"]
            retried = data["attempt"] == 1 and (run_id in retries or (exp_dir / "runs" / f"{run_id}.t2.json").exists())
            found.append({"path": path, "data": data, "job": jobs[run_id], "before": before, "retried": retried})
    return found


def _store(put, ctx, case, ref, job, path, data, changed, state, before, now) -> None:
    """Write the rechecked run file and append the changed run, finding and effort rows."""
    data.update(run_status=state[0], abort_reason=state[1], partial=state[2], recheck={"at": now, "before": before})
    write_json(path, data, evidence=True)
    pipeline._put_run_row(put, ctx, case, ref, job, data["calls"], state)
    pipeline._put_call_rows(put, ctx, case, job, changed, state, path, data["attempt"], with_context=False)


# --- reparse (P3c, addendum 1.2 no. 7): stored answers that only the parser could not read -------------------

UNPARSABLE = "unparsable answer"


def _answer_parser(arm: str):
    """The reader of the answer format of an arm (version 1.1)."""
    if arm == "house_operation":
        return parse_operation_findings
    return pipeline.PARSERS[ARMS[arm]["findings_format"]]


def _unparsable(call: dict) -> bool:
    """A completed, isolated call that was invalid only because its answer could not be read (never an isolation
    case)."""
    result = call.get("review_result") or {}
    return (
        call["status"] == "invalid"
        and str(call.get("abort_reason") or "").startswith(UNPARSABLE)
        and result.get("run_status") == "completed"
        and result.get("text") is not None
        and probes.check_start_record(result) == (None, None)
    )


def _reread(call: dict, arm: str, run_id: str) -> bool:
    """Read the stored answer of ``call`` again; on success the call is completed with the new findings (ids with the
    suffix ``__p11``). The original review result, input and session data stay as they are."""
    found, problems = _answer_parser(arm)(call["review_result"]["text"], call["call_id"])
    if problems:
        return False
    for f in found:
        f.update(finding_id=f["finding_id"] + "__p11", run_id=run_id)
    call.update(status="completed", abort_reason=None, findings=found, problems=[])
    return True


def _reparse_plan(path, data: dict, job: dict, ctx: dict, now: str):
    """The re-read run file and its rows with their full content (``written_at`` and ``schema_version`` fixed, so a
    resumed booking recognizes a row it booked before); ``None`` if the answers stay unreadable."""
    new, rows, target = copy.deepcopy(data), [], path.with_name(f"{path.stem}.p11.json")
    changed = [c for c in new["calls"] if _unparsable(c) and _reread(c, job["arm"], job["run_id"])]
    if not changed:
        return None
    state = job_state(job, new["calls"], new["attempt"])
    new.update(
        run_status=state[0],
        abort_reason=state[1],
        partial=state[2],
        parser_version="1.1",
        reparse={"at": now, "of": path.name},
    )
    case = {"case_id": job["case_id"], **historic_case(ctx["settings"], ctx["exp_dir"], job)}
    pipeline._put_run_row(
        rows.append, ctx, case, {"reference_version": job["reference_version"]}, job, new["calls"], state
    )
    for call in changed:
        for f in call["findings"] if state[0] != "invalid" and usable(call) else []:
            rows.append(
                new_record(
                    "finding",
                    finding_id=f["finding_id"],
                    run_id=job["run_id"],
                    raw_ref=f"runs/{target.name}",
                    cause=f["text"],
                    location=f["location"],
                    severity=f["severity"],
                    defect_class=f["defect_class"],
                )
            )
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    return {"file": new, "rows": [{"schema_version": SCHEMA_VERSION, "written_at": stamp} | r for r in rows]}


def _body(row: dict) -> str:
    return json.dumps({k: v for k, v in row.items() if k not in ("prev_hash", "line_hash")}, sort_keys=True)


def _book_planned(s: dict, exp_dir, rows: list) -> None:
    """Append the planned rows that are not in the ledger yet; a planned row that is in the ledger but not in
    ``ledger-lines.json`` (a stop between the two writes) only gets its index entry. The experiment lock is held."""
    index, ledger_file = exp_dir / "ledger-lines.json", Path(s["ledger_path"])
    lines = read_json(index) if index.is_file() else []
    booked = {_body(row): row["line_hash"] for row in ledger.read_records(ledger_file)} if ledger_file.is_file() else {}
    for rec in rows:
        known = booked.get(_body(rec))
        if known is None or known not in lines:
            lines.append(known or ledger.append(s["ledger_path"], rec))
            write_json(index, lines)


def _reparse_file(s: dict, exp_dir, path, jobs: dict, ctx: dict, now: str):
    """Read one run file again under the lock of the experiment: ``None`` (no unparsable call), ``already`` (a
    ``.p11.json`` exists: never overwritten), ``unreadable`` or ``reparsed``. The planned rows are kept first as
    ``reparse/<file stem>.json``; a resumed reparse books only the rows still missing, then writes the ``.p11.json``."""
    data = read_json(path)
    if not any(_unparsable(c) for c in data["calls"]):
        return None
    target = path.with_name(f"{path.stem}.p11.json")
    if target.exists():
        return "already"
    pending = exp_dir / "reparse" / f"{path.stem}.json"
    planned = read_json(pending) if pending.is_file() else _reparse_plan(path, data, jobs[data["run_id"]], ctx, now)
    if planned is None:
        return "unreadable"
    write_json(pending, planned, evidence=True)
    _book_planned(s, exp_dir, planned["rows"])
    write_json(target, planned["file"], evidence=True)  # last: its existence means the rows are booked
    return "reparsed"


def _without_times(planned: dict) -> dict:
    """A planned re-read without the two times that differ between two readings of the same run file."""
    file = planned["file"] | {"reparse": {k: v for k, v in planned["file"]["reparse"].items() if k != "at"}}
    return {"file": file, "rows": [{k: v for k, v in row.items() if k != "written_at"} for row in planned["rows"]]}


def _check_pending(exp_dir, paths: list, jobs: dict, ctx: dict, now: str) -> None:
    """The rows kept by an interrupted reparse must be the ones the archive gives today, else ValueError."""
    for path in paths:
        pending = exp_dir / "reparse" / f"{path.stem}.json"
        if not pending.is_file() or path.with_name(f"{path.stem}.p11.json").exists():
            continue
        data = read_json(path)
        wanted, kept = _reparse_plan(path, data, jobs[data["run_id"]], ctx, now), read_json(pending)
        try:
            agree = wanted is not None and same(_without_times(kept), _without_times(wanted))
        except (KeyError, TypeError, AttributeError):
            agree = False
        if not agree:
            raise ValueError(f"reparse/{pending.name}: the pending rows differ from the archived run file")


def _reparse_candidates(paths: list, plan: dict, jobs: dict) -> list:
    """``(job, run file data, unparsable calls)`` of every run file that a reparse would read again."""
    out = []
    for path in paths:
        data = _read_run(path, plan, jobs)
        calls = [c for c in data["calls"] if _unparsable(c)]
        if calls and not path.with_name(f"{path.stem}.p11.json").exists():
            out.append((jobs[data["run_id"]], data, calls))
    return out


def reparse_experiment(project_root, experiment) -> dict:
    """Read the stored answers of ``invalid`` runs with ``abort_reason`` ``unparsable answer`` again with parser 1.1.

    No model call. For each run file with such a call that now reads, ``runs/<file stem>.p11.json`` is written and run
    and finding rows are appended; the original file, the earlier rows and ``plan.json`` stay. A run file with a
    ``.p11`` file is left alone. Every binding of the plan is checked against the archived evidence before the first
    write (``archive_binding``). Returns ``checked``, ``reparsed``, ``unreadable`` (still unparsable), ``already``.
    """
    s = load_settings(project_root)
    exp_dir = experiment_dir(s, experiment)
    plan = read_json(exp_dir / "plan.json")
    check_plan("plan.json", plan)
    jobs, now = {j["run_id"]: j for j in plan["jobs"]}, pipeline._now()
    out = dict.fromkeys(("checked", "reparsed", "unreadable", "already"), 0)
    paths = [p for p in sorted((exp_dir / "runs").glob("*.json")) if not p.name.endswith(".p11.json")]
    affected = _reparse_candidates(paths, plan, jobs)
    require_planned_keys(plan, [job for job, _, _ in affected])
    ctx = pipeline._context(None, exp_dir, plan, now) | {"settings": s}
    _check_closer_targets(s, exp_dir)  # an operation plan names its work tree: nothing is written there
    check_archive_binding(s, plan, exp_dir, affected)  # before the lock file: it is a write too
    _check_pending(exp_dir, paths, jobs, ctx, now)
    for path in paths:
        with _lock(exp_dir):  # the existence check, the rows and the .p11.json under one lock of the experiment
            outcome = _reparse_file(s, exp_dir, path, jobs, ctx, now)
        if outcome:
            out["checked"] += 1
            out[outcome] += 1
    return out
