"""Settings of modelledger: documented defaults, ``review-metrics.json`` and the sealed store name."""

import copy
import hashlib
import json
import os
from pathlib import Path

from modelledger import session_link
from modelledger.contracts import ARMS, COUNTING_MODE

# Paths are relative to the project root. reference_store is a NAME, never a path: the machine-local
# mapping (resolve_reference_dir) tells where the sealed reference solutions live.
DEFAULTS = {
    "case_dir": "review-metrics/cases",
    "ledger_path": "review-metrics/metrics-ledger.jsonl",
    "out_dir": "review-metrics/runs",
    "reference_store": "review-metrics-references",
    "reviewer": {"kind": "replay", "replay_dir": "review-metrics/replay"},
    "arms": [
        name for name, arm in ARMS.items() if "course" in arm["comparison_kinds"] and not arm["includes_requirements"]
    ],  # = default_arms()
    "counting_modes": ["course", "contract"],
    "session_link": {},
    # Operation (P3c): names written to the case and evidence rows of a real review, and the area map.
    # project: project name (None: the folder name of the project); repo: repository name (None: not named);
    # areas: [[path prefix, area], ...] over the files a change touches; the first entry that matches wins,
    # no match is "unassigned".
    "project": None,
    "repo": None,
    "areas": [],
}
PATH_KEYS = ("case_dir", "ledger_path", "out_dir")

EFFORTS = ("low", "medium", "high", "xhigh", "max")
# The direct command line reviewers, removed in package D. An old project setting or plan may still name them: the
# settings load (report, recheck, score), every start (run, run --retry-failed, probe) is refused.
REMOVED_KINDS = ("claude_cli", "codex_cli")

# modelquorum (package M2): ``command`` is the start of the argument list (program and fixed arguments before ``ask``);
# ``tool`` names the guest tool of ModelQuorum, ``max_turns`` is passed for ``vibe`` and ``claude`` (package M2c); for
# ``claude`` the reviewer setting must carry a ``model`` key (the project default is for ``codex`` and ``vibe``).
MODELQUORUM_TOOLS = ("codex", "vibe", "claude")
MODELQUORUM_DEFAULT_COMMAND = ["modelquorum"]
# the only place of the program that names the default model; ``reviewer.model`` of a project overrides it
MODELQUORUM_DEFAULTS = {"tool": "codex", "model": "gpt-6.3-astra", "effort": "high", "timeout_s": 600, "max_turns": 20}
# package M2d: the material always goes into the question; the recipe of a modelquorum reviewer carries this way, so
# it differs from the recipe of a plan written before M2d (material in ``root/input.md``, no transport part)
MATERIAL_TRANSPORT = "question"


class ReviewerRemoved(ValueError):
    """A start with a reviewer kind that was removed in package D (the command line ends with exit code 2)."""


def refuse_removed(reviewer) -> None:
    """``ReviewerRemoved`` if a reviewer setting or the reviewer of a plan names a removed kind."""
    kind = reviewer.get("kind") if isinstance(reviewer, dict) else None
    if kind in REMOVED_KINDS:
        raise ReviewerRemoved(f"reviewer.kind {kind}: this reviewer kind was removed, use modelquorum")


def _text(key, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key}: must be a non-empty string, got {value!r}")


def _names(key, value, allowed):
    if not isinstance(value, list) or not value:
        raise ValueError(f"{key}: must be a non-empty list, got {value!r}")
    for item in value:
        if item not in allowed:
            raise ValueError(f"{key}: unknown value {item!r} (allowed: {list(allowed)})")
    if len(set(value)) != len(value):
        raise ValueError(f"{key}: duplicate entries in {value!r}")


def _areas(areas) -> list:
    """``[[path prefix, area], ...]`` as a list of pairs of non-empty strings; returns a copy."""
    if not isinstance(areas, list) or not all(
        isinstance(a, list) and len(a) == 2 and all(isinstance(x, str) and x.strip() for x in a) for a in areas
    ):
        raise ValueError(f"areas: must be a list of [path prefix, area] pairs of non-empty strings, got {areas!r}")
    return [list(a) for a in areas]


def area_of(areas: list, paths) -> str:
    """The area of a change: the first entry of ``areas`` whose folder prefix matches a touched path, else
    ``unassigned``."""
    for prefix, area in areas:
        folder = prefix.rstrip("/")
        if any(p == folder or p.startswith(folder + "/") for p in paths):
            return area
    return "unassigned"


def areas_of(areas: list, paths) -> dict:
    """Path -> its area, each path on its own: one entry must not answer for all of them."""
    return {path: area_of(areas, [path]) for path in paths}


def course_arms() -> list:
    """The arms of the course comparison (``comparison_kinds`` contains ``course``): the arms ``arms`` may name."""
    return [name for name, arm in ARMS.items() if "course" in arm["comparison_kinds"]]


def default_arms() -> list:
    """The default of ``arms``: the course arms that do not carry the requirements (those run only when named)."""
    return [name for name in course_arms() if not ARMS[name]["includes_requirements"]]


def _common(result: dict) -> None:
    """Model, effort and time limit, checked alike for every reviewer that calls a command line."""
    _text("reviewer.model", result["model"])
    if result["effort"] not in EFFORTS:
        raise ValueError(f"reviewer.effort: unknown value {result['effort']!r} (allowed: {list(EFFORTS)})")
    timeout = result["timeout_s"]
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not timeout > 0:
        raise ValueError(f"reviewer.timeout_s: must be a number > 0, got {timeout!r}")


def _command(result: dict) -> list:
    command = result["command"]
    if not isinstance(command, list) or not command or not all(isinstance(i, str) for i in command):
        raise ValueError(f"reviewer.command: must be a non-empty list of strings, got {command!r}")
    return command


def _normalize_modelquorum(reviewer: dict) -> dict:
    result = {"kind": "modelquorum", "command": list(MODELQUORUM_DEFAULT_COMMAND), **MODELQUORUM_DEFAULTS}
    result.update(copy.deepcopy(reviewer))
    _command(result)
    _common(result)
    allowed = {"kind", "command", *MODELQUORUM_DEFAULTS}
    for key in reviewer:
        if key not in allowed:
            raise ValueError(f"reviewer.{key}: unknown setting for modelquorum (allowed: {sorted(allowed)})")
    if result["tool"] not in MODELQUORUM_TOOLS:
        raise ValueError(f"reviewer.tool: unknown value {result['tool']!r} (allowed: {list(MODELQUORUM_TOOLS)})")
    if result["tool"] == "claude" and "model" not in reviewer:
        raise ValueError("reviewer.model: required for tool claude")
    if result["tool"] == "codex" and result["effort"] not in ("medium", "high"):
        raise ValueError(f"reviewer.effort: for tool codex only medium or high, got {result['effort']!r}")
    turns = result["max_turns"]
    if isinstance(turns, bool) or not isinstance(turns, int) or turns <= 0:
        raise ValueError(f"reviewer.max_turns: must be an integer > 0, got {turns!r}")
    return result


def normalize_reviewer(reviewer) -> dict:
    """Validate a reviewer setting by its ``kind`` and fill the defaults; returns a copy.

    A setting of a removed kind (``REMOVED_KINDS``) is returned as it is, unchecked: nothing can start with it, but the
    experiments of its project stay readable.
    """
    if not isinstance(reviewer, dict):
        raise ValueError("reviewer: must be an object with kind")
    kind = reviewer.get("kind")
    if kind == "replay":
        if set(reviewer) != {"kind", "replay_dir"}:
            raise ValueError("reviewer: must be an object with kind and replay_dir")
        _text("reviewer.replay_dir", reviewer["replay_dir"])
        return dict(reviewer)
    if kind == "modelquorum":
        return _normalize_modelquorum(reviewer)
    if kind in REMOVED_KINDS:
        return copy.deepcopy(reviewer)
    raise ValueError(f"reviewer.kind: unknown value {kind!r} (allowed: replay, modelquorum)")


def _digest(reviewer_settings: dict, cli_version, **extra) -> str:
    body = {
        "command": reviewer_settings["command"],
        "model": reviewer_settings["model"],
        "effort": reviewer_settings["effort"],
        "cli_version": cli_version,
        "tool": reviewer_settings["tool"],
        "max_turns": reviewer_settings["max_turns"],
    }
    raw = json.dumps(body | extra, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def isolation_hash(reviewer_settings: dict, cli_version) -> str:
    """SHA-256 over the unresolved command, model, effort, the version of the guest tool the product reports, tool and
    ``max_turns``; not the instructions."""
    return _digest(reviewer_settings, cli_version)


def recipe_version(reviewer_settings: dict, cli_version, instructions: str) -> str:
    """First eight hex characters of the SHA-256 over the isolation fields plus the instructions and the material
    transport ``question`` (package M2d). The reported ModelQuorum build does not go into it."""
    return _digest(reviewer_settings, cli_version, instructions=instructions, material_transport=MATERIAL_TRANSPORT)[:8]


def load_settings(project_root) -> dict:
    """Defaults plus ``<project_root>/review-metrics.json``; relative paths resolve to ``Path``."""
    root = Path(project_root)
    path = root / "review-metrics.json"
    given = {}
    if path.is_file():
        try:
            given = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ValueError(f"{path}: cannot read JSON ({exc})") from exc
        if not isinstance(given, dict):
            raise ValueError(f"{path}: must be a JSON object")
    for key in given:
        if key not in DEFAULTS:
            raise ValueError(f"{key}: unknown setting (allowed: {list(DEFAULTS)})")
    result = copy.deepcopy(DEFAULTS) | {"arms": default_arms()} | copy.deepcopy(given)
    for key in PATH_KEYS + ("reference_store",):
        _text(key, result[key])
    if any(sep in result["reference_store"] for sep in "/\\:"):
        raise ValueError("reference_store: must be a name, not a path")
    result["session_link"] = session_link.normalize(result["session_link"])
    for key in ("project", "repo"):
        if result[key] is not None:
            _text(key, result[key])
    result["areas"] = _areas(result["areas"])
    reviewer = result["reviewer"] = normalize_reviewer(result["reviewer"])
    _names("arms", result["arms"], tuple(course_arms()))
    _names("counting_modes", result["counting_modes"], COUNTING_MODE)
    if set(result["counting_modes"]) != set(COUNTING_MODE):
        raise ValueError("counting_modes: must contain course and contract (13.4)")
    for key in PATH_KEYS:
        result[key] = root / result[key]
    if reviewer["kind"] == "replay":
        reviewer["replay_dir"] = root / reviewer["replay_dir"]
    result["project_root"] = root
    return result


def resolve_reference_dir(settings: dict, stores_path: Path | None = None) -> Path:
    """Resolve the store name to a folder via the machine-local mapping (JSON: name -> path)."""
    if stores_path is None:
        given = os.environ.get("REVIEW_METRICS_STORES")
        base = os.environ.get("LOCALAPPDATA")
        if given:
            stores_path = Path(given)
        elif base:
            stores_path = Path(base) / "modelledger" / "review-metrics" / "stores.json"
        else:
            raise FileNotFoundError("store mapping not found: neither REVIEW_METRICS_STORES nor LOCALAPPDATA is set")
    name = settings["reference_store"]
    if not Path(stores_path).is_file():
        raise FileNotFoundError(f"store {name!r}: mapping file not found: {stores_path}")
    mapping = json.loads(Path(stores_path).read_text(encoding="utf-8"))
    if not isinstance(mapping, dict) or name not in mapping:
        raise FileNotFoundError(f"store {name!r}: not listed in {stores_path}")
    return Path(mapping[name])
