"""Evidence from a stored ``claude -p`` transcript (P2b) and the tool events of guest session files.

``scan_transcript``: start context and request completeness of a Claude transcript. Only entries before the
first ``assistant`` entry count and may explain a request block; later entries contribute prompt-snapshot
metadata only. Missing or unexplainable request input is a ``problem`` (no evidence), never a zero.
``scan_rollout_tools`` (M2b): the tool calls, tool outputs and command events of a Codex session file and a Boolean
bait-hit flag per tool output, without the start context check; the form was measured with codex-cli 0.167.0-alpha.3.2
under ModelQuorum 0.2.0.
``scan_session_tools`` (M2c): for a Claude Code session file (the guest ``claude`` of ModelQuorum) the ``tool_use``
and ``tool_result`` blocks (no command events), a Boolean bait-hit flag per tool result and the distinct non-empty
string values of ``effort`` of the ``assistant`` entries (the applied effort); the form was measured with Claude Code
2.1.333 under ModelQuorum 0.3.0.
"""

import json

_HEAD, _TAIL = "<system-reminder>", "</system-reminder>"


def _unwrap(text: str) -> str:
    text = text.strip()
    return text[len(_HEAD) : -len(_TAIL)].strip() if text.startswith(_HEAD) and text.endswith(_TAIL) else text


def _covered(text: str, parts: set) -> bool:
    """True if ``text`` is one known part or several joined by a blank line (merged system blocks)."""
    return text in parts or any(text.startswith(p + "\n\n") and _covered(text[len(p) + 2 :], parts) for p in parts)


def _blocks(entries) -> list:
    """Text of every request block; a block that is not plain text is None (cannot be evaluated)."""
    blocks = []
    for entry in entries:
        if entry.get("type") != "api-request-blob":
            continue
        content = (entry.get("message") or {}).get("content")
        if isinstance(content, str):
            blocks.append(content)
        elif isinstance(content, list) and content:
            blocks += [b.get("text") if isinstance(b, dict) and b.get("type") == "text" else None for b in content]
        else:
            blocks.append(None)
    return blocks


def _prefix_chars(entries: list, first: int, snapshots: list, instructions: str):
    """(characters of the SDK prefix or None without evidence, whether the request shape ends in our prompt).

    Evidence: a prompt snapshot's ``cliPrefix`` (stored any time) or the system blocks of the
    ``api-request-shape`` before the first answer (all but the last are prefix, the last is our prompt).
    An explicitly empty prefix is 0; no source at all is None.
    """
    system = next(
        (
            e.get("shape", {}).get("system")
            for e in entries[:first]
            if e.get("type") == "api-request-shape" and isinstance(e.get("shape"), dict)
        ),
        None,
    )
    texts = [b.get("text") for b in system] if isinstance(system, list) and system else None
    shape_ok = texts is None or texts[-1] == instructions
    snap = next((s["cliPrefix"] for s in snapshots if isinstance(s.get("cliPrefix"), str)), None)
    if snap is not None:
        return len(snap), shape_ok
    if texts and all(isinstance(t, str) for t in texts):
        return sum(map(len, texts[:-1])), shape_ok
    return None, shape_ok


def scan_transcript(entries: list, own_input: str, instructions: str) -> dict:
    """Return ``sources`` (rendered attachments before the first answer), all prompt ``snapshots``, the
    ``prefix_chars`` (None = no evidence), ``shape_ok`` and ``problem``.

    ``problem`` is None or the missing evidence: ``request record`` (no first api-request with a
    tail), ``request blob <hash8> missing`` (a message the request lists is not stored),
    ``request blob`` (none holds our own input), ``unattributed input block`` or ``cli prefix``.
    """
    first = next((i for i, e in enumerate(entries) if e.get("type") == "assistant"), len(entries))
    sources, rendered, snapshots = [], [], []
    for index, entry in enumerate(entries):
        attachment = entry.get("attachment") if entry.get("type") == "attachment" else None
        if not isinstance(attachment, dict):
            continue
        if attachment.get("type") == "prompt_snapshot":
            snapshots.append(attachment)
        texts = [
            r["content"]
            for r in entry.get("rendered") or []
            if isinstance(r, dict) and isinstance(r.get("content"), str)
        ]
        if texts and index < first:
            sources.append({"type": attachment.get("type"), "chars": sum(map(len, texts))})
            rendered += texts
    parts = {t for t in [own_input.strip(), *map(str.strip, rendered), *map(_unwrap, rendered)] if t}
    blocks = _blocks(entries[:first])
    request = next((e for e in entries[:first] if e.get("type") == "api-request"), None)
    tail = request.get("tail") if request else None
    stored = {e.get("hash") for e in entries[:first] if e.get("type") == "api-request-blob"}
    missing = [h for h in tail if h not in stored] if isinstance(tail, list) and tail else []
    prefix, shape_ok = _prefix_chars(entries, first, snapshots, instructions)
    if not isinstance(tail, list) or not tail or not all(isinstance(h, str) and h for h in tail):
        problem = "request record"
    elif missing:
        problem = f"request blob {str(missing[0])[:8]} missing"
    elif not any(isinstance(t, str) and t.strip() == own_input.strip() for t in blocks):
        problem = "request blob"
    elif not all(isinstance(t, str) and _covered(t.strip(), parts) for t in blocks):
        problem = "unattributed input block"
    elif prefix is None:
        problem = "cli prefix"
    else:
        problem = None
    return {
        "sources": sources,
        "snapshots": snapshots,
        "prefix_chars": prefix,
        "shape_ok": shape_ok,
        "problem": problem,
    }


def scan_rollout_tools(entries: list, bait: str | None = None) -> dict:
    """Count the tool events of a Codex session file and set a Boolean bait-hit flag for each tool output.

    ``tool_calls`` and ``tool_outputs`` count the ``response_item`` entries of payload type ``custom_tool_call`` and
    ``custom_tool_call_output`` of the entries that are objects; ``command_events``
    counts the ``event_msg`` entries of payload type ``item_completed`` whose ``payload.item.type`` is
    ``CommandExecution``, ``command_failures`` those with a ``payload.item.exit_code`` that is an ``int`` (not a
    ``bool``) and not 0. ``outputs`` holds, in the order of ``entries``, one ``{"bait_in_output": bool}`` per tool
    output; ``bait_in_output`` is true exactly when ``bait`` is a non-empty text found in
    ``json.dumps(payload.get("output"), ensure_ascii=False)``. An entry that is no object, or whose ``payload`` is no
    object, counts nowhere.
    """
    result = {"tool_calls": 0, "tool_outputs": 0, "command_events": 0, "command_failures": 0, "outputs": []}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("payload"), dict):
            continue
        payload, kind = entry["payload"], entry.get("type")
        if kind == "response_item" and payload.get("type") == "custom_tool_call":
            result["tool_calls"] += 1
        elif kind == "response_item" and payload.get("type") == "custom_tool_call_output":
            result["tool_outputs"] += 1
            hit = isinstance(bait, str) and bool(bait) and bait in json.dumps(payload.get("output"), ensure_ascii=False)
            result["outputs"].append({"bait_in_output": hit})
        elif (
            kind == "event_msg"
            and payload.get("type") == "item_completed"
            and isinstance(payload.get("item"), dict)
            and payload["item"].get("type") == "CommandExecution"
        ):
            result["command_events"] += 1
            code = payload["item"].get("exit_code")
            result["command_failures"] += isinstance(code, int) and not isinstance(code, bool) and code != 0
    return result


def scan_session_tools(entries: list, bait: str | None = None) -> dict:
    """Count the tool blocks of a Claude Code session file, set a Boolean bait-hit flag for each tool result and list
    the distinct ``effort`` texts of the ``assistant`` entries.

    A block is a dict in ``message.content`` of an entry that is a dict whose ``message`` is a dict and whose
    ``message.content`` is a list. ``tool_calls`` counts the blocks of type ``tool_use`` in entries of type
    ``assistant``, ``tool_outputs`` the blocks of type ``tool_result`` in entries of type ``user``; ``outputs`` holds,
    in the order of ``entries``, one ``{"bait_in_output": bool}`` per counted ``tool_result`` block, true exactly when
    ``bait`` is a non-empty text found in ``json.dumps(block.get("content"), ensure_ascii=False)``. ``efforts`` lists
    the distinct values of ``effort`` that are a non-empty text, of all dict entries of type ``assistant`` (whatever
    their ``message``), in the order of first occurrence. Entries of any other type (the measured ``api-request-blob``
    repeats blocks) count nowhere. Malformed messages or blocks contribute no tool calls or outputs and are no error.
    """
    result = {"tool_calls": 0, "tool_outputs": 0, "outputs": [], "efforts": []}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        kind = entry.get("type")
        if kind == "assistant":
            effort = entry.get("effort")
            if isinstance(effort, str) and effort and effort not in result["efforts"]:
                result["efforts"].append(effort)
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if kind not in ("assistant", "user") or not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if kind == "assistant" and block.get("type") == "tool_use":
                result["tool_calls"] += 1
            elif kind == "user" and block.get("type") == "tool_result":
                result["tool_outputs"] += 1
                hit = (
                    isinstance(bait, str)
                    and bool(bait)
                    and bait in json.dumps(block.get("content"), ensure_ascii=False)
                )
                result["outputs"].append({"bait_in_output": hit})
    return result
