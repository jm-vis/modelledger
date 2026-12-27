"""Setting up a house home for a new user (``init``, package N).

``init`` creates the folder (``house_round.home_of``), ``panel/`` and ``rounds/`` in it and, last, the settings file, so
a call that was stopped before is completed by the next one. Settings that are there are never changed.
"""

import json
from pathlib import Path

from modelledger import house_round
from modelledger.house_round import SETTINGS_FILE, HouseRoundError


def load_ready(home) -> dict:
    """The settings of a house home that also names ``rounds_dir``, the folder the round files are written into."""
    cfg = house_round.load_home(home)
    if cfg["rounds_dir"] is None:
        entry = json.dumps(str(cfg["home"].resolve() / "rounds"), ensure_ascii=False)
        raise HouseRoundError(
            f'{cfg["home"] / SETTINGS_FILE}: rounds_dir: not set; add the entry "rounds_dir": {entry}'
        )
    return cfg


def _create(home: Path) -> None:
    if home.exists() and not home.is_dir():
        raise HouseRoundError(f"{home}: is a file; the house home must be a folder")
    for folder in (home, home / "panel", home / "rounds"):
        folder.mkdir(parents=True, exist_ok=True)
    settings = {
        "panel_dir": str(home / "panel"),
        "runs_log": str(home / "runs.jsonl"),
        "rounds_dir": str(home / "rounds"),
        "defect_classes": None,
        "mirror_dir": None,
        "session_link": False,
    }
    house_round.write_settings(home / SETTINGS_FILE, settings)


def setup(home) -> list:
    """Set up the house home, or say that it is; returns the lines to print. ``home`` is the option ``--home``: when it
    was given, the command of ModelLedger in the lines names it too."""
    option, home = house_round.home_option(home), house_round.home_of(home).resolve()
    there = (home / SETTINGS_FILE).exists()
    if not there:
        _create(home)
    cfg = load_ready(home)
    log = cfg["runs_log"]
    return [
        f"{'already set up' if there else 'set up'}: {home}",
        f"run log, the path for --log of modelquorum panel: {log}",
        "This folder must lie outside the project folder: ModelQuorum refuses a --log below --root (exit 2).",
        "Next, in the project folder: first write the lineup file (the request, here ../lineup.json), then",
        f'modelquorum panel --request ../lineup.json --root . --out ../review-1 --log "{log}" --round 1',
        "python -m modelledger import-panel --lineup ../lineup.json --panel ../review-1 --project my-app" + option,
    ]
