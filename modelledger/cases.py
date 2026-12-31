"""Load cases and reference solutions; build the reviewer input per course arm (``CONTRACTS.md``, sections 7 and 8)."""

import json
import re
from pathlib import Path

from modelledger.contracts import (
    ARMS,
    CASE_CLASS,
    CASE_FORM,
    CASE_META_FORM,
    DEFECT_FORM,
    REFERENCE_FORM,
    SEVERITY,
    check_reviewer_input,
)

_FORMAT = (
    "Report each finding as a block: a line 'ISSUE: <description>' followed by a line "
    "'SEVERITY: <high|medium|low>'. Report nothing else."
)
_HOUSE_FORMAT = (
    "Report each finding as one line `<MUSS|SOLL|HINWEIS> | <file>:<line> | <error class "
    "or -> | <text>`. If you find nothing, answer with the single line `NONE`. Report "
    "nothing else."
)
# The standard of house_standard (addendum 1.4), derived from the rejection rule of the assignment judges; narrower
# than rule v2 on purpose. One text, single spaces where the template breaks lines.
_HOUSE_STANDARD = (
    "Report a finding only if the change behaves wrongly against the task, the requirements or a contract visible "
    "in the material: name the input or situation and the wrong result. Do not report style, naming or the wording "
    "of messages; missing tests; performance or portability that no requirement asks for; inputs that the code in "
    "the material cannot produce; behaviour that the task or the requirements ask for or leave open; remarks "
    "without effect on a result. If you cannot decide from the material whether something is a defect, report it "
    "as HINWEIS and say what you could not check."
)
# The second version of the standard (house_standard_v2, addendum 1.5), confirmed by the managing director on
# 2026-11-12. One text, single spaces where the template breaks lines; _HOUSE_STANDARD above stays as it is.
_HOUSE_STANDARD_V2 = (
    "Report a finding only if the change behaves wrongly against the task, the requirements or a contract visible "
    "in the material: name the input or situation and the wrong result. Data that reaches the code from a file, "
    "the command line, the environment or a caller can have any type and value, also where the code in the "
    "material writes such data itself; a crash or a wrong result on such data is a finding. Where the task and "
    "the requirements are silent, measure the change against its evident purpose: a check that lets invalid data "
    "pass, a record that states something that did not happen and a step that loses data a later step needs are "
    "findings. Do not report style, naming or the wording of messages; missing tests; performance or portability "
    "that no requirement asks for; situations that no input can bring about; behaviour that the task or the "
    "requirements ask for; remarks without effect on a result. If you cannot decide from the material whether "
    "something is a defect, report it as HINWEIS and say what you could not check."
)
_HASH = re.compile(r"[0-9a-f]{64}")
_META_TEXTS = (
    "project",
    "repo",
    "base_revision",
    "candidate_revision",
    "visible_requirements",
    "language",
    "risk_group",
    "split",
    "defect_family",
)
# Neutral wording, a decision of package P1c: the course wording is not available.
INSTRUCTIONS = {
    "l4_diff_only": "Review the change (title and diff). " + _FORMAT,
    "l4_context": "Review the change (title, diff, task and context). " + _FORMAT,
    "l5_no_context": "Review the change (title and diff). " + _FORMAT,
    "l5_full": "Review the change (title, diff, task and full context). " + _FORMAT,
    "l5_selective_15": "Review the change (title, diff, task and selected context). " + _FORMAT,
    "l6_general": "Review the change (title, diff, task and selected context). " + _FORMAT,
    "l6_ensemble:security": "Review the change for security problems only (title, diff, task and "
    "selected context). " + _FORMAT,
    "l6_ensemble:pattern": "Review the change for deviations from established code patterns only "
    "(title, diff, task and selected context). " + _FORMAT,
    "house_diff_only": "Review the change (title and diff). " + _HOUSE_FORMAT,
    "house_context": "Review the change (title, diff, task and context). " + _HOUSE_FORMAT,
    # Addendum 1.4: the visible requirements of the case; house_standard adds the standard before the format.
    "house_requirements": "Review the change (title, diff, task, requirements and context). " + _HOUSE_FORMAT,
    "house_standard": "Review the change (title, diff, task, requirements and context). "
    + _HOUSE_STANDARD
    + " "
    + _HOUSE_FORMAT,
    # Addendum 1.5: the second version of the standard, a recipe of its own.
    "house_standard_v2": "Review the change (title, diff, task, requirements and context). "
    + _HOUSE_STANDARD_V2
    + " "
    + _HOUSE_FORMAT,
    # A real review (P3c): the order above the instruction names scope, standard and diff files; the reviewer reads
    # the work tree itself, and the answer ends with a verdict line (findings.parse_operation_findings).
    "house_operation": (
        "Review the change as instructed above. You may read the working tree and the diff files "
        "named above. Begin your answer with one line per finding `<MUSS|SOLL|HINWEIS> | "
        "<file>:<line or -> | <error class or -> | <text>`, or the single line `NONE`; then an "
        "empty line; then your reasoning; end with the single line `VERDICT: APPROVED` or "
        "`VERDICT: REVISE`."
    ),
}


def validate_meta(meta) -> list[str]:
    """Error texts for the ``meta`` of a case file (empty list = valid)."""
    if not isinstance(meta, dict) or set(meta) != set(CASE_META_FORM):
        return [f"meta: keys must be exactly {list(CASE_META_FORM)}"]
    errors = []
    if meta["case_class"] not in CASE_CLASS:
        errors.append(f"case_class: must be one of {list(CASE_CLASS)}")
    size = meta["size"]
    if size is not None and not (isinstance(size, int) and not isinstance(size, bool) and size >= 0):
        errors.append("size: must be a non-negative integer or null")
    manifest = meta["source_manifest"]
    if manifest is not None and not (
        isinstance(manifest, dict)
        and all(isinstance(k, str) and isinstance(v, str) and _HASH.fullmatch(v) for k, v in manifest.items())
    ):
        errors.append("source_manifest: must be null or a dict of path -> 64 lowercase hex characters")
    digest = meta["diff_hash"]
    if digest is not None and not (isinstance(digest, str) and _HASH.fullmatch(digest)):
        errors.append("diff_hash: must be null or 64 lowercase hex characters")
    if meta["candidate_revision"] is None and manifest is None:
        errors.append("candidate_revision/source_manifest: one of them must be set")
    errors += [
        f"{k}: must be a string or null" for k in _META_TEXTS if meta[k] is not None and not isinstance(meta[k], str)
    ]
    return errors


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path}: cannot read JSON ({exc})") from exc


def load_cases(case_dir, retired=frozenset()) -> dict[str, dict]:
    """Read ``<case_dir>/<name>/case.json`` for every sub folder; other files are ignored.

    Folders named in ``retired`` (the caller takes them from ``case_status`` of the references) are not read.
    """
    root = Path(case_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"case directory not found: {root}")
    result = {}
    for folder in sorted(p for p in root.iterdir() if p.is_dir() and p.name not in retired):
        path = folder / "case.json"
        if not path.is_file():
            continue
        case = _read_json(path)
        if not isinstance(case, dict) or set(case) != set(CASE_FORM):
            raise ValueError(f"{path}: keys must be exactly {list(CASE_FORM)}")
        if case["case_id"] != folder.name:
            raise ValueError(f"{path}: case_id {case['case_id']!r} differs from folder name")
        if case["task"] is not None and not isinstance(case["task"], str):
            raise ValueError(f"{path}: task must be a string or null")
        contexts = case["contexts"]
        if not isinstance(contexts, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in contexts.items()
        ):
            raise ValueError(f"{path}: contexts must be a dict of name -> text")
        errors = validate_meta(case["meta"])
        if errors:
            raise ValueError(f"{path}: {'; '.join(errors)}")
        result[case["case_id"]] = case
    return dict(sorted(result.items()))


def load_references(reference_dir) -> dict[str, dict]:
    """Read ``<reference_dir>/<case_id>.json``; result maps case_id to the reference solution."""
    root = Path(reference_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"reference directory not found: {root}")
    result = {}
    for path in sorted(root.glob("*.json")):
        ref = _read_json(path)
        if not isinstance(ref, dict) or set(ref) != set(REFERENCE_FORM):
            raise ValueError(f"{path}: keys must be exactly {list(REFERENCE_FORM)}")
        if not isinstance(ref["defects"], list):
            raise ValueError(f"{path}: defects must be a list")
        seen = set()
        for i, defect in enumerate(ref["defects"]):
            if not isinstance(defect, dict) or set(defect) != set(DEFECT_FORM):
                raise ValueError(f"{path}: defect {i} keys must be exactly {list(DEFECT_FORM)}")
            if defect["severity"] not in SEVERITY:
                raise ValueError(f"{path}: defect {i} has unknown severity {defect['severity']!r}")
            if not isinstance(defect["critical"], bool):
                raise ValueError(f"{path}: defect {i} critical must be a bool")
            for key in ("evidence", "confirmed_by"):
                if defect[key] is not None and not isinstance(defect[key], str):
                    raise ValueError(f"{path}: defect {i} {key} must be a string or null")
            if defect["defect_id"] in seen:
                raise ValueError(f"{path}: defect_id {defect['defect_id']!r} is not unique")
            seen.add(defect["defect_id"])
        result[path.stem] = ref
    return result


def selected_contexts(case: dict, arm: str) -> list[str]:
    """Context names ``reviewer_input`` writes for ``arm``, in its order; arms without context: []."""
    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}")
    spec = ARMS[arm]
    if not spec["includes_context"]:
        return []
    names = sorted(case["contexts"])
    return names[:15] if spec["context_source"] == "selective_15" else names


def reviewer_input(case: dict, arm: str, role: str | None = None) -> dict:
    """Build the reviewer input for ``arm`` (13.2); never takes a reference solution.

    context_source selective_15 keeps at most the first 15 names in sorted order; the real
    selection follows in a later phase.
    """
    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}")
    spec = ARMS[arm]
    if bool(spec["roles"]) != (role is not None) or (role is not None and role not in spec["roles"]):
        raise ValueError(f"arm {arm!r}: role {role!r} is invalid (allowed: {list(spec['roles'])})")
    result = {
        "case_id": case["case_id"],
        "arm": arm,
        "title": case["title"],
        "diff": case["diff"],
        "instructions": INSTRUCTIONS[f"{arm}:{role}" if role else arm],
    }
    if spec["includes_task"]:
        if case["task"] is None:
            raise ValueError(f"case {case['case_id']!r}: arm {arm!r} needs a task but it is null")
        result["task"] = case["task"]
    if spec["includes_requirements"]:
        requirements = case["meta"]["visible_requirements"]
        if not (requirements or "").strip():
            raise ValueError(f"case {case['case_id']!r}: arm {arm!r} needs visible requirements but there are none")
        result["requirements"] = requirements
    if spec["includes_context"]:
        result["context"] = "\n".join(f"### {n}\n{case['contexts'][n]}\n" for n in selected_contexts(case, arm))
    errors = check_reviewer_input(result)
    if errors:
        raise AssertionError(f"reviewer input violates the contract: {errors}")
    return result
