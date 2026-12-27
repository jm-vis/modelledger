"""Import of a finished panel of ModelQuorum without the house runner (``import-panel``, package N).

The import reads the lineup file (the request of ``modelquorum panel``), the folder of its ``--out`` and the run log
named by the setting ``runs_log``. From them it makes the evidence a house round needs, the copies of the results in
``panel_dir/<stem>`` and the round file in ``rounds_dir``, and hands it to ``house_round.import_round``, which books it.
``<stem>`` is ``<panel id>-r<round>``.

Input that is incomplete or contradicts itself or what is recorded is refused before evidence is published, last by
``gather`` and ``classify`` of ``house_round`` on a trial folder. The booking comes after that and can still fail or be
refused (rule R8, a lost ledger); the published evidence then stays, and the same call books it once the cause is gone.
Published evidence is never overwritten: equal files are used again, missing ones added, anything else is a conflict.
The folder of ``--panel`` is only read.
"""

import json
import os
import shutil
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from modelledger import home_setup, house_audit, house_round, mq_result
from modelledger._vendor import prozesssperre
from modelledger.house_round import LEDGER_DIR, LOCK_FILE, LOCK_WAIT_S, ROUND_SUFFIX, SETTINGS_FILE, HouseRoundError
from modelledger.matching import _shown

ROLES = ("voting", "advisory")
MAX_SEATS = 3
LIMITS = ("timeout_ms", "max_turns")
REQUEST, RESULT, TEXT = ".request.json", ".ask.json", ".ask.txt"  # the files of a seat that are read here
NOT_STARTED = {"verdict": None, "run_id": None, "model": None, "exit_code": 2, "state": "usage_error"}


class EvidenceError(HouseRoundError):
    """The files of the panel are ``incomplete`` (exit 5) or in ``conflict`` (exit 4); no evidence was published."""

    def __init__(self, state: str, text: str):
        super().__init__(text)
        self.state = state


def _incomplete(text: str) -> EvidenceError:
    return EvidenceError("incomplete", text)


def _conflict(text: str) -> EvidenceError:
    return EvidenceError("conflict", text)


def _read_object(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as exc:
        raise HouseRoundError(f"{path}: cannot read JSON ({type(exc).__name__}: {str(exc)[:80]})") from exc
    if not isinstance(data, dict):
        raise HouseRoundError(f"{path}: must be a JSON object")
    return data


# --- the lineup file ----------------------------------------------------------------------------------------------


def _seat(where: str, seat) -> dict:
    """A seat of the lineup file, checked; its limits as ``int`` (``1e3`` is 1000)."""
    if not isinstance(seat, dict):
        raise HouseRoundError(f"{where}: must be an object with id, tool and role")
    if not isinstance(seat.get("id"), str) or not house_round._NAME.fullmatch(seat["id"]):
        raise HouseRoundError(f"{where}.id: must be a plain name, got {_shown(seat.get('id'))}")
    if not isinstance(seat.get("tool"), str) or not seat["tool"].strip():
        raise HouseRoundError(f"{where}.tool: must be the name of a tool, got {_shown(seat.get('tool'))}")
    if seat.get("role") not in ROLES:
        raise HouseRoundError(f"{where}.role: must be one of {list(ROLES)}, got {_shown(seat.get('role'))}")
    limits = {key: seat[key] for key in LIMITS if key in seat}
    for key, value in limits.items():
        if type(value) not in (int, float) or value <= 0 or not value.is_integer():
            raise HouseRoundError(f"{where}.{key}: must be a positive whole number, got {_shown(value)}")
    return seat | {key: int(value) for key, value in limits.items()}


def read_lineup(path: Path) -> dict:
    """The lineup file, checked as far as the import uses it; other fields are passed on as they are."""
    data = _read_object(path)
    if data.get("type") != "review":
        raise HouseRoundError(f"{path}: type: must be 'review', got {_shown(data.get('type'))}")
    seats = data.get("seats")
    if not isinstance(seats, list) or not 1 <= len(seats) <= MAX_SEATS:
        raise HouseRoundError(f"{path}: seats: must be a list of 1 to {MAX_SEATS} seats")
    seats = [_seat(f"{path}: seats[{n}]", seat) for n, seat in enumerate(seats)]
    if len({seat["id"] for seat in seats}) != len(seats):
        raise HouseRoundError(f"{path}: seats: an id is given more than once")
    if not any(seat["role"] == "voting" for seat in seats):
        raise HouseRoundError(f"{path}: seats: at least one role must be 'voting'")
    return data | {"seats": seats}


# --- the folder of the panel --------------------------------------------------------------------------------------


def _check_requests(panel: Path, lineup: dict, lineup_path: Path) -> None:
    """The folder and the lineup file belong together: no file of a seat the lineup does not name, and every request
    file asks what the lineup asks."""
    seats = {seat["id"]: seat for seat in lineup["seats"]}
    for file in sorted(panel.iterdir()):
        ending = next((e for e in (REQUEST, RESULT, TEXT) if file.name.endswith(e)), None)
        if ending and file.name.removesuffix(ending) not in seats:
            raise _conflict(f"{file}: a seat that the lineup file {lineup_path} does not name")
    for seat_id, seat in seats.items():
        file = panel / f"{seat_id}{REQUEST}"
        if not file.exists():
            continue
        try:
            sent = _read_object(file)
        except HouseRoundError as exc:
            raise _incomplete(str(exc)) from exc
        for key in ("type", "question", "paths", "tool"):
            if sent.get(key) != (seat if key == "tool" else lineup).get(key):
                raise _conflict(f"{file}: {key}: differs from the lineup file {lineup_path}")


def _refusal(panel: Path, seat_id: str) -> str:
    """The line with which ``ask`` refused a seat that has no result: its text file holds exactly the usage line and
    this one. Any other seat without a result may have run, its evidence is incomplete."""
    file = panel / f"{seat_id}{TEXT}"
    try:
        lines = file.read_text(encoding="utf-8").removesuffix("\n").split("\n")
    except (OSError, ValueError):
        lines = []
    if len(lines) != 2 or not lines[0].startswith("usage: ") or not lines[1].startswith("usage error: "):
        raise _incomplete(
            f"{panel / (seat_id + RESULT)}: missing, and {file.name} does not say that the seat was refused"
        )
    return lines[1]


def _check_requested(file: Path, seat: dict, ask: dict, lineup_path: Path) -> None:
    """Thinking level and model of a result are those the lineup file asks for. The model of a seat through a route
    comes from the route. ``not_supported``: ModelQuorum had no such option for the tool."""
    for key in ("thinking",) if "route" in seat or "fallback" in seat else ("thinking", "model"):
        field = f"{key}_requested"
        state = ask["value_states"][field]
        if ask[field] != seat[key] if key in seat else state not in ("not_requested", "not_supported"):
            there = _shown(ask[field]) if state == "observed" else state
            asked = _shown(seat[key]) if key in seat else "nothing"
            raise _conflict(f"{file}: run.{field}: is {there}, the lineup file {lineup_path} asks for {asked}")


def _read_results(panel: Path, seats: list, lineup_path: Path) -> dict:
    """Seat id -> ``{"raw", "ask"}`` for every seat that started. The others must have been refused by ``ask``."""
    results, refused = {}, []
    for seat in seats:
        file = panel / f"{seat['id']}{RESULT}"
        if not file.exists():
            refused.append(f"{seat['id']}: {_refusal(panel, seat['id'])}")
            continue
        try:
            _read_object(file)  # names a broken file in the words of this command
            raw = file.read_bytes()
            ask = mq_result.read_ask_result(raw.decode("utf-8"))
        except (OSError, ValueError) as exc:
            raise _incomplete(str(exc) if str(file) in str(exc) else f"{file}: {exc}") from exc
        if not isinstance(ask["run_id"], str) or not ask["run_id"]:
            raise _incomplete(f"{file}: run.id: must be a text, got {_shown(ask['run_id'])}")
        _check_requested(file, seat, ask, lineup_path)
        results[seat["id"]] = {"raw": raw, "ask": ask}
    if not results:
        raise _incomplete(
            f"{panel}: no review took place, every seat was refused ({'; '.join(refused)}); correct the cause and run "
            "the panel again with a new --out"
        )
    return results


# --- the run log --------------------------------------------------------------------------------------------------


def _log_of(cfg: dict, seat_id: str, run_id: str, line) -> dict:
    """The log line of a started seat; it must be the line of a panel and of this seat."""
    where = f"{cfg['runs_log']}: run {run_id} of seat {seat_id}"
    if line is None:
        raise _incomplete(f"{where}: no line; {_log_advice(cfg)}")
    try:
        log = mq_result.read_log_line(line)
    except ValueError as exc:
        raise _incomplete(f"{where}: {exc}") from exc
    panel = log["panel"] if isinstance(log["panel"], dict) else {}
    if not isinstance(panel.get("id"), str) or not house_round._NAME.fullmatch(panel["id"]):
        raise _incomplete(f"{where}: panel.id: the line names no panel, got {_shown(panel.get('id'))}")
    if type(panel.get("round")) is not int or panel["round"] < 1:
        raise _incomplete(f"{where}: panel.round: must be a round number, got {_shown(panel.get('round'))}")
    if panel.get("seat") != seat_id:
        raise _conflict(f"{where}: panel.seat: the line is that of seat {_shown(panel.get('seat'))}")
    return log


def _log_advice(cfg: dict) -> str:
    settings = cfg["home"] / SETTINGS_FILE
    return f"--log of modelquorum panel must point to {cfg['runs_log']}, the setting runs_log in {settings}"


def _check_route(where: str, seat: dict, route, lineup_path: Path) -> None:
    """The run took the route the lineup file asks for. Of a fallback list only the name is known here, so any route
    fits it; a seat without either ran through none."""
    fits = route == seat["route"] if "route" in seat else (route is not None) == ("fallback" in seat)
    if not fits:
        asked = next((f"{key} {_shown(seat[key])}" for key in ("route", "fallback") if key in seat), "none")
        raise _conflict(f"{where}: route: is {_shown(route)}, the lineup file {lineup_path} asks for {asked}")


def _read_logs(cfg: dict, seats: list, results: dict, lineup_path: Path) -> dict:
    """Seat id -> its log line. All lines name one panel and one round, and a seat without a result has none."""
    run_ids = {seat_id: result["ask"]["run_id"] for seat_id, result in results.items()}
    try:
        lines = house_round._log_lines(cfg["runs_log"], set(run_ids.values()))
        every = house_audit.read_log(cfg["runs_log"])
    except HouseRoundError as exc:
        raise _conflict(f"{cfg['runs_log']}: {exc}") from exc
    except OSError as exc:
        raise _incomplete(f"{cfg['runs_log']}: cannot read the run log ({exc.strerror}); {_log_advice(cfg)}") from exc
    logs = {seat_id: _log_of(cfg, seat_id, run_id, lines.get(run_id)) for seat_id, run_id in run_ids.items()}
    for seat in seats:
        if seat["id"] in logs:
            where = f"{cfg['runs_log']}: run {run_ids[seat['id']]} of seat {seat['id']}"
            _check_route(where, seat, logs[seat["id"]]["route"], lineup_path)
    for key in ("id", "round"):
        named = sorted({log["panel"][key] for log in logs.values()})
        if len(named) > 1:
            raise _conflict(f"{cfg['runs_log']}: panel.{key}: the seats name different ones: {named}")
    panel_id = next(iter(logs.values()))["panel"]["id"]
    ran = {p.get("seat") for e in every.values() if isinstance(p := e.get("panel"), dict) and p.get("id") == panel_id}
    for seat in seats:
        if seat["id"] not in results and seat["id"] in ran:
            raise _incomplete(
                f"{cfg['runs_log']}: seat {seat['id']} has a line of this panel, but its result is missing"
            )
    return logs


# --- the evidence of the round ------------------------------------------------------------------------------------


def _round_bytes(stem: str, names: dict, seats: list, results: dict, logs: dict) -> bytes:
    """The round file: no time in it, so the same panel always gives the same bytes. What the folder does not say (state
    and exit code of the whole panel, versions of the procedure) is left out."""
    reviewers = []
    for seat in seats:
        ask = results[seat["id"]]["ask"] if seat["id"] in results else None
        own = NOT_STARTED if ask is None else {k: ask[k] for k in ("verdict", "run_id", "exit_code", "state")}
        model = None if ask is None else ask["model_requested"]
        reviewers.append({k: seat[k] for k in ("id", "tool", "role")} | own | {"model": model})
    data = {"stem": stem, **names, "panel_id": next(iter(logs.values()))["panel"]["id"]}
    origins = [log["origin"] for log in logs.values()]
    if origins[0] is not None and all(origin == origins[0] for origin in origins):
        data["origin"] = origins[0]
    limits = {seat["id"]: {key: seat[key] for key in LIMITS if key in seat} for seat in seats}
    data |= {"reviewers": reviewers, "procedure": {"seats": {seat: own for seat, own in limits.items() if own}}}
    return (json.dumps(data, indent=2) + "\n").encode("ascii")


def _flat(value, where: str = "") -> dict:
    """Dotted place -> value of every single value; an entry of a list is named by its ``id``."""
    if isinstance(value, dict):
        entries = value.items()
    elif isinstance(value, list):
        entries = [(e.get("id", n) if isinstance(e, dict) else n, e) for n, e in enumerate(value)]
    else:
        return {where: value}
    return {k: v for key, e in entries for k, v in _flat(e, f"{where}.{key}" if where else str(key)).items()}


def _difference(there: bytes, now: bytes) -> str:
    try:
        old = _flat(json.loads(there))
    except (ValueError, RecursionError):
        return "other content"
    new = _flat(json.loads(now))
    keys = [key for key in dict.fromkeys([*new, *old]) if old.get(key) != new.get(key)]
    return "; ".join(f"{k}: recorded {_shown(old.get(k))}, now {_shown(new.get(k))}" for k in keys) or "other content"


def _check_published(target: Path, round_file: Path, results: dict, round_raw: bytes) -> None:
    """Evidence that is already there is no link and has the same bytes."""
    for path in (target, round_file):
        if path.is_symlink() or path.is_junction():
            raise HouseRoundError(
                f"{path}: is a link; evidence is written into the folder itself only, remove the link"
            )
    for seat_id, result in results.items():
        file = target / f"{seat_id}{RESULT}"
        if file.exists() and file.read_bytes() != result["raw"]:
            raise _conflict(f"{file}: this panel is recorded with another result of seat {seat_id}")
    if round_file.exists() and (there := round_file.read_bytes()) != round_raw:
        raise _conflict(f"{round_file}: this panel is recorded otherwise: {_difference(there, round_raw)}")


def _write(path: Path, raw: bytes) -> None:
    with open(path, "xb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())


def _judge(cfg: dict, trial: Path, stem: str) -> None:
    """The decision of the booking, taken on the trial folder against every ledger of the home."""
    attempt = house_round.gather(cfg | {"panel_dir": trial}, trial / f"{stem}{ROUND_SUFFIX}")
    decision = house_round.classify(attempt, house_round._directory(cfg))
    if decision["state"] in ("conflict", "incomplete"):
        raise EvidenceError(decision["state"], f"{stem}: project {attempt.get('project')}: {decision['reason']}")


def _add_results(source: Path, target: Path) -> None:
    """Write step 1: the whole folder in one step, or the files that a folder already there lacks."""
    if not target.exists():
        os.replace(source, target)
        return
    for file in source.iterdir():
        if not (target / file.name).exists():
            os.replace(file, target / file.name)


def _add_round(path: Path, raw: bytes) -> None:
    """Write step 2: the round file in one step."""
    if path.exists():  # compared before
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.tmp")
    temp.unlink(missing_ok=True)  # of a stopped call; only the holder of the key lock is here
    try:
        _write(temp, raw)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def _step(number: int, what: str):
    try:
        yield
    except (OSError, RuntimeError) as exc:
        text = f"write step {number} of 3 ({what}) failed: {exc}; the same call again does the rest"
        raise HouseRoundError(text) from exc


def _publish(cfg: dict, stem: str, results: dict, round_raw: bytes) -> Path:
    """Judge the evidence in a trial folder and move it to its place, under the key lock of the home; returns the round
    file."""
    target, round_file = cfg["panel_dir"] / stem, cfg["rounds_dir"] / f"{stem}{ROUND_SUFFIX}"
    with prozesssperre.zielsperre(cfg["home"] / LOCK_FILE, LOCK_WAIT_S):
        _check_published(target, round_file, results, round_raw)
        trial = cfg["panel_dir"] / f".import-{uuid4().hex}"
        try:
            with _step(1, f"trial folder {trial}"):
                (trial / stem).mkdir(parents=True)
                for seat_id, result in results.items():
                    _write(trial / stem / f"{seat_id}{RESULT}", result["raw"])
                _write(trial / f"{stem}{ROUND_SUFFIX}", round_raw)
            _judge(cfg, trial, stem)
            with _step(1, f"results into {target}"):
                _add_results(trial / stem, target)
            with _step(2, f"round file {round_file}"):
                _add_round(round_file, round_raw)
        finally:
            shutil.rmtree(trial, ignore_errors=True)
    return round_file


# --- the command --------------------------------------------------------------------------------------------------


def _check_names(names: dict) -> None:
    for key, name in names.items():
        if name is None and key != "project":
            continue
        if not isinstance(name, str) or not house_round._NAME.fullmatch(name):
            raise HouseRoundError(
                f"--{key}: {_shown(name)} is no plain name (ASCII letters, digits, . _ -, the first an ASCII letter or "
                "digit)"
            )


def _check_targets(cfg: dict, panel: Path) -> None:
    """The folder of ``--panel`` is only read: no place the import writes to lies in it."""
    if not panel.is_dir():
        raise HouseRoundError(f"--panel: {panel}: no such folder")
    targets = [cfg["panel_dir"], cfg["rounds_dir"], cfg["home"], cfg["home"] / LEDGER_DIR]
    if cfg["mirror_dir"] is not None:
        targets.append(cfg["mirror_dir"])
        targets.append(cfg["mirror_dir"] / LEDGER_DIR)
    for target in targets:
        if target.resolve().is_relative_to(panel.resolve()):
            raise HouseRoundError(
                f"--panel: {panel}: the import would write into this folder ({target}); run the panel with an --out "
                f"outside the folders of the ledger ({cfg['home']})"
            )


def import_panel(home, lineup, panel, project, package=None, gate=None, runner=None) -> dict:
    """Import one finished panel (``import-panel``); returns what ``house_round.import_round`` returns. Files that are
    incomplete or contradict each other or what is recorded are an ``EvidenceError``, before evidence is published.
    Every other refusal is a ``HouseRoundError``; one of the booking (step 3) leaves the published evidence in place."""
    names = {"project": project, "package": package, "gate": gate}
    _check_names(names)
    cfg, lineup, panel = home_setup.load_ready(home), Path(lineup), Path(panel)
    _check_targets(cfg, panel)
    request = read_lineup(lineup)
    seats = request["seats"]
    _check_requests(panel, request, lineup)
    results = _read_results(panel, seats, lineup)
    logs = _read_logs(cfg, seats, results, lineup)
    first = next(iter(logs.values()))["panel"]
    stem = f"{first['id']}-r{first['round']}"
    round_file = _publish(cfg, stem, results, _round_bytes(stem, names, seats, results, logs))
    with _step(3, f"booking into project {project}"):
        return house_round.import_round(home, round_file, runner)
