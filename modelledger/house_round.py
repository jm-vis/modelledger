"""Import of finished ModelQuorum house rounds into project ledgers (package M3; ``CONTRACTS.md``, section 20).

A house round is one formal review, of a plan or a code gate by the house runner or a panel taken over by
``import-panel``: its round file ``<stem>-runde.json`` (written by the house runner or by ``panel_import``), one line
per started seat in the run log of ModelQuorum and one result ``<seat>.ask.json`` per started seat in the panel folder.
The import reads these files only: it calls no model, starts no guest process and needs no network. The one outside call
is the lookup of a guest session in the session record (setting ``session_link``); when that fails, the round is booked
all the same, and a seat with a guest id is recorded as ``pending`` if its tool has a session reader, otherwise as
``not_supported``. Package M1c: a run row takes the ``origin`` of its log line (format 7), the attempt row that of the
round file (the house runner takes it from the panel output, ``panel_import`` from the run log); ``unknown`` is always
``{"state": "unknown"}``.

The house home is a folder with the settings file ``house-rounds.json``, the ledgers ``ledgers/<project>.jsonl`` (one
per project, ``unassigned`` for a round without an assignment) and the lock ``keys.lock``. The key directory is the set
of keys of every ledger of the home, read under that lock: an attempt is known by its ``panel_id``, a seat by the
ModelQuorum ``run_id``, a finding by its ``finding_id`` and an attempt without a panel id by
``void:<stem>``. Check and booking of one attempt run under the lock, so two imports of the same attempt book it once,
and a stopped import is completed by the next.

``settle`` is the fixed way of a package from its findings to the next round: it reads in every round of the package,
books the assessments and fixes of one input file and refuses while a finding is open. It checks completeness and that
a named commit, file or test exists; the judgement on a finding stays with the caller.

``check`` answers before a round whether its project, package and gate may be used; it writes nothing and takes no lock.

Required fields (package K, addendum 1.7): every run row carries ``area``, ``reviewer_effort`` and ``recipe_version`` or
the state that says why it is empty; a confirmed ``MUST`` or ``SHOULD`` needs a defect class of the catalog.
``SOURCE_FIELDS`` names the source of each. ``refresh`` appends a new run row where settings or evidence now give
another value; every evaluation reads the last row of a run.

Settings (``house-rounds.json``): ``panel_dir`` and ``runs_log`` (absolute paths of the panel folder and the run log of
ModelQuorum), ``stems`` (``[[stem prefix, project, package, gate], ...]``, the assignment of round files that do not
name their project themselves; the longest matching prefix wins), ``session_link`` (as in a project's settings),
``projects`` (the names of the known projects; only ``load_known``, for ``house-check`` and ``house-assign-areas``,
judges them, every other function ignores their content),
``areas`` (``{project: [[path prefix, area], ...]}``), ``defect_classes`` (absolute path of the defect class catalog),
``rounds_dir`` (absolute path of the folder of the round files, for ``refresh`` and ``audit``), ``checked_versions``
(``{tool: [version, ...]}``, further versions at which a field was found ``not_supported``), ``mirror_dir`` (absolute
path of the folder of the copies) and for the check of the required fields ``audit_since`` and ``procedure_since``
(times with their zone: from when on R1 and the ``procedure`` part of R3 apply) and ``audit_accepted``
(``[[run_id, reason], ...]``, the runs excepted from these two). ``defect_classes`` and ``mirror_dir`` may be ``null``
(not used on purpose: as without the entry, but without its hint), ``session_link`` may be ``false`` (no session record,
no program is called).

Every command that books goes through ``_writing`` and ``_book``: before it the check that the ledger lost no row (R8),
after it the copy. ``house_audit`` checks the booked rows; ``audit`` is the same check over the whole home.
"""

import hashlib
import json
import math
import os
import re
import subprocess
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from modelledger import house_audit, house_mirror, ledger, mq_result, operation, session_link, settings
from modelledger._vendor import prozesssperre
from modelledger.contracts import MULTIPLE, NOT_APPLICABLE, RECIPE_FIELDS, SOURCE_FIELDS, UNASSIGNED, new_record
from modelledger.matching import _shown, check_assignments
from modelledger.settings import area_of, areas_of

SETTINGS_FILE = "house-rounds.json"
LEDGER_DIR = "ledgers"
LOCK_FILE = "keys.lock"
HOME_ENV = "MODELLEDGER_HOUSE_HOME"
DEFAULT_HOME = ".modelledger"  # in the user folder
LOCK_WAIT_S = 60
ROUND_SUFFIX = "-runde.json"
_STEM = re.compile(r"-r(\d+)(?:-w(\d+))?$")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_CHECK_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")  # of ``load_known`` and ``check``
_CHECK_FORM = "1 to 64 ASCII letters, digits, . _ -, the first an ASCII letter or digit"
ENVELOPE = ("written_at", "prev_hash", "line_hash")
REFRESHED = ("area", "reviewer_effort", "recipe", "recipe_version", "guest_state")  # what ``refresh`` renews
# Not compared when a booked row is checked against the evidence: what depends on settings, on the version of this
# program or on a lookup is no changed evidence, and a row of schema 1.1 stays known.
MUTABLE = (*REFRESHED, "refreshed_at", "defect_class", "schema_version")
COUNTS = ("new", "known", "incomplete", "partial", "void", "conflict", "invalid")  # invalid: a row fails the contract
USAGE_KEYS = ("input_tokens", "output_tokens", "cached_input_tokens", "cache_creation_input_tokens")


class HouseRoundError(ValueError):
    """A command on the house home failed. Invalid settings are found before anything is written; an import that was
    stopped may have published evidence or booked rows (``panel_import``)."""


class HouseInputError(HouseRoundError):
    """The given input is wrong (form, a reference that does not exist, another package): exit 2, nothing booked of
    it."""


class HouseLossError(HouseRoundError):
    """Rule R8: the copy of a ledger is no beginning of it. The text is the line to print; exit 3, nothing booked."""


# --- settings -----------------------------------------------------------------------------------------------------


def home_of(home) -> Path:
    """The house home: the given folder, else the environment variable ``MODELLEDGER_HOUSE_HOME``, else the folder
    ``.modelledger`` of the user."""
    if home is None:
        home = os.environ.get(HOME_ENV) or Path.home() / DEFAULT_HOME
    return Path(home)


def home_option(home) -> str:
    """The option ``--home`` for a command to print, empty when the caller did not give it."""
    return "" if home is None else f' --home "{Path(home).resolve()}"'


SETTINGS = (
    "panel_dir",
    "runs_log",
    "stems",
    "session_link",
    "projects",
    "areas",
    "checked_versions",
    "rounds_dir",
    "defect_classes",
    "audit_since",
    "audit_accepted",
    "procedure_since",
    "mirror_dir",
)
OPTIONAL_USE = ("defect_classes", "mirror_dir")  # ``null``: not used on purpose; without the entry ``hints`` names it


def _moment(value, where: str):
    """A setting that is a time: text in ISO form with its time zone."""
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        moment = None
    if moment is None or moment.tzinfo is None:
        raise HouseRoundError(f"{where}: must be a time with its zone (2026-12-08T00:00:00Z), got {value!r}")
    return moment


def _patient(step):
    """``step()``, tried again for about two seconds: on Windows a file that another command reads or replaces at this
    moment refuses the access for an instant. Many short pauses find a free moment between steady readers."""
    for _ in range(100):
        try:
            return step()
        except PermissionError:
            time.sleep(0.02)
    return step()


def write_settings(path: Path, values: dict) -> None:
    """Write the settings file in one step: whoever reads it finds the old or the new one, never a part."""
    temp = path.with_name(path.name + ".tmp")
    try:
        with open(temp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(values, ensure_ascii=False, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        _patient(lambda: os.replace(temp, path))
    finally:
        temp.unlink(missing_ok=True)


def load_home(home) -> dict:
    """The settings of a house home, checked; the folders and files as ``Path``, the catalog as ``classes`` (its ids,
    ``None`` when the setting is missing or ``null``). ``projects`` is passed on unchecked, ``None`` when missing: a
    wrong list must not stop the import of a finished round. ``given`` holds the settings as they stand in the file."""
    option, home = home_option(home), home_of(home)
    path = home / SETTINGS_FILE
    try:
        # an editor may write a byte order mark
        given = json.loads(_patient(lambda: path.read_text(encoding="utf-8-sig")))
    except FileNotFoundError as exc:
        raise HouseRoundError(
            f"{home}: no {SETTINGS_FILE} in this folder; set it up with: python -m modelledger init{option}"
        ) from exc
    except (OSError, ValueError) as exc:
        raise HouseRoundError(f"{path}: cannot read the settings ({type(exc).__name__}: {str(exc)[:80]})") from exc
    if not isinstance(given, dict):
        raise HouseRoundError(f"{path}: must be a JSON object")
    for key in given:
        if key not in SETTINGS:
            raise HouseRoundError(f"{path}: {key}: unknown setting (allowed: {list(SETTINGS)})")
    for key in ("panel_dir", "runs_log", *(k for k in ("rounds_dir", "defect_classes", "mirror_dir") if k in given)):
        value = given.get(key)
        if value is None and key in OPTIONAL_USE:
            continue
        if not isinstance(value, str) or not Path(value).is_absolute():
            raise HouseRoundError(f"{path}: {key}: must be an absolute path, got {value!r}")
    if given.get("mirror_dir") is not None and Path(given["mirror_dir"]).resolve() == home.resolve():
        raise HouseRoundError(f"{path}: mirror_dir: must be another folder than the house home")
    accepted = given.get("audit_accepted", [])
    if not isinstance(accepted, list) or not all(
        isinstance(a, list) and len(a) == 2 and all(isinstance(x, str) and x.strip() for x in a) for a in accepted
    ):
        raise HouseRoundError(f"{path}: audit_accepted: must be a list of [run_id, reason]")
    stems = given.get("stems", [])
    if not isinstance(stems, list) or not all(
        isinstance(s, list) and len(s) == 4 and all(isinstance(x, str) and x for x in s) for s in stems
    ):
        raise HouseRoundError(f"{path}: stems: must be a list of [stem prefix, project, package, gate]")
    for entry in stems:
        _project_name(entry[1], f"{path}: stems")
    areas, versions = given.get("areas", {}), given.get("checked_versions", {})
    if not isinstance(areas, dict):
        raise HouseRoundError(f"{path}: areas: must be an object {{project: [[path prefix, area], ...]}}")
    if not isinstance(versions, dict) or not all(
        isinstance(v, list) and all(isinstance(x, str) and x for x in v) for v in versions.values()
    ):
        raise HouseRoundError(f"{path}: checked_versions: must be an object {{tool: [version, ...]}}")
    try:
        link = given.get("session_link")
        link = link if link is False else session_link.normalize(link)
        areas = {_project_name(name, "areas"): settings._areas(table) for name, table in areas.items()}
    except ValueError as exc:
        raise HouseRoundError(f"{path}: {exc}") from exc
    return {
        "home": home,
        "given": given,
        "panel_dir": Path(given["panel_dir"]),
        "runs_log": Path(given["runs_log"]),
        "stems": [list(s) for s in stems],
        "session_link": link,
        "projects": given.get("projects"),
        "areas": areas,
        "checked_versions": versions,
        "rounds_dir": Path(given["rounds_dir"]) if "rounds_dir" in given else None,
        "classes": _catalog(Path(given["defect_classes"])) if given.get("defect_classes") is not None else None,
        "audit_accepted": dict(accepted),
        "mirror_dir": Path(given["mirror_dir"]) if given.get("mirror_dir") is not None else None,
        "unset": [key for key in OPTIONAL_USE if key not in given],
    } | {
        key: _moment(given[key], f"{path}: {key}") if key in given else None
        for key in ("audit_since", "procedure_since")
    }


def _catalog(path: Path) -> frozenset:
    """The ids of the defect class catalog (``classes``, each with ``id``). An unreadable one is an input error of
    every command: nothing is booked without it."""
    try:
        ids = frozenset(entry["id"] for entry in json.loads(path.read_text(encoding="utf-8-sig"))["classes"])
        if not ids or not all(isinstance(i, str) and i for i in ids):
            raise ValueError("classes must be a non-empty list of objects with a text id")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise HouseInputError(f"defect_classes: {path}: {type(exc).__name__}: {str(exc)[:80]}") from exc
    return ids


def hints(home, booking: bool) -> list:
    """What every command of the house rounds says about its settings before it runs, about the copy only one that
    books; an entry that is ``null`` is no gap. Invalid settings are named by the command itself."""
    try:
        cfg = load_home(home)
    except HouseRoundError:
        return []
    lines = []
    if "defect_classes" in cfg["unset"]:
        lines.append(
            f"note: defect_classes is not set in {SETTINGS_FILE}: defect classes are neither checked nor required"
        )
    if booking and "mirror_dir" in cfg["unset"]:
        lines.append(f"note: mirror_dir is not set in {SETTINGS_FILE}: no copy of the ledgers, no check for lost rows")
    return lines


def _project_name(name, where: str) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise HouseRoundError(
            f"{where}: project {name!r} is no plain name (ASCII letters, digits, . _ -, the "
            "first an ASCII letter or digit)"
        )
    return name


def ledger_path(cfg: dict, project: str) -> Path:
    return cfg["home"] / LEDGER_DIR / f"{project}.jsonl"


def _booked_name(cfg: dict, project: str) -> str:
    """The project as its ledger spells it: a file system that ignores letter case opens ``Demo.jsonl`` also as
    ``demo``, but the table ``areas`` is found by the exact name. Without a ledger the name as given."""
    path = ledger_path(cfg, _project_name(project, "project"))
    return path.resolve().stem if path.is_file() else project


def assignment(cfg: dict, data: dict, stem: str) -> dict:
    """Project, package and gate of a round: the round file's own fields, else the stem table (longest prefix), else
    ``unassigned``. The house runner writes each of the three only when given: a ``package`` or ``gate`` of the round
    file wins over the table also without ``project``. A round file of ``import-panel`` always names the project."""
    if data.get("project") is not None:
        return {
            "project": _project_name(data["project"], "round file"),
            "package": data.get("package"),
            "gate": data.get("gate"),
        }
    hits = [s for s in cfg["stems"] if stem.startswith(s[0])]
    if hits:
        prefix, project, package, gate = max(hits, key=lambda s: len(s[0]))
        return {
            "project": project,
            "package": package if data.get("package") is None else data["package"],
            "gate": gate if data.get("gate") is None else data["gate"],
        }
    return {"project": UNASSIGNED, "package": data.get("package"), "gate": data.get("gate")}


def round_and_attempt(stem: str) -> tuple:
    """``(round, attempt)`` from ``-rN`` and ``-wN`` at the end of the stem; a missing part is ``None``."""
    match = _STEM.search(stem)
    if not match:
        return None, None
    return int(match.group(1)), int(match.group(2)) if match.group(2) else None


# --- evidence -----------------------------------------------------------------------------------------------------


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _log_lines(path: Path, run_ids: set) -> dict:
    """``run_id`` -> the raw line of the run log. Two different lines for one ``run_id`` are contradicting evidence
    (``HouseRoundError``); the same line twice is one line."""
    found = {}
    with open(path, "rb") as handle:
        for raw in handle:
            try:  # every line is decoded: a run_id written with escapes is the same run_id; a line that is no UTF-8
                text = raw.decode("utf-8", errors="strict").rstrip("\r\n")  # (a cut character) is skipped like
                run_id = json.loads(text).get("run_id")  # any other line that is no JSON object
            except (ValueError, AttributeError, RecursionError):  # UnicodeDecodeError is a ValueError
                continue
            if not isinstance(run_id, str) or run_id not in run_ids:
                continue
            if run_id in found and found[run_id] != text:
                raise HouseRoundError(f"conflicting log lines for {run_id}")
            found[run_id] = text
    return found


def gather(cfg: dict, round_path) -> dict:
    """The evidence of one attempt: ``{"state": void|attempt|incomplete|conflict, "reason", ...}``. Reads files only.

    A seat without ``run_id`` whose ``state`` is ``usage_error`` never started: it has no evidence and is left out of
    ``seats``. An attempt without a started voting seat is ``void``, with the seats that did start."""
    round_path = Path(round_path)
    raw = round_path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        return {"state": "incomplete", "reason": f"round file not readable: {exc}", "file": round_path}
    stem = data.get("stem") if isinstance(data, dict) else None
    # a plain name: the stem names the panel folder of this attempt (``..`` would lead out of it)
    if not isinstance(stem, str) or not _NAME.fullmatch(stem) or round_path.name != stem + ROUND_SUFFIX:
        return {"state": "incomplete", "reason": "round file without a stem matching its name", "file": round_path}
    out = {"cfg": cfg, "file": round_path, "stem": stem, "data": data, "round_sha": _sha(raw)}
    out |= assignment(cfg, data, stem)
    try:  # the origin of the round file is checked for every file
        out["origin"] = ledger_origin(mq_result.check_origin(data["origin"]) if "origin" in data else None)
    except ValueError as exc:
        return out | {"state": "incomplete", "reason": f"round file: {exc}"}
    if data.get("panel_id") is None:
        if "panel_output_unreadable" in (data.get("reasons") or []):  # seats may have run: their evidence is lost
            return out | {"state": "incomplete", "reason": "panel output unreadable"}
        return out | {
            "state": "void",
            "reason": None,
            "seats": [],
            "source_digest": _sha(json.dumps({"round": out["round_sha"]}).encode()),
        }
    reviewers = data.get("reviewers")
    if not isinstance(reviewers, list) or not reviewers or not all(isinstance(r, dict) for r in reviewers):
        return out | {"state": "incomplete", "reason": "round file without seats"}
    started = [r for r in reviewers if r.get("run_id") is not None or r.get("state") != "usage_error"]
    if any(not isinstance(r.get("run_id"), str) or not r["run_id"] for r in started):
        return out | {"state": "incomplete", "reason": "a seat without run_id"}
    run_ids = {r["run_id"] for r in started}
    if len(run_ids) != len(started):
        return out | {"state": "conflict", "reason": "duplicate run_id within the attempt"}
    try:
        lines = _log_lines(cfg["runs_log"], run_ids) if run_ids else {}
    except HouseRoundError as exc:
        return out | {"state": "conflict", "reason": str(exc)}
    except (OSError, UnicodeDecodeError) as exc:
        return out | {"state": "incomplete", "reason": f"run log not readable: {exc}"}
    seats, digest = [], []
    for reviewer in started:
        seat, run_id = reviewer.get("id"), reviewer["run_id"]
        if not isinstance(seat, str) or not _NAME.fullmatch(seat):
            return out | {"state": "incomplete", "reason": f"seat id {seat!r} is no plain name"}
        if not isinstance(reviewer.get("tool"), str) or not reviewer["tool"].strip():  # the tool names the provider
            return out | {"state": "incomplete", "reason": f"{seat}: missing tool"}
        if run_id not in lines:
            return out | {"state": "incomplete", "reason": f"{seat}: no line of run {run_id} in the run log"}
        ask_path = cfg["panel_dir"] / stem / f"{seat}.ask.json"
        try:
            ask_raw = ask_path.read_bytes()
        except OSError:
            return out | {"state": "incomplete", "reason": f"{seat}: result {ask_path.name} missing"}
        try:
            log = mq_result.read_log_line(lines[run_id])
            ask = mq_result.read_ask_result(ask_raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            return out | {"state": "incomplete", "reason": f"{seat}: {exc}"}
        if ask["run_id"] != run_id:
            return out | {"state": "conflict", "reason": f"{seat}: result run_id {ask['run_id']} is not {run_id}"}
        panel = log["panel"] if isinstance(log["panel"], dict) else {}
        if panel.get("id") not in (None, data["panel_id"]) or panel.get("seat") not in (None, seat):
            return out | {"state": "conflict", "reason": f"{seat}: log line of another panel or seat"}
        seats.append({"reviewer": reviewer, "log": log, "ask": ask})
        digest.append({"seat": seat, "log": _sha(lines[run_id].encode("utf-8")), "ask": _sha(ask_raw)})
    kind = "attempt" if any(r.get("role") == "voting" for r in started) else "void"
    return out | {
        "state": kind,
        "reason": None,
        "seats": seats,
        "source_digest": _sha(json.dumps({"round": out["round_sha"], "seats": digest}, sort_keys=True).encode()),
    }


# --- rows ---------------------------------------------------------------------------------------------------------


def experiment_id(att: dict) -> str:
    return att["data"].get("panel_id") or f"void:{att['stem']}"


def round_verdict(reviewers: list):
    """The verdict of the voting seats: one REVISE gives REVISE, all APPROVED gives APPROVED, else ``None`` (also
    when a voting seat never started). Advisory seats and the panel state do not count."""
    verdicts = [r.get("verdict") for r in reviewers if r.get("role") == "voting"]
    if "REVISE" in verdicts:
        return "REVISE"
    return "APPROVED" if verdicts and all(v == "APPROVED" for v in verdicts) else None


def _input(data: dict) -> dict:
    state = data.get("review_state") or {}
    return {
        "base": state.get("base"),
        "changes": [
            {"path": c.get("path"), "kind": c.get("kind"), "sha256": c.get("sha256")}
            for c in state.get("changes") or []
        ],
        "context": [{"path": c.get("target"), "sha256": c.get("sha256")} for c in state.get("context") or []],
    }


def _location(item: dict):
    if item["line_from"] is not None:
        where = f"line:{item['line_from']}" + (
            f"-{item['line_to']}" if item["line_to"] not in (None, item["line_from"]) else ""
        )
    elif item["section"]:
        where = f"section:{item['section']}"
    else:
        where = None
    parts = [p for p in (item["file"], where) if p]
    return " ".join(parts) or None


def _usage(log: dict):
    values = {k: log[k] for k in USAGE_KEYS}
    return values if any(v is not None for v in values.values()) else None


ORIGIN_UNKNOWN = {"state": "unknown"}


def ledger_origin(value) -> dict:
    """The ledger form of an origin: ``{"state": "unknown"}`` for ``None`` and for ``unknown`` (also when the product
    delivers six fields), else the object of the product with all six fields (``observed`` or ``given``)."""
    if value is None or value.get("state") == "unknown":
        return dict(ORIGIN_UNKNOWN)
    return dict(value)


def _area(cfg: dict, project: str, data: dict) -> tuple:
    """``(area, paths without an area)`` of a round: ``None`` without a changed path, ``unassigned`` when one path has
    no area, ``multiple`` over several areas."""
    table = cfg["areas"].get(project, [])
    of = areas_of(table, [c["path"] for c in _input(data)["changes"] if c["path"]])
    without = [path for path, area in of.items() if area == UNASSIGNED]
    if not of or without:
        return UNASSIGNED if of else None, without
    names = set(of.values())
    return MULTIPLE if len(names) > 1 else names.pop(), []


def _effort(log: dict) -> tuple:
    """``(effort, state of an empty one)``: the effort the guest ran with, never the one that was only requested."""
    if log["tool"] not in SOURCE_FIELDS["reviewer_effort"]["tools"]:
        return None, "not_connected"
    state = log["value_states"]["thinking_effective"]
    return log["thinking_effective"], state if state == "not_supported" else "not_observed"


def _object(value) -> dict:
    return value if isinstance(value, dict) else {}


def _recipe(data: dict, seat: str, log: dict) -> dict:
    """The recipe of a run. ``procedure`` is missing in round files written before the house runner knew it; one of
    ``import-panel`` names only the limits of the seats, no versions."""
    procedure = _object(data.get("procedure"))
    limits = _object(_object(procedure.get("seats")).get(seat))
    applicable = SOURCE_FIELDS["max_turns"]["tools"].get(log["tool"]) != NOT_APPLICABLE
    return {
        "rubric_id": log["rubric_id"],
        "tool": log["tool"],
        "tool_version": log["tool_version"],
        "quorum_version": procedure.get("quorum_version"),
        "runner_version": procedure.get("runner_version"),
        "max_turns": limits.get("max_turns") if applicable else NOT_APPLICABLE,
        "timeout_ms": limits.get("timeout_ms"),
    }


def _run_row(cfg: dict, project: str, data: dict, log: dict, values: dict) -> dict:
    """A run row of ``values`` with its required fields, taken from the round file and the log line."""
    effort, empty = _effort(log)
    recipe = _recipe(data, values["seat"], log)
    text = json.dumps(recipe, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    required = {
        "area": _area(cfg, project, data)[0],
        "reviewer_effort": effort,
        "recipe": recipe,
        "recipe_version": _sha(text.encode("utf-8"))[:8],
    }
    row = new_record("run", house=True, **(values | required))
    if effort is None:
        row["status"]["reviewer_effort"] = empty
    if None in recipe.values():
        row["status"]["recipe_version"] = "partial"
    return row


def _area_notes(paths: list) -> list:
    return [f"note: no area for {path}" for path in paths]


def booking_notes(att: dict) -> list:
    """What the booking of an attempt shows: each changed path without an area, each class of a reviewer that is not in
    the catalog (it stays in the result of the reviewer)."""
    classes = att["cfg"]["classes"]
    given = [item["class"] for seat in att["seats"] for item in seat["ask"]["findings"] or []]
    unknown = [] if classes is None else [c for c in dict.fromkeys(given) if c is not None and c not in classes]
    notes = [f"note: class {c} not in catalog" for c in unknown]
    return (_area_notes(_area(att["cfg"], att["project"], att["data"])[1]) if att["seats"] else []) + notes


def rows(att: dict) -> list:
    """The ledger rows of one attempt, in booking order: the attempt, then per seat its run row and its findings. The
    guest state of a run row is left open (``None``); ``with_guest_state`` sets it before the row is booked."""
    data, eid, classes = att["data"], experiment_id(att), att["cfg"]["classes"]
    round_, attempt = round_and_attempt(att["stem"])
    void = att["state"] == "void"
    planned = data["reviewers"] if data.get("panel_id") is not None else []  # a seat that never started included
    out = [
        new_record(
            "experiment",
            house=True,
            experiment_id=eid,
            comparison_kind="house_round",
            metric="review_quality",
            metric_basis="house_round",
            variants=[r.get("id") for r in planned],
            planned_runs=len(planned),
            project=att["project"],
            package=att["package"],
            gate=att["gate"],
            round=round_,
            attempt=attempt,
            stem=att["stem"],
            attempt_kind="void_attempt" if void else "attempt",
            panel_id=data.get("panel_id"),
            panel_state=data.get("panel_state"),
            panel_exit_code=data.get("panel_exit_code"),
            round_verdict=None if void else round_verdict(planned),
            void_reasons=list(data.get("reasons") or []) if void else None,
            input=_input(data),
            source_digest=att["source_digest"],
            origin=dict(att.get("origin") or ORIGIN_UNKNOWN),
        )
    ]
    for seat in att["seats"]:
        rev, log, ask = seat["reviewer"], seat["log"], seat["ask"]
        guest = log["session_id"] if log["format_version"] >= 5 else ask["session_id"]
        abort = log["abort_reason"] if log["format_version"] >= 5 else ask["abort_reason"]
        verdict = rev.get("verdict")
        out.append(
            _run_row(
                att["cfg"],
                att["project"],
                data,
                log,
                {
                    "run_id": rev["run_id"],
                    "experiment_id": eid,
                    "metric": "review_quality",
                    "variant": rev["id"],
                    "reviewer_provider": f"modelquorum-{rev.get('tool')}",
                    "reviewer_model": rev.get("model"),
                    "session_ref": guest,
                    "started_at": log["started_at"],
                    "finished_at": log["ended_at"],
                    "run_status": "completed" if verdict in ("APPROVED", "REVISE") else "failed",
                    "abort_reason": abort,
                    "panel_id": data["panel_id"],
                    "seat": rev["id"],
                    "role": rev.get("role"),
                    "quorum_state": log["state"],
                    "verdict": verdict,
                    "exit_code": rev.get("exit_code"),
                    "duration_ms": log["guest_duration_ms"],
                    "usage": _usage(log),
                    "guest_state": None,
                    "origin": ledger_origin(log["origin"]),
                },
            )
        )
        for item in ask["findings"] or []:
            out.append(
                new_record(
                    "finding",
                    house=True,
                    finding_id=item["finding_id"],
                    run_id=rev["run_id"],
                    raw_ref=f"{att['stem']}/{rev['id']}.ask.json",
                    location=_location(item),
                    defect_class=item["class"] if classes is None or item["class"] in classes else None,
                    seat=rev["id"],
                    role=rev.get("role"),
                    level=item["level"],
                    file=item["file"],
                    line_from=item["line_from"],
                    line_to=item["line_to"],
                    section=item["section"],
                    text=item["text"],
                )
            )
    return out


def key_of(row: dict) -> tuple:
    kind = row["record_type"]
    return kind, row.get(
        {"experiment": "experiment_id", "run": "run_id", "finding": "finding_id", "repair": "repair_id"}.get(
            kind, "call_id"
        )
    )


def _body(row: dict) -> dict:
    """The content of a row as compared: without envelope and the fields of ``MUTABLE``."""
    status = {k: v for k, v in (row.get("status") or {}).items() if k not in MUTABLE}
    return {k: v for k, v in row.items() if k not in ENVELOPE + MUTABLE + ("status",)} | {"status": status}


# --- guest state --------------------------------------------------------------------------------------------------


def guest_lookup(cfg: dict, runner=None):
    """``guest_state(provider, session_id)`` by the order of F6: no id is ``missing``; the id is looked up for every
    tool (a record already there is ``linked``, also for a tool without a reader of its sessions); without a hit (not
    found, record not reachable) a tool without a reader is ``not_supported``, every other tool ``pending``. The lookup
    is the one of the session link (no ingest). With the setting ``session_link`` ``false`` no program is called and
    every id is ``not_supported``."""
    spec, runner = cfg["session_link"], runner or session_link.run_command

    def state(provider, session_id):
        if not session_id:
            return "missing"
        if spec is False:
            return "not_supported"
        source = session_link.SOURCES.get(provider)
        extra = (spec["workdir"],) if spec.get("workdir") is not None else ()
        query = source or provider.removeprefix("modelquorum-")
        try:
            code = runner(session_link.lookup_argv(spec, session_id, query), spec["timeout_s"], *extra)[0]
        except (OSError, subprocess.TimeoutExpired):
            code = None
        if code == 0:
            return "linked"
        return "not_supported" if source is None else "pending"

    return state


def with_guest_state(row: dict, state) -> dict:
    """A run row with its guest state set (other rows unchanged)."""
    if row["record_type"] != "run":
        return row
    out = dict(row, guest_state=state(row["reviewer_provider"], row["session_ref"]))
    out["status"] = {k: v for k, v in row["status"].items() if k != "guest_state"}
    return out


# --- the ledgers of the home --------------------------------------------------------------------------------------


def _ledger_rows(path: Path) -> tuple:
    """``(rows, torn)``: the records of a ledger; ``torn`` is true when the last line has no line end (a write that
    stopped inside the line). Any other unreadable line is a ``LedgerError``. The file is read once: without the
    writer lock it may grow between two reads."""
    if not path.is_file():
        return [], False
    # the line end is judged on the bytes: a write may stop inside a UTF-8 character
    *lines, tail = path.read_bytes().split(b"\n")
    records = []
    for number, raw in enumerate(lines, 1):
        line = ledger._decode(raw + b"\n")
        if line is None:
            raise ledger.LedgerError(f"{path}: line {number}: not UTF-8")
        record = ledger._parse(line)
        if record is None:
            raise ledger.LedgerError(f"{path}: line {number}: not a JSON object")
        records.append(record)
    return records, bool(tail)


def _drop_torn_tail(path: Path) -> None:
    """Cut a last line without line end (only that line; the chain before it stays as it is)."""
    data = path.read_bytes()
    cut = data.rfind(b"\n") + 1
    with open(path, "r+b") as handle:
        handle.truncate(cut)
        handle.flush()
        os.fsync(handle.fileno())


def _check_loss(cfg: dict, path: Path) -> None:
    """Rule R8 for one ledger: the copy is read before the original, so a booking in between is no loss."""
    if cfg["mirror_dir"] is not None:
        copy = house_mirror.read(cfg["mirror_dir"] / LEDGER_DIR / path.name)
        lost = house_mirror.loss(path.stem, copy, house_mirror.read(path))
        if lost:
            raise HouseLossError(lost)


@contextmanager
def _writing(cfg: dict, project: str, new: bool = False):
    """The one way to book into a ledger, for every command: the key lock of the home, then the writer lock of the
    ledger, then the check for lost rows, then the setting ``areas`` as it is now; yields the path of the ledger. Only
    an import may begin a ``new`` ledger."""
    path = ledger_path(cfg, _project_name(project, "project"))
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
    elif not path.is_file():
        _check_loss(cfg, path)
        raise HouseRoundError(f"{path}: no ledger of project {project}")
    with prozesssperre.zielsperre(cfg["home"] / LOCK_FILE, LOCK_WAIT_S), ledger.writer_lock(path, LOCK_WAIT_S):
        _check_loss(cfg, path)
        cfg["areas"] = load_home(cfg["home"])["areas"]  # ``house-assign-areas`` may have held the lock
        yield path


def _book(cfg: dict, path: Path, new: list, torn: bool = False, after_append=None) -> list:
    """Append ``new`` as one chain, checked before the ledger changes; a torn last line is cut first. Then the copy is
    brought up to date, also without a new row; returns what it has to say. Only within ``_writing``."""
    prepared = ledger.prepare(path, new, past_torn_tail=torn)
    if torn:
        _drop_torn_tail(path)
    for row, (_, data) in zip(new, prepared, strict=True):
        ledger.write_line(path, data)
        if after_append:
            after_append(row)
    if cfg["mirror_dir"] is None:
        return []
    return house_mirror.update(cfg["home"], cfg["mirror_dir"], [path, cfg["home"] / SETTINGS_FILE])


def _directory(cfg: dict) -> dict:
    """The key directory: ledger name -> ``{"rows": [...], "torn": bool}`` for every ledger of the home."""
    folder = cfg["home"] / LEDGER_DIR
    out = {}
    if folder.is_dir():
        for path in sorted(folder.iterdir()):
            if path.suffix == ".jsonl" and path.is_file():
                rows_, torn = _ledger_rows(path)
                out[path.stem] = {"rows": rows_, "torn": torn}
    return out


def _first_rows(rows_: list) -> dict:
    """Key -> the first row of that key (the imported row; later finding rows carry assessments)."""
    first = {}
    for row in rows_:
        first.setdefault(key_of(row), row)
    return first


def classify(att: dict, directory: dict) -> dict:
    """The decision for one attempt against the key directory: ``{"state": new|known|partial|conflict|incomplete|void,
    "reason", "missing": [rows to book]}``. ``void`` is a void attempt not yet booked; ``partial`` an attempt booked in
    part (a stopped import), whose missing rows are booked next."""
    if att["state"] in ("incomplete", "conflict"):
        return {"state": att["state"], "reason": att["reason"], "missing": []}
    expected = rows(att)
    if len({key_of(r) for r in expected}) != len(expected):
        return {"state": "conflict", "reason": "duplicate key within the attempt", "missing": []}
    target = att["project"]
    if any(name != target and name.casefold() == target.casefold() for name in directory):
        return {"state": "conflict", "reason": "project names resolve to the same ledger", "missing": []}
    own = _first_rows(directory.get(target, {}).get("rows", []))
    for name, entry in directory.items():
        if name == target:
            continue
        other = _first_rows(entry["rows"])
        for row in expected:
            if key_of(row) in other:
                return {
                    "state": "conflict",
                    "missing": [],
                    "reason": f"assignment conflict: {key_of(row)[1]} is booked in the ledger {name}",
                }
    for entry in directory.values():  # a stem belongs to exactly one experiment_id
        for row in entry["rows"]:
            if (
                row.get("record_type") == "experiment"
                and row.get("stem") == att["stem"]
                and row.get("experiment_id") != expected[0]["experiment_id"]
            ):
                return {
                    "state": "conflict",
                    "missing": [],
                    "reason": f"stem {att['stem']} is booked as another attempt ({row.get('experiment_id')})",
                }
    missing = []
    for row in expected:
        have = own.get(key_of(row))
        if have is None:
            missing.append(row)
        elif _body(have) != _body(row):
            return {
                "state": "conflict",
                "missing": [],
                "reason": f"{key_of(row)[1]}: booked with other content (changed evidence)",
            }
    if not missing:
        return {"state": "known", "reason": None, "missing": []}
    if len(missing) == len(expected):
        return {"state": "void" if att["state"] == "void" else "new", "reason": None, "missing": missing}
    return {"state": "partial", "reason": f"{len(missing)} of {len(expected)} rows missing", "missing": missing}


def import_round(home, round_file, runner=None, _after_append=None) -> dict:
    """Import one round file (``import-round``): ``{"state", "reason", "project", "written", "notes"}``, where
    ``notes`` are the lines to print: notes, findings of the check of the booked rows, the state of the copy. The state
    is ``known`` after a complete booking before; ``conflict``, ``incomplete`` and ``lost`` (rule R8) write nothing.

    Order (F4): the key lock of the home, then the writer lock of the target ledger; under both the ledgers are read
    again and the attempt is checked; every missing row is built with its guest state and checked as a chain before
    the ledger changes; then a torn last line is cut and the rows are appended; then both locks are released."""
    cfg = load_home(home)
    att = gather(cfg, round_file)
    project, stem = att.get("project"), att.get("stem")
    out = {"project": project, "stem": stem, "written": 0, "notes": []}
    if att["state"] in ("incomplete", "conflict"):
        return out | {"state": att["state"], "reason": att["reason"]}
    try:
        with _writing(cfg, project, new=True) as path:
            directory = _directory(cfg)
            decision = classify(att, directory)
            out |= {"state": decision["state"], "reason": decision["reason"]}
            if decision["state"] == "conflict":
                return out
            state = guest_lookup(cfg, runner) if decision["missing"] else None
            missing = [with_guest_state(row, state) for row in decision["missing"]]
            copied = _book(cfg, path, missing, directory.get(project, {}).get("torn", False), _after_append)
    except HouseLossError as exc:
        decision = classify(att, _directory(cfg))
        if decision["state"] == "conflict":  # goes before a loss
            return out | {"state": "conflict", "reason": decision["reason"]}
        return out | {"state": "lost", "reason": "rule R8", "notes": [str(exc)]}
    if not missing:
        return out | {"notes": copied}
    runs = [row for row in missing if row["record_type"] == "run"]
    found = [row for row in missing if row["record_type"] == "finding"]
    gaps = house_audit.check_imported(cfg, project, stem, found)
    if runs:  # a void attempt may have none, and then no run log either
        log, stems = house_audit.read_log(cfg["runs_log"]), {experiment_id(att): stem}
        gaps = house_audit.check_runs(cfg, project, runs, stems, log, Path(round_file).parent) + gaps
    return out | {"written": len(missing), "notes": booking_notes(att) + gaps + copied}


def round_files(folder) -> list:
    return sorted(p for p in Path(folder).iterdir() if p.is_file() and p.name.endswith(ROUND_SUFFIX))


def import_rounds(home, folder, apply: bool = False, runner=None) -> dict:
    """The catch-up way (``import-rounds``): every round file of ``folder``. Without ``apply`` only the counts (nothing
    written, no lookup): each file is classified against the ledgers as they would stand after the files before it, so
    the counts are those of ``apply`` unless a ledger lost rows (rule R8 is not checked). With ``apply`` each file is
    imported as by ``import_round``; ``notes`` are the notes of what was booked, each once."""
    cfg = load_home(home)
    counts, details, notes = dict.fromkeys(COUNTS, 0), [], {}
    if not apply:
        directory = {
            name: {"rows": list(entry["rows"]), "torn": entry["torn"]} for name, entry in _directory(cfg).items()
        }
        for path in round_files(folder):
            att = gather(cfg, path)
            decision = classify(att, directory)
            if decision["missing"]:  # the row check of the booking, with a guest state that asks no session record
                target = ledger_path(cfg, att["project"])
                try:
                    ledger.prepare(
                        target,
                        [
                            with_guest_state(r, lambda provider, sid: "pending" if sid else "missing")
                            for r in decision["missing"]
                        ],
                        past_torn_tail=directory.get(att["project"], {}).get("torn", False),
                    )
                except ledger.LedgerError as exc:  # nothing booked: the project name stays free, as with --apply
                    decision = {"state": "invalid", "reason": str(exc), "missing": []}
                else:
                    directory.setdefault(att["project"], {"rows": [], "torn": False})["rows"].extend(
                        decision["missing"]
                    )
            counts[decision["state"]] += 1
            details.append((path.name, decision["state"], decision["reason"]))
        return {"counts": counts, "details": details, "notes": []}
    for path in round_files(folder):
        try:
            done = import_round(home, path, runner)
        except ledger.LedgerError as exc:  # nothing of this attempt was written (rows are checked first)
            done = {"state": "invalid", "reason": str(exc), "notes": []}
        notes |= dict.fromkeys(done["notes"])
        counts[done["state"]] = counts.get(done["state"], 0) + 1  # ``lost`` is counted only when it occurs
        details.append((path.name, done["state"], done["reason"]))
    return {"counts": counts, "details": details, "notes": list(notes)}


# --- follow-up ----------------------------------------------------------------------------------------------------


def _refreshed(cfg: dict, project: str, rows_: list, guests: dict, now: str) -> tuple:
    """``(new run rows, notes)``: for every booked run whose required fields or guest state now have another value a
    copy of its last row with these values. What has no usable evidence any more keeps its values and is named."""
    runs, new, notes = _runs(rows_), [], {}
    lines = _log_lines(cfg["runs_log"], set(runs)) if runs else {}  # void attempts only: maybe no run log

    def stays(stem, reason):
        notes[f"note: {project}: {stem}: {reason}, values unchanged"] = None

    for exp in (r for r in rows_ if r["record_type"] == "experiment"):
        stem = exp["stem"]
        try:
            data = json.loads((cfg["rounds_dir"] / f"{stem}{ROUND_SUFFIX}").read_text(encoding="utf-8"))
        except FileNotFoundError:
            stays(stem, "no round file")
            continue
        except ValueError:
            data = None
        if not isinstance(data, dict) or experiment_id({"data": data, "stem": stem}) != exp["experiment_id"]:
            stays(stem, "the round file is not that of the booked attempt")
            continue
        for run_id, run in runs.items():
            if run["experiment_id"] != exp["experiment_id"]:
                continue
            if run_id not in lines:
                stays(stem, f"no line of run {run_id} in the run log")
                continue
            try:
                log = mq_result.read_log_line(lines[run_id])
            except ValueError as exc:
                stays(stem, f"line of run {run_id} in the run log: {exc}")
                continue
            values = {k: v for k, v in run.items() if k not in (*ENVELOPE, "status", "record_type", "schema_version")}
            values |= {"guest_state": guests.get(run_id, run["guest_state"]), "refreshed_at": now}
            row = _run_row(cfg, project, data, log, values)
            if any((run.get(k), run["status"].get(k)) != (row[k], row["status"].get(k)) for k in REFRESHED):
                new.append(row)
                notes |= dict.fromkeys(_area_notes(_area(cfg, project, data)[1]))
    return new, list(notes)


def _load_with_rounds(home) -> dict:
    cfg = load_home(home)
    if cfg["rounds_dir"] is None or not cfg["rounds_dir"].is_dir():
        raise HouseInputError(f"rounds_dir is not set in {SETTINGS_FILE} or is no folder: {cfg['rounds_dir']}")
    return cfg


def _stems(rows_: list) -> dict:
    return {r["experiment_id"]: r["stem"] for r in rows_ if r["record_type"] == "experiment"}


def refresh(home, now: str, project=None, apply: bool = False, runner=None, _after_append=None) -> dict:
    """The follow-up of booked runs (``house-refresh``): ``{"exit", "lines"}``. Area, effort and recipe are taken again
    from the round file in ``rounds_dir`` and the run log, a ``pending`` guest session is looked up again. A changed
    run gets a new row with the same ``run_id`` and ``refreshed_at``; booked rows stay. Without ``apply`` only the
    counts. The new rows are checked like those of an import."""
    cfg, out = _load_with_rounds(home), []
    directory, lookup = _directory(cfg), guest_lookup(cfg, runner)
    if project is not None and project not in directory:  # the exact name: the area table is found by it
        if apply:
            _check_loss(cfg, ledger_path(cfg, _project_name(project, "project")))
        raise HouseRoundError(f"no ledger of project {project!r}")
    if apply and project is None:  # a ledger that is gone has only its copy left to name it
        out += _losses(cfg, {name: copy for name, copy in _copies(cfg).items() if name not in directory})
    for name in directory if project is None else [project]:
        rows_ = directory[name]["rows"]
        runs = _runs(rows_)
        guests = {  # looked up before the locks: a lookup may start a process
            run_id: lookup(run["reviewer_provider"], run["session_ref"])
            for run_id, run in runs.items()
            if run["guest_state"] == "pending"
        }
        if apply:
            try:
                with _writing(cfg, name) as path:
                    rows_, torn = _ledger_rows(path)
                    new, notes = _refreshed(cfg, name, rows_, guests, now)
                    copied = _book(cfg, path, new, torn, _after_append)
            except HouseLossError as exc:  # the other projects go on
                out.append(str(exc))
                continue
            log = house_audit.read_log(cfg["runs_log"]) if new else {}
            notes += house_audit.check_runs(cfg, name, new, _stems(rows_), log, cfg["rounds_dir"]) + copied
        else:
            new, notes = _refreshed(cfg, name, rows_, guests, now)
        counted = f"refreshed {len(new)}" if apply else f"to refresh {len(new)} (counted, nothing written)"
        out += [*notes, f"{name}: runs {len(runs)}, {counted}"]
    return {"exit": SETTLE_OPEN if house_audit.findings(out) else SETTLE_OK, "lines": out}


def _copies(cfg: dict) -> dict:
    """Ledger name -> the bytes of its copy, for every copy in ``mirror_dir``."""
    folder = cfg["mirror_dir"] / LEDGER_DIR if cfg["mirror_dir"] is not None else None
    if folder is None or not folder.is_dir():
        return {}
    return {p.stem: house_mirror.read(p) for p in sorted(folder.iterdir()) if p.suffix == ".jsonl"}


def _losses(cfg: dict, copies: dict) -> list:
    """The findings of rule R8 for copies read before their ledgers."""
    found = (house_mirror.loss(n, copy, house_mirror.read(ledger_path(cfg, n))) for n, copy in copies.items())
    return [lost for lost in found if lost]


def audit(home, now: datetime) -> dict:
    """The check of the whole house home (``house-audit``): ``{"exit", "lines"}``, one line per finding of the rules R1
    to R8 and at the end their numbers; exit 1 with a finding. It writes nothing and takes no lock."""
    cfg, lines = _load_with_rounds(home), []
    copies = _copies(cfg)  # before the ledgers: a booking in between is no loss
    log = house_audit.read_log(cfg["runs_log"])
    ledgers = {name: entry["rows"] for name, entry in _directory(cfg).items()}
    runs = {name: _runs(rows_) for name, rows_ in ledgers.items()}
    booked = {run_id for own in runs.values() for run_id in own}
    lines += house_audit.unbooked(cfg, log, booked, now)
    for name, rows_ in ledgers.items():
        own, stems = list(runs[name].values()), _stems(rows_)
        lines += house_audit.check_runs(cfg, name, own, stems, log, cfg["rounds_dir"])
        with_run = {run["experiment_id"] for run in own}  # a void attempt may have none
        for eid, stem in stems.items():
            there = house_audit.has_round_file(cfg["rounds_dir"] / f"{stem}{ROUND_SUFFIX}")
            if not there and eid not in with_run:
                lines.append(house_audit.no_round_file(name, stem))
        lines += [
            house_audit.finding("R6", f"{name} {fid}", gap, "book the class with house-assess")
            for fid, gap in _class_gaps(_latest(rows_), cfg["classes"]).items()
        ]
        lines += house_audit.check_areas(name, own)
    lines += house_audit.check_versions(cfg, [log[run_id] for run_id in booked if run_id in log])
    lines += _losses(cfg, copies)
    found = [line.split()[1] for line in house_audit.findings(lines)]
    total = ", ".join(f"{rule} {found.count(rule)}" for rule in house_audit.RULES)
    return {"exit": 1 if found else 0, "lines": [*lines, f"findings: {total}"]}


def propose_areas(home, project: str, repo) -> list:
    """A proposal for the setting ``areas`` of a project (``house-areas``), the lines to print: the booked entries, then
    every top folder of the repo and every folder (up to two levels) or top file named by a finding that has no area
    yet, deeper ones first, each with the number of findings it would take. A name that ModelLedger gives itself is no
    proposal, only a note. No setting is changed."""
    cfg = load_home(home)
    git = ["git", "-C", str(repo)]
    inside = subprocess.run([*git, "rev-parse", "--is-inside-work-tree"], capture_output=True)
    listed = subprocess.run([*git, "ls-files", "-z"], capture_output=True)
    if listed.returncode or inside.stdout.strip() != b"true":  # a bare repository lists nothing
        raise HouseInputError(f"repo: {repo} is no git work tree")
    project = _booked_name(cfg, project)
    have = cfg["areas"].get(project, [])

    def without(paths):
        return [p.split("/") for p in paths if p and area_of(have, [p]) == UNASSIGNED]

    named = without(f["file"] for f in _latest(_ledger_rows(ledger_path(cfg, project))[0]).values())
    prefixes = {p[0] for p in without(listed.stdout.decode("utf-8").split("\0")) if len(p) > 1}
    prefixes |= {p[0] for p in named} | {"/".join(p[:2]) for p in named if len(p) > 2}
    new = [[p, p] for p in sorted(prefixes, key=lambda p: (-p.count("/"), p))]
    taken = [area_of(new, ["/".join(p)]) for p in named]
    reserved = [entry for entry in new if entry[1] in (UNASSIGNED, MULTIPLE)]
    way_out = "give the path another area name by hand in the setting areas"
    hint = f"; no proposal: ModelLedger uses this name itself, {way_out}"
    return [
        *(f"note: {e[0]}: findings {taken.count(e[0])}{hint if e in reserved else ''}" for e in new),
        json.dumps({"areas": {project: have + [e for e in new if e not in reserved]}}, ensure_ascii=False, indent=2),
    ]


# --- check before a round -----------------------------------------------------------------------------------------


def _known_projects(cfg: dict) -> list:
    """The setting ``projects``, checked: a non-empty list of plain names, unique without regard to case."""
    where, names = f"{cfg['home'] / SETTINGS_FILE}: projects", cfg["projects"]
    if names is None:
        raise HouseInputError(f"{where}: not set; must list the known projects")
    if not isinstance(names, list) or not names:
        raise HouseInputError(f"{where}: must be a non-empty list of project names")
    seen = {}
    for name in names:
        if not isinstance(name, str) or not _CHECK_NAME.fullmatch(name):
            raise HouseInputError(f"{where}: {name!r} is no plain name ({_CHECK_FORM})")
        folded = name.casefold()
        if folded == UNASSIGNED:
            raise HouseInputError(f"{where}: {name!r} is reserved for rounds without an assignment")
        if folded in seen:
            raise HouseInputError(f"{where}: {seen[folded]!r} and {name!r} are the same name (case is ignored)")
        seen[folded] = name
    return names


def load_known(home, project: str) -> dict:
    """The settings of a house home whose setting ``projects`` lists ``project`` letter for letter. Invalid settings and
    an unknown project are a ``HouseInputError``."""
    try:
        cfg = load_home(home)
    except HouseRoundError as exc:
        raise HouseInputError(str(exc)) from exc
    known = _known_projects(cfg)
    if project not in known:
        raise HouseInputError(f"project {project!r} is unknown (known: {', '.join(known)})")
    return cfg


def check(home, project: str, package: str, gate: str) -> list:
    """Whether a round may run under ``project``, ``package`` and ``gate`` (``house-check``): the lines to print, a note
    when the package has no booked attempt. A refusal and invalid settings are a ``HouseInputError``.

    Reads only and takes no lock. Every booked attempt counts, void ones included; a torn last line is passed over."""
    cfg = load_known(home, project)
    for field, name in (("package", package), ("gate", gate)):
        if not _CHECK_NAME.fullmatch(name):
            raise HouseInputError(f"{field} {name!r} is no plain name ({_CHECK_FORM})")
    booked = {
        row.get("package")
        for row in _ledger_rows(ledger_path(cfg, project))[0]
        if row.get("record_type") == "experiment"
    }
    if package in booked:
        return []
    similar = sorted(p for p in booked if isinstance(p, str) and p.casefold() == package.casefold())
    if similar:
        raise HouseInputError(f"package {package!r} is already booked in project {project} as {', '.join(similar)}")
    return [f"note: new package {package} in project {project}"]


# --- assessment, repair, report ----------------------------------------------------------------------------------


def _project_rows(cfg: dict, project: str) -> list:
    path = ledger_path(cfg, _project_name(project, "project"))
    if not path.is_file():
        raise HouseRoundError(f"{path}: no ledger of project {project}")
    return ledger.read_records(path)


def _latest(rows_: list) -> dict:
    latest = {}
    for row in rows_:
        if row["record_type"] == "finding":
            latest[row["finding_id"]] = row
    return latest


def _runs(rows_: list) -> dict:
    """``run_id`` -> the last row of the run: a follow-up row replaces the row of the import, the run counts once."""
    return {row["run_id"]: row for row in rows_ if row["record_type"] == "run"}


def _original(fid: str, latest: dict) -> str:
    """The end of the chain of ``duplicate_of``, the finding itself without one."""
    while latest[fid]["duplicate_of"] is not None:
        fid = latest[fid]["duplicate_of"]
    return fid


def _class_of(fid: str, latest: dict, classes):
    """The defect class of a finding: that of its original; ``None`` when there is none or the catalog has it not."""
    value = latest[_original(fid, latest)]["defect_class"]
    return value if classes is None or value in classes else None


def _class_gaps(latest: dict, classes) -> dict:
    """Finding -> what its defect class lacks, for every finding that needs one and has none: a confirmed ``MUST`` or
    ``SHOULD`` and the confirmed original of one. Without a catalog none is needed."""
    if classes is None:
        return {}
    confirmed = [fid for fid, row in latest.items() if row["assessment"] == "confirmed"]
    needed = {fid for fid in confirmed if latest[fid]["level"] in ("MUST", "SHOULD")}
    needed |= {_original(fid, latest) for fid in needed}
    gaps = {}
    for fid in confirmed:  # in the order of the ledger
        if fid in needed and _class_of(fid, latest, classes) is None:
            end = _original(fid, latest)
            gaps[fid] = "defect class missing" if end == fid else f"defect class of original {end} missing"
    return gaps


_RUN_TIME = re.compile(r"^mq-(\d{8}T\d{9})Z-")


def _run_start(run: dict) -> float:
    """The start of a Quorum run as a time stamp: ``started_at`` of its run row, else the time in its ``run_id``
    (``mq-<YYYYMMDDTHHMMSSmmm>Z-...``); unknown is ``inf`` (never older than a known run)."""
    text = run.get("started_at")
    if isinstance(text, str):
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    match = _RUN_TIME.match(str(run.get("run_id") or ""))
    if match:
        return datetime.strptime(match.group(1) + "000", "%Y%m%dT%H%M%S%f").replace(tzinfo=UTC).timestamp()
    return math.inf


def _assignment_errors(rows_: list, assignments: list, project) -> list:
    """One text per assignment that does not fit the ledger of the project (the rules of ``assess``)."""
    latest, errors = _latest(rows_), []
    runs = _runs(rows_)

    def age(fid):  # the order of the evidence: the start of the Quorum run, not the import order
        return _run_start(runs.get(latest[fid]["run_id"]) or {})

    for a in assignments:
        fid = a["finding_id"]
        if fid not in latest:
            errors.append(f"{fid}: not a finding of project {project}")
            continue
        if a["assessment"] in ("rejected", "unclear") and not (a["reason"] or "").strip():
            errors.append(f"{fid}: {a['assessment']} needs a reason")
        dup = a["duplicate_of"]
        # older: its run began earlier; the same start or an unknown start gives no order
        if dup is not None and (
            dup == fid or dup not in latest or not (math.isfinite(age(fid)) and age(dup) < age(fid))
        ):
            errors.append(f"{fid}: duplicate_of {dup!r} must be an older finding of the project")
    return errors


def _class_errors(assignments: list, classes) -> list:
    """One text per assignment with a ``defect_class`` it may not carry."""
    errors = []
    for a in (a for a in assignments if "defect_class" in a):
        fid, value = a["finding_id"], a["defect_class"]
        if classes is None:
            errors.append(f"{fid}: defect_class needs the setting defect_classes")
        elif a["duplicate_of"] is not None:
            errors.append(f"{fid}: a duplicate takes no defect_class, book it at the end of the duplicate chain")
        elif not isinstance(value, str) or value not in classes:
            errors.append(f"{fid}: defect_class {_shown(value)} is not in the catalog")
    return errors


def _assessment_row(row: dict, a: dict, now: str, classes):
    """The new finding row of an assignment, ``None`` when the latest row of the finding already says the same. Without
    ``defect_class`` in the assignment the booked class stays, unless the catalog has it not."""
    change = {
        "assessment": a["assessment"],
        "assessed_by": a["decided_by"],
        "assessment_reason": a["reason"],
        "duplicate_of": a["duplicate_of"],
        "defect_id": a["defect_id"],
    }
    if "defect_class" in a:
        change["defect_class"] = a["defect_class"]
    if all(row[k] == v for k, v in change.items()):
        return None
    if classes is not None and row["defect_class"] not in classes:
        change.setdefault("defect_class", None)
    body = {k: v for k, v in row.items() if k not in ENVELOPE + ("status", "record_type", "schema_version")}
    return new_record("finding", house=True, **(body | change | {"assessed_at": now}))


def assess(home, project, assignments: list, now: str) -> dict:
    """Assess findings of a project's house rounds (form ``ASSIGNMENT_FORM``): one new finding row per changed
    assessment, the imported row stays. Every assessment needs a reason; by the rule of addendum 1.6 (E46) a finding
    whose concrete claim a counter-evidence refutes is ``rejected``, not ``unclear``, and the reason names the
    contradiction. ``duplicate_of`` names an older finding of the same project. ``open``: the findings of the
    assignments that still need a defect class, as texts; the assessments are booked all the same. ``notes``: findings
    of the check of the given classes and the state of the copy, as lines."""
    cfg = load_home(home)
    wrong = _class_errors(assignments, cfg["classes"])
    if wrong:
        raise HouseInputError("invalid assignments: " + "; ".join(wrong))
    new = []
    with _writing(cfg, project) as path:
        rows_ = _project_rows(cfg, project)
        errors = _assignment_errors(rows_, assignments, project)
        if errors:
            raise HouseRoundError("invalid assignments: " + "; ".join(errors))
        latest = _latest(rows_)
        for a in assignments:
            rec = _assessment_row(latest[a["finding_id"]], a, now, cfg["classes"])
            if rec is not None:
                new.append(rec)
                latest[a["finding_id"]] = rec
        copied = _book(cfg, path, new)
        latest = _latest(_project_rows(cfg, project))  # what now stands in the ledger
    gaps = _class_gaps(latest, cfg["classes"])
    given = {a["finding_id"]: a for a in assignments}  # the last entry of a finding counts
    return {
        "written": len(new),
        "unchanged": len(assignments) - len(new),
        "open": [f"open: {fid}: {gaps[fid]}" for fid in given if fid in gaps],
        "notes": house_audit.check_given(project, list(given.values()), latest) + copied,
    }


REPAIR_KEYS = ("repair_id", "finding_id", "patch_ref", "test_ref", "test_evidence")
ACCEPTED = "accepted:"  # patch_ref of a risk taken on the word of a person; it goes with test_ref ``none`` only
NO_TEST = "none"
_COMMIT_HASH = re.compile(r"[0-9a-fA-F]{7,64}")


def _is_accepted(row: dict) -> bool:
    """A repair row that records an accepted risk instead of a fix."""
    return row["patch_ref"].startswith(ACCEPTED) and row["test_ref"] == NO_TEST


def _repair_form(entry, optional=()) -> None:
    if not isinstance(entry, dict) or not set(REPAIR_KEYS) <= set(entry) <= set(REPAIR_KEYS) | set(optional):
        raise HouseInputError(
            f"repair: needs exactly {list(REPAIR_KEYS)}" + "".join(f" ({key} optional)" for key in optional)
        )
    if any(not isinstance(entry[k], str) or not entry[k].strip() for k in REPAIR_KEYS):
        raise HouseInputError(
            "repair: repair_id, finding_id, patch_ref, test_ref and test_evidence must be non-empty text"
        )


def _repo_file(repo: Path, name: str):
    """The file ``name`` (relative to ``repo``) if it lies in the repo, else ``None``."""
    path = repo / name
    return path if not Path(name).anchor and path.is_file() and operation._inside(path, repo) else None


def _reference_error(repo: Path, entry: dict):
    """Why ``patch_ref`` or ``test_ref`` of a fix does not exist in ``repo``, or ``None``. Whether the test meets the
    defect is not judged here."""
    patch, test, where = entry["patch_ref"], entry["test_ref"], f"repair {entry['repair_id']}"
    if patch.startswith(ACCEPTED) or test == NO_TEST:
        if _is_accepted(entry) and patch.removeprefix(ACCEPTED).strip():
            return None
        return f"{where}: an accepted risk needs patch_ref accepted:<who> together with test_ref none"
    kind, _, value = patch.partition(":")
    if kind == "commit":
        if not _COMMIT_HASH.fullmatch(value) or not operation._check_commit(repo, value):
            return f"{where}: patch_ref {patch}: no such commit in {repo}"
    elif kind != "file":
        return f"{where}: patch_ref {patch!r} must be commit:<hash>, file:<path> or accepted:<who>"
    elif _repo_file(repo, value) is None:
        return f"{where}: patch_ref {patch}: no such file in {repo}"
    name, has_test, wanted = test.partition("::")
    path = _repo_file(repo, name)
    if path is None:
        return f"{where}: test_ref {test}: no such file in {repo}"
    if has_test and (not wanted or wanted.encode("utf-8") not in path.read_bytes()):
        return f"{where}: test_ref {test}: the test name does not stand in {name}"
    return None


def repair(home, project, entry: dict, repo) -> dict:
    """Book the fix of one finding: a repair row with ``finding_id``; ``source_run_id`` is the run of that
    finding. The finding must be ``confirmed``, and patch and test must exist in ``repo`` (or the row records an
    accepted risk). Returns ``line_hash`` and ``notes``, the state of the copy as lines."""
    _repair_form(entry, ("source_run_id",))
    wrong = _reference_error(Path(repo), entry)
    if wrong:
        raise HouseInputError(wrong)
    cfg = load_home(home)
    with _writing(cfg, project) as path:
        rows_ = _project_rows(cfg, project)
        finding = _latest(rows_).get(entry["finding_id"])
        if finding is None:
            raise HouseRoundError(f"repair: {entry['finding_id']} is not a finding of project {project}")
        if entry.get("source_run_id") not in (None, finding["run_id"]):
            raise HouseRoundError(
                f"repair: finding {entry['finding_id']} belongs to run {finding['run_id']}, "
                f"not {entry['source_run_id']}"
            )
        if finding["assessment"] != "confirmed":
            raise HouseRoundError(f"repair: finding {entry['finding_id']} is not confirmed")
        if any(key_of(r) == ("repair", entry["repair_id"]) for r in rows_):
            raise HouseRoundError(f"repair: {entry['repair_id']} is booked already")
        copied = _book(cfg, path, [_repair_row(entry, finding)])
        return {"line_hash": _project_rows(cfg, project)[-1]["line_hash"], "notes": copied}


def _repair_row(entry: dict, finding: dict) -> dict:
    return new_record("repair", house=True, **{k: entry[k] for k in REPAIR_KEYS}, source_run_id=finding["run_id"])


def _missing(fid: str, latest: dict, fixed: set, gaps: dict):
    """What a finding still needs, ``None`` when it is complete: ``rejected`` with a reason, or ``confirmed`` with a fix
    row (an accepted risk counts), for a duplicate at the end of its chain of confirmed findings, and with its defect
    class where one is needed (``gaps`` of ``_class_gaps``)."""
    row = latest[fid]
    if row["assessment"] == "rejected":
        return None if (row["assessment_reason"] or "").strip() else "reason missing"
    if row["assessment"] != "confirmed":
        return f"assessment {row['assessment'] or 'missing'}"
    end = fid
    while latest[end]["duplicate_of"] is not None:
        end = latest[end]["duplicate_of"]
        if latest[end]["assessment"] != "confirmed":
            return f"original {end} is {latest[end]['assessment'] or 'not assessed'}"
    missing = [] if end in fixed else ["fix missing" if end == fid else f"fix of original {end} missing"]
    return ", ".join(missing + ([gaps[fid]] if fid in gaps else [])) or None


SETTLE_OK, SETTLE_INPUT, SETTLE_OPEN, SETTLE_CONFLICT, SETTLE_INCOMPLETE = 0, 2, 3, 4, 5


def load_settlement(path) -> dict:
    """The input file of ``settle``: exactly ``assignments`` (form ``ASSIGNMENT_FORM``, each finding once) and
    ``repairs`` (exactly ``REPAIR_KEYS``, each repair once). A refusal is a ``HouseInputError``."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HouseInputError(f"{path}: cannot read JSON ({type(exc).__name__}: {str(exc)[:80]})") from exc
    if not isinstance(data, dict) or set(data) != {"assignments", "repairs"} or not isinstance(data["repairs"], list):
        raise HouseInputError(f"{path}: must be an object with exactly the lists assignments and repairs")
    try:
        check_assignments(data["assignments"], f"{path}: assignments", house=True)
    except ValueError as exc:
        raise HouseInputError(str(exc)) from exc
    for entry in data["repairs"]:
        _repair_form(entry)
    for key, entries in (("finding_id", data["assignments"]), ("repair_id", data["repairs"])):
        seen = [e[key] for e in entries]
        twice = sorted({v for v in seen if seen.count(v) > 1})
        if twice:
            raise HouseInputError(f"{path}: {key} more than once: {', '.join(twice)}")
    return data


def _catch_up(cfg: dict, project: str, package: str, folder, runner) -> list:
    """Import every round file of ``folder`` that belongs to the package: ``[(gate, round, result of import_round)]``.
    A file that is no JSON in UTF-8 is assigned by the stem table alone."""
    done = []
    for path in round_files(folder):
        stem = path.name.removesuffix(ROUND_SUFFIX)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            data = {}
        own = assignment(cfg, data if isinstance(data, dict) else {}, stem)
        if (own["project"], own["package"]) == (project, package):
            done.append(
                (own["gate"], round_and_attempt(stem)[0], {**import_round(cfg["home"], path, runner), "stem": stem})
            )
    return done


def _round_gaps(attempts: list, gate, before_round) -> list:
    """The rounds without a valid attempt, as texts: 1 to ``before_round`` - 1 of ``gate``, or (``before_round`` None)
    of every gate 1 to its highest round. Gates and highest rounds come from all attempts, void ones included."""
    highest, valid = {}, set()
    for exp in attempts:
        highest[exp["gate"]] = max(highest.get(exp["gate"], 0), exp["round"] or 0)
        if exp["attempt_kind"] == "attempt":
            valid.add((exp["gate"], exp["round"]))
    if before_round is not None:
        highest = {gate: before_round - 1}
    return [
        f"gate {g} round {n}: no valid attempt booked"
        for g, top in highest.items()
        for n in range(1, top + 1)
        if (g, n) not in valid
    ]


def settle(
    home,
    project: str,
    package: str,
    file,
    repo,
    rounds,
    now: str,
    gate=None,
    before_round=None,
    runner=None,
    _after_append=None,
) -> dict:
    """The fixed booking of a package (``house-settle``): ``{"exit", "lines"}``.

    First every round file of the package in ``rounds`` is imported; what is booked there stays. Then, under the key
    lock and the writer lock, the assessments and fixes of ``file`` are checked against the ledger and booked,
    assessments first; with an error, an open finding or a finding of the check (rules R2 to R4; R5 and R7 only for the
    whole package) none of them is written. ``gate`` and ``before_round`` limit the findings and runs that must be
    complete to the earlier rounds of one gate; without them every one of the package counts.
    A wrong input file or folder is a ``HouseInputError``, raised before anything is read in."""
    cfg = load_home(home)
    given, repo = load_settlement(file), Path(repo)
    if (gate is None) != (before_round is None) or (before_round is not None and before_round < 2):
        raise HouseInputError("settle: gate and before_round (2 or higher) go together")
    for name, folder in (("repo", repo), ("rounds", Path(rounds))):
        if not folder.is_dir():
            raise HouseInputError(f"{name}: {folder} is no folder")
    scope = "close" if before_round is None else f"gate {gate} before round {before_round}"
    lines, head = [], f"package {package}, {scope}"

    def in_scope(gate_, round_):
        return before_round is None or (gate_ == gate and round_ is not None and round_ < before_round)

    def refused(code, problems, what):
        return {"exit": code, "lines": lines + problems + [f"not settled: {head}: {what}, nothing of the file written"]}

    caught = _catch_up(cfg, project, package, rounds, runner)
    lines += dict.fromkeys(note for _, _, done in caught for note in done["notes"])
    conflicts = [f"conflict: {d['stem']}: {d['reason']}" for _, _, d in caught if d["state"] == "conflict"]
    path = cfg["home"] / LEDGER_DIR / f"{project}.jsonl"
    booked = _ledger_rows(path)[0] if path.is_file() else []
    valid = {
        (r["gate"], r["round"])
        for r in booked
        if r["record_type"] == "experiment"
        and (r["project"], r["package"], r["attempt_kind"]) == (project, package, "attempt")
    }
    blocking = []
    for gate_, round_, done in caught:
        if done["state"] == "incomplete":
            text = f"evidence incomplete: {done['stem']} ({done['reason']})"
            if in_scope(gate_, round_) and (gate_, round_) not in valid:
                blocking.append(text)
            else:
                lines.append(f"note: {text}")
    if conflicts:
        return refused(SETTLE_CONFLICT, conflicts, f"{len(conflicts)} rounds in conflict")
    if blocking:
        return refused(SETTLE_INCOMPLETE, blocking, f"{len(blocking)} rounds without complete evidence")
    try:
        _check_loss(cfg, path)
    except HouseLossError as exc:
        return refused(SETTLE_OPEN, [] if str(exc) in lines else [str(exc)], "the ledger lost rows")
    if not booked:
        return refused(SETTLE_INPUT, [], f"no attempt of the package booked in project {project}")

    with _writing(cfg, project) as path:
        rows_, torn = _ledger_rows(path)
        attempts = {
            r["experiment_id"]: r
            for r in rows_
            if r["record_type"] == "experiment" and (r["project"], r["package"]) == (project, package)
        }
        if not attempts:
            return refused(SETTLE_INPUT, [], f"no attempt of the package booked in project {project}")
        gaps = _round_gaps(list(attempts.values()), gate, before_round)
        if gaps:
            return refused(SETTLE_INPUT, [f"error: {g}" for g in gaps], f"{len(gaps)} rounds missing")
        attempt_of = {
            r["run_id"]: attempts[r["experiment_id"]]
            for r in rows_
            if r["record_type"] == "run" and r["experiment_id"] in attempts
        }
        latest, errors = _latest(rows_), _assignment_errors(rows_, given["assignments"], project)
        errors += _class_errors(given["assignments"], cfg["classes"])
        for entry in given["assignments"] + given["repairs"]:
            fid = entry["finding_id"]
            if fid in latest and latest[fid]["run_id"] not in attempt_of:
                errors.append(f"{fid}: a finding of another package")
        if errors:
            return refused(SETTLE_INPUT, [f"error: {e}" for e in errors], f"{len(errors)} input errors")

        assessed = [_assessment_row(latest[a["finding_id"]], a, now, cfg["classes"]) for a in given["assignments"]]
        new_assessments = [row for row in assessed if row is not None]
        latest |= {row["finding_id"]: row for row in new_assessments}
        repairs = [r for r in rows_ if r["record_type"] == "repair"]
        by_id, new_repairs, clashes = {r["repair_id"]: r for r in repairs}, [], []
        for entry in given["repairs"]:
            have, fid = by_id.get(entry["repair_id"]), entry["finding_id"]
            if have is not None:
                if any(have.get(k) != entry[k] for k in REPAIR_KEYS):
                    clashes.append(f"conflict: repair {entry['repair_id']} is booked with other content")
                continue
            if fid not in latest:
                errors.append(f"repair {entry['repair_id']}: {fid} is not a finding of project {project}")
            elif latest[fid]["assessment"] != "confirmed":
                errors.append(f"repair {entry['repair_id']}: finding {fid} is not confirmed")
            elif wrong := _reference_error(repo, entry):
                errors.append(wrong)
            else:
                new_repairs.append(_repair_row(entry, latest[fid]))
        if errors:
            return refused(SETTLE_INPUT, [f"error: {e}" for e in errors], f"{len(errors)} input errors")
        if clashes:
            return refused(SETTLE_CONFLICT, clashes, f"{len(clashes)} repairs in conflict")
        fixed = {r.get("finding_id") for r in repairs + new_repairs}
        open_, class_gaps = [], _class_gaps(latest, cfg["classes"])
        for fid, row in latest.items():
            exp = attempt_of.get(row["run_id"])
            missing = _missing(fid, latest, fixed, class_gaps) if exp and in_scope(exp["gate"], exp["round"]) else None
            if missing:
                open_.append(
                    f"open: {fid} gate {exp['gate']} round {exp['round']} {row['level']} "
                    f"{row['location'] or 'no place'}: {missing}"
                )
        runs = _runs(rows_)
        own = [runs[i] for i, exp in attempt_of.items() if in_scope(exp["gate"], exp["round"])]
        log = house_audit.read_log(cfg["runs_log"]) if own else {}
        checked = house_audit.check_runs(cfg, project, own, _stems(rows_), log, Path(rounds))
        checked += house_audit.check_given(project, given["assignments"], latest)
        if before_round is None:
            checked += house_audit.check_areas(project, own)
            checked += house_audit.check_versions(cfg, [log[r["run_id"]] for r in own if r["run_id"] in log])
        lines += [line for line in checked if line not in lines]
        gaps = house_audit.findings(lines)  # those of the rounds read in included
        if open_ or gaps:
            what = [f"{len(open_)} findings open"] if open_ else []
            what += [f"{len(gaps)} findings of the audit"] if gaps else []
            return refused(SETTLE_OPEN, open_, ", ".join(what))

        copied = _book(cfg, path, new_assessments + new_repairs, torn, _after_append)
        lines += [line for line in copied if line not in lines]  # an import before may have said the same
    lines.append(
        f"settled: {head}: assessments {len(new_assessments)} booked, "
        f"{len(assessed) - len(new_assessments)} already booked; repairs {len(new_repairs)} booked, "
        f"{len(given['repairs']) - len(new_repairs)} already booked; 0 findings open"
    )
    return {"exit": SETTLE_OK, "lines": lines}


def cases(rows_: list) -> dict:
    """The counted cases of a project: the original finding -> its occurrences (itself first, then the findings that
    name it through ``duplicate_of``, also over several steps). A finding without ``duplicate_of`` is its own case."""
    latest = _latest(rows_)

    def root(fid):
        seen = set()
        while latest[fid]["duplicate_of"] in latest and fid not in seen:
            seen.add(fid)
            fid = latest[fid]["duplicate_of"]
        return fid

    out = {}
    for fid in latest:
        out.setdefault(root(fid), []).append(fid)
    return {key: sorted(found, key=lambda f: f != key) for key, found in out.items()}


def _sum(values: list, unit: str = "") -> str:
    """The sum of the observed values and the number of runs without a value, which never count as 0."""
    seen = [v for v in values if v is not None]
    parts = [f"{round(sum(seen))}{unit}"] if seen else []
    if len(seen) < len(values):
        parts.append(f"not observed: {len(values) - len(seen)} runs")
    return " ".join(f"({p})" if n else p for n, p in enumerate(parts))


def _package_line(rows_: list, package, classes) -> str:
    """The figures of one package in one line, the same in the package report and in the trend table. The acceptance
    rate is the share of confirmed among the confirmed and rejected findings, duplicates included."""
    attempts = {r["experiment_id"]: r for r in rows_ if r["record_type"] == "experiment" and r["package"] == package}
    runs = [r for r in _runs(rows_).values() if r["experiment_id"] in attempts]
    run_ids, latest = {r["run_id"] for r in runs}, _latest(rows_)
    own = [fid for fid, f in latest.items() if f["run_id"] in run_ids]
    repairs = [r for r in rows_ if r["record_type"] == "repair" and r.get("finding_id")]
    fixed = {r["finding_id"] for r in repairs}
    booked = [r for r in repairs if r["finding_id"] in own]
    accepted = sum(map(_is_accepted, booked))
    rounds, name = {}, NOT_GIVEN if package is None else package
    for exp in attempts.values():
        rounds.setdefault(exp["gate"], set()).update([exp["round"]] if exp["attempt_kind"] == "attempt" else [])
    in_package = sum(not set(own).isdisjoint(found) for found in cases(rows_).values())
    states, gaps = [latest[fid]["assessment"] for fid in own], _class_gaps(latest, classes)
    silent = [r for r in runs if r["verdict"] is None]
    yes, judged = states.count("confirmed"), states.count("confirmed") + states.count("rejected")
    parts = [
        "rounds " + ", ".join(f"{NOT_GIVEN if g is None else g} {len(n)}" for g, n in rounds.items()),
        f"void attempts {sum(e['attempt_kind'] == 'void_attempt' for e in attempts.values())}",
        f"aborted runs {sum(r['abort_reason'] is not None for r in runs)}",
        f"runs without verdict {len(silent)} (aborted {sum(r['abort_reason'] is not None for r in silent)})",
        f"findings {len(own)}",
        f"cases {in_package}",
        f"confirmed {yes}",
        f"rejected {states.count('rejected')}",
        f"open {sum(_missing(fid, latest, fixed, gaps) is not None for fid in own)}",
        f"fixes {len(booked) - accepted}",
        f"accepted risks {accepted}",
        f"unclear {states.count('unclear')}",
        f"not assessed {states.count(None)}",
        f"acceptance rate {100 * yes / judged:.2f} % ({yes} of {judged})" if judged else "acceptance rate not observed",
    ]
    for provider in dict.fromkeys(r["reviewer_provider"] for r in runs):
        of = [r for r in runs if r["reviewer_provider"] == provider]
        tokens = [_sum([(r["usage"] or {}).get(k) for r in of]) for k in ("input_tokens", "output_tokens")]
        parts.append(
            f"{provider.removeprefix('modelquorum-')}: review time {_sum([r['duration_ms'] for r in of], ' ms')}, "
            f"input tokens {tokens[0]}, output tokens {tokens[1]}"
        )
    return f"package {name}: " + "; ".join(parts)


def _packages(rows_: list) -> list:
    """The packages of a project in the order of their first round (the earliest start of a run)."""
    package_of = {r["experiment_id"]: r["package"] for r in rows_ if r["record_type"] == "experiment"}
    start = dict.fromkeys(package_of.values(), math.inf)
    for run in _runs(rows_).values():
        package = package_of[run["experiment_id"]]
        start[package] = min(start[package], _run_start(run))
    return sorted(start, key=start.get)


def _recipes(rows_: list) -> dict:
    """``recipe_version`` -> ``(number, name, changes)`` in the order of the first run of each recipe in the project;
    ``changes`` names the parts that differ from the recipe before it of the same tool."""
    out, before = {}, {}
    for run in sorted(_runs(rows_).values(), key=lambda r: (_run_start(r), r["run_id"])):
        recipe, version = run.get("recipe"), run["recipe_version"]
        if recipe is None or version in out:
            continue
        tool, old = recipe["tool"], before.get(recipe["tool"], recipe)
        changes = [
            f"{k} {'unknown' if old[k] is None else old[k]} -> {'unknown' if recipe[k] is None else recipe[k]}"
            for k in RECIPE_FIELDS
            if old[k] != recipe[k]
        ]
        partial = ", partial" if run["status"].get("recipe_version") == "partial" else ""
        out[version] = (len(out) + 1, f"({version}, {tool}{partial})", ", ".join(changes) or f"first of {tool}")
        before[tool] = recipe
    return out


def _recipe_lines(rows_: list, runs: list) -> list:
    """The section on the recipes of ``runs``, numbered over the whole project."""
    used = [run["recipe_version"] for run in runs if run.get("recipe") is not None]
    lines = [
        f"- recipe {number} {name}: runs {used.count(version)}, {changes}"
        for version, (number, name, changes) in _recipes(rows_).items()
        if version in used
    ]
    if len(used) < len(runs):
        lines.append(f"- without a recipe: runs {len(runs) - len(used)}")
    return ["", "## Recipes", "", *lines] if lines else []


NO_CLASS = "without a class"
NOT_GIVEN, NO_VERDICT = "not given", "no verdict"


def _attempt_line(exp: dict) -> str:
    """The line of an attempt in the report. A missing package, gate, panel state or verdict is said in words, a missing
    round or attempt number is left out."""
    if exp["attempt_kind"] == "void_attempt":
        return f"- {exp['stem']}: void attempt ({', '.join(exp['void_reasons'] or []) or 'no reason'})"
    names = "/".join(NOT_GIVEN if exp[k] is None else exp[k] for k in ("package", "gate"))
    numbers = "".join(f" {k} {exp[k]}" for k in ("round", "attempt") if exp[k] is not None)
    state = "state not observed" if exp["panel_state"] is None else exp["panel_state"]
    verdict = NO_VERDICT if exp["round_verdict"] is None else f"verdict {exp['round_verdict']}"
    return f"- {names}{numbers} ({exp['stem']}, panel {exp['panel_id']}, {state}): {verdict}"


def _finding_lines(latest: dict, own: list, table: list, classes) -> list:
    """The sections on the findings by area (the present table over the file of each finding) and by defect class (a
    duplicate with that of its original), the most frequent first."""
    if not own:
        return []
    by_area, by_class = {}, {}
    for fid in own:
        file = latest[fid]["file"]
        by_area.setdefault(area_of(table, [file]) if file else "no file", []).append(fid)
        by_class.setdefault(_class_of(fid, latest, classes) or NO_CLASS, []).append(fid)

    def ranked(groups):
        return sorted(groups.items(), key=lambda g: (g[0] == NO_CLASS, -len(g[1]), g[0]))

    def counted(name, found):
        confirmed = sum(latest[fid]["assessment"] == "confirmed" for fid in found)
        return f"- {name}: findings {len(found)} (confirmed {confirmed})"

    lines = ["", "## Findings by area", ""]
    for name, found in ranked(by_area):
        kinds = {kind: [f for f in found if f in of] for kind, of in by_class.items()}
        shares = ", ".join(f"{kind} {len(of)}" for kind, of in ranked(kinds) if of)
        lines.append(f"{counted(name, found)}; {shares}")
    return [*lines, "", "## Findings by defect class", "", *(counted(*group) for group in ranked(by_class))]


def report(home, project, package=None) -> str:
    """The house rounds of a project as text: per attempt the verdict, per seat role, verdict and guest (state and id),
    per finding its level, place and assessment (``assessment pending`` while there is none), its repairs or accepted
    risks, and the stem and run of its evidence; then the recipes and the findings by area and defect class. With
    ``package`` only that package, closed by its line of figures; without it the trend table follows, the same line for
    every package."""
    cfg = load_home(home)
    project = _booked_name(cfg, project)
    rows_ = _project_rows(cfg, project)
    latest = _latest(rows_)
    attempts = [r for r in rows_ if r["record_type"] == "experiment" and package in (None, r["package"])]
    if not attempts:
        raise HouseRoundError(f"project {project}: no attempt of package {package}")
    ids, recipes = {exp["experiment_id"] for exp in attempts}, _recipes(rows_)
    runs = [run for run in _runs(rows_).values() if run["experiment_id"] in ids]
    repairs = {}
    for r in rows_:
        if r["record_type"] == "repair" and r.get("finding_id"):
            repairs.setdefault(r["finding_id"], []).append(r)
    lines = [f"# House rounds of {project}" + (f", package {package}" if package is not None else ""), ""]
    for exp in attempts:
        lines.append(_attempt_line(exp))
        for run in (r for r in runs if r["experiment_id"] == exp["experiment_id"]):
            lines.append(
                f"  - seat {run['seat']} ({run['role']}): {run['verdict'] or NO_VERDICT}, guest {run['guest_state']}"
                + (f" {run['session_ref']}" if run["session_ref"] else "")
                + (f", recipe {recipes[run['recipe_version']][0]}" if run.get("recipe") is not None else "")
            )
            for fid, f in latest.items():
                if f["run_id"] != run["run_id"]:
                    continue
                state = f["assessment"] or "assessment pending"
                extra = f", duplicate of {f['duplicate_of']}" if f["duplicate_of"] else ""
                fixes = "".join(
                    f", accepted risk {r['repair_id']} by {r['patch_ref'].removeprefix(ACCEPTED)} ({r['test_evidence']})"
                    if _is_accepted(r)
                    else f", repair {r['repair_id']} ({r['test_evidence']})"
                    for r in repairs.get(fid, [])
                )
                fixes = " ".join(fixes.splitlines())  # the evidence is free text: one finding, one line
                lines.append(
                    f"    - {fid} {f['level']} {f['location'] or 'no place'}: {state}{extra}{fixes} "
                    f"[{exp['stem']}, run {f['run_id']}]"
                )
    run_ids = {run["run_id"] for run in runs}
    own = [fid for fid, f in latest.items() if f["run_id"] in run_ids]
    lines += _recipe_lines(rows_, runs)
    lines += _finding_lines(latest, own, cfg["areas"].get(project, []), cfg["classes"])
    if package is not None:
        lines += ["", _package_line(rows_, package, cfg["classes"])]
    else:
        lines += ["", f"findings {len(latest)}, cases {len(cases(rows_))}", "", "## Trend by package", ""]
        lines += [f"- {_package_line(rows_, name, cfg['classes'])}" for name in _packages(rows_)]
    return "\n".join(lines) + "\n"
