"""Metrics for the review-metrics experiments (RFC 0029 measurement contract, 7 and 13.4).

Rates are fractions between 0 and 1 (float); a rate without denominator is ``None``.
No rounding and no percent conversion here (the report does that). Standard library only.
"""

from .contracts import COUNTS_CONTRACT, COUNTS_COURSE, METRICS_EXTRA, PLANNED_RUN_FORM, RUN_STATUS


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


def _count(owner: str, name: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{owner}.{name}: must be an int, got {_shown(value)}")
    if value < 0:
        raise ValueError(f"{owner}.{name}: must not be negative, got {_shown(value)}")
    return value


def _checked_int(value: int, what: str) -> int:
    """A count this module computed (a sum of counts), checked: it must convert to a float without overflow (F1R3-1);
    an int sum of two counts of ``10**308`` cannot. ``ValueError`` naming ``what``."""
    try:
        float(value)
    except OverflowError as exc:
        raise ValueError(f"{what}: {_shown(value)} is no number a float can hold") from exc
    return value


def _check_counts(counts, keys: tuple, owner: str) -> None:
    if not isinstance(counts, dict):
        raise ValueError(f"{owner}: counts must be a dict")
    for key in keys:
        if key not in counts:
            raise ValueError(f"{owner}.{key}: missing key")
    for key in counts:
        if key not in keys:
            raise ValueError(f"{owner}.{key}: unknown key")
        _count(owner, key, counts[key])


def _rate(numerator: int, denominator: int):
    return numerator / denominator if denominator else None


def course_metrics(counts: dict) -> dict:
    """Course counting (13.4): precision = hits / findings_total, recall = hits / expected."""
    _check_counts(counts, COUNTS_COURSE, "course")
    hits, total, expected = counts["hits"], counts["findings_total"], counts["expected"]
    if hits > expected:
        raise ValueError(f"course.hits: {_shown(hits)} exceeds expected {_shown(expected)}")
    if hits > total:
        raise ValueError(f"course.hits: {_shown(hits)} exceeds findings_total {_shown(total)}")
    return {
        **counts,
        "precision": _rate(hits, total),
        "recall": _rate(hits, expected),
        "f1": _rate(2 * hits, total + expected),
    }


def contract_metrics(counts: dict) -> dict:
    """Contract counting (13.4): duplicates and unclear are passed through as noise measures."""
    _check_counts(counts, COUNTS_CONTRACT, "contract")
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    return {
        **counts,
        "precision": _rate(tp, tp + fp),
        "recall": _rate(tp, tp + fn),
        "f1": _rate(2 * tp, 2 * tp + fp + fn),
    }


def spread(blocks: list[dict]) -> dict:
    """Spread of an arm over its repetition blocks (13.4, micro mean per block).

    A block is ``{"repetition": n, "course": counts, "contract": counts}`` with the counts already
    summed over all cases. Per block both counting modes give their rates; over the blocks each rate
    gets mean, minimum and maximum. A block whose rate is ``None`` stays in ``blocks``, is named in
    ``null_blocks`` and is left out of the three values; ``valid_blocks`` counts the others. One
    block gives no spread: ``single`` is true, ``summary`` is ``None``. Case rates are never averaged.
    """
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("blocks: must be a non-empty list")
    out, seen = [], set()
    for block in blocks:
        if not isinstance(block, dict) or set(block) != {"repetition", "course", "contract"}:
            raise ValueError("blocks: every block needs exactly repetition, course and contract")
        number = _count("block", "repetition", block["repetition"])
        if number < 1 or number in seen:
            raise ValueError(f"block.repetition: {_shown(number)} is not a new repetition number from 1")
        seen.add(number)
        out.append(
            {
                "repetition": number,
                "course": course_metrics(block["course"]),
                "contract": contract_metrics(block["contract"]),
            }
        )
    summary = None
    if len(out) > 1:
        summary = {}
        for mode in ("course", "contract"):
            summary[mode] = {}
            for rate in METRICS_EXTRA:
                values = [b[mode][rate] for b in out if b[mode][rate] is not None]
                summary[mode][rate] = {
                    "mean": sum(values) / len(values) if values else None,
                    "min": min(values) if values else None,
                    "max": max(values) if values else None,
                    "valid_blocks": len(values),
                    "null_blocks": [b["repetition"] for b in out if b[mode][rate] is None],
                }
    return {
        "repetitions": len(out),
        "single": len(out) == 1,
        "blocks": out,
        "summary": summary,
        "note": "one repetition, no spread" if len(out) == 1 else None,
    }


def _check_run(run, seen: set) -> tuple[int, int]:
    """Validate one planned run; returns ``(expected, hits)`` with hits 0 for a run without usable result."""
    if not isinstance(run, dict):
        raise ValueError("planned_runs: each run must be a dict")
    for key in PLANNED_RUN_FORM:
        if key not in run:
            raise ValueError(f"run.{key}: missing key")
    for key in run:
        if key not in PLANNED_RUN_FORM:
            raise ValueError(f"run.{key}: unknown key")
    run_id, status, partial = run["run_id"], run["run_status"], run["partial"]
    if not isinstance(run_id, str) or not run_id:  # before the set lookup: a list would be unhashable there
        raise ValueError(f"run.run_id: must be a non-empty string, got {_shown(run_id)}")
    if run_id in seen:
        raise ValueError(f"run.run_id: duplicate {_shown(run_id)}")
    seen.add(run_id)
    if not isinstance(status, str) or status not in RUN_STATUS:
        raise ValueError(f"run.run_status: unknown value {_shown(status)}")
    if not isinstance(partial, bool):
        raise ValueError(f"run.partial: must be a bool, got {_shown(partial)}")
    expected = _count("run", "expected", run["expected"])
    done = status == "completed"
    if done and partial:
        raise ValueError("run.partial: a completed run cannot be partial")
    if done or partial:
        hits = _count("run", "hits", run["hits"])
        if hits > expected:
            raise ValueError(f"run.hits: {_shown(hits)} exceeds expected {_shown(expected)}")
        return expected, hits
    if run["hits"] is not None:
        raise ValueError("run.hits: must be None for a run without usable result")
    return expected, 0


def operative_summary(planned_runs: list[dict]) -> dict:
    """Operative evaluation (CONTRACTS.md, section 10): failed runs without result count as 0 hits. The root is a list
    of runs (the empty list is valid); anything else is a ``ValueError``."""
    if not isinstance(planned_runs, list):
        raise ValueError(f"planned_runs: must be a list of runs, got {type(planned_runs).__name__}")
    out = {
        "planned": len(planned_runs),
        "completed": 0,
        "failed": 0,
        "aborted": 0,
        "invalid": 0,
        "expected": 0,
        "hits": 0,
        "failed_runs": [],
        "partial_runs": [],
        "clean_completed": 0,
    }
    seen = set()
    for run in planned_runs:
        expected, hits = _check_run(run, seen)
        run_id, status, partial, done = (
            run["run_id"],
            run["run_status"],
            run["partial"],
            run["run_status"] == "completed",
        )
        out[status] += 1
        out["expected"] += expected
        out["hits"] += hits
        if done:
            out["clean_completed"] += expected == 0
        else:
            out["failed_runs"].append(run_id)
            if partial:
                out["partial_runs"].append(run_id)
    for key in ("expected", "hits"):  # F1R3-1: a sum of counts is a result; it must be a number a float can hold
        _checked_int(out[key], f"planned_runs: the sum of {key}")
    out["missed"] = out["expected"] - out["hits"]  # 0 <= missed <= expected: checked with it
    out["recall"] = _rate(out["hits"], out["expected"])  # hits <= expected: a fraction from 0 to 1
    return out
