"""Shared test fixtures for modelledger: copies of the contract examples.

One source per kind: ``contracts.EXAMPLES`` is the only source of example records. This module
hands out deep copies so that no test mutates the shared originals. Tests that need their own
specific shapes (findings, arms, plan inputs) keep local builders next to the tests.
"""

import copy
import json
import sys
from pathlib import Path

from modelledger import contracts as c
from modelledger.session_logs import input_text

TESTS_DIR = Path(__file__).resolve().parent
CLAUDE_CLI_DIR = TESTS_DIR / "fixtures" / "claude_cli"


def claude_cli_case(case):
    """Reviewer input (dict) staged in ``fixtures/claude_cli/<case>/reviewer_input.json``."""
    return json.loads((CLAUDE_CLI_DIR / case / "reviewer_input.json").read_text(encoding="utf-8"))


CODEX_CLI_DIR = TESTS_DIR / "fixtures" / "codex_cli"
FAKE_MODELQUORUM = TESTS_DIR / "fake_modelquorum.py"


def modelquorum_settings(**changes):
    """``modelquorum`` reviewer settings whose program is ``fake_modelquorum.py`` run by this Python
    (no real ModelQuorum), unless ``changes`` sets ``command``. The material goes into the question (package M2d)."""
    return {"kind": "modelquorum", "command": [sys.executable, str(FAKE_MODELQUORUM)]} | changes


def build_input(reviewer_input: dict) -> str:
    """Instructions and input text in one text: instructions, blank line, input text (the anchor of the input
    sums that the former Codex adapter sent on stdin; the sums stay the proof that the input text is unchanged)."""
    return f"{reviewer_input['instructions']}\n\n{input_text(reviewer_input)}"


def session_file(folder, entries=None):
    """Write ``<folder>/session.jsonl`` as JSON lines and return its path; the default is one ``session_meta`` line.
    A stand-in for the session file of the guest tool, for a ``session_finder`` that does not search the home folder."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    entries = [{"type": "session_meta", "payload": {}}] if entries is None else entries
    path = folder / "session.jsonl"
    path.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries), encoding="utf-8", newline="\n")
    return path


def codex_events(name, kind="out"):
    """Events of a fixture of the preliminary run C: the JSON stream (``out``) or the rollout (``rollout``) of run
    ``name``."""
    file = CODEX_CLI_DIR / (f"{name}.out" if kind == "out" else f"{name}-rollout.jsonl")
    return [json.loads(x) for x in file.read_text(encoding="utf-8").splitlines() if x.strip()]


def example(record_type, **changes):
    """Deep copy of the example record of ``record_type``, envelope fields included."""
    record = copy.deepcopy(c.EXAMPLES[record_type])
    record.update(changes)
    return record


def case_file(case_id="c1", **changes):
    """Deep copy of the case file form (``contracts.EXAMPLE_CASE``) under ``case_id``."""
    case = copy.deepcopy(c.EXAMPLE_CASE)
    case["case_id"] = case_id
    case.update(changes)
    return case


def reference_file(**changes):
    """Deep copy of the reference file form (``contracts.EXAMPLE_REFERENCE``)."""
    ref = copy.deepcopy(c.EXAMPLE_REFERENCE)
    ref.update(changes)
    return ref


LINE_BREAK_TEXT = (
    "a" + chr(0x85) + "b" + chr(0x2028) + "c" + chr(0x2029) + "d"
)  # str.splitlines ends a line at each of these characters


def add_line_break_row(ledger_path) -> None:
    """Append one valid ledger record whose free text carries U+0085, U+2028 and U+2029 (required case 2: every reader
    of the ledger must still read the file; the row belongs to no experiment of the test)."""
    from modelledger import ledger  # late: keeps this module's import list small

    ledger.append(
        ledger_path,
        unchained("experiment", experiment_id="x-line-breaks", comparison_kind="operation", hypothesis=LINE_BREAK_TEXT),
    )


def unchained(record_type, **changes):
    """Example record without ``prev_hash``/``line_hash`` (``ledger.append`` sets them)."""
    record = example(record_type)
    record.pop("prev_hash", None)
    record.pop("line_hash", None)
    record.update(changes)
    return record
