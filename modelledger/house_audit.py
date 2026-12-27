"""The check of the required fields of house rounds (package K, rules R1 to R5 and R7).

Every rule reads what it expects from the raw fields of the run log, the round file and the result of the reviewer, at
the places ``SOURCE_FIELDS`` names, never through the code of the import: a connection lost there must be found here.
The functions return lines to print. A line that starts with ``audit: `` is a finding and names the way out;
``accepted: `` is a run excepted by the setting ``audit_accepted``; ``note: `` blocks nothing.
"""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from modelledger.contracts import MULTIPLE, NOT_APPLICABLE, RECIPE_FIELDS, SOURCE_FIELDS, UNASSIGNED
from modelledger.settings import area_of

RULES = ("R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8")
MIN_AGE = timedelta(hours=24)  # R1: a younger run may still be waiting for its import
REFRESH = "correct the setting or the import, then house-refresh --apply"
BOOK_CLASS = "correct the import, then book the class with house-assess"


def finding(rule: str, subject: str, text: str, way_out: str) -> str:
    return f"audit: {rule} {subject}: {text}; {way_out}"


def findings(lines: list) -> list:
    return [line for line in lines if line.startswith("audit: ")]


# --- the raw evidence ---------------------------------------------------------------------------------------------


def read_log(path) -> dict:
    """``run_id`` -> the raw object of its line in the run log; a line that is no JSON object is skipped."""
    log = {}
    for raw in Path(path).read_bytes().split(b"\n"):
        try:
            entry = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            continue
        if isinstance(entry, dict) and isinstance(entry.get("run_id"), str):
            log[entry["run_id"]] = entry
    return log


def _read_object(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def has_round_file(path: Path) -> bool:
    """Whether there is a round file; ``ValueError`` naming it when it is no JSON in UTF-8."""
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except ValueError as exc:
        raise ValueError(f"{path}: cannot read JSON ({exc})") from exc
    return True


def _at(data, field: str, seat=None):
    """The raw value at a dotted place of ``SOURCE_FIELDS``, ``None`` when there is no such place."""
    for part in field.split("."):
        data = data.get(seat if part == "<seat>" else part) if isinstance(data, dict) else None
    return data


def _time(log: dict):
    """The start of a run, else the time of its log line; ``None`` when neither is a time."""
    try:
        return datetime.fromisoformat(_at(log, "run.started_at.value") or log.get("time")).astimezone(UTC)
    except (TypeError, ValueError):
        return None


def _expected_area(cfg: dict, project: str, changes):
    table = cfg["areas"].get(project, [])
    names = {area_of(table, [c["path"]]) for c in changes or [] if c.get("path")}
    if UNASSIGNED in names:
        return UNASSIGNED
    return MULTIPLE if len(names) > 1 else next(iter(names), None)


# --- the rules ----------------------------------------------------------------------------------------------------


def unbooked(cfg: dict, log: dict, booked: set, now: datetime) -> list:
    """R1: the runs of a panel in the run log that stand in no ledger."""
    lines = []
    for run_id, entry in log.items():
        panel = _at(entry, "panel.id")
        if panel is None or run_id in booked:
            continue
        start = _time(entry)
        if start and (start >= now - MIN_AGE or (cfg["audit_since"] and start < cfg["audit_since"])):
            continue  # a run without a time is never left out
        if run_id in cfg["audit_accepted"]:
            lines.append(f"accepted: R1 {run_id}: {cfg['audit_accepted'][run_id]}")
            continue
        way_out = (
            "import its round (import-panel, or import-rounds --apply when the house runner wrote a round file), or "
            "enter the run with a reason in audit_accepted"
        )
        lines.append(finding("R1", run_id, f"run of panel {panel} is in no ledger", way_out))
    return lines


def _check_run(cfg: dict, project: str, run: dict, log: dict, data) -> list:
    """R2 to R4 for one run row. ``data``: its round file, ``None`` when there is none to compare with."""
    subject, tool, states = f"{project} {run['run_id']}", log.get("tool"), run["status"]
    recipe = run.get("recipe") or {}
    empty, other, gaps, unwritten, lines = [], [], [], [], []
    for name, entry in SOURCE_FIELDS.items():
        if entry["file"] == "ask" or (entry["file"] == "round" and data is None):
            continue
        own = name not in RECIPE_FIELDS
        kind = entry["tools"].get(tool, "not_connected") if "tools" in entry else "supplied"
        value, state = _at(log if entry["file"] == "log" else data, entry["field"], run["seat"]), "not_observed"
        if name == "area":
            value = _expected_area(cfg, project, value)
        elif isinstance(value, dict):  # a value of the run log with its state
            state = "not_supported" if value.get("state") == "not_supported" else state
            value = value.get("value") if value.get("state") == "observed" else None
        if kind == "not_supported" and value is not None:
            text = f"{name}: {tool} delivers {value!r}, the table says not_supported"
            lines.append(finding("R4", subject, text, "correct the table SOURCE_FIELDS"))
        if kind == NOT_APPLICABLE:
            value = NOT_APPLICABLE
        elif entry["field"].startswith("procedure.") and value is None:
            unwritten.append(name)
        if own and kind == "not_connected":
            value, state = None, kind
        booked, booked_state = (run if own else recipe).get(name), states.get(name)
        if booked is None and value is not None:
            empty.append(name)
        elif booked != value:
            other.append(f"{name} is {booked!r}, the source says {value!r}")
        elif own and booked is None and booked_state != state:
            other.append(f"{name} has the state {booked_state}, the source says {state}")
        if own and booked is None and booked_state in (None, "not_connected"):
            gaps.append(f"{name} is empty with the state {booked_state}")
    if recipe:
        text = json.dumps(recipe, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        if run["recipe_version"] != hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]:
            other.append(f"recipe_version {run['recipe_version']!r} does not fit the recipe")
        if (states.get("recipe_version") == "partial") != (None in recipe.values()):
            other.append(f"the state {states.get('recipe_version')} of recipe_version does not fit the recipe")
    if empty:
        other.insert(0, f"empty although the source has a value: {', '.join(empty)}")
    if other:
        lines.insert(0, finding("R2", subject, "; ".join(other), REFRESH))
    if gaps:
        lines.append(finding("R3", subject, "; ".join(gaps), REFRESH))
    since, start = cfg["procedure_since"], _time(log)
    if unwritten and since and (start is None or start >= since):
        if run["run_id"] in cfg["audit_accepted"]:
            lines.append(f"accepted: R3 {subject}: {cfg['audit_accepted'][run['run_id']]}")
        else:
            way_out = (
                "correct the house runner (not for a round of import-panel, which never has the versions) and enter the "
                "run with a reason in audit_accepted"
            )
            text = f"procedure of the round file lacks {', '.join(unwritten)}"
            lines.append(finding("R3", subject, text, way_out))
    return lines


def no_round_file(project: str, stem: str) -> str:
    return f"note: {project}: {stem}: no round file of this attempt, values from the round file are not checked"


def check_runs(cfg: dict, project: str, runs: list, stems: dict, log: dict, rounds: Path) -> list:
    """R2 to R4 for run rows against the run log and the round files in ``rounds``; ``stems``: ``experiment_id`` ->
    stem. What has no evidence to compare with is named."""
    lines, files = {}, {}
    for run in runs:
        stem, run_id = stems[run["experiment_id"]], run["run_id"]
        if stem not in files:
            files[stem] = _read_object(rounds / f"{stem}-runde.json")
        data = files[stem]
        if data is None or data.get("panel_id") != run["panel_id"]:
            lines[no_round_file(project, stem)] = None
            data = None
        if run_id not in log:
            lines[f"note: {project}: {stem}: no line of run {run_id} in the run log, the run is not checked"] = None
            continue
        lines |= dict.fromkeys(_check_run(cfg, project, run, log[run_id], data))
    return list(lines)


def _class_finding(project: str, row: dict, given) -> list:
    """R2 for a finding row whose defect class is not the ``given`` one, R3 for an empty one without a reason."""
    subject, booked, state = f"{project} {row['finding_id']}", row["defect_class"], row["status"].get("defect_class")
    lines = []
    if given is not None and booked != given:
        lines.append(finding("R2", subject, f"defect_class is {booked!r}, given was {given!r}", BOOK_CLASS))
    if booked is None and state in (None, "not_connected"):
        lines.append(finding("R3", subject, f"defect_class is empty with the state {state}", BOOK_CLASS))
    return lines


def check_imported(cfg: dict, project: str, stem: str, rows: list) -> list:
    """The defect classes of newly imported finding rows against the results of the reviewers. A class outside the
    catalog is not expected in the ledger; later checks leave a class alone, a person may correct it."""
    given = {}
    for seat in dict.fromkeys(row["seat"] for row in rows):
        result = _read_object(cfg["panel_dir"] / stem / f"{seat}.ask.json")
        for item in _at(result, SOURCE_FIELDS["defect_class"]["field"].rpartition(".")[0]) or []:
            if item.get("class") in (cfg["classes"] or ()):
                given[item.get("finding_id")] = item["class"]
    return [line for row in rows for line in _class_finding(project, row, given.get(row["finding_id"]))]


def check_given(project: str, assignments: list, latest: dict) -> list:
    """The defect class of every finding of an assignments file against its last row."""
    lines = []
    for entry in assignments:
        lines += _class_finding(project, latest[entry["finding_id"]], entry.get("defect_class"))
    return lines


def check_versions(cfg: dict, logs: list) -> list:
    """R5: the version of the latest run of each tool for which ``SOURCE_FIELDS`` calls a field not_supported."""
    lines = []
    logs = sorted((log for log in logs if _time(log)), key=lambda log: (_time(log), log["run_id"]))
    for name, entry in SOURCE_FIELDS.items():
        for tool, checked in entry.get("checked", {}).items():
            own = [log for log in logs if log.get("tool") == tool]
            known = [log for log in own if log.get("version")]
            if own and not own[-1].get("version"):
                lines.append(f"note: {tool}: the latest run {own[-1]['run_id']} names no version")
            if known and known[-1]["version"] not in (*checked, *cfg["checked_versions"].get(tool, ())):
                subject = f"{tool} {known[-1]['version']}"
                text = f"{name} as not_supported was not checked at this version (run {known[-1]['run_id']})"
                lines.append(finding("R5", subject, text, "check it, then enter the version in checked_versions"))
    return lines


def check_areas(project: str, runs: list) -> list:
    """R7: the runs whose round has a changed file without an area."""
    return [
        finding("R7", f"{project} {run['run_id']}", "the area is unassigned", REFRESH)
        for run in runs
        if run["area"] == UNASSIGNED
    ]
