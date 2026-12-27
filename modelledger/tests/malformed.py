"""Single mutations of a valid input, for the tests of the error channel (P3f F1 fix rounds 1 and 2).

``mutations(valid)`` yields ``(label, mutated value)`` for every node of a JSON-like value: the value is replaced in
turn by the ten plain values of ``REPLACEMENTS`` (None, True, 0, 1.5, an empty and a non-empty string, an empty and a
non-empty list, an empty and a non-empty object) and by the hostile values of ``HOSTILE`` (fix round 2: a negative
number, an int of 401 digits that no float can hold, an int beyond the digit limit of the text conversion, infinity,
minus infinity, NaN, a text with a lone surrogate, a text of 100 000 characters, a list nested 100 000 deep; fix round
3: the float ``1e308`` and the int ``10**308``, which pass a single check but not a sum of two); every key of an object
is removed once and every item of a list is removed once. ``saturations`` sets all number nodes at once (fix round 3).

``mutations(valid, as_text=True)`` yields ``(label, JSON text)`` instead, for the blocks that read a file: every value
is written as it can stand in a file (the large ints as digits, the surrogate as ``\\ud800``, ``Infinity``,
``-Infinity`` and ``NaN`` as the tokens Python's JSON reader takes, the deep list as brackets). Every hostile value can
be written that way; none is left out.

The helper never fails on a hostile value itself: a hostile value is built fresh for every mutation (never deep-copied,
never converted to text), it is labeled with a fixed name, and the text form is made by putting the raw text of the
value in place of a placeholder string. ``failures(valid, run, allowed)`` feeds every mutation to ``run`` and returns
what escaped: an exception that is not one of ``allowed`` (the promised channel), with the label of the mutation. A call
that ends without an exception is accepted here (a mutation can be a valid input; the root form of every block is
checked explicitly by its own test).

Fix round 4 (the series is the executable definition of the promise, CONTRACTS “Scope of the promise”): ``finite_text``
also finds a decimal number written out that no finite float can hold; ``outputs``, ``restore`` and ``changed`` take,
restore and compare the output place of a block that writes (path and hash per file), so a refusal can be shown to
leave it byte for byte as it was; ``names_a_file`` checks that a refusal names a file of the attempt.

Fix round 5: the promise is data, ``PROMISE`` (one row per way of the series; CONTRACTS “Scope of the promise” shows the
same table, ``table_rows``, and a test compares them), and every series runs through ``series``, which takes its row
and enforces exactly the checks the row declares: what is declared and not supplied, or supplied and not declared, is
an error of the series. ``RAN`` records every row a series ran, for the test that every row was run. ``all_finite``
walks tuples as well.

Fix round 6 (F1R6-1, F1R6-2: ``series`` enforced that a place and names were given, not that they fit the row): every
name a series hands in is a file (it has a file ending; a folder or a text without ending is an error of the series),
except the package spec ``EXPERIMENT/EVALUATION`` in a row that declares it; ``names_a_file`` finds a name only as a
whole part of a path. The output place is made by one builder per kind of the table (``ledger_place``, ``run_place``,
``compare_place``, ``review_place``); a row names its kind, and ``series`` takes only a place of that kind made by its
builder, never a list built by hand.
"""

import copy
import hashlib
import json
import math
import os
import re
import shutil
import sys
import time
from pathlib import Path

REPLACEMENTS = (None, True, 0, 1.5, "", "x", [], ["x"], {}, {"x": 1})

DEEP = 100_000  # deeper than the interpreter can walk recursively (json, repr, ==, deepcopy)
LONG = 100_000


def _deep_list():
    value = []
    for _ in range(DEEP):
        value = [value]
    return value


# (fixed name, factory of a fresh value, the value as it stands in a JSON file)
HOSTILE = (
    ("-1", lambda: -1, "-1"),
    ("10**400", lambda: 10**400, "1" + "0" * 400),
    ("10**5000", lambda: 10**5000, "1" + "0" * 5000),
    ("inf", lambda: float("inf"), "Infinity"),
    ("-inf", lambda: float("-inf"), "-Infinity"),
    ("nan", lambda: float("nan"), "NaN"),
    ("lone surrogate", lambda: "a\ud800", '"a\\ud800"'),
    ("long text", lambda: "x" * LONG, '"' + "x" * LONG + '"'),
    ("deep list", _deep_list, "[" * (DEEP + 1) + "]" * (DEEP + 1)),
    # fix round 3: each passes the check of a single value; two of them in one sum do not
    ("1e308", lambda: 1e308, "1e308"),
    ("10**308", lambda: 10**308, "1" + "0" * 308),
)

# Saturation (fix round 3): every number node of the valid input at once, in turn with the same value or the mixed
# assignment 10**308, 10**308, 0.5, ... (in the order of the nodes). (fixed name, value of node n, its JSON text)
SATURATIONS = (
    ("1e308", lambda n: 1e308, lambda n: "1e308"),
    ("10**308", lambda n: 10**308, lambda n: "1" + "0" * 308),
    ("-1e308", lambda n: -1e308, lambda n: "-1e308"),
    (
        "mixed 10**308, 10**308, 0.5",
        lambda n: (10**308, 10**308, 0.5)[n % 3],
        lambda n: ("1" + "0" * 308, "1" + "0" * 308, "0.5")[n % 3],
    ),
)


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def number_paths(valid, skip=()) -> list:
    """Paths of every number node (int or float, no bool) of ``valid``; a node whose own key is in ``skip`` is left out
    (for example the identity fields a reader compares with the plan)."""
    return [p for p in _paths(valid) if p and is_number(_get(valid, p)) and p[-1] not in skip]


def saturations(valid, skip=(), as_text: bool = False):
    """Yield ``(label, saturated copy or JSON text)`` for every assignment of ``SATURATIONS``: all number nodes of
    ``valid`` (``number_paths``) set at once. ``valid`` may be a list of inputs (several files): the nodes are counted
    across them, so a mixed assignment spreads over the files."""
    paths = number_paths(valid, skip)
    for name, value, raw in SATURATIONS:
        copied = copy.deepcopy(valid)
        for n, path in enumerate(paths):
            _get(copied, path[:-1])[path[-1]] = f"@@number-{n}@@" if as_text else value(n)
        if as_text:
            text = json.dumps(copied)
            for n in range(len(paths)):
                text = text.replace(f'"@@number-{n}@@"', raw(n), 1)
            yield f"all numbers := {name} ({len(paths)} nodes)", text
        else:
            yield f"all numbers := {name} ({len(paths)} nodes)", copied


def all_finite(value) -> bool:
    """Every number in ``value`` (a parsed JSON value, iteratively walked) is finite and converts to a float."""
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            stack.extend(node.values())
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
        elif is_number(node):
            try:
                if not math.isfinite(float(node)):
                    return False
            except OverflowError:
                return False
    return True


_NOT_FINITE_TEXT = re.compile(r"(?<![A-Za-z])(-?inf|nan|-?Infinity|NaN)(?![A-Za-z])")
# a decimal number written out in a text (fix round 4): digits, an optional fraction and exponent, not part of a word
_NUMBER_TEXT = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?!\w)")


def finite_text(text: str) -> bool:
    """No ``inf``, ``nan``, ``Infinity`` or ``NaN`` as a word in an output text, and no decimal number written out that
    does not convert to a finite float (fix round 4: ``10**400`` as 401 digits, ``1e400``)."""
    if _NOT_FINITE_TEXT.search(text) is not None:
        return False
    return all(math.isfinite(float(m.group())) for m in _NUMBER_TEXT.finditer(text))


# --- the output place of a block that writes (fix round 4) ------------------------------------------------------------


def outputs(places, exclude=()) -> dict:
    """The state of the output place of a block: ``places`` is a list of ``(folder, deep)``; every folder that exists,
    every entry directly in it (``deep`` false) or below it (``deep`` true) is a key (its path as text), a file with its
    bytes, a folder with ``None``. A path in ``exclude`` (the mutated input file) is left out. Only the output place is
    read, never the whole experiment (the run files below ``runs`` are a folder entry, not read). A ``Place`` adds the
    paths its kind leaves out (fix round 6)."""
    skip = {str(Path(p)) for p in tuple(exclude) + getattr(places, "exclude", ())}
    out = {}
    for folder, deep in places:
        folder = Path(folder)
        if not folder.is_dir():
            continue
        out[str(folder)] = None
        for entry in sorted(folder.rglob("*") if deep else folder.iterdir()):
            if str(entry) not in skip:
                out[str(entry)] = None if entry.is_dir() else entry.read_bytes()
    return out


def digest(state: dict) -> dict:
    """Path and SHA-256 per file (``None`` per folder) of an ``outputs`` state: what two states are compared by."""
    return {path: None if data is None else hashlib.sha256(data).hexdigest() for path, data in state.items()}


def changed(before: dict, after: dict) -> list:
    """The paths whose presence or content differs between two ``outputs`` states (empty: byte for byte the same)."""
    one, two = digest(before), digest(after)
    return sorted(p for p in one.keys() | two.keys() if one.get(p, "<absent>") != two.get(p, "<absent>"))


def restore(places, saved: dict, exclude=()) -> None:
    """Bring the output place back to ``saved`` (an ``outputs`` state): what is new is removed, what differs or is
    missing is written back. Run before every mutation, so every mutation starts from the output of the valid input."""
    now = outputs(places, exclude)
    for path in sorted(set(now) - set(saved), key=len, reverse=True):  # deepest first
        target = Path(path)
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    for path, data in sorted(saved.items()):
        target = Path(path)
        if data is None:
            target.mkdir(parents=True, exist_ok=True)
        elif now.get(path) != data:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


def names_a_file(message: str, names) -> bool:
    """The message of a refusal names one of the files of the attempt (by its file name or path), as a whole part of
    a path (fix round 6): ``scores.json`` is not found in ``e1.scores.json``, ``e1.json`` not in ``e1.json5``; a
    full stop or a colon after the name ends it."""
    return any(re.search(r"(?<![\w.-])" + re.escape(str(name)) + r"(?![\w-]|\.\w)", message) for name in names)


# --- the output place of a row: one builder per kind of the table (fix round 6) ---------------------------------------

_BUILT = object()  # the token of the builders below: a place is never made by hand


class Place:
    """The output place of a row of ``PROMISE``: its ``kind`` (a key of ``PLACES``, whose text is the cell of the
    table), ``folders`` as ``(folder, deep)`` for ``outputs`` (iterating a place gives them) and ``exclude``, the
    paths the kind leaves out. Made only by ``ledger_place``, ``run_place``, ``compare_place`` and ``review_place``."""

    def __init__(self, kind: str, folders, exclude=(), *, token=None):
        if token is not _BUILT or kind not in PLACES:
            raise AssertionError("an output place is made by a builder of malformed, not by hand")
        self.kind = kind
        self.folders = tuple((Path(folder), bool(deep)) for folder, deep in folders)
        self.exclude = tuple(str(Path(p)) for p in exclude)

    def __iter__(self):
        return iter(self.folders)


def ledger_place(existing, new) -> Place:
    """Kind ``ledger``: the folder of the existing ledger ``existing`` (with its valid line) and the empty folder of
    the new ledger ``new``, each with everything below it; the lock files of both ledgers are left out."""
    existing, new = Path(existing), Path(new)
    return Place(
        "ledger",
        [(existing.parent, True), (new.parent, True)],
        [p.with_name(p.name + ".lock") for p in (existing, new)],
        token=_BUILT,
    )


def run_place(exp) -> Place:
    """Kind ``run``: the top of the experiment folder ``exp`` (with ``scores.json``) and ``evaluations`` below it,
    with everything in it (the package ``e0``)."""
    exp = Path(exp)
    return Place("run", [(exp, False), (exp / "evaluations", True)], token=_BUILT)


def compare_place(out, first: str = "expa", second: str = "expb") -> Place:
    """Kind ``compare``: the top of ``out``, the top of both compared experiments and both ``evaluations`` folders
    with everything in them."""
    out = Path(out)
    return Place(
        "compare",
        [
            (out, False),
            (out / first, False),
            (out / second, False),
            (out / first / "evaluations", True),
            (out / second / "evaluations", True),
        ],
        token=_BUILT,
    )


def review_place(case_dir, target) -> Place:
    """Kind ``review``: the case folder of the project (with the case of the unchanged input) and the reference
    target, each with everything below it."""
    return Place("review", [(Path(case_dir), True), (Path(target), True)], token=_BUILT)


def _a_file(name, package: bool) -> bool:
    """``name`` is the name or path of a file: it has a file ending and is no folder (fix round 6). With ``package``
    the spec of a package (``EXPERIMENT/EVALUATION``, two parts without a file ending) is taken as well."""
    text = str(name)
    path = Path(text)
    if package and re.fullmatch(r"[^/\\.]+/[^/\\.]+", text):
        return True
    return bool(text) and path.suffix != "" and not path.is_dir()


_PLACEHOLDER = "@@hostile-value-placeholder@@"


def _paths(node, prefix=()):
    yield prefix
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _paths(value, prefix + (key,))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _paths(value, prefix + (index,))


def _get(root, path):
    for step in path:
        root = root[step]
    return root


def _label(path) -> str:
    return "/".join(str(p) for p in path) or "<root>"


def _replaced(valid, path, new):
    copied = copy.deepcopy(valid)
    if not path:
        return new
    _get(copied, path[:-1])[path[-1]] = new
    return copied


def mutations(valid, as_text: bool = False, single: bool = True, removal: bool = True):
    """Yield ``(label, mutated deep copy)`` for every single mutation of ``valid`` (``single``: every node replaced by
    ``REPLACEMENTS`` and ``HOSTILE``; ``removal``: every key and list item removed once); with ``as_text`` the second
    item is the JSON text of the mutation (one line)."""
    if as_text and _PLACEHOLDER in json.dumps(valid):
        raise ValueError("the valid input carries the placeholder of the hostile values")
    for path in list(_paths(valid)):
        where = _label(path)
        for replacement in REPLACEMENTS if single else ():
            mutated = _replaced(valid, path, copy.deepcopy(replacement))
            yield f"{where} := {replacement!r}", (json.dumps(mutated) if as_text else mutated)
        for name, make, raw in HOSTILE if single else ():
            label = f"{where} := <{name}>"
            if as_text:
                yield label, json.dumps(_replaced(valid, path, _PLACEHOLDER)).replace(json.dumps(_PLACEHOLDER), raw, 1)
            else:
                yield label, _replaced(valid, path, make())
        if path and removal:
            copied = copy.deepcopy(valid)
            parent = _get(copied, path[:-1])
            del parent[path[-1]]
            yield f"{where} removed", (json.dumps(copied) if as_text else copied)


class Rejected(Exception):
    """Raised by a test wrapper when the block answered with its own refusal that is no exception (a list of error
    texts, a problem list, exit code 1); it counts as the promised channel, not as accepted."""


def _message(exc) -> str:
    """The first 100 characters of an escaped exception, never failing on the message itself (an exception can carry a
    hostile value as its argument: ``KeyError(10**5000)`` cannot be shown)."""
    try:
        return str(exc)[:100]
    except (ValueError, RecursionError):
        return "<message cannot be shown>"


def _full_message(exc) -> str:
    """The whole message of a refusal (for the file name check), never failing on the message itself."""
    try:
        return str(exc)
    except (ValueError, RecursionError):
        return ""


# --- the promise as data (fix round 5) --------------------------------------------------------------------------------
#
# One row per way of the series. CONTRACTS.md, section “Scope of the promise”, shows this table (``table_rows``); a test
# compares both line by line. ``series`` runs a way from its row and enforces exactly what the row declares:
#   single, removal, saturation: which inputs are made (``mutations`` with ``REPLACEMENTS`` and ``HOSTILE``, removal of
#     every key and list item, ``saturations``); extra: fixed inputs on top, named in the row
#   channel: the promised channel (``CHANNELS``); file: True (the refusal names a file of the attempt) or the reason why
#     not ("no, because …")
#   place: the kind of the output place that stays byte for byte as it was on a refusal (a key of ``PLACES``, made by
#     its builder; fix round 6), or "not applicable, because …"
#   result: the checks of an accepted result (``all_finite``, ``finite_text``), or "not applicable, because …"

_NO_PLACE = "not applicable, because the way writes nothing"
_DIRECT = "no, because the direct caller passes no file"
# fix round 6: a comparison row names a file or the spec of one of the two packages (CONTRACTS, Comparison)
PACKAGE_SPEC = "yes, or the package spec `EXPERIMENT/EVALUATION`"
# kind of the output place -> its text in the table; the builder of each kind stands above (``Place``)
PLACES = {
    "ledger": "existing ledger with one valid row, empty folder of a new ledger (lock files excepted)",
    "run": "top level of the experiment (with `scores.json`) and `evaluations` with the package `e0`",
    "review": "case folder with the case of the unchanged input, reference target",
    "compare": "top level of `out` and of both experiments, both folders `evaluations` (the comparison writes nothing)",
}
_BOTH = ("all_finite", "finite_text")


def _row(single, removal, saturation, channel, file, place, result, extra=None) -> dict:
    return {
        "single": single,
        "removal": removal,
        "saturation": saturation,
        "extra": extra,
        "channel": channel,
        "file": file,
        "place": place,
        "result": result,
    }


_MUTATED = (True, True, False)  # single mutation and removal, no saturation
_SATURATED = (False, False, True)

PROMISE = {
    "ledger.append": _row(*_MUTATED, "LedgerError", True, "ledger", _BOTH),
    "ledger.read_records": _row(*_MUTATED, "LedgerError", True, _NO_PLACE, ("all_finite",)),
    "ledger.verify": _row(
        *_MUTATED,
        "problem list",
        "no, because the list names, per problem, the line of the one file",
        _NO_PLACE,
        "not applicable, because acceptance is an empty problem list",
    ),
    "matching.validate_assignments": _row(
        *_MUTATED,
        "error text list",
        _DIRECT,
        _NO_PLACE,
        "not applicable, because acceptance is an empty list of errors",
    ),
    "matching.counts": _row(*_MUTATED, "ValueError", _DIRECT, _NO_PLACE, ("all_finite",)),
    "matching.load_assignments": _row(*_MUTATED, "ValueError", True, _NO_PLACE, ("all_finite",)),
    "metrics.operative_summary": _row(*_MUTATED, "ValueError", _DIRECT, _NO_PLACE, ("all_finite",)),
    "score_all+evaluate/run": _row(*_MUTATED, "ValueError", True, "run", _BOTH),
    "score_all+evaluate/retry": _row(*_MUTATED, "ValueError", True, "run", _BOTH),
    "score_all+evaluate/plan": _row(*_MUTATED, "ValueError", True, "run", _BOTH),
    "score_all+evaluate/retries": _row(*_MUTATED, "ValueError", True, "run", _BOTH),
    "score_all+evaluate/assignments": _row(*_MUTATED, "ValueError", True, "run", _BOTH),
    "score_all+evaluate/probes": _row(*_MUTATED, "ValueError", True, "run", _BOTH),
    "score_all+evaluate/probes applicable": _row(*_MUTATED, "ValueError", True, "run", _BOTH),
    "score_all+evaluate/run files": _row(*_SATURATED, "ValueError", True, "run", _BOTH),
    "scoring.check_plan/operation plan": _row(
        *_MUTATED,
        "ValueError",
        True,
        _NO_PLACE,
        "not applicable, because `check_plan` only checks and returns nothing",
    ),
    "scoring.ledger_rows/ledger-lines.json": _row(*_MUTATED, "ValueError", True, _NO_PLACE, ("all_finite",)),
    "casebuild._evidence": _row(*_MUTATED, "ValueError", True, _NO_PLACE, ("all_finite",)),
    "from-review/ledger-lines.json": _row(*_MUTATED, "Exit 1", True, "review", _BOTH),
    "from-review/finding row": _row(*_MUTATED, "Exit 1", True, "review", _BOTH),
    "report --compare/package": _row(*_MUTATED, "Exit 1", PACKAGE_SPEC, "compare", ("finite_text",)),
    "report --compare/scores": _row(*_MUTATED, "Exit 1", PACKAGE_SPEC, "compare", ("finite_text",)),
    "report --compare/plan": _row(*_MUTATED, "Exit 1", PACKAGE_SPEC, "compare", ("finite_text",)),
    "report --compare/scores, saturated": _row(*_SATURATED, "Exit 1", PACKAGE_SPEC, "compare", ("finite_text",)),
    "report --compare (old plan)/ledger-lines.json": _row(*_MUTATED, "Exit 1", True, "compare", ("finite_text",)),
    "report --compare (old plan)/case row": _row(*_MUTATED, "Exit 1", PACKAGE_SPEC, "compare", ("finite_text",)),
    "report.render_compare": _row(*_MUTATED, "ValueError", _DIRECT, _NO_PLACE, ("finite_text",)),
    "report.render_compare, saturated": _row(*_SATURATED, "ValueError", _DIRECT, _NO_PLACE, ("finite_text",)),
    "report.render_report, saturated": _row(*_SATURATED, "ValueError", _DIRECT, _NO_PLACE, ("finite_text",)),
    "report.split_spec": _row(
        True, False, False, "ValueError", _DIRECT, _NO_PLACE, ("all_finite",), extra="plus ten fixed specs"
    ),
    "metrics.operative_summary, saturated": _row(*_SATURATED, "ValueError", _DIRECT, _NO_PLACE, ("all_finite",)),
    "metrics.course_metrics, saturated": _row(*_SATURATED, "ValueError", _DIRECT, _NO_PLACE, ("all_finite",)),
    "metrics.contract_metrics, saturated": _row(*_SATURATED, "ValueError", _DIRECT, _NO_PLACE, ("all_finite",)),
    "metrics.spread, saturated": _row(*_SATURATED, "ValueError", _DIRECT, _NO_PLACE, ("all_finite",)),
}

# channel name -> its text in the table; the exception type is resolved in ``_channel`` (a refusal that is no
# exception, a list or exit 1, reaches the series as ``Rejected`` from the wrapper, carrying the message)
CHANNELS = {
    "LedgerError": "`LedgerError`",
    "ValueError": "`ValueError`",
    "problem list": "problem list (texts)",
    "error text list": "list of error texts",
    "Exit 1": "Exit 1 with `error: …`",
}

RAN = {}  # row -> (inputs, attempts accepted, attempts refused): the ways the series ran in this process


def _yes(flag) -> str:
    return "yes" if flag else "no"


def table_rows() -> list:
    """The rows of the table in CONTRACTS.md, section “Scope of the promise”: (way, scope, channel, place, result)."""
    rows = []
    for key, row in PROMISE.items():
        scope = (
            f"single change {_yes(row['single'])}, removal {_yes(row['removal'])}, saturation {_yes(row['saturation'])}"
        )
        if row["extra"]:
            scope += f", {row['extra']}"
        file = "yes" if row["file"] is True else row["file"]
        place = PLACES.get(row["place"], row["place"])
        result = row["result"] if isinstance(row["result"], str) else ", ".join(f"`{c}`" for c in row["result"])
        rows.append((f"`{key}`", scope, f"{CHANNELS[row['channel']]}; file: {file}", place, result))
    return rows


def _channel(name: str) -> tuple:
    if name == "LedgerError":
        from modelledger import ledger  # the one exception type of a module, resolved where the series runs

        return (ledger.LedgerError,)
    if name == "ValueError":
        return (ValueError,)
    return (Rejected,)


class Outcome:
    """What an accepted attempt hands to the series for the result check: ``values`` (structured results, checked
    with ``all_finite``) and ``texts`` (output texts, checked with ``finite_text``)."""

    def __init__(self, values=(), texts=()):
        self.values, self.texts = tuple(values), tuple(texts)


class Escaped(AssertionError):
    """A breach of the promise of a row (wrong channel form, no file name, a changed output place, an unchecked or
    not finite result); the series counts it as escaped."""


def _inputs(row: dict, valid, as_text: bool, skips, extra):
    if row["single"] or row["removal"]:
        yield from mutations(valid, as_text, single=row["single"], removal=row["removal"])
    if row["saturation"]:
        for skip in skips:
            for label, value in saturations(valid, skip, as_text):
                yield label + (f" (not {', '.join(skip)})" if skip else ""), value
    yield from extra


def _check_result(key: str, checks: tuple, outcome) -> None:
    outcome = Outcome() if outcome is None else outcome
    if not isinstance(outcome, Outcome):
        raise Escaped(f"{key}: an accepted attempt hands in {type(outcome).__name__}, not an Outcome")
    for check, given, test in (("all_finite", outcome.values, all_finite), ("finite_text", outcome.texts, finite_text)):
        if (check in checks) != bool(given):
            raise Escaped(
                f"{key}: result check {check} "
                + ("declared, but nothing handed in" if check in checks else "not declared, but something handed in")
            )
        if not all(test(item) for item in given):
            raise Escaped(f"accepted, but a result carries a number that is not finite ({check})")


def series(
    key: str, valid, call, *, places=None, exclude=(), names=None, as_text: bool = False, skips=((),), extra=()
) -> None:
    """Run the way ``key`` of ``PROMISE``: every input its row declares goes to ``call(input, attempt)``; ``call``
    writes the input where the block reads it and runs the block through ``attempt(fn)`` (once or several times, for
    example ``score_all`` and then ``evaluate``). ``attempt`` enforces the row: an exception of the channel (or
    ``Rejected`` from the wrapper) is a refusal, whose message names one of ``names`` if the row says so and after
    which the output place (``places``, a ``Place`` of the kind of the row, made by its builder; ``exclude``: the input
    files) is byte for byte as before; anything else that leaves ``fn`` escapes; an accepted ``fn`` returns an
    ``Outcome``, checked as the row declares. Before every input the output place is brought back to its state at the
    start (the output of the valid input, which the caller makes before). Supplying what the row does not declare, or
    not supplying what it declares, is an error of the series itself, and so is a place of another kind or built by
    hand, or a name that is no file (fix round 6). AssertionError listing what escaped."""
    row = PROMISE[key]
    declared_place = row["place"] in PLACES
    if not declared_place and not row["place"].startswith("not applicable, because"):
        raise AssertionError(f"{key}: the row names no kind of output place and gives no reason")
    if declared_place != (places is not None):
        raise AssertionError(
            f"{key}: the row {'declares' if declared_place else 'has no'} output place, the series "
            f"{'supplies none' if declared_place else 'supplies one'}"
        )
    if places is not None and not isinstance(places, Place):
        raise AssertionError(
            f"{key}: the output place is a {type(places).__name__} built by hand, not a place made by "
            f"the builder of its kind"
        )
    if places is not None and places.kind != row["place"]:
        raise AssertionError(
            f"{key}: the row declares the output place {row['place']!r}, the series supplies {places.kind!r}"
        )
    declared_names = row["file"] is True or row["file"] == PACKAGE_SPEC
    if declared_names != (names is not None):
        raise AssertionError(f"{key}: the row and the series disagree on the file name check")
    if names is not None:
        names = tuple(names)
        no_file = [str(n) for n in names if not _a_file(n, row["file"] == PACKAGE_SPEC)]
        if not names or no_file:
            raise AssertionError(f"{key}: every name must be a file (with a file ending), these are not: {no_file[:5]}")
    if bool(row["extra"]) != bool(extra):
        raise AssertionError(f"{key}: the row and the series disagree on the fixed inputs")
    checks = () if isinstance(row["result"], str) else row["result"]
    channel = _channel(row["channel"])
    saved = outputs(places, exclude) if declared_place else None
    if declared_place and not any(data is not None for data in saved.values()):
        raise AssertionError(f"{key}: no output of the valid input is in the output place before the series")
    started = time.monotonic()
    counts = {"inputs": 0, "attempts": 0, "accepted": 0, "refused": 0}
    escaped, accepted_labels = [], []

    def attempt(fn):
        before = outputs(places, exclude) if declared_place else None
        counts["attempts"] += 1
        try:
            outcome = fn()
        except channel as exc:
            if names is not None and not names_a_file(_full_message(exc), names):
                raise Escaped(f"refusal without a file name: {type(exc).__name__}: {_message(exc)}") from None
            if declared_place:
                diff = changed(before, outputs(places, exclude))
                if diff:
                    # the last two parts of each path: the message is cut at 100 characters (fix round 6)
                    shown = ["/".join(Path(p).parts[-2:]) for p in diff[:3]]
                    raise Escaped(f"refused, but the output place changed: {shown}") from None
            counts["refused"] += 1
            return None
        _check_result(key, checks, outcome)
        counts["accepted"] += 1
        return outcome if outcome is not None else Outcome()

    for label, value in _inputs(row, valid, as_text, skips, extra):
        counts["inputs"] += 1
        if declared_place:
            restore(places, saved, exclude)
        tried, refused = counts["attempts"], counts["refused"]
        try:
            call(value, attempt)
            if counts["attempts"] == tried:
                raise Escaped("the wrapper ran no attempt")
            if counts["refused"] == refused:
                accepted_labels.append(label)
        except BaseException as exc:  # noqa: BLE001 - the point of the series is to see anything that escapes
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            escaped.append(f"{label}: {type(exc).__name__}: {_message(exc)}")
        finally:
            del value
    if declared_place:
        restore(places, saved, exclude)
    if counts["inputs"] == 0:
        raise AssertionError(f"{key}: the row made no input")
    if not escaped:  # a row counts as run when its whole series kept the promise
        RAN[key] = (counts["inputs"], counts["accepted"], counts["refused"])
    print(
        f"[series] {key}: {counts['inputs']} inputs, attempts accepted {counts['accepted']}, refused "
        f"{counts['refused']}, {round(time.monotonic() - started, 1)} s, {len(escaped)} escaped",
        file=sys.stderr,
    )
    if os.environ.get("RM_SERIES_ACCEPTED"):
        print(f"[accepted] {key}: " + " | ".join(accepted_labels), file=sys.stderr)
    if os.environ.get("RM_SERIES_ESCAPED"):
        for line in escaped:
            print(f"[escaped] {key}: {line}", file=sys.stderr)
    if escaped:
        raise AssertionError(
            f"{len(escaped)} of {counts['inputs']} inputs escaped the promise of {key}:\n" + "\n".join(escaped[:25])
        )
