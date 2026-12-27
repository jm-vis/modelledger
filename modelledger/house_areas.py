"""The area of a changed file before a round: ``house-assign-areas`` and the option ``--path`` of ``house-check``.

A path without an area makes the whole round ``unassigned`` (rule R7), which shows only after the reviewers were paid.
``check`` refuses such a round before it starts, ``assign`` adds entries to the setting ``areas``.
"""

import re
import unicodedata

from modelledger import house_mirror, house_round
from modelledger._vendor import prozesssperre
from modelledger.contracts import MULTIPLE, UNASSIGNED
from modelledger.house_round import LOCK_FILE, SETTINGS_FILE, HouseInputError
from modelledger.settings import area_of, areas_of

RESERVED = (UNASSIGNED, MULTIPLE)  # areas that ModelLedger gives a round itself
_AREA = re.compile(r"[A-Za-z0-9 ._/&-]+")
_BY_HAND = f"an entry of the setting areas names it {UNASSIGNED!r}; change the name in that entry by hand"
_AREA_FORM = "must have only ASCII letters, digits, spaces and - _ . / &, and no space at either end"
# The form of a path is that of the changes of the house runner: another one never matches a change.
_HIDDEN = ("Cc", "Cf", "Cs", "Zl", "Zp")
_IGNORABLE = re.compile(  # what Unicode calls default ignorable, outside of the categories above
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufff8\U000e0000-\U000e0fff]"
)
_NOT_IN_A_NAME = re.compile(r'[<>:"|?*]')
_QUOTE = re.compile("['\u2018-\u201b]")  # PowerShell reads each of them as a single quotation mark


def path_refusal(path: str):
    """Why ``path`` cannot be the path of a change, ``None`` when it can: relative to the repo, with ``/``."""
    parts = path.split("/")
    if not path.strip():
        return "must not be empty"
    if _IGNORABLE.search(path) or any(unicodedata.category(c) in _HIDDEN for c in path):
        return "contains control or invisible characters"
    if "\\" in path:
        return "must use / as the separator"
    if path.startswith("/") or re.match("[A-Za-z]:", path):
        return "must be relative"
    if "" in parts:
        return "must not contain an empty segment"
    if "." in parts or ".." in parts:
        return "must not contain . or .."
    if _NOT_IN_A_NAME.search(path):
        return "contains a character not allowed in a file name"
    if any(part.endswith((".", " ")) for part in parts):
        return "has a segment that must not end with a dot or a space"
    if any(part.upper().lower() == ".git" for part in parts):
        return "must not name .git"
    return None


def _refuse_paths(paths: list, form=lambda path: path) -> None:
    """A ``HouseInputError`` that names every path whose ``form`` is wrong."""
    wrong = [f"path {path!r} {reason}" for path in dict.fromkeys(paths) if (reason := path_refusal(form(path)))]
    if wrong:
        raise HouseInputError("\n".join(wrong))


def _without(table: list, paths: list) -> dict:
    """Each path without an area -> whether an entry of the settings gives it the name ``unassigned`` itself. A new
    entry behind that one would have no effect."""
    without = [path for path, area in areas_of(table, paths).items() if area == UNASSIGNED]
    starts = [[start, "covered"] for start, _ in table]
    return {path: area != UNASSIGNED for path, area in areas_of(starts, without).items()}


# --- check before a round -----------------------------------------------------------------------------------------


def _option(name: str, value) -> str:
    """``--name=value`` for PowerShell: one argument, whatever stands in the value."""
    return "'" + _QUOTE.sub(lambda mark: mark[0] * 2, f"--{name}={value}") + "'"


def check(home, project: str, paths: list) -> None:
    """Whether every path of a round has an area (``house-check --path``): a ``HouseInputError`` names each one of wrong
    form, else each one without an area and what gives it one. Reads only and takes no lock."""
    cfg = house_round.load_known(home, project)
    _refuse_paths(paths)
    table = cfg["areas"].get(project, [])
    without = _without(table, paths)
    if not without:
        return
    count = f"{len(without)} paths have" if len(without) > 1 else "1 path has"
    used = ", ".join(dict.fromkeys(area for _, area in table)) or "none"
    lines = [f"{count} no area in project {project} (areas in use: {used})"]
    place = f"{_option('project', project)} {_option('home', cfg['home'].resolve())}"
    for path, by_hand in without.items():
        call = f"house-assign-areas {place} {_option('area', '<area>')} {_option('path', path)} --apply"
        lines += [f"no area: {path}", _BY_HAND if by_hand else f"python -m modelledger {call}"]
    raise HouseInputError("\n".join(lines))


# --- assignment ---------------------------------------------------------------------------------------------------


def _folder(path: str) -> str:
    """The path as it is stored: a folder may be given with a ``/`` at the end."""
    return path.removesuffix("/")


def _extension(table: list, area: str, paths: list, word: str) -> tuple:
    """``(new entries, lines to print)``: one path after the other, an entry of this call counts for the next path."""
    if covered := [path for path, by_hand in _without(table, paths).items() if by_hand]:
        raise HouseInputError("\n".join(f"path {path!r}: {_BY_HAND}" for path in covered))
    new, lines = [], []
    for path in paths:
        have = area_of(table + new, [path])
        if have == UNASSIGNED:
            new.append([path, area])
            lines.append(f"{word}: {path} -> {area}")
        else:
            lines.append(f"has an area: {path} -> {have}")
    return new, lines


def assign(home, project: str, area: str, paths: list, apply: bool = False) -> list:
    """Give every path without an area the area ``area`` (``house-assign-areas``); returns the lines to print. An area
    that is there stays, new entries stand at the end of the setting ``areas``. Without ``apply`` nothing is written.

    With it the settings are read, extended and replaced under the key lock of the home, which every booking takes;
    under the same lock the copy in ``mirror_dir`` is brought up to date. A copy that fails leaves the entry valid."""
    cfg = house_round.load_known(home, project)
    if area in RESERVED:
        raise HouseInputError(f"area {area!r} is reserved: ModelLedger gives it itself")
    if not _AREA.fullmatch(area) or area.strip(" ") != area:
        raise HouseInputError(f"area {area!r} {_AREA_FORM}")
    _refuse_paths(paths, _folder)
    paths = [_folder(path) for path in paths]
    if not apply:
        new, lines = _extension(cfg["areas"].get(project, []), area, paths, "would add")
        return [*lines, f"project {project}: {_entries(new)} to add, nothing written (add them with --apply)"]
    with prozesssperre.zielsperre(cfg["home"] / LOCK_FILE, house_round.LOCK_WAIT_S):
        cfg = house_round.load_known(home, project)  # as the settings are now
        new, lines = _extension(cfg["areas"].get(project, []), area, paths, "added")
        file = cfg["home"] / SETTINGS_FILE
        if new:
            cfg["given"].setdefault("areas", {}).setdefault(project, []).extend(new)
            house_round.write_settings(file, cfg["given"])
        copied = [] if cfg["mirror_dir"] is None else house_mirror.update(cfg["home"], cfg["mirror_dir"], [file])
    return [*lines, f"project {project}: {_entries(new)} added", *copied]


def _entries(new: list) -> str:
    return "1 entry" if len(new) == 1 else f"{len(new)} entries"
