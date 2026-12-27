"""Assignments of findings to reference defects and the counts of both counting modes (13.4)."""

import json
from pathlib import Path

from modelledger.contracts import ASSESSMENT, ASSIGNMENT_FORM, ASSIGNMENT_OPTIONAL, COUNTING_MODE

FURTHER = ASSIGNMENT_OPTIONAL[0]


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


def load_assignments(path, house: bool = False) -> list[dict]:
    """Read a JSON list of assignments; every entry has the keys of ASSIGNMENT_FORM and, if it likes,
    ``further_defect_ids``; with ``house`` (house rounds) all of ASSIGNMENT_OPTIONAL. The form of every field is checked
    (``_id_problems``); a refusal is a ``ValueError`` naming the file, the entry and the field. That a further defect
    belongs to a reference (``validate_assignments``) or a defect class to the catalog is not known here."""
    return parse_assignments(read_assignments_bytes(path), path, house)


def read_assignments_bytes(path) -> bytes:
    """The bytes of an assignments file; a file that cannot be read is a ``ValueError`` naming it."""
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise ValueError(f"{path}: cannot read JSON ({type(exc).__name__}: {str(exc)[:80]})") from exc


class IntBeyondDigitLimit:
    """Stands for a JSON int the text conversion of Python refuses (more digits than the interpreter allows), so the
    form check can name the field instead of the whole file failing."""


def _parse_int(text: str):
    try:
        return int(text)
    except ValueError:  # the digit limit of the text conversion
        return IntBeyondDigitLimit()


def parse_assignments(raw: bytes, path, house: bool = False) -> list[dict]:
    """``load_assignments`` for bytes already read: the same bytes can be scored and hashed."""
    try:
        data = json.loads(raw.decode("utf-8"), parse_int=_parse_int)
    except (ValueError, RecursionError) as exc:  # RecursionError: JSON nested beyond the decoder
        raise ValueError(f"{path}: cannot read JSON ({type(exc).__name__}: {str(exc)[:80]})") from exc
    return check_assignments(data, path, house)


def check_assignments(data, path, house: bool = False) -> list[dict]:
    """The form check of ``load_assignments`` for a list already read; ``path`` names its place in the message."""
    if not isinstance(data, list):
        raise ValueError(f"{path}: must be a JSON list")
    optional = ASSIGNMENT_OPTIONAL if house else (FURTHER,)
    for i, entry in enumerate(data):
        if not isinstance(entry, dict) or not set(ASSIGNMENT_FORM) <= set(entry) <= set(ASSIGNMENT_FORM + optional):
            raise ValueError(f"{path}: entry {i}: keys must be {list(ASSIGNMENT_FORM)} and may add {list(optional)}")
        if not isinstance(entry["assessment"], str) or entry["assessment"] not in ASSESSMENT:
            raise ValueError(f"{path}: entry {i}: unknown assessment {_shown(entry['assessment'])}")
        problems = _text_problems(entry) + _id_problems(entry)
        if problems:
            raise ValueError(f"{path}: entry {i}: " + "; ".join(problems))
    return data


def _text_problems(a: dict) -> list[str]:
    """One text per field of ``decided_by`` and ``reason`` that is no text or is empty."""
    wrong = [k for k in ("decided_by", "reason") if not isinstance(a[k], str) or not a[k].strip()]
    return [f"{key} must be a non-empty string" for key in wrong]


def _id_problems(a: dict) -> list[str]:
    """One text per field with the wrong type: ``finding_id`` and ``assessment`` are text, ``defect_id`` and
    ``duplicate_of`` are text or null, ``further_defect_ids`` (if present) a list of distinct non-empty texts that
    does not repeat ``defect_id`` and is empty unless the assessment is ``confirmed``. Checked before any set, count,
    lookup or message uses the value (a list would be unhashable there, an int beyond the digit limit cannot be
    shown)."""
    problems = []
    for key in ("finding_id", "assessment"):
        if not isinstance(a.get(key), str):
            problems.append(f"{key} must be text, not {type(a.get(key)).__name__}")
    for key in ("defect_id", "duplicate_of"):
        if a.get(key) is not None and not isinstance(a.get(key), str):
            problems.append(f"{key} must be text or null, not {type(a.get(key)).__name__}")
    return problems + _further_problems(a)


def _further_problems(a: dict) -> list[str]:
    """The texts for a wrong ``further_defect_ids`` of an assignment (none if the key is missing). Entries are checked
    for their type before the set of the entries is made."""
    if FURTHER not in a:
        return []
    value = a[FURTHER]
    if not isinstance(value, list):
        return [f"{FURTHER} must be a list, not {type(value).__name__}"]
    problems = []
    for n, entry in enumerate(value):
        if not isinstance(entry, str):
            problems.append(f"{FURTHER}[{n}] must be text, not {type(entry).__name__}")
        elif not entry.strip():
            problems.append(f"{FURTHER}[{n}] must not be empty")
    texts = [entry for entry in value if isinstance(entry, str) and entry.strip()]
    if len(set(texts)) != len(texts):
        problems.append(f"{FURTHER} names a defect twice")
    if isinstance(a.get("defect_id"), str) and a["defect_id"] in texts:
        problems.append(f"{FURTHER} must not repeat defect_id {_shown(a['defect_id'])}")
    if value and a.get("assessment") != "confirmed":
        problems.append(f"{FURTHER} must be empty unless the assessment is confirmed")
    return problems


def further_units(assignments) -> int:
    """The number of further defects the assignments name: each entry of ``further_defect_ids`` is one more unit that
    was assessed (measurement contract 7). Assignments of the form ``validate_assignments`` accepts."""
    return sum(len(a.get(FURTHER, [])) for a in assignments)


def _named(assignments) -> list[str]:
    """The defects the confirmed assignments name, one entry per naming: ``defect_id`` and every further defect."""
    return [d for a in assignments if a["assessment"] == "confirmed" for d in (a["defect_id"], *a.get(FURTHER, []))]


def validate_assignments(findings, reference, assignments) -> list[str]:
    """Return error texts (empty = valid); one assignment per finding, rules of measurement contract 7.

    The form of every input is checked before any lookup, set or sort uses it: ``findings`` a list of objects with a
    text ``finding_id``, ``reference`` an object with a list ``defects`` of objects with a text ``defect_id``,
    ``assignments`` a list. A broken container ends the check with one text; a broken entry gets its own text."""
    if not isinstance(findings, list):
        return [f"findings: must be a list, not {type(findings).__name__}"]
    if not isinstance(reference, dict) or not isinstance(reference.get("defects"), list):
        return ["reference: must be an object with a list 'defects'"]
    if not isinstance(assignments, list):
        return [f"assignments: must be a list, not {type(assignments).__name__}"]
    errors = []
    for n, f in enumerate(findings):
        if not isinstance(f, dict) or not isinstance(f.get("finding_id"), str):
            errors.append(f"finding {n}: must be an object with a text finding_id")
    for n, d in enumerate(reference["defects"]):
        if not isinstance(d, dict) or not isinstance(d.get("defect_id"), str):
            errors.append(f"reference defect {n}: must be an object with a text defect_id")
    if errors:
        return errors
    ids = [f["finding_id"] for f in findings]
    errors += [f"{i}: finding_id not unique" for i in sorted({i for i in ids if ids.count(i) > 1})]
    known = set(ids)
    defects = {d["defect_id"] for d in reference["defects"]}
    by_id, malformed = {}, set()
    for n, a in enumerate(assignments):
        problems = (
            ["must be an object"]
            if not isinstance(a, dict)
            else (
                [f"{k} missing" for k in ASSIGNMENT_FORM if k not in a]
                + [f"unknown key {_shown(k)}" for k in a if k not in (*ASSIGNMENT_FORM, FURTHER)]
                or _id_problems(a)
            )
        )
        if problems:
            label = (
                a["finding_id"] if isinstance(a, dict) and isinstance(a.get("finding_id"), str) else f"assignment {n}"
            )
            errors += [f"{label}: {problem}" for problem in problems]
            malformed.add(label)
            continue
        fid = a["finding_id"]
        if fid not in known:
            errors.append(f"{fid}: assignment for an unknown finding")
        elif fid in by_id:
            errors.append(f"{fid}: more than one assignment")
        else:
            by_id[fid] = a
    errors += [f"{fid}: no assignment" for fid in sorted(known - set(by_id) - malformed)]
    originals = {}
    for fid, a in by_id.items():
        kind, did, dup = a["assessment"], a["defect_id"], a["duplicate_of"]
        if kind not in ASSESSMENT:
            errors.append(f"{fid}: unknown assessment {_shown(kind)}")
        errors += [f"{fid}: {problem}" for problem in _text_problems(a)]
        errors += [
            f"{fid}: {FURTHER} names {_shown(d)}, which is no defect of the reference"
            for d in a.get(FURTHER, [])
            if d not in defects
        ]
        if kind == "confirmed":
            if did not in defects:
                errors.append(f"{fid}: confirmed needs a defect_id from the reference, got {_shown(did)}")
            if dup is None:
                originals.setdefault(did, []).append(fid)
        else:
            if did is not None:
                errors.append(f"{fid}: {kind} must have defect_id null")
            if dup is not None:
                errors.append(f"{fid}: duplicate_of only allowed for confirmed")
    for fid, a in by_id.items():
        dup = a["duplicate_of"]
        if a["assessment"] != "confirmed" or dup is None:
            continue
        target = by_id.get(dup)
        if (
            dup == fid
            or target is None
            or target["assessment"] != "confirmed"
            or target["defect_id"] != a["defect_id"]
            or target["duplicate_of"] is not None
        ):
            errors.append(
                f"{fid}: duplicate_of {_shown(dup)} must be another confirmed original finding of the same defect"
            )
    for did, ids in originals.items():
        if len(ids) > 1:
            errors.append(
                f"{', '.join(sorted(ids))}: several confirmed findings for defect {_shown(did)} without duplicate_of"
            )
    return errors


def counts(findings, reference, assignments, counting_mode) -> dict:
    """Counts per counting mode (13.4): ``course`` or ``contract``; no rates here.

    Hits are the defects any confirmed assignment names (``defect_id`` or a further defect), each once. ``course``
    counts assessed units: the findings plus the further defects (``further_units``), so hits never exceed the total.
    For every named defect each naming after the first is a duplicate; ``duplicates`` is their sum."""
    if not isinstance(counting_mode, str) or counting_mode not in COUNTING_MODE:
        raise ValueError(f"unknown counting_mode {_shown(counting_mode)}")
    errors = validate_assignments(findings, reference, assignments)
    if errors:
        raise ValueError("invalid assignments: " + "; ".join(errors))
    expected = len(reference["defects"])
    kinds = [a["assessment"] for a in assignments]
    named = _named(assignments)
    hits = len(set(named))
    if counting_mode == "course":
        return {"hits": hits, "findings_total": len(findings) + further_units(assignments), "expected": expected}
    return {
        "tp": hits,
        "fp": kinds.count("rejected"),
        "fn": expected - hits,
        "duplicates": len(named) - hits,
        "unclear": kinds.count("unclear"),
    }
