"""Readers of the session files of the guest tools.

These functions find and read the session files that Claude and Codex store, and check a stored Claude transcript. They
live here until a separate module takes over. Session files are only read.
"""

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from modelledger.transcript_check import scan_transcript


def input_text(reviewer_input: dict) -> str:
    """User input as text, fixed order: Title, Task, Requirements, Diff, then each context (never the instructions)."""
    text = f"Title: {reviewer_input['title']}\n\n"
    if reviewer_input.get("task"):
        text += f"Task:\n{reviewer_input['task']}\n\n"
    if reviewer_input.get("requirements"):
        text += f"Requirements:\n{reviewer_input['requirements']}\n\n"
    text += f"Diff:\n{reviewer_input['diff']}\n"
    context = reviewer_input.get("context")
    items = (
        [(f"Context {name}", body) for name, body in context.items()]
        if isinstance(context, dict)
        else [("Context", context)]
        if context
        else []
    )
    return text + "".join(f"\n{label}:\n{body}\n" for label, body in items)


def transcript_path(cwd, session_id: str, home=None) -> Path:
    """``<home>/.claude/projects/<cwd with every character outside A-Za-z0-9 as ->/<session_id>.jsonl``.

    CLI 2.1.319 encodes every such character (underscores and dots too), not only ``: \\ /``.
    """
    folder = re.sub(r"[^A-Za-z0-9]", "-", str(cwd))
    return Path(home or Path.home()) / ".claude" / "projects" / folder / f"{session_id}.jsonl"


def _jsonl(path):
    """(entries, bad line count); a missing file gives ([], 0), an undecodable one ([], 1).

    A line ends at the line feed only (a carriage return directly before it belongs to the line end). U+0085, U+2028,
    U+2029 and the other characters at which ``str.splitlines`` cuts may stand in JSON text and are ordinary characters
    of a line; the bytes are read (text mode would turn a lone carriage return into a line end)."""
    try:
        text = Path(path).read_bytes().decode("utf-8")
    except OSError:
        return [], 0
    except ValueError:
        return [], 1
    lines = [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]
    entries, bad = [], 0
    for line in filter(str.strip, lines):
        try:
            entry = json.loads(line)
        except ValueError:
            entry = None
        if isinstance(entry, dict):
            entries.append(entry)
        else:
            bad += 1
    return entries, bad


def find_rollout(thread_id: str, home=None):
    """The rollout file of a thread, found by its id in the day folders around now (local time), not by the second."""
    sessions = Path(home or Path.home()) / ".codex" / "sessions"
    now = datetime.now().astimezone()
    for day in (now, now - timedelta(days=1), now + timedelta(days=1)):
        folder = sessions / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"
        hits = sorted(folder.glob(f"rollout-*-{thread_id}.jsonl")) if folder.is_dir() else []
        if hits:
            return hits[-1]
    return None


def check_transcript(rec, entries, text, instructions, violations, failures):
    """Check a stored Claude transcript: sets the start context in ``rec``, appends to ``violations`` and
    ``failures``."""
    scan = scan_transcript(entries, text, instructions)
    snapshots = scan["snapshots"]
    if scan["problem"]:  # no proof: the size stays None (a proven zero is 0)
        failures.append(f"no isolation evidence: {scan['problem']}")
    else:
        prefix = scan["prefix_chars"]
        sources = scan["sources"] + ([{"type": "cli_prefix", "chars": prefix}] if prefix else [])
        rec |= {"start_context_sources": sources, "start_context_chars": sum(x["chars"] for x in sources)}
    if not scan["shape_ok"]:
        violations.append("system prompt differs")
    if not any(isinstance(s.get("tools"), list) for s in snapshots):
        failures.append("no isolation evidence: prompt snapshot")
    if any(s.get("systemPrompt") != [instructions] for s in snapshots):
        violations.append("system prompt differs")
    if any(s.get("tools") for s in snapshots):
        violations.append("snapshot tools not empty")
