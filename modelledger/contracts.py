"""Field set 1.0, data forms and validation for the review-metrics ledger.

``CONTRACTS.md`` describes these forms: the field set (section 1), the data
forms (section 7), the arms (section 8) and the counting modes (section 9).
Plain tuples, dicts and functions only; standard library only.

Rates are fractions between 0 and 1; a rate that is not defined (denominator 0)
is ``None``. Only the report converts to percent with two decimals.
"""

import hashlib
import json
import math
import re

from modelledger import mq_result

SCHEMA_VERSION = "1.0"
# Addendum 1.6 (house rounds, package M3): rows of an imported ModelQuorum house round carry schema 1.1 and the extra
# fields of HOUSE_FIELDS; rows of schema 1.0 stay valid unchanged and may not carry those fields.
# Addendum 1.7 (package K): new house rows carry schema 1.2 with the fields of HOUSE_FIELDS_1_2 and two more states of
# an empty field; rows of schema 1.1 stay valid, a ledger may mix the versions.
HOUSE_SCHEMA_VERSION = "1.2"
HOUSE_SCHEMA_VERSIONS = ("1.1", HOUSE_SCHEMA_VERSION)
SCHEMA_VERSIONS = (SCHEMA_VERSION, *HOUSE_SCHEMA_VERSIONS)
GENESIS_HASH = "0" * 64

RECORD_TYPES = ("experiment", "case", "reference", "run", "context", "finding", "effort", "repair")
COMMON_FIELDS = ("schema_version", "record_type", "written_at", "prev_hash", "line_hash", "status")

# Literal copy of the table "Field set 1.0" (13.5), including the additions of 13.5
# (run.metric, run.area, effort.session_ref, effort.first_output_at).
# For "case", candidate_revision and source_manifest are alternatives: one must be present.
FIELDS = {
    "experiment": (
        "experiment_id",
        "comparison_kind",
        "metric",
        "hypothesis",
        "primary_metric",
        "metric_basis",
        "effect_threshold",
        "constraints",
        "variants",
        "planned_runs",
        "budget",
        "owner",
        "approval_status",
    ),
    "case": (
        "case_id",
        "case_version",
        "case_class",
        "project",
        "repo",
        "base_revision",
        "candidate_revision",
        "source_manifest",
        "diff_hash",
        "task",
        "visible_requirements",
        "language",
        "size",
        "risk_group",
        "area",
        "split",
        "defect_family",
    ),
    "reference": (
        "reference_version",
        "case_id",
        "defect_id",
        "cause",
        "location",
        "impact",
        "severity",
        "critical",
        "confirmed_by",
        "evidence",
        "required_sources",
        "case_status",
    ),
    "run": (
        "run_id",
        "experiment_id",
        "metric",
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
        "knowledge_release",
        "index_generation",
        "session_ref",
        "started_at",
        "first_output_at",
        "finished_at",
        "run_status",
        "abort_reason",
    ),
    "context": (
        "context_id",
        "run_id",
        "query",
        "available_scope",
        "candidates",
        "selected",
        "delivered",
        "source_versions",
        "search_channel",
        "rank",
        "selection_reason",
        "context_tokens",
        "context_chars",
        "token_count_method",
        "gaps",
        "index_build_ms",
        "retrieval_ms",
    ),
    "finding": (
        "finding_id",
        "run_id",
        "raw_ref",
        "cause",
        "location",
        "impact",
        "severity",
        "defect_class",
        "duplicate_of",
        "defect_id",
        "assessment",
        "assessed_by",
        "assessment_reason",
        "assessed_at",
        "found_after_run",
        "control_test_level",
    ),
    "effort": (
        "call_id",
        "parent_call_id",
        "run_id",
        "session_ref",
        "role",
        "provider",
        "started_at",
        "first_output_at",
        "finished_at",
        "input_tokens",
        "output_tokens",
        "cache_write_tokens",
        "cache_read_tokens",
        "reasoning_tokens",
        "error",
        "retry",
        "price_version",
        "currency",
        "cost",
        "coverage",
    ),
    "repair": (
        "repair_id",
        "source_run_id",
        "patch_ref",
        "test_ref",
        "test_evidence",
        "regressions",
        "acceptance",
        "human_minutes",
        "defect_class",
        "observation_days",
        "recurrence_evidence",
    ),
}

METRIC = ("review_quality", "review_time", "cost", "latency")
CASE_CLASS = ("demo", "development", "assessment")
RUN_STATUS = ("completed", "failed", "aborted", "invalid")
ASSESSMENT = ("confirmed", "rejected", "unclear")
CONTROL_TEST_LEVEL = ("unit", "functional", "integration", "e2e")
SEARCH_CHANNEL = ("mandatory", "exact", "graph", "semantic")
COMPARISON_KIND = ("course", "house_abc", "operation", "house_round")
COUNTING_MODE = ("course", "contract")
# States of an empty field that only schema 1.2 knows: the source does not deliver the value (not_supported), or it
# does and the program does not read it (not_connected). not_observed: both are there, this run had no value.
HOUSE_EMPTY_STATES = ("not_supported", "not_connected")
STATUS_VALUES = ("measured", "derived", "estimated", "partial", "not_observed", *HOUSE_EMPTY_STATES)
SEVERITY = ("high", "medium", "low")
# area and defect_class are free strings (project-specific / error-class register id).

# Addendum 1.6 (package M3): the extra fields of a house-round row (schema 1.1), by record type. experiment: one row per
# attempt (comparison_kind house_round); run: one row per seat; finding: one row per finding of a seat; repair: the
# finding it repairs. All of them are required in a row of schema 1.1 of that type (null only with not_observed).
HOUSE_FIELDS = {
    "experiment": (
        "project",
        "package",
        "gate",
        "round",
        "attempt",
        "stem",
        "attempt_kind",
        "panel_id",
        "panel_state",
        "panel_exit_code",
        "round_verdict",
        "void_reasons",
        "input",
        "source_digest",
        "origin",
    ),
    "run": (
        "panel_id",
        "seat",
        "role",
        "quorum_state",
        "verdict",
        "exit_code",
        "duration_ms",
        "usage",
        "guest_state",
        "origin",
    ),
    "finding": ("seat", "role", "level", "file", "line_from", "line_to", "section", "text"),
    "repair": ("finding_id",),
}
# Addendum 1.7: the further fields of schema 1.2. recipe: the parts of the review recipe (recipe_version is its hash);
# refreshed_at: the time of a follow-up row (house-refresh), null in the row of the import.
HOUSE_FIELDS_1_2 = {"run": ("recipe", "refreshed_at")}
RECIPE_FIELDS = (
    "rubric_id",
    "tool",
    "tool_version",
    "quorum_version",
    "runner_version",
    "max_turns",
    "timeout_ms",
)
UNASSIGNED = "unassigned"  # the project of a round without an assignment; the area of a round with a file without one
MULTIPLE = "multiple"  # the area of a round that touches several areas
NOT_APPLICABLE = "not_applicable"
# Required field or part of the recipe -> its source: the file (round file, run log, result of the reviewer) and the
# field in it. ``tools``: what depends on the guest tool (a tool without an entry is not_connected); ``checked``: the
# tool versions at which a not_supported was checked, extended by the setting ``checked_versions``. The import does not
# read the places from here; the check of the required fields (``house_audit``) does.
SOURCE_FIELDS = {
    "area": {"file": "round", "field": "review_state.changes"},
    "reviewer_effort": {
        "file": "log",
        "field": "run.thinking_effective",
        "tools": {"codex": "supplied", "vibe": "not_supported", "claude": "not_supported"},
        "checked": {"vibe": ("3.1.5",), "claude": ("2.1.333",)},
    },
    "rubric_id": {"file": "log", "field": "rubric_id"},
    "tool": {"file": "log", "field": "tool"},
    "tool_version": {"file": "log", "field": "version"},
    "quorum_version": {"file": "round", "field": "procedure.quorum_version"},
    "runner_version": {"file": "round", "field": "procedure.runner_version"},
    "max_turns": {
        "file": "round",
        "field": "procedure.seats.<seat>.max_turns",
        "tools": {"codex": NOT_APPLICABLE, "vibe": "supplied", "claude": "supplied"},
    },
    "timeout_ms": {"file": "round", "field": "procedure.seats.<seat>.timeout_ms"},
    "defect_class": {"file": "ask", "field": "findings.items.class"},
}
ATTEMPT_KIND = ("attempt", "void_attempt")
SEAT_ROLE = ("voting", "advisory")
QUORUM_VERDICT = ("APPROVED", "REVISE")
QUORUM_LEVEL = ("MUST", "SHOULD", "MAY")
GUEST_STATE = ("missing", "linked", "not_supported", "pending")
ORIGIN_STATE = ("observed", "given", "unknown")
ORIGIN_UNKNOWN_FORM = {"state": "unknown"}


def house_fields(record_type: str, version: str) -> tuple:
    """The extra fields of a house-round row of this type and schema version; none in schema 1.0."""
    if version not in HOUSE_SCHEMA_VERSIONS:
        return ()
    added = HOUSE_FIELDS_1_2.get(record_type, ()) if version == HOUSE_SCHEMA_VERSION else ()
    return HOUSE_FIELDS.get(record_type, ()) + added


def origin_errors(value) -> list[str]:
    """Error texts for the ``origin`` of a house row: exactly ``{"state": "unknown"}``, or an object that
    passes ``mq_result.check_origin`` with state ``observed`` or ``given`` (the six fields of the product)."""
    if value == ORIGIN_UNKNOWN_FORM:
        return []
    try:
        checked = mq_result.check_origin(value)
    except ValueError as exc:
        return [f"origin: {str(exc).removeprefix('mq result: ')}"]
    if checked["state"] not in ORIGIN_STATE[:2]:
        return ['origin: state unknown is written as exactly {"state": "unknown"}']
    return []


# Record field -> value range.
ENUM_FIELDS = {
    "metric": METRIC,
    "case_class": CASE_CLASS,
    "run_status": RUN_STATUS,
    "assessment": ASSESSMENT,
    "control_test_level": CONTROL_TEST_LEVEL,
    "search_channel": SEARCH_CHANNEL,
    "comparison_kind": COMPARISON_KIND,
    "severity": SEVERITY,
    "counting_mode": COUNTING_MODE,
}
# Value ranges of the house fields (schema 1.1 and 1.2).
HOUSE_ENUM_FIELDS = {
    "attempt_kind": ATTEMPT_KIND,
    "role": SEAT_ROLE,
    "verdict": QUORUM_VERDICT,
    "round_verdict": QUORUM_VERDICT,
    "level": QUORUM_LEVEL,
    "guest_state": GUEST_STATE,
}
HOUSE_NUMERIC_FIELDS = {
    "experiment": ("round", "attempt", "panel_exit_code"),
    "run": ("exit_code", "duration_ms"),
    "finding": ("line_from", "line_to"),
}

# Course arms, contract 13.2, and the two house arms of addendum 1.1 (13.9).
# context_source: None | course_handpicked | full | selective_15 | house_touched_files.
# findings_format: the reply format the reviewer is asked for and the parser reads: course | house.
# comparison_kinds: the comparison kinds (COMPARISON_KIND) an arm may run in; course and house arms: ["course"].
ARMS = {
    "l4_diff_only": {
        "includes_task": False,
        "includes_context": False,
        "includes_requirements": False,
        "context_source": None,
        "model_calls": 1,
        "roles": (),
        "findings_format": "course",
        "comparison_kinds": ["course"],
    },
    "l4_context": {
        "includes_task": True,
        "includes_context": True,
        "includes_requirements": False,
        "context_source": "course_handpicked",
        "model_calls": 1,
        "roles": (),
        "findings_format": "course",
        "comparison_kinds": ["course"],
    },
    "l5_no_context": {
        "includes_task": False,
        "includes_context": False,
        "includes_requirements": False,
        "context_source": None,
        "model_calls": 1,
        "roles": (),
        "findings_format": "course",
        "comparison_kinds": ["course"],
    },
    "l5_full": {
        "includes_task": True,
        "includes_context": True,
        "includes_requirements": False,
        "context_source": "full",
        "model_calls": 1,
        "roles": (),
        "findings_format": "course",
        "comparison_kinds": ["course"],
    },
    "l5_selective_15": {
        "includes_task": True,
        "includes_context": True,
        "includes_requirements": False,
        "context_source": "selective_15",
        "model_calls": 1,
        "roles": (),
        "findings_format": "course",
        "comparison_kinds": ["course"],
    },
    "l6_general": {
        "includes_task": True,
        "includes_context": True,
        "includes_requirements": False,
        "context_source": "selective_15",
        "model_calls": 1,
        "roles": (),
        "findings_format": "course",
        "comparison_kinds": ["course"],
    },
    "l6_ensemble": {
        "includes_task": True,
        "includes_context": True,
        "includes_requirements": False,
        "context_source": "selective_15",
        "model_calls": 2,
        "roles": ("security", "pattern"),
        "findings_format": "course",
        "comparison_kinds": ["course"],
    },
    "house_diff_only": {
        "includes_task": False,
        "includes_context": False,
        "includes_requirements": False,
        "context_source": None,
        "model_calls": 1,
        "roles": (),
        "findings_format": "house",
        "comparison_kinds": ["course"],
    },
    "house_context": {
        "includes_task": True,
        "includes_context": True,
        "includes_requirements": False,
        "context_source": "house_touched_files",
        "model_calls": 1,
        "roles": (),
        "findings_format": "house",
        "comparison_kinds": ["course"],
    },
    # Addendum 1.4: house_context plus the visible requirements of the case; house_standard adds the standard
    # (cases.INSTRUCTIONS) to the instruction. Both only run when named (settings.default_arms leaves them out).
    "house_requirements": {
        "includes_task": True,
        "includes_context": True,
        "includes_requirements": True,
        "context_source": "house_touched_files",
        "model_calls": 1,
        "roles": (),
        "findings_format": "house",
        "comparison_kinds": ["course"],
    },
    "house_standard": {
        "includes_task": True,
        "includes_context": True,
        "includes_requirements": True,
        "context_source": "house_touched_files",
        "model_calls": 1,
        "roles": (),
        "findings_format": "house",
        "comparison_kinds": ["course"],
    },
    # Addendum 1.5: built like house_standard; the instruction carries the second version of the standard
    # (cases.INSTRUCTIONS). Runs only when named.
    "house_standard_v2": {
        "includes_task": True,
        "includes_context": True,
        "includes_requirements": True,
        "context_source": "house_touched_files",
        "model_calls": 1,
        "roles": (),
        "findings_format": "house",
        "comparison_kinds": ["course"],
    },
    # A real review of the house (P3c): the reviewer reads the work tree itself; only comparison kind operation.
    "house_operation": {
        "includes_task": False,
        "includes_context": False,
        "includes_requirements": False,
        "context_source": "workdir",
        "model_calls": 1,
        "roles": (),
        "findings_format": "house",
        "comparison_kinds": ["operation"],
    },
}

# A reviewer input carries at most these keys; reference-solution keys never appear in it.
REVIEWER_INPUT_FIELDS = ("case_id", "arm", "title", "diff", "instructions", "task", "requirements", "context")
FORBIDDEN_IN_REVIEWER_INPUT = (
    "defect_id",
    "cause",
    "location",
    "impact",
    "severity",
    "critical",
    "reference_version",
    "defects",
    "case_status",
)

# Data forms (keys only) passed between the modules.
CASE_FORM = ("case_id", "case_version", "title", "diff", "task", "contexts", "area", "meta")
# meta: the case fields of 13.5 that case.json carries beyond CASE_FORM's other keys.
CASE_META_FORM = (
    "case_class",
    "project",
    "repo",
    "base_revision",
    "candidate_revision",
    "source_manifest",
    "diff_hash",
    "visible_requirements",
    "language",
    "size",
    "risk_group",
    "split",
    "defect_family",
)
REFERENCE_FORM = ("reference_version", "case_status", "defects")
DEFECT_FORM = ("defect_id", "cause", "location", "impact", "severity", "critical", "evidence", "confirmed_by")
FINDING_FORM = ("finding_id", "run_id", "text", "severity", "location", "defect_class")
ASSIGNMENT_FORM = ("finding_id", "defect_id", "assessment", "duplicate_of", "decided_by", "reason")
# Optional keys of an assignment. further_defect_ids (addendum 1.3): a list of further reference defects the finding
# hits (only confirmed). defect_class (addendum 1.7): house rounds only, an id of the defect class catalog.
ASSIGNMENT_OPTIONAL = ("further_defect_ids", "defect_class")
# Review result of a reviewer (replay: new fields None). Types: session_ref, model, provider,
# price_version, currency: str | None; turns: int | None; cost: finite number >= 0 | None (status
# derived, else not_observed); start_record: dict | None; usage: None or a dict with exactly
# REVIEW_RESULT_USAGE_FIELDS (each a number or None).
REVIEW_RESULT_USAGE_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_write_tokens",
    "cache_read_tokens",
    "reasoning_tokens",
)
REVIEW_RESULT_FORM = (
    "run_status",
    "text",
    "started_at",
    "first_output_at",
    "finished_at",
    "usage",
    "status",
    "abort_reason",
    "session_ref",
    "model",
    "turns",
    "provider",
    "price_version",
    "cost",
    "currency",
    "start_record",
)
PLANNED_RUN_FORM = ("run_id", "case_id", "variant", "run_status", "expected", "hits", "partial")
COUNTS_COURSE = ("hits", "findings_total", "expected")
COUNTS_CONTRACT = ("tp", "fp", "fn", "duplicates", "unclear")
METRICS_EXTRA = ("precision", "recall", "f1")
REPORT_INPUT_FORM = ("experiment", "arms", "coverage")

# Fixed measurement fields: null or a finite int/float (no bool, no string, no NaN/inf).
NUMERIC_FIELDS = {
    "experiment": ("effect_threshold", "planned_runs"),
    "case": ("size",),
    "run": ("repetition",),
    "context": ("rank", "context_tokens", "context_chars", "index_build_ms", "retrieval_ms"),
    "effort": (
        "input_tokens",
        "output_tokens",
        "cache_write_tokens",
        "cache_read_tokens",
        "reasoning_tokens",
        "retry",
        "cost",
    ),
    "repair": ("regressions", "human_minutes", "observation_days"),
}

_HASH = re.compile(r"[0-9a-f]{64}")


def same(a, b) -> bool:
    """Equal as JSON: ``True`` is not ``1``, but the numbers ``1`` and ``1.0`` are the same version."""
    if all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in (a, b)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[key], b[key]) for key in a)
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def evidence_json(data, **kwargs) -> str:
    """JSON text of an evidence file (run file, ``probes.json``, start record) that always encodes as UTF-8: the text
    of ``json.dumps(..., ensure_ascii=False)`` as before; only if a text in ``data`` cannot be encoded (a lone
    surrogate from a case or from a reported version) the whole document is written with JSON escapes
    (``ensure_ascii=True``), so the surrogate stands as ``\\ud800`` and reads back as it was (package M2d)."""
    text = json.dumps(data, ensure_ascii=False, **kwargs)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return json.dumps(data, ensure_ascii=True, **kwargs)
    return text


def canonical_line(record: dict) -> bytes:
    """Canonical form: record without line_hash (prev_hash kept), sorted compact JSON, UTF-8."""
    body = {k: v for k, v in record.items() if k != "line_hash"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def compute_line_hash(record: dict) -> str:
    """SHA-256 (lowercase hex) over canonical_line(record)."""
    return hashlib.sha256(canonical_line(record)).hexdigest()


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_record(record: dict, comparison_kind: str | None = None) -> list[str]:
    """Return error texts for a ledger record (empty list = valid)."""
    if not isinstance(record, dict):
        return ["record: must be a dict"]
    record_type = record.get("record_type")
    if not isinstance(record_type, str) or record_type not in FIELDS:
        return [f"record_type: unknown value {record_type!r}"]
    errors = []
    version = record.get("schema_version")
    if version not in SCHEMA_VERSIONS:
        errors.append("schema_version: expected '1.0', '1.1' or '1.2' (1.1 and 1.2: house rounds only)")
    house = house_fields(record_type, version)
    empty_states = ("not_observed", *(HOUSE_EMPTY_STATES if version == HOUSE_SCHEMA_VERSION else ()))
    if version in HOUSE_SCHEMA_VERSIONS:
        own_kind = record.get("comparison_kind") if record_type == "experiment" else comparison_kind
        if record_type not in HOUSE_FIELDS:
            errors.append(f"schema_version: {version} has no {record_type} rows")
        elif own_kind != "house_round":
            errors.append(f"schema_version: {version} only in a house_round experiment")
        if record_type == "repair" and not (isinstance(record.get("finding_id"), str) and record["finding_id"].strip()):
            errors.append("finding_id: house repair requires a finding id")
    elif record_type == "experiment" and record.get("comparison_kind") == "house_round":
        errors.append("comparison_kind: house_round requires schema_version 1.1 or 1.2")
    allowed = set(COMMON_FIELDS) | set(FIELDS[record_type]) | set(house)
    errors += [f"{key}: unknown field for {record_type}" for key in record if key not in allowed]

    optional = set()
    if record_type == "case":
        optional |= {"candidate_revision", "source_manifest"}
        if record.get("candidate_revision") is None and record.get("source_manifest") is None:
            errors.append("candidate_revision/source_manifest: one of them must be present and set")
        if comparison_kind == "operation":
            optional.add("case_class")
    if record_type == "context" and str(record.get("selection_reason") or "").startswith("provided:"):
        optional.add("search_channel")
    for field in COMMON_FIELDS + FIELDS[record_type] + house:
        if field not in record and field not in optional:
            errors.append(f"{field}: required field missing")

    status = record.get("status")
    if not isinstance(status, dict):
        errors.append("status: must be a dict")
        status = {}
    for key, value in status.items():
        if key not in record or key == "status":
            errors.append(f"status.{key}: not a field of this record")
        if value not in STATUS_VALUES:
            errors.append(f"status.{key}: unknown status value {value!r}")
        elif value in HOUSE_EMPTY_STATES and value not in empty_states:
            errors.append(f"status.{key}: {value} only in schema_version {HOUSE_SCHEMA_VERSION}")
    for key, value in record.items():
        if key == "status" or key not in allowed:
            continue
        if value is None and status.get(key) not in empty_states:
            errors.append(f"{key}: null only allowed with status {' or '.join(empty_states)}")
        if value is not None and status.get(key) in empty_states:
            errors.append(f"{key}: status {status[key]} requires null")
        if key == "recipe" and value is not None and not (isinstance(value, dict) and set(value) == set(RECIPE_FIELDS)):
            errors.append(f"recipe: must have exactly the keys {list(RECIPE_FIELDS)}")
        numeric = NUMERIC_FIELDS.get(record_type, ()) + (HOUSE_NUMERIC_FIELDS.get(record_type, ()) if house else ())
        if key == "origin" and key in house:
            errors += origin_errors(value)
        if key in house and key in HOUSE_ENUM_FIELDS and value is not None and value not in HOUSE_ENUM_FIELDS[key]:
            errors.append(f"{key}: unknown value {value!r}")
        if (
            key in numeric
            and value is not None
            and not (_is_number(value) and (isinstance(value, int) or math.isfinite(value)))
        ):
            errors.append(f"{key}: must be null or a finite number")
        if _is_number(value) and key not in status:
            errors.append(f"{key}: number needs an entry in status")
        if key in ENUM_FIELDS and key not in house and value is not None and value not in ENUM_FIELDS[key]:
            errors.append(f"{key}: unknown value {value!r}")
    for key in ("prev_hash", "line_hash"):
        if key in record and not (isinstance(record[key], str) and _HASH.fullmatch(record[key])):
            errors.append(f"{key}: must be 64 lowercase hex characters")
    return errors


def check_reviewer_input(reviewer_input: dict) -> list[str]:
    """Return errors if a reviewer input carries unknown or reference-solution keys."""
    errors = []
    for key in reviewer_input:
        if key in FORBIDDEN_IN_REVIEWER_INPUT:
            errors.append(f"{key}: reference-solution field must never reach the reviewer")
        elif key not in REVIEWER_INPUT_FIELDS:
            errors.append(f"{key}: not allowed in a reviewer input")
    return errors


def new_record(record_type: str, house: bool = False, **values) -> dict:
    """Record body with every field of its type (missing ones None) and the status object.

    A number is ``measured``, a None is ``not_observed``; unknown keys raise ValueError. The
    envelope fields (schema_version, written_at, prev_hash, line_hash) are added by the ledger.
    ``house`` (addenda 1.6 and 1.7): a house-round row of schema 1.2 with the fields of ``house_fields``; it carries its
    ``schema_version`` itself.
    """
    if record_type not in FIELDS or (house and record_type not in HOUSE_FIELDS):
        raise ValueError(f"record_type: unknown value {record_type!r}")
    names = FIELDS[record_type] + (house_fields(record_type, HOUSE_SCHEMA_VERSION) if house else ())
    unknown = sorted(set(values) - set(names))
    if unknown:
        raise ValueError(f"{record_type}: unknown fields {unknown}")
    record = {"record_type": record_type} | {f: values.get(f) for f in names}
    record["status"] = {
        k: "not_observed" if v is None else "measured" for k, v in record.items() if v is None or _is_number(v)
    }
    if house:
        record["schema_version"] = HOUSE_SCHEMA_VERSION
    return record


def _record(record_type: str, **fields) -> dict:
    """Build an example record: the record body (only the given fields) plus the envelope fields."""
    body = new_record(record_type, **fields)
    for name in set(FIELDS[record_type]) - set(fields):
        del body[name]
        body["status"].pop(name, None)
    return {
        "schema_version": SCHEMA_VERSION,
        "written_at": "2026-11-06T10:00:00+01:00",
        "prev_hash": GENESIS_HASH,
        "line_hash": "a" * 64,
        **body,
    }


EXAMPLES = {
    "experiment": _record(
        "experiment",
        experiment_id="exp-001",
        comparison_kind="course",
        metric="review_quality",
        hypothesis="Context raises recall",
        primary_metric="course_f1",
        metric_basis="course",
        effect_threshold=0.05,
        constraints="no tools",
        variants=["l4_diff_only", "l4_context"],
        planned_runs=2,
        budget="none",
        owner="maintainer",
        approval_status="approved",
    ),
    "case": _record(
        "case",
        case_id="demo-01",
        case_version="1",
        case_class="demo",
        project="demo",
        repo="demo-repo",
        base_revision="b1",
        candidate_revision="c1",
        source_manifest={"limits.py": "e" * 64},
        diff_hash="d" * 64,
        task="Add a limit check",
        visible_requirements="limit must be enforced",
        language="python",
        size=12,
        risk_group="low",
        area="core",
        split="demo",
        defect_family="boundary",
    ),
    "reference": _record(
        "reference",
        reference_version="1",
        case_id="demo-01",
        defect_id="D1",
        cause="off-by-one",
        location="limits.py:12",
        impact="limit exceeded by one",
        severity="high",
        critical=True,
        confirmed_by="maintainer",
        evidence="test_limit",
        required_sources=["limits.py"],
        case_status="confirmed",
    ),
    "run": _record(
        "run",
        run_id="run-001",
        experiment_id="exp-001",
        metric="review_quality",
        case_id="demo-01",
        case_version="1",
        area="core",
        reference_version="1",
        variant="l4_diff_only",
        repetition=1,
        pair_id="pair-1",
        reviewer_provider="replay",
        reviewer_model="replay",
        reviewer_effort="none",
        recipe_version="r1",
        knowledge_release="k1",
        index_generation="g1",
        session_ref="s-1",
        started_at="2026-11-06T10:00:00+01:00",
        first_output_at="2026-11-06T10:00:02+01:00",
        finished_at="2026-11-06T10:00:05+01:00",
        run_status="completed",
        abort_reason=None,
    ),
    "context": _record(
        "context",
        context_id="ctx-001",
        run_id="run-001",
        query="limit check",
        available_scope="course repo",
        candidates=["a.py", "b.py"],
        selected=["a.py"],
        delivered="runs/run-001/context.txt",
        source_versions={"a.py": "v1"},
        search_channel="exact",
        rank=1,
        selection_reason="exact match",
        context_tokens=420,
        context_chars=1500,
        token_count_method="estimate",
        gaps=[],
        index_build_ms=0,
        retrieval_ms=35,
    ),
    "finding": _record(
        "finding",
        finding_id="f-001",
        run_id="run-001",
        raw_ref="runs/run-001/raw.txt",
        cause="off-by-one",
        location="limits.py:12",
        impact="limit exceeded",
        severity="high",
        defect_class="boundary",
        duplicate_of=None,
        defect_id="D1",
        assessment="confirmed",
        assessed_by="maintainer",
        assessment_reason="matches D1",
        assessed_at="2026-11-06T11:00:00+01:00",
        found_after_run=None,
        control_test_level="unit",
    ),
    "effort": _record(
        "effort",
        call_id="call-001",
        parent_call_id=None,
        run_id="run-001",
        session_ref="s-1",
        role="general",
        provider="replay",
        started_at="2026-11-06T10:00:00+01:00",
        first_output_at="2026-11-06T10:00:02+01:00",
        finished_at="2026-11-06T10:00:05+01:00",
        input_tokens=1200,
        output_tokens=300,
        cache_write_tokens=0,
        cache_read_tokens=0,
        reasoning_tokens=0,
        error=None,
        retry=0,
        price_version="p1",
        currency="EUR",
        cost=0.02,
        coverage="full",
    ),
    "repair": _record(
        "repair",
        repair_id="rep-001",
        source_run_id="run-001",
        patch_ref="patches/1.diff",
        test_ref="tests/test_limit.py",
        test_evidence="green",
        regressions=0,
        acceptance="accepted",
        human_minutes=15,
        defect_class="boundary",
        observation_days=30,
        recurrence_evidence="none",
    ),
}
# Fields that are None in an example must say not_observed (also covered by validate_record).
for _rec in EXAMPLES.values():
    for _k, _v in list(_rec.items()):
        if _v is None:
            _rec["status"][_k] = "not_observed"

# The case row of an operation run: no case_class (13.5), the base revision and the manifest of the checked files.
EXAMPLE_OPERATION_CASE = _record(
    "case",
    case_id="op-20261109T100000Z-a1b2c3",
    case_version="1",
    project="demo",
    repo="demo-repo",
    base_revision="b1",
    candidate_revision=None,
    source_manifest={"limits.py": "e" * 64},
    diff_hash="d" * 64,
    task="Add a limit check",
    visible_requirements=None,
    language=None,
    size=4,
    risk_group=None,
    area="core",
    split=None,
    defect_family=None,
)

EXAMPLE_CASE = {
    "case_id": "demo-01",
    "case_version": "1",
    "title": "Add a limit check",
    "diff": "--- a/limits.py\n+++ b/limits.py\n@@\n-if n > LIMIT:\n+if n >= LIMIT:\n",
    "task": "Reject values at the limit",
    "contexts": {"limits.py": "LIMIT = 10\n"},
    "area": "core",
    "meta": {
        "case_class": "demo",
        "project": "demo",
        "repo": "demo-repo",
        "base_revision": "b1",
        "candidate_revision": "c1",
        "source_manifest": None,
        "diff_hash": None,
        "visible_requirements": "Reject values at the limit",
        "language": "python",
        "size": None,
        "risk_group": "low",
        "split": "demo",
        "defect_family": None,
    },
}
EXAMPLE_REFERENCE = {
    "reference_version": "1",
    "case_status": "confirmed",
    "defects": [
        {
            "defect_id": "D1",
            "cause": "off-by-one",
            "location": "limits.py:12",
            "impact": "limit exceeded by one",
            "severity": "high",
            "critical": True,
            "evidence": None,
            "confirmed_by": None,
        }
    ],
}
EXAMPLE_FINDING = {
    "finding_id": "f-001",
    "run_id": "run-001",
    "text": "Boundary is off by one",
    "severity": "high",
    "location": "limits.py:12",
    "defect_class": None,
}
EXAMPLE_ASSIGNMENT = {
    "finding_id": "f-001",
    "defect_id": "D1",
    "assessment": "confirmed",
    "duplicate_of": None,
    "decided_by": "maintainer",
    "reason": "matches D1",
}
EXAMPLE_REVIEW_RESULT = {
    "run_status": "completed",
    "text": "ISSUE: off by one\nSEVERITY: high",
    "started_at": "2026-11-06T10:00:00+01:00",
    "first_output_at": None,
    "finished_at": "2026-11-06T10:00:05+01:00",
    "usage": None,
    "status": {"usage": "not_observed", "first_output_at": "not_observed", "cost": "not_observed"},
    "abort_reason": None,
    "session_ref": None,
    "model": None,
    "turns": None,
    "provider": None,
    "price_version": None,
    "cost": None,
    "currency": None,
    "start_record": None,
}
EXAMPLE_PLANNED_RUN = {
    "run_id": "run-001",
    "case_id": "demo-01",
    "variant": "l4_diff_only",
    "run_status": "completed",
    "expected": 1,
    "hits": 1,
    "partial": False,
}
