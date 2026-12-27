"""The way plan -> run -> report of modelledger, plus retry, probe, ledger check and selftest.

One experiment lives in ``<out_dir>/<experiment_id>/`` (probes.json, plan.json, runs/<run_id>.json,
runs/<run_id>.t2.json, retries.json, raw/<call_id>/, assignments.json, scores.json, report.md,
ledger-lines.json). A run is one review per case, arm and repetition (``<case_id>__<arm>__r<n>``);
a reviewer call inside it (one per role) gets a ``call_id`` ending in ``__t<attempt>`` and an effort row.
The evaluation (``score_all`` and what it needs) lives in ``scoring.py``.
"""

import hashlib
import json
import secrets
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from modelledger import ledger, probes
from modelledger import session_link as links
from modelledger import settings as cfg
from modelledger.cases import INSTRUCTIONS, load_cases, load_references, reviewer_input, selected_contexts
from modelledger.contracts import ARMS, COMMON_FIELDS, COMPARISON_KIND, new_record, same
from modelledger.findings import PARSER_VERSION, parse_course_findings, parse_house_findings
from modelledger.probes import ProbeFailed  # noqa: F401  (re-exported: the command line catches it)
from modelledger.report import render_report
from modelledger.reviewer_modelquorum import ModelQuorumReviewer
from modelledger.reviewer_replay import ReplayReviewer
from modelledger.scoring import (
    EXPERIMENT,
    REVIEWER,
    call_ids,
    check_reference_versions,  # noqa: F401
    current_rows,
    experiment_dir,
    historic_case,
    job_state,
    ledger_rows,
    load_results,
    read_json,
    reference_dir,
    score_all,
    usable,
    write_json,
)
from modelledger.settings import load_settings

DEMO = Path(__file__).resolve().parent / "demo"
PARSERS = {"course": parse_course_findings, "house": parse_house_findings}
# The adapters by ``reviewer.kind``; ``modelquorum`` names its provider per tool (``provider_of``) and tells its
# probe ability, hashes and recipes.
REVIEWERS = {"replay": ReplayReviewer, "modelquorum": ModelQuorumReviewer}
COURSE_CONTEXT = {"comparison_kind": "course", "workdir": None}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _sha(text: str) -> str:
    # surrogatepass: a lone surrogate in a case must reach the adapter's preflight (failed), not break the case
    # row; for valid UTF-8 the hash is unchanged
    return hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()


def new_experiment_id() -> str:
    """``exp-<UTC time>-<6 hex characters>``; collision free enough for one project."""
    return datetime.now(UTC).strftime("exp-%Y%m%dT%H%M%SZ-") + secrets.token_hex(3)


def _reason_not_applicable(case: dict, arm: str):
    """Why ``arm`` cannot run on ``case`` (a missing task, or missing visible requirements: none or only white
    space), else ``None``."""
    if ARMS[arm]["includes_task"] and case["task"] is None:
        return "arm needs a task"
    if ARMS[arm]["includes_requirements"] and not (case["meta"]["visible_requirements"] or "").strip():
        return "arm needs the visible requirements"
    return None


def _applies(case: dict, arm: str) -> bool:
    return _reason_not_applicable(case, arm) is None


def _instruction_key(arm: str, role) -> str:
    return f"{arm}:{role}" if role else arm


def _check_arms(arms: list, comparison_kind: str = "course") -> None:
    """Arms must exist, read a known format and be allowed in the comparison kind (before any reviewer call)."""
    if comparison_kind not in COMPARISON_KIND:
        raise ValueError(f"comparison_kind: unknown value {comparison_kind!r} (allowed: {list(COMPARISON_KIND)})")
    if len(set(arms)) != len(arms):
        raise ValueError(f"arms: duplicate entries in {arms!r}")
    for arm in arms:
        if arm not in ARMS:
            raise ValueError(f"arms: unknown arm {arm!r}")
        if ARMS[arm].get("findings_format") not in PARSERS:
            raise ValueError(f"arms: {arm!r} has no findings_format (allowed: {sorted(PARSERS)})")
        if comparison_kind not in ARMS[arm].get("comparison_kinds", ()):
            raise ValueError(
                f"arms: {arm!r} is not allowed in comparison kind {comparison_kind!r} "
                f"(allowed there: {ARMS[arm].get('comparison_kinds')})"
            )


def _check_repetitions(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"repetitions: must be an integer >= 1, got {value!r}")
    return value


def _adapter(reviewer_settings: dict):
    """The adapter class of ``reviewer.kind``; ``ReviewerRemoved`` for a kind removed in package D, ValueError
    ``unknown reviewer kind`` otherwise."""
    cfg.refuse_removed(reviewer_settings)
    kind = reviewer_settings.get("kind")
    if kind not in REVIEWERS:
        raise ValueError(f"reviewer.kind: unknown reviewer kind {kind!r} (allowed: {sorted(REVIEWERS)})")
    return REVIEWERS[kind]


def make_reviewer(reviewer_settings: dict):
    """The reviewer of the ``reviewer`` setting: replay files or ModelQuorum."""
    cls = _adapter(reviewer_settings)
    return cls(reviewer_settings["replay_dir"]) if cls is ReplayReviewer else cls(reviewer_settings)


def _reviewer_info(reviewer_settings: dict) -> dict:
    """Kind, provider, model and effort of the reviewer; the plan keeps them and a retry must match them."""
    cls = _adapter(reviewer_settings)
    if cls is ReplayReviewer:
        return {"kind": "replay", **REVIEWER}
    return {
        "kind": cls.KIND,
        "provider": cls.provider_of(reviewer_settings),
        "model": reviewer_settings["model"],
        "effort": reviewer_settings["effort"],
    }


def _input_hash(case: dict, arm: str):
    """SHA-256 over the reviewer inputs (all roles) of a case and arm; ``None`` if the arm does not apply."""
    if not _applies(case, arm):
        return None
    rins = {role or "general": reviewer_input(case, arm, role) for role in ARMS[arm]["roles"] or [None]}
    # backslashreplace: a lone surrogate in a case must reach the adapter's preflight (failed), not break the plan;
    # for valid UTF-8 the hash is unchanged
    text = json.dumps(rins, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8", errors="backslashreplace")).hexdigest()


def _recipes(arms: list, reviewer_settings: dict, version) -> dict:
    """Recipe per arm (per role for ensembles) from the instructions text; empty for the replay reviewer."""
    cls = _adapter(reviewer_settings)
    if cls is ReplayReviewer:
        return {}
    return {
        key: cls.recipe_version(reviewer_settings, version, INSTRUCTIONS[key])
        for arm in arms
        for key in (_instruction_key(arm, role) for role in ARMS[arm]["roles"] or [None])
    }


def _plan(
    experiment_id: str, arms: list, cases: dict, refs: dict, repetitions: int, probe: dict, reviewer_settings: dict
) -> dict:
    jobs = [
        {
            "run_id": f"{case['case_id']}__{arm}__r{rep}",
            "case_id": case["case_id"],
            "arm": arm,
            "repetition": rep,
            "pair_id": f"{case['case_id']}__r{rep}",
            "roles": list(ARMS[arm]["roles"]),
            "applicable": _applies(case, arm),
            "reason": _reason_not_applicable(case, arm),
            "input_hash": _input_hash(case, arm),
            "case_version": case["case_version"],
            "area": case["area"],
            "reference_version": refs[case["case_id"]]["reference_version"],
        }
        for rep in range(1, repetitions + 1)
        for case in cases.values()
        for arm in arms
    ]
    plan = {
        "experiment_id": experiment_id,
        "arms": arms,
        "repetitions": repetitions,
        "written_at": _now(),
        "case_classes": sorted({case["meta"]["case_class"] for case in cases.values()}),
        "reviewer": _reviewer_info(reviewer_settings),
        "cli_version": probe.get("cli_version"),
        "isolation_hash": probe.get("isolation_hash"),
        "recipes": _recipes(arms, reviewer_settings, probe.get("cli_version")),
        "jobs": jobs,
    }
    if reviewer_settings.get("kind") == "modelquorum":  # package M2d: marks a plan with the material in the question
        plan["material_transport"] = cfg.MATERIAL_TRANSPORT
    return plan


def _refuse_pre_m2d_plan(plan: dict) -> None:
    """A modelquorum plan written before package M2d (no ``material_transport``) cannot be retried: ValueError."""
    reviewer = plan.get("reviewer") if isinstance(plan, dict) else None
    if isinstance(reviewer, dict) and reviewer.get("kind") == "modelquorum" and "material_transport" not in plan:
        raise ValueError(
            "plan.json: written before package M2d (material in the question); retry is not supported, "
            "start a new experiment with the same cases"
        )


UNFINISHED = ("failed", "aborted", "invalid")


def unfinished_runs(project_root, experiment, run_ids=None) -> list:
    """``(run_id, status, reason)`` of every applicable run of the experiment (only ``run_ids`` if given) whose
    effective status is failed, aborted or invalid; the command line reports them (package M2d)."""
    exp_dir = experiment_dir(load_settings(project_root), experiment)
    plan = read_json(exp_dir / "plan.json")
    results = load_results(exp_dir, plan)
    return [
        (job["run_id"], results[job["run_id"]]["status"], results[job["run_id"]]["reason"])
        for job in plan["jobs"]
        if job["applicable"]
        and (run_ids is None or job["run_id"] in run_ids)
        and results[job["run_id"]]["status"] in UNFINISHED
    ]


def _isolation_status(ctx: dict, result: dict, key: str) -> tuple[str, str | None]:
    """Status and reason of a call with a start record after the pipeline's own isolation checks (violation wins)."""
    status, reason = result["run_status"], result["abort_reason"]
    violation, gap = probes.check_start_record(result)
    rec = result["start_record"]
    if violation:
        return "invalid", f"isolation:{violation}"
    if status == "invalid":
        return status, reason
    # only a PROVEN difference (hash known) is a deviation; an unknown part (None) is missing evidence
    if rec.get("isolation_hash") is not None and rec["isolation_hash"] != ctx["isolation_hash"]:
        return "invalid", "isolation:isolation hash differs from the probes"
    if rec.get("recipe_version") is not None and rec["recipe_version"] != ctx["recipes"].get(key):
        return "invalid", "isolation:recipe differs from the plan"
    if gap:  # never upgrade the adapter's word: no proof is no completed and no quality
        return "failed", reason if status == "failed" and reason else f"no isolation evidence: {gap}"
    return status, reason


def _review(ctx: dict, case: dict, arm: str, role, run_id: str, call_id: str) -> dict:
    """One reviewer call; an answer the parser cannot read completely makes the call invalid."""
    rin = reviewer_input(case, arm, role)
    result = ctx["reviewer"].review(rin, role, ctx["exp_dir"] / "raw" / call_id, ctx.get("run_context", COURSE_CONTEXT))
    status, reason = result["run_status"], result["abort_reason"]
    if result["start_record"] is not None:
        status, reason = _isolation_status(ctx, result, _instruction_key(arm, role))
    found, problems = ([], [])
    if result["text"] is not None:
        found, problems = PARSERS[ARMS[arm]["findings_format"]](result["text"], call_id)
    for f in found:
        f["run_id"] = run_id
    if status == "completed" and problems:
        status, reason = "invalid", f"unparsable answer: {len(problems)} problem line(s)"
    return {
        "role": role,
        "call_id": call_id,
        "reviewer_input": rin,
        "review_result": result,
        "status": status,
        "abort_reason": reason,
        "findings": found,
        "problems": problems,
    }


def _case_row(case: dict) -> dict:
    meta = case["meta"]
    return new_record(
        "case",
        case_id=case["case_id"],
        case_version=case["case_version"],
        case_class=meta["case_class"],
        project=meta["project"],
        repo=meta["repo"],
        base_revision=meta["base_revision"],
        candidate_revision=meta["candidate_revision"],
        source_manifest=meta["source_manifest"] or {n: _sha(t) for n, t in sorted(case["contexts"].items())},
        diff_hash=meta["diff_hash"] or _sha(case["diff"]),
        task=case["task"],
        visible_requirements=meta["visible_requirements"],
        language=meta["language"],
        size=len(case["diff"].splitlines()) if meta["size"] is None else meta["size"],
        risk_group=meta["risk_group"],
        area=case["area"],
        split=meta["split"],
        defect_family=meta["defect_family"],
    )


def _put_run_row(put, ctx: dict, case: dict, ref: dict, job: dict, calls: list, state: tuple) -> None:
    status, reason, _ = state
    info, results = ctx["info"], [c["review_result"] for c in calls]
    stamps = lambda key: [r[key] for r in results if r[key]]  # noqa: E731
    first = lambda key, default=None: next((r[key] for r in results if r[key] is not None), default)  # noqa: E731
    recipes = sorted(
        {
            r["start_record"]["recipe_version"]
            for r in results
            if r["start_record"] and r["start_record"].get("recipe_version")
        }
    )
    put(
        new_record(
            "run",
            run_id=job["run_id"],
            experiment_id=ctx["exp_dir"].name,
            metric=EXPERIMENT["metric"],
            case_id=case["case_id"],
            case_version=case["case_version"],
            area=case["area"],
            reference_version=ref["reference_version"],
            variant=job["arm"],
            repetition=job["repetition"],
            pair_id=job["pair_id"],
            reviewer_provider=info["provider"],
            reviewer_model=first("model", info["model"]),
            reviewer_effort=info["effort"],
            recipe_version="+".join(recipes) or None,
            session_ref=first("session_ref"),
            # a run without a reviewer call has no time to show: null with status not_observed, never the
            # plan time (the plan time is not a time the run was observed)
            started_at=min(stamps("started_at"), default=None),
            first_output_at=min(stamps("first_output_at"), default=None),
            finished_at=max(stamps("finished_at"), default=None),
            run_status=status,
            abort_reason=reason,
        )
    )


def _put_effort_row(put, ctx: dict, call: dict, run_id: str, attempt: int) -> None:
    result = call["review_result"]
    row = new_record(
        "effort",
        call_id=call["call_id"],
        run_id=run_id,
        role=call["role"] or "general",
        session_ref=result["session_ref"],
        provider=result["provider"] or ctx["info"]["provider"],
        started_at=result["started_at"],
        first_output_at=result["first_output_at"],
        finished_at=result["finished_at"],
        error=call["abort_reason"],
        retry=attempt - 1 if attempt > 1 else None,
        price_version=result["price_version"],
        currency=result["currency"],
        cost=result["cost"],
        **(result["usage"] or {}),
    )
    if row["cost"] is not None:
        row["status"]["cost"] = "derived"
    put(row)


def _put_call_rows(
    put,
    ctx: dict,
    case: dict,
    job: dict,
    calls: list,
    state: tuple,
    path: Path,
    attempt: int,
    with_context: bool = True,
):
    """Context row (first attempt, unless ``with_context`` is false), finding rows of usable calls, effort row per
    call."""
    run_id, arm = job["run_id"], job["arm"]
    if with_context and attempt == 1 and calls and ARMS[arm]["includes_context"]:
        rin, names = calls[0]["reviewer_input"], selected_contexts(case, arm)
        put(
            new_record(
                "context",
                context_id=f"{run_id}-ctx",
                run_id=run_id,
                available_scope="case contexts",
                candidates=sorted(case["contexts"]),
                selected=names,
                delivered=names,
                source_versions={n: _sha(case["contexts"][n]) for n in names},
                selection_reason=f"provided:{ARMS[arm]['context_source']}",
                context_chars=len(rin["context"]),
            )
        )
    for call in calls:
        for f in call["findings"] if state[0] != "invalid" and usable(call) else []:
            put(
                new_record(
                    "finding",
                    finding_id=f["finding_id"],
                    run_id=run_id,
                    raw_ref=f"runs/{path.name}",
                    cause=f["text"],
                    location=f["location"],
                    severity=f["severity"],
                    defect_class=f["defect_class"],
                )
            )
    for call in calls:
        _put_effort_row(put, ctx, call, run_id, attempt)


def _parser_version(arm: str) -> str:
    """The parser version a run file was read with: 1.1 for the house format (it reads the place ``-`` since 1.1);
    the course reader is the same in 1.0 and 1.1, so its files keep 1.0."""
    return PARSER_VERSION if ARMS[arm]["findings_format"] == "house" else "1.0"


def _run_job(put, ctx: dict, case: dict, ref: dict, job: dict, attempt: int = 1) -> Path:
    """Review one case with one arm: run file plus run, context, finding and effort rows; returns the file."""
    run_id = job["run_id"]
    calls = [_review(ctx, case, job["arm"], role, run_id, call_id) for call_id, role in call_ids(job, attempt).items()]
    state = job_state(job, calls, attempt)
    path = ctx["exp_dir"] / "runs" / (f"{run_id}.json" if attempt == 1 else f"{run_id}.t{attempt}.json")
    write_json(
        path,
        {
            "run_id": run_id,
            "experiment_id": ctx["exp_dir"].name,
            "case_id": case["case_id"],
            "arm": job["arm"],
            "repetition": job["repetition"],
            "pair_id": job["pair_id"],
            "attempt": attempt,
            "run_status": state[0],
            "abort_reason": state[1],
            "partial": state[2],
            "parser_version": _parser_version(job["arm"]),
            "calls": calls,
            "session_link": {"status": "pending", "reason": "not yet linked", "calls": []},
        },
        evidence=True,
    )
    _put_run_row(put, ctx, case, ref, job, calls, state)
    _put_call_rows(put, ctx, case, job, calls, state, path, attempt)
    return path


def _references(settings: dict, references) -> dict:
    return load_references(reference_dir(settings, references))


def _run_probes(settings: dict, reviewer, ref_dir: Path, exp_dir: Path) -> dict:
    """Probes at the start of an experiment: written to ``probes.json``; ``ProbeFailed`` unless they passed.

    The adapter tells whether its reviewer can be probed (the replay reviewer cannot: ``applicable`` false,
    ``passed`` None).
    """
    applicable, reason = _adapter(settings["reviewer"]).probe_support(settings["reviewer"])
    if applicable:
        data = probes.run_probes(reviewer, settings["reviewer"], ref_dir, exp_dir / "probes")
    else:
        data = probes.not_applicable(reason)
    probes.write_probes(exp_dir, data)
    probes.ensure_passed(data)
    return data


def _context(reviewer, exp_dir: Path, plan: dict, planned_at: str) -> dict:
    """What every call needs besides case and arm: reviewer, folders, and the reviewer data, isolation hash and recipes
    of the plan (never of the present settings: a recheck of an old plan has no adapter for its reviewer)."""
    return {
        "reviewer": reviewer,
        "exp_dir": exp_dir,
        "info": dict(plan["reviewer"]),
        "isolation_hash": plan["isolation_hash"],
        "recipes": plan["recipes"],
        "planned_at": planned_at,
    }


def _link_sessions(paths: list, settings: dict, spec) -> None:
    spec = links.normalize(spec) if spec is not None else settings["session_link"]
    for path in paths:
        links.link_run_file(path, spec)


def probe_only(project_root, references=None, reviewer=None) -> dict:
    """Run the same probes without an experiment (hand check) into ``<out_dir>/probe-<time>/``."""
    s = load_settings(project_root)
    cfg.refuse_removed(s["reviewer"])
    folder = s["out_dir"] / (datetime.now(UTC).strftime("probe-%Y%m%dT%H%M%SZ-") + secrets.token_hex(3))
    applicable, reason = _adapter(s["reviewer"]).probe_support(s["reviewer"])
    if applicable:
        data = probes.run_probes(
            reviewer or make_reviewer(s["reviewer"]), s["reviewer"], reference_dir(s, references), folder
        )
    else:  # a reviewer without isolation (replay): "not applicable", no call
        data = probes.not_applicable(reason)
    probes.write_probes(folder, data)
    return {"dir": folder, "probes": data}


def _load_inputs(settings: dict, references) -> tuple[dict, dict, Path]:
    """Cases, reference solutions and the reference folder; every case needs a reference solution."""
    ref_dir = reference_dir(settings, references)
    refs = load_references(ref_dir)
    # the source of retirement is case_status of the references; a retired case is not read (addendum 1.2, no. 6)
    cases = load_cases(
        settings["case_dir"], retired=frozenset(k for k, r in refs.items() if r["case_status"] == "retired")
    )
    absent = sorted(set(cases) - set(refs))
    if absent or not cases:
        raise ValueError(f"no cases, or no reference solution for case(s) {absent}")
    return cases, refs, ref_dir


def _put_setup_rows(put, plan: dict, cases: dict, refs: dict) -> None:
    """Experiment row, then a case and a reference row per case."""
    put(
        new_record(
            "experiment",
            experiment_id=plan["experiment_id"],
            **EXPERIMENT,
            primary_metric="course_f1",
            metric_basis="course",
            variants=plan["arms"],
            constraints=("guest file reading enabled" if plan["reviewer"]["kind"] == "modelquorum" else "no tools"),
            planned_runs=len(plan["jobs"]),
        )
    )
    for case in cases.values():
        ref = refs[case["case_id"]]
        put(_case_row(case))
        put(
            new_record(
                "reference",
                reference_version=ref["reference_version"],
                case_id=case["case_id"],
                case_status=ref["case_status"],
                evidence={"expected_defects": len(ref["defects"])},
            )
        )


def run_all(
    project_root, arms=None, references=None, experiment=None, repetitions=1, reviewer=None, session_link=None
) -> dict:
    """Probes, plan, review every case with every arm ``repetitions`` times, run files, ledger rows, session links.

    ``reviewer`` replaces the one of the settings (tests); ``session_link`` the setting of the same name.
    A failed probe raises ``ProbeFailed`` after writing ``probes.json``; no plan, run file or row exists then.
    """
    s = load_settings(project_root)
    cfg.refuse_removed(s["reviewer"])  # before the experiment folder exists
    arms = list(arms or s["arms"])
    _check_arms(arms, "course")
    repetitions = _check_repetitions(repetitions)
    cases, refs, ref_dir = _load_inputs(s, references)
    exp_dir = experiment_dir(s, experiment or new_experiment_id())
    if exp_dir.exists():
        raise ValueError(f"experiment {exp_dir.name!r} exists already: {exp_dir}")
    exp_dir.mkdir(parents=True)
    reviewer = reviewer or make_reviewer(s["reviewer"])
    probe = _run_probes(s, reviewer, ref_dir, exp_dir)
    plan = _plan(exp_dir.name, arms, cases, refs, repetitions, probe, s["reviewer"])
    write_json(exp_dir / "plan.json", plan)
    s["ledger_path"].parent.mkdir(parents=True, exist_ok=True)
    lines, paths, ctx = [], [], _context(reviewer, exp_dir, plan, plan["written_at"])

    def put(record):
        lines.append(ledger.append(s["ledger_path"], record))

    try:
        _put_setup_rows(put, plan, cases, refs)
        for job in plan["jobs"]:
            paths.append(_run_job(put, ctx, cases[job["case_id"]], refs[job["case_id"]], job))
    finally:
        write_json(exp_dir / "ledger-lines.json", lines)
    _link_sessions(paths, s, session_link)
    return plan


def _check_retry_binding(settings: dict, plan: dict, cases: dict, todo: list, exp_dir: Path) -> None:
    """A retry runs the planned inputs on the planned reviewer; any difference is a ValueError before a call."""
    reviewer = settings["reviewer"]
    info = _reviewer_info(reviewer)
    if info != plan["reviewer"]:
        raise ValueError(f"reviewer differs from the plan: {info} instead of {plan['reviewer']}")
    changed = _recipes(plan["arms"], reviewer, plan["cli_version"]) != plan["recipes"] or (
        reviewer["kind"] != "replay"
        and _adapter(reviewer).isolation_hash(reviewer, plan["cli_version"]) != plan["isolation_hash"]
    )
    if changed:
        raise ValueError("reviewer configuration (command, instructions or CLI version) differs from the plan")
    _check_case_binding(settings, cases, todo, exp_dir)


def _check_case_binding(settings: dict, cases: dict, todo: list, exp_dir: Path) -> None:
    """The cases of the planned runs still are the planned ones (input, case version, area), else ValueError."""
    for job in todo:
        case = cases.get(job["case_id"])
        if case is None or _input_hash(case, job["arm"]) != job["input_hash"]:
            raise ValueError(f"{job['run_id']}: the case or its input differs from the plan (input_hash)")
        for field, was in historic_case(settings, exp_dir, job).items():  # the history, never the present value
            if not same(case[field], was):
                raise ValueError(f"{job['run_id']}: {field} is {case[field]!r}, the run was made with {was!r}")


def retry_failed(project_root, experiment, references=None, reviewer=None, session_link=None) -> dict:
    """Repeat every ``failed`` run exactly once (``runs/<run_id>.t2.json``, ``call_id`` ``__t2``, ``retry`` 1).

    ``invalid`` is never retried; ``plan.json`` and the first attempts stay untouched; ``retries.json``
    records the retry and makes a second call a ``ValueError``.
    """
    s = load_settings(project_root)
    cfg.refuse_removed(s["reviewer"])
    if not experiment:
        raise ValueError("experiment: the id of the experiment to retry is required")
    exp_dir = experiment_dir(s, experiment)
    if not (exp_dir / "plan.json").is_file():
        raise ValueError(f"{exp_dir}: no plan.json, not an experiment")
    plan = read_json(exp_dir / "plan.json")
    cfg.refuse_removed(plan.get("reviewer") if isinstance(plan, dict) else None)  # also without a failed run
    _refuse_pre_m2d_plan(plan)  # a plan from before package M2d: before every other check and any call
    if (exp_dir / "retries.json").exists():
        raise ValueError(f"{experiment}: retries.json exists, the failed runs were already retried once")
    cases, refs = load_cases(s["case_dir"]), _references(s, references)
    check_reference_versions(plan, refs)
    results = load_results(exp_dir, plan)
    todo = [job for job in plan["jobs"] if job["applicable"] and results[job["run_id"]]["status"] == "failed"]
    if not todo:
        return {"experiment_id": plan["experiment_id"], "runs": [], "completed": 0}
    _check_retry_binding(s, plan, cases, todo, exp_dir)
    ctx = _context(reviewer or make_reviewer(s["reviewer"]), exp_dir, plan, _now())
    lines, paths, retried = read_json(exp_dir / "ledger-lines.json"), [], []

    def put(record):
        lines.append(ledger.append(s["ledger_path"], record))

    try:
        for job in todo:
            paths.append(_run_job(put, ctx, cases[job["case_id"]], refs[job["case_id"]], job, attempt=2))
            first = results[job["run_id"]]
            retried.append(
                {
                    "run_id": job["run_id"],
                    "attempt": 2,
                    "file": f"runs/{paths[-1].name}",
                    "first_status": first["status"],
                    "first_reason": first["reason"],
                }
            )
    finally:
        write_json(exp_dir / "ledger-lines.json", lines)
        write_json(exp_dir / "retries.json", {"retried_at": _now(), "runs": retried})
    _link_sessions(paths, s, session_link)
    done = sum(read_json(p)["run_status"] == "completed" for p in paths)
    return {"experiment_id": plan["experiment_id"], "runs": [r["run_id"] for r in retried], "completed": done}


def coverage(ledger_path, exp_dir) -> dict:
    """Per field over the ledger rows of this experiment: rows with a value, rows carrying the field.

    Every line named in ``ledger-lines.json`` must be in the ledger, otherwise ValueError.
    """
    wanted, seen = set(read_json(Path(exp_dir) / "ledger-lines.json")), {}
    rows = ledger_rows(ledger_path, exp_dir)
    found = {row["line_hash"] for row in rows}
    for row in current_rows(rows):  # a finding row replaced by a later assessment row counts once
        for key, value in row.items():
            if key not in COMMON_FIELDS:
                cell = seen.setdefault(key, {"observed": 0, "total": 0})
                cell["total"] += 1
                cell["observed"] += value is not None
    if wanted - found:
        raise ValueError(
            f"coverage: {len(wanted - found)} of {len(wanted)} ledger lines of this experiment are missing"
        )
    return dict(sorted(seen.items()))


def report_all(project_root, experiment=None) -> Path:
    """Render ``report.md`` of the experiment from its ``scores.json`` and ledger coverage."""
    s = load_settings(project_root)
    exp_dir = experiment_dir(s, experiment)
    scores = read_json(exp_dir / "scores.json")
    path = exp_dir / "report.md"
    path.write_text(
        render_report({**scores, "coverage": coverage(s["ledger_path"], exp_dir)}), encoding="utf-8", newline="\n"
    )
    return path


def verify_ledger(path) -> int:
    problems = ledger.verify(path)
    for message in problems:
        print(message, file=sys.stderr)
    if not problems:
        print("ok")
    return 1 if problems else 0


def selftest(out=None) -> int:
    """Run -> score -> report -> verify on a copy of the demo; the package demo is never written."""
    if out:
        work = Path(out).resolve()
        if work == DEMO or DEMO in work.parents:
            raise ValueError(f"--out: must not be inside the package demo folder: {work}")
        if work.exists() and (not work.is_dir() or any(work.iterdir())):
            raise ValueError(f"--out: must be a missing or empty folder: {work}")
    else:
        work = Path(tempfile.mkdtemp(prefix="review-metrics-selftest-"))
    shutil.copytree(DEMO, work, ignore=shutil.ignore_patterns("references", "assignments.json"), dirs_exist_ok=True)
    refs = DEMO / "references"
    run_all(work, references=refs, experiment="demo")
    shutil.copyfile(DEMO / "assignments.json", work / "out" / "demo" / "assignments.json")
    score_all(work, "demo", refs)
    report = report_all(work, "demo")
    ledger_path = load_settings(work)["ledger_path"]
    print(f"work folder kept: {work}\nledger: {ledger_path}\nreport: {report}")
    return verify_ledger(ledger_path)
