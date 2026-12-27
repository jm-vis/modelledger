"""Markdown report from the report input form (RFC 0029 measurement contract, 7 and 13.4).

Both counting modes (course, contract) are always shown. Rates arrive as fractions; only here they
become percent with two decimals, ``None`` is "n/a" (not defined). The parts of phase 2 (limit of
the statement, probes, completeness, session coverage; per arm spread, start context, retries) are
optional keys: an input without them renders as before.
"""

import json
import math
import re
from pathlib import Path

from modelledger.contracts import COUNTS_CONTRACT, COUNTS_COURSE, METRICS_EXTRA, REPORT_INPUT_FORM

OPERATIVE_KEYS = (
    "planned",
    "completed",
    "failed",
    "aborted",
    "invalid",
    "expected",
    "hits",
    "missed",
    "recall",
    "failed_runs",
    "partial_runs",
    "clean_completed",
)
UNCLEAR_LIMIT = 0.10  # share of unclear findings above which the report calls the result provisional (7)
HOUSE_CASES = "house cases instead of course cases"  # how the limit of the statement names them
RATE_NAMES = dict(zip(METRICS_EXTRA, ("Precision", "Recall", "F1"), strict=True))


def _need(data, keys, path):
    """Raise ValueError naming the first missing key of ``keys`` in ``data``."""
    if not isinstance(data, dict):
        raise ValueError(f"{path}: must be a dict")
    for key in keys:
        if key not in data:
            raise ValueError(f"{path}.{key}: required key missing" if path else f"{key}: required key missing")


def _pct(value, what: str = "rate") -> str:
    """A rate as percent with two decimals, ``None`` as "n/a"; the rate and the result of ``value * 100`` are
    checked (``_checked``): a value that is no finite number a float can hold, or whose percent value is none
    (``1e308``), is a ``ValueError`` naming ``what`` (F1R3-2)."""
    if value is None:
        return "n/a"
    scaled = _checked(_checked(value, what) * 100, f"{what} in percent")
    return f"{scaled:.2f} %"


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


def _cell(value) -> str:
    """A table cell or a name in a sentence from a value read from a file: text as it is; a number (no bool) only after
    the number check (``_checked``, F1R4-2: no number becomes text unchecked, so no ``inf``, ``nan`` or an int no float
    can hold reaches a report); null and a bool as ``str``; anything else as ``_shown`` (never fails on a value that
    cannot be shown)."""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(_checked(value, "number"))
    if value is None or isinstance(value, bool):
        return str(value)
    return _shown(value)


def _finite(value) -> bool:
    """An int or float (no bool) that is finite and can be converted to a float without overflow (``10**400`` cannot);
    no upper bound of its own for ints."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:  # an int beyond the float range
        return False


def _checked(value, what: str):
    """``value`` if it is a finite number a float can hold (``_finite``), else a ``ValueError`` naming ``what``: the
    result check of every number this module formats or computes from a file (F1R3-2)."""
    if _finite(value):
        return value
    raise ValueError(f"{what}: {_shown(value)} is no finite number a float can hold")


def _checked_sum(values, what: str):
    """The checked sum of checked numbers: an int sum beyond the float range, a float sum that became infinite and the
    ``OverflowError`` of a mixed sum (``10**308 + 10**308 + 0.5``) are a ``ValueError`` naming ``what``."""
    values = [_checked(value, what) for value in values]
    try:
        total = sum(values)
    except OverflowError as exc:
        raise ValueError(f"{what}: the sum cannot be computed ({exc})") from exc
    return _checked(total, what)


def _checked_share(part, whole, what: str):
    """``part / whole`` of two checked numbers (``None`` for a ``whole`` of 0), the quotient checked as well."""
    part, whole = _checked(part, what), _checked(whole, what)
    if not whole:
        return None
    try:
        share = part / whole
    except OverflowError as exc:
        raise ValueError(f"{what}: the share cannot be computed ({exc})") from exc
    return _checked(share, what)


def _num(value) -> str:
    """A cell or a number in a sentence: ``_cell`` (a number is checked there before it becomes text)."""
    return _cell(value)


def _table(header, rows) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] * len(header)) + "|"]
    return lines + ["| " + " | ".join(_num(cell) for cell in row) + " |" for row in rows]


def _runs(ids) -> str:
    return ", ".join(ids) if ids else "none"


def _plural(n: int, one: str, many: str) -> str:
    return f"{_num(n)} {one if n == 1 else many}"


def _spread_lines(arm: dict, base: str) -> list[str]:
    spread = arm.get("spread")
    if spread is None:
        return []
    _need(spread, ("repetitions", "single", "blocks", "summary", "note"), f"{base}.spread")
    if spread["single"] or spread["summary"] is None:
        return ["Spread: one repetition, no spread", ""]
    rows = []
    for mode in ("course", "contract"):
        for rate, label in RATE_NAMES.items():
            cell = spread["summary"][mode][rate]
            _need(cell, ("mean", "min", "max", "valid_blocks"), f"{base}.spread.summary.{mode}.{rate}")
            rows.append(
                [
                    mode,
                    label,
                    _pct(cell["mean"]),
                    _pct(cell["min"]),
                    _pct(cell["max"]),
                    f"{_num(cell['valid_blocks'])} of {_num(spread['repetitions'])}",
                ]
            )
    head = (
        f"Spread over {_num(spread['repetitions'])} repetitions "
        f"(micro average per block, blocks without a value excluded):"
    )
    return [head, ""] + _table(["counting_mode", "Metric", "Mean", "Minimum", "Maximum", "Valid blocks"], rows) + [""]


def _start_context_lines(arm: dict, base: str) -> list[str]:
    ctx = arm.get("start_context")
    if ctx is None:
        return []
    _need(ctx, ("chars_min", "chars_max", "calls_measured", "calls_unmeasured"), f"{base}.start_context")
    if not (ctx["chars_max"] or ctx["calls_unmeasured"]):
        return []
    text = f"Start context: measured for {_num(ctx['calls_measured'])} calls"
    if ctx["chars_min"] != ctx["chars_max"]:
        text += f", range {_num(ctx['chars_min'])} to {_num(ctx['chars_max'])} characters"
    if ctx["calls_unmeasured"]:
        text += f", without evidence: {_num(ctx['calls_unmeasured'])}"
    return [text, ""]


def _check_arm(arm: dict, base: str) -> None:
    _need(arm, ("variant", "reviewer", "course", "contract", "operative", "cases"), base)
    _need(arm["reviewer"], ("provider", "model", "effort"), f"{base}.reviewer")
    _need(arm["course"], COUNTS_COURSE + METRICS_EXTRA, f"{base}.course")
    _need(arm["contract"], COUNTS_CONTRACT + METRICS_EXTRA, f"{base}.contract")
    _need(arm["operative"], OPERATIVE_KEYS, f"{base}.operative")
    for n, case in enumerate(arm["cases"]):
        _need(case, ("case_id", "run_status", "course", "contract"), f"{base}.cases[{n}]")
        _need(case["course"], COUNTS_COURSE, f"{base}.cases[{n}].course")
        _need(case["contract"], COUNTS_CONTRACT, f"{base}.cases[{n}].contract")


def _arm_section(arm: dict, index: int) -> list[str]:
    base = f"arms[{index}]"
    _check_arm(arm, base)
    rev, co, ct, op = arm["reviewer"], arm["course"], arm["contract"], arm["operative"]
    rates = lambda m: [_pct(m["precision"]), _pct(m["recall"]), _pct(m["f1"])]  # noqa: E731
    rows = [
        ["course", co["hits"], co["findings_total"], co["expected"], "–", "–"] + rates(co),
        ["contract", ct["tp"], ct["fp"], ct["fn"], ct["duplicates"], ct["unclear"]] + rates(ct),
    ]
    context = arm.get("start_context") or {}
    title = f"## Arm {_cell(arm['variant'])}" + (
        f" plus measured start context ({_num(context['chars_max'])} characters)" if context.get("chars_max") else ""
    )
    lines = [title, "", f"Reviewer: {_cell(rev['provider'])} / {_cell(rev['model'])} / {_cell(rev['effort'])}", ""]
    lines += _start_context_lines(arm, base)
    lines += _table(
        [
            "counting_mode",
            "Hits",
            "Assessed units or false alarms",
            "Expected defects or missed",
            "Duplicates",
            "Unclear",
            "Precision",
            "Recall",
            "F1",
        ],
        rows,
    ) + [""]
    if "further_units" in arm:
        lines += [f"Further units (further defects per finding): {_num(arm['further_units'])}", ""]
    lines += _spread_lines(arm, base)
    cases = [
        [
            k["case_id"],
            k.get("repetition", "–"),
            k["run_status"],
            "/".join(_num(k["course"][key]) for key in COUNTS_COURSE),
            "/".join(_num(k["contract"][key]) for key in COUNTS_CONTRACT),
        ]
        for k in arm["cases"]
    ]
    lines += _table(
        ["Case", "Rep.", "run_status", "course hits/assessed units/expected", "contract tp/fp/fn/dup/unclear"],
        cases,
    ) + [""]
    failed = _checked_sum([op["failed"], op["aborted"], op["invalid"]], f"{base}.operative failed+aborted+invalid")
    lines.append(
        f"Operative (all planned runs): planned {_num(op['planned'])}, completed {_num(op['completed'])}, "
        f"non-completed {_num(failed)} (failed {_num(op['failed'])}, "
        f"aborted {_num(op['aborted'])}, invalid {_num(op['invalid'])}), expected defects {_num(op['expected'])}, "
        f"hits {_num(op['hits'])}, missed {_num(op['missed'])}, recall {_pct(op['recall'])}, "
        f"clean completed runs {_num(op['clean_completed'])}; non-completed runs: {_runs(op['failed_runs'])}; "
        f"partial results: {_runs(op['partial_runs'])}"
    )
    if "retries" in arm:
        _need(arm["retries"], ("first_failures", "retried", "recovered"), f"{base}.retries")
        r = arm["retries"]
        lines += [
            "",
            f"Non-completed first attempts: {_num(r['first_failures'])}, retries: {_num(r['retried'])} "
            f"(of these completed: {_num(r['recovered'])})",
        ]
    return lines + [""]


def _probe_line(probes: dict) -> str:
    _need(probes, ("applicable", "passed"), "experiment.probes")
    if not probes["applicable"]:
        return f"Probes: not applicable ({probes.get('reason') or 'no reason recorded'})"
    _need(probes, ("isolation", "bait", "isolation_hash"), "experiment.probes")
    parts = []
    for key, name in (("isolation", "isolation probe"), ("bait", "bait probe")):
        _need(probes[key], ("passed", "reason"), f"experiment.probes.{key}")
        parts.append(f"{name} passed" if probes[key]["passed"] else f"{name} NOT passed ({probes[key]['reason']})")
    digest = probes["isolation_hash"]
    return f"Probes: {', '.join(parts)}" + (f" (isolation hash {digest[:8]})" if digest else "")


def _further_units(arm: dict, where: str) -> int:
    """``further_units`` of an arm: 0 if the key is missing (counts of rule v2, no further check). If the key is
    present, ``further_units``, ``course.findings_total`` and ``contract.unclear`` of the arm must all be whole numbers
    (``type(x) is int``: no bool, no float, not even 3.0), because the writer (``scoring``) writes whole numbers only
    under rule v3. The calculation is then plain integer arithmetic: ``room`` is ``course.findings_total`` less
    ``contract.unclear`` and must not be negative (also not for the value 0); the value is 0, or from 1 to
    ``room - 1``: further units belong to confirmed findings, so with any further unit at least one reported finding
    that is not unclear must remain. ``ValueError`` starting with ``where``, naming ``further_units`` and, for a
    wrong type, the counter."""
    if "further_units" not in arm:
        return 0
    value = arm["further_units"]
    counters = {
        "further_units": value,
        "course.findings_total": arm["course"]["findings_total"],
        "contract.unclear": arm["contract"]["unclear"],
    }
    for name, number in counters.items():
        if type(number) is not int:
            raise ValueError(
                f"{where}further_units: {name} {_shown(number)} must be a whole number (int) "
                f"when further_units is present"
            )
    room = counters["course.findings_total"] - counters["contract.unclear"]
    if room < 0:
        raise ValueError(f"{where}further_units {_shown(value)}: contract.unclear exceeds course.findings_total")
    if not (value == 0 or 1 <= value <= room - 1):
        allowed = (
            "0, or a positive whole number of at most "
            f"{_shown(room - 1)} (course.findings_total less contract.unclear less 1)"
            if room > 1
            else "0"
        )
        raise ValueError(f"{where}further_units {_shown(value)} must be {allowed}")
    return value


def _provisional_line(arms: list, where: str = "") -> list[str]:
    """Measurement contract 7: a result with a large share of unclear findings is provisional. ``where`` starts a
    refusal (the comparison names the package)."""
    # both sums and the share are checked (F1R3-2): 10**308, 10**308, 0.5 over three arms is a ValueError, no
    # OverflowError; two counts of 1e308 do not become infinity
    # the total is the number of reported findings: the assessed units (course.findings_total) minus the further units
    # (a missing key, old counts, is 0), subtracted per arm (whole numbers with a key: exact) before the arms are summed
    deductions = [_further_units(arm, where) for arm in arms]
    unclear = _checked_sum([arm["contract"]["unclear"] for arm in arms], f"{where}contract.unclear over the arms")
    reported = [
        _checked(arm["course"]["findings_total"], f"{where}course.findings_total") - deduction
        for arm, deduction in zip(arms, deductions, strict=True)
    ]
    total = _checked_sum(reported, f"{where}course.findings_total less further_units over the arms")
    share = _checked_share(unclear, total, f"{where}share of unclear findings")
    if share is None or share <= UNCLEAR_LIMIT:
        return []
    return [
        f"Provisional: {_num(unclear)} of {_num(total)} findings ({_pct(share, f'{where}share of unclear findings')}) "
        f"unclear; until they are settled, the contract metrics "
        f"count as a provisional development baseline"
    ]


def _experiment_lines(exp: dict, arms: list) -> list[str]:
    lines = []
    if "repetitions" in exp:
        _need(exp, ("repetitions", "case_count"), "experiment")
        k, kinds = exp["repetitions"], exp.get("case_classes") or ["development"]
        what = HOUSE_CASES if kinds == ["development"] else f"cases of class {', '.join(kinds)}"
        lines.append(
            f"Limit of the statement: {_plural(k, 'repetition', 'repetitions')} over "
            f"{_num(exp['case_count'])} cases ({what}, not comparable with the course rows); "
            f"spread from {_plural(k, 'block', 'blocks')} per arm."
        )
    lines += _provisional_line(arms)
    if "probes" in exp:
        lines.append(_probe_line(exp["probes"]))
    if "complete" in exp:
        _need(exp, ("gaps",), "experiment")
        gaps = exp["gaps"]
        if exp["complete"]:
            lines.append("Completeness: yes (every case, arm and repetition has a completed run)")
        else:
            lines.append(f"Completeness: NO, {_plural(len(gaps), 'gap', 'gaps')}")
    if "session_coverage" in exp:
        cov = exp["session_coverage"]
        _need(cov, ("expected", "linked", "missing", "ambiguous", "skipped"), "experiment.session_coverage")
        if not cov["expected"]:
            lines.append("Session coverage: not applicable (no calls with a start record)")
        else:
            linked = _checked(cov["linked"], "experiment.session_coverage.linked")  # before the comparison
            expected = _checked(cov["expected"], "experiment.session_coverage.expected")
            line = f"Session coverage: {_num(linked)} of {_num(expected)} calls found"
            if linked < expected:
                line += (
                    f" (gap: missing {_num(cov['missing'])}, ambiguous {_num(cov['ambiguous'])}, "
                    f"skipped {_num(cov['skipped'])}, unlinked {_num(cov.get('unlinked', 0))})"
                )
            lines.append(line)
    lines = [x for line in lines for x in (line, "")]
    if exp.get("complete") is False:
        for n, gap in enumerate(exp["gaps"]):
            _need(gap, ("case_id", "arm", "repetition", "status", "reason"), f"experiment.gaps[{n}]")
        lines += ["Gaps (case, arm and repetition without a completed run):", ""]
        lines += _table(
            ["Case", "Arm", "Repetition", "run_status", "Reason"],
            [[g["case_id"], g["arm"], g["repetition"], g["status"], g["reason"] or "–"] for g in exp["gaps"]],
        ) + [""]
    return lines


# --- operation reports (P3c): package report, list of operation runs, comparison of two evaluation packages -------


def _assessment_text(a: dict) -> str:
    """Assessment state of an operation run: not yet assessed, or acceptance rate (confirmed over confirmed +
    rejected)."""
    if not a["total"]:
        return "no findings"
    if a["open"] == a["total"]:
        return "not assessed"
    decided = a["confirmed"] + a["rejected"]
    rate = "n/a" if not decided else f"{_pct(a['confirmed'] / decided)} ({a['confirmed']} of {decided})"
    text = f"acceptance rate {rate}, unclear {a['unclear']}"
    return text + (f", not assessed {a['open']}" if a["open"] else "")


def _usage_text(row: dict) -> str:
    usage = row["usage"]
    if not usage:
        return "not_observed"
    names = (("input_tokens", "input"), ("output_tokens", "output"), ("reasoning_tokens", "reasoning"))
    parts = [f"{label} {'not_observed' if usage[key] is None else usage[key]}" for key, label in names]
    return ", ".join(parts + ["cost not_observed"])


def _calls_text(value) -> str:
    return "not_observed" if value is None else str(value)


def _operation_cells(row: dict) -> list:
    sev = row["severities"]
    return [
        row["package"],
        row["round"],
        row["reviewer"],
        row["recipe"] or "not_observed",
        row["area"],
        row["run_status"],
        row["abort_reason"] or "–",
        row["started_at"],
        row["finished_at"] or "–",
        f"high {sev['high']}, medium {sev['medium']}, low {sev['low']}",
        row["verdict"] or "–",
        _assessment_text(row["assessment"]),
        _usage_text(row),
        f"{_calls_text(row['tool_events'])} / {_calls_text(row['read_events'])}",
        row["session"] or "–",
    ]


OPERATION_COLUMNS = [
    "Package",
    "Round",
    "Reviewer",
    "Recipe",
    "Area",
    "run_status",
    "Abort reason",
    "Start",
    "End",
    "Findings",
    "Verdict",
    "Assessment state",
    "Usage",
    "Tool calls / read calls",
    "Session link",
]


def render_package(row: dict) -> str:
    """Report of one operation experiment: one line per column."""
    lines = [
        f"# Package report {row['experiment_id']}",
        "",
        "Comparison kind: operation (no trend, no mean values)",
        "",
    ]
    return (
        "\n".join(
            lines + [f"- {name}: {cell}" for name, cell in zip(OPERATION_COLUMNS, _operation_cells(row), strict=True)]
        )
        + "\n"
    )


def render_operations(rows: list) -> str:
    """One line per operation experiment, aborted ones included; no trend."""
    lines = [
        "# Operation runs",
        "",
        "Comparison kind: operation; one row per experiment, no trend, no mean values.",
        "",
    ]
    return (
        "\n".join(
            lines
            + _table(["Experiment"] + OPERATION_COLUMNS, [[r["experiment_id"]] + _operation_cells(r) for r in rows])
        )
        + "\n"
    )


_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def split_spec(spec: str) -> tuple:
    """``(project or None, experiment/evaluation)`` of ``[PROJECT::]EXPERIMENT/EVALUATION``; the last ``::`` splits
    (an experiment id never contains a colon). A spec that is no text is a ``ValueError`` (fix round 5: the series of
    ``split_spec`` hands in every replacement and hostile value; a number came back unchecked)."""
    if not isinstance(spec, str):
        raise ValueError(f"compare: {_shown(spec)}: a package is named by text")
    if "::" in spec:
        project, _, rest = spec.rpartition("::")
        if not project:
            raise ValueError(f"compare: {_shown(spec)}: the project before '::' is empty")
        return project, rest
    return None, spec


def _read_object(path: Path, via: str = "") -> dict:
    """A JSON file whose root is an object; ``ValueError`` naming the file (unreadable, not UTF-8, nested beyond the
    decoder, or another root) and ``via``, the file that named it (fix round 4: the scores file of a package)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:  # UnicodeDecodeError is a ValueError
        raise ValueError(f"compare: {path}{via}: cannot read JSON ({type(exc).__name__}: {str(exc)[:80]})") from exc
    if not isinstance(data, dict):
        raise ValueError(f"compare: {path}{via}: must be a JSON object")
    return data


def check_plan_jobs(where, plan) -> None:
    """The core form of ``plan.json`` that every reader of a plan needs (the comparison here, the evaluation in
    ``scoring.check_plan`` on top of it): the root an object, ``jobs`` a list of objects with text ``case_id`` and
    ``run_id``. ``case_version`` has no form of its own (F1R3-3): ``pipeline`` copies it unchecked from ``case.json``
    (a number there is a valid case); the comparison compares it by its JSON text (``_version_key``). ``ValueError``
    starting with ``where``."""
    jobs = plan.get("jobs") if isinstance(plan, dict) else None
    if not isinstance(jobs, list):
        raise ValueError(f"{where}: the plan must be an object with a list 'jobs'")
    for n, job in enumerate(jobs):
        if (
            not isinstance(job, dict)
            or not isinstance(job.get("case_id"), str)
            or not isinstance(job.get("run_id"), str)
        ):
            raise ValueError(f"{where}: jobs[{n}] must be an object with a text case_id and run_id")


def _version_key(spec, job) -> tuple:
    """``(case_id, case_version as canonical JSON text)``: hashable and sortable for any version the writer can copy
    from ``case.json`` (text, number, list, object); a version that cannot be written as JSON is a ``ValueError``."""
    try:
        return job["case_id"], json.dumps(job["case_version"], sort_keys=True)
    except (ValueError, TypeError, RecursionError) as exc:  # nested beyond the encoder; not JSON (direct caller)
        raise ValueError(
            f"compare: {spec}: run {_shown(job['run_id'])}: case_version cannot be compared ({type(exc).__name__})"
        ) from exc


def _check_plan(where, plan, spec) -> None:
    """The part of ``plan.json`` the comparison reads (``check_plan_jobs``), in the words of the comparison."""
    check_plan_jobs(f"compare: {where} ({spec})", plan)


def _check_compared(p, files: dict | None = None) -> None:
    """The form of one comparison object (``spec``, ``package``, ``scores``, ``plan``) as ``render_compare`` reads it,
    in the same words for objects read from files and for objects handed in directly. ``files`` (``load_package``) maps
    ``package``, ``scores`` and ``plan`` to the file each was read from: a refusal then names that file (F1R4-2), a
    direct caller gets the spec and the field."""
    if not isinstance(p, dict) or not isinstance(p.get("spec"), str):
        raise ValueError("compare: a package must be an object with a text spec")
    spec = p["spec"]

    def at(part: str) -> str:
        return f"compare: {files[part]} ({spec})" if files else f"compare: {spec}"

    for key in ("package", "scores", "plan"):
        if not isinstance(p.get(key), dict):
            raise ValueError(f"{at(key)}: {key} must be an object")
    if not isinstance(p["package"].get("label"), str):
        raise ValueError(f"{at('package')}: package.label must be text")
    for key in ("reference_hash", "assignment_rule", "parser"):  # compared between both packages: text or absent
        if p["package"].get(key) is not None and not isinstance(p["package"][key], str):
            raise ValueError(f"{at('package')}: package.{key} must be text")
    _check_plan(f"{files['plan'] if files else spec + ' plan'}", p["plan"], spec)
    for job in p["plan"]["jobs"]:
        if "case_version" not in job:
            raise ValueError(f"{at('plan')}: run {_shown(job['run_id'])} has no case_version")
    scores = p["scores"]
    if not isinstance(scores.get("experiment"), dict) or not isinstance(
        scores["experiment"].get("comparison_kind"), str
    ):
        raise ValueError(f"{at('scores')}: scores.experiment.comparison_kind must be text")
    arms = scores.get("arms")
    if not isinstance(arms, list):
        raise ValueError(f"{at('scores')}: scores.arms must be a list")
    for n, arm in enumerate(arms):
        at_arm = f"{at('scores')}: scores.arms[{n}]"
        # the text fields in the form their writer gives them (F1R4-2), before anything is formatted: variant is an arm
        # of the plan (text, scoring.check_plan); reviewer is plan.reviewer (provider, model and effort text or null,
        # scoring._check_plan_head; pipeline._reviewer_info writes text, operation null)
        if (
            not isinstance(arm, dict)
            or not isinstance(arm.get("reviewer"), dict)
            or not isinstance(arm.get("variant"), str)
        ):
            raise ValueError(f"{at_arm} needs a text variant and a reviewer object")
        if any(
            k not in arm["reviewer"] or not (arm["reviewer"][k] is None or isinstance(arm["reviewer"][k], str))
            for k in ("provider", "model", "effort")
        ):
            raise ValueError(f"{at_arm}.reviewer needs provider, model and effort, each text or null")
        course, contract = arm.get("course"), arm.get("contract")
        if (
            "further_units" in arm
            and isinstance(course, dict)
            and "findings_total" in course
            and isinstance(contract, dict)
            and "unclear" in contract
        ):
            _further_units(arm, f"{at_arm}.")  # absent in counts of rule v2: 0; first, so it names the counter
        if not isinstance(course, dict) or not all(_finite(course.get(k)) for k in COUNTS_COURSE):
            raise ValueError(f"{at_arm}.course needs finite numbers {list(COUNTS_COURSE)}")
        if not isinstance(contract, dict) or not _finite(contract.get("unclear")):
            raise ValueError(f"{at_arm}.contract needs a finite number 'unclear'")
        for rates, name in ((course, "course"), (contract, "contract")):  # a rate is a fraction from 0 to 1 (metrics)
            if "f1" not in rates or (rates["f1"] is not None and not (_finite(rates["f1"]) and 0 <= rates["f1"] <= 1)):
                raise ValueError(f"{at_arm}.{name}.f1 must be present as a number from 0 to 1 or null")


def load_package(out_dir, spec: str, settings: dict | None = None) -> dict:
    """Evaluation package and its scores for ``<experiment>/<evaluation>``; both ids are required.

    ``settings`` are those of the project the package belongs to (its ledger gives the case version of a plan from
    before the plan carried it, T-4); ``spec`` stays the name shown in the table."""
    parts = spec.split("/") if isinstance(spec, str) else []
    if len(parts) != 2 or not all(_PART.fullmatch(p) for p in parts):
        raise ValueError(f"compare: {_shown(spec)} is not <experiment>/<evaluation>; both ids are required")
    folder = Path(out_dir) / parts[0] / "evaluations"
    if not (folder / f"{parts[1]}.json").is_file():
        raise ValueError(f"compare: no evaluation package {spec} (the standard scores.json is no package)")
    package = _read_object(folder / f"{parts[1]}.json")
    name = package.get("scores_file")
    if not isinstance(name, str) or not _PART.fullmatch(name.removesuffix(".json")) or name != Path(name).name:
        raise ValueError(f"{folder / (parts[1] + '.json')}: scores_file must be a plain file name, got {_shown(name)}")
    scores = _read_object(folder / name, f" (scores_file of {folder / (parts[1] + '.json')})")
    exp_dir = Path(out_dir) / parts[0]
    plan = _read_object(exp_dir / "plan.json")
    _check_plan(exp_dir / "plan.json", plan, spec)
    if any("case_version" not in job for job in plan["jobs"]):  # plan of phase 2: ask the case row of the experiment
        if settings is None:
            raise ValueError(f"compare: {spec}: the plan has no case_version per run and no ledger was given")
        from modelledger.scoring import historic_case  # late: scoring imports this module

        plan["jobs"] = [
            job
            if "case_version" in job
            else job | {"case_version": historic_case(settings, exp_dir, job)["case_version"]}
            for job in plan["jobs"]
        ]
    loaded = {"spec": spec, "package": package, "scores": scores, "plan": plan}
    _check_compared(
        loaded, {"package": folder / f"{parts[1]}.json", "scores": folder / name, "plan": exp_dir / "plan.json"}
    )  # a refusal names the file it comes from (F1R4-2)
    return loaded


def render_compare(first: dict, second: dict) -> str:
    """Table reviewer x arm of two evaluation packages of course experiments. Cases (with their versions), reference
    hash, assignment rule and parser version must be equal, else ValueError naming the difference. The form of both
    objects is checked first (``ValueError`` naming the field), also for objects handed in directly."""
    _check_compared(first)
    _check_compared(second)
    both = f"{first['spec']} against {second['spec']}"  # a difference of the two packages names both (fix round 4)
    for key in ("reference_hash", "assignment_rule", "parser"):
        if first["package"].get(key) != second["package"].get(key):
            raise ValueError(
                f"compare: {both}: package.{key} differs ({_shown(first['package'].get(key))} against "
                f"{_shown(second['package'].get(key))})"
            )
    cases = [{_version_key(p["spec"], j) for j in p["plan"]["jobs"]} for p in (first, second)]
    if cases[0] != cases[1]:
        raise ValueError(f"compare: {both}: the cases of the plans differ ({sorted(cases[0] ^ cases[1])})")
    for p in (first, second):
        if p["scores"]["experiment"]["comparison_kind"] != "course":
            raise ValueError(f"compare: {p['spec']} is no course experiment")
    rows = [
        [
            " / ".join(_cell(arm["reviewer"][k]) for k in ("provider", "model", "effort")),
            _cell(arm["variant"]),
            p["spec"],
            "/".join(_cell(arm["course"][k]) for k in COUNTS_COURSE),
            _pct(arm["course"]["f1"]),
            _pct(arm["contract"]["f1"]),
            _cell(arm["contract"]["unclear"]),
        ]
        for p in (first, second)
        for arm in p["scores"]["arms"]
    ]
    head = (
        ["# Comparison of two evaluation packages", ""]
        + [f"- {p['spec']}: {p['package']['label']}" for p in (first, second)]
        + [""]
    )
    for p in (first, second):  # the provisional mark of the report applies to every package (measurement contract 7)
        head += [f"{p['spec']}: {line}" for line in _provisional_line(p["scores"]["arms"], f"compare: {p['spec']}: ")]
    head += [""] if any(_provisional_line(p["scores"]["arms"]) for p in (first, second)) else []
    return (
        "\n".join(
            head
            + _table(
                [
                    "Reviewer",
                    "Arm",
                    "Package",
                    "course hits/assessed units/expected",
                    "course F1",
                    "contract F1",
                    "Unclear",
                ],
                rows,
            )
        )
        + "\n"
    )


def render_report(report_input: dict) -> str:
    """Render the report; raises ValueError (with key path) if a required key is missing."""
    _need(report_input, REPORT_INPUT_FORM, "")
    exp = report_input["experiment"]
    _need(exp, ("experiment_id", "comparison_kind", "metric"), "experiment")
    lines = [
        f"# Report {exp['experiment_id']}",
        "",
        f"Comparison kind: {exp['comparison_kind']} · Metric: {exp['metric']}",
        "",
    ]
    for index, arm in enumerate(report_input["arms"]):
        _check_arm(arm, f"arms[{index}]")
    lines += _experiment_lines(exp, report_input["arms"])
    for index, arm in enumerate(report_input["arms"]):
        lines += _arm_section(arm, index)
    rows = []
    for name, cov in report_input["coverage"].items():
        _need(cov, ("observed", "total"), f"coverage.{name}")
        share = _checked_share(cov["observed"], cov["total"], f"coverage.{name}")
        rows.append([name, cov["observed"], cov["total"], _pct(share)])
    lines += ["## Coverage by field", ""] + _table(["Field", "Observed", "Total", "Share"], rows)
    return "\n".join(lines) + "\n"
