"""Test support: a scripted stand-in for the ModelQuorum reviewer (no process, no model), and stored results of the
direct reviewers removed in package D.

``ScriptedReviewer(behave)`` answers every call from ``behave(rin, role, run_dir, n)``, which returns
the changes to a complete, isolated review result (see ``make_result``). All calls are recorded.
``claude_result`` and ``codex_result`` build results as the direct reviewers stored them: only for the readers of
archives.
"""

import copy
from pathlib import Path

from modelledger import settings as cfg
from modelledger.reviewer_modelquorum import ModelQuorumReviewer
from modelledger.tests.fixtures import modelquorum_settings

VERSION = "0.166.0-alpha.6"  # of the guest tool, as ModelQuorum reports it
CLAUDE_VERSION = "2.1.316"
NORM = cfg.normalize_reviewer(modelquorum_settings())
PROVIDER = ModelQuorumReviewer.provider_of(NORM)
NOW = "2026-11-07T10:00:00+00:00"
ARCHIVED_LOCK = {"profile": "messwerk", "paths": ["C:/archive/refs"]}


def complete_record(instructions: str, **changes) -> dict:
    """A complete start record of an isolated call (field names of ``ModelQuorumReviewer``)."""
    rec = {
        "reviewer_kind": "modelquorum",
        "comparison_kind": "course",
        "probe": None,
        "tool": NORM["tool"],
        "argv": ["modelquorum", "--model", NORM["model"], "--thinking", NORM["effort"]],
        "cwd": "cwd",
        "cwd_before": [],
        "cwd_after": [],
        "exit_code": 0,
        "cli_version": VERSION,
        "evidence_gaps": [],
        "tool_event_list": [],
        "transcript_path": "R/rollout.jsonl",
        "isolation_hash": cfg.isolation_hash(NORM, VERSION),
        "recipe_version": cfg.recipe_version(NORM, VERSION, instructions),
    }
    return rec | changes


def claude_record(instructions: str, **changes) -> dict:
    """A complete start record as the direct Claude reviewer stored it (without ``reviewer_kind``)."""
    rec = {
        "argv": ["claude"],
        "cwd": "cwd",
        "cwd_before": [],
        "cwd_after": [],
        "init": {
            "tools": [],
            "mcp_servers": [],
            "model": "m-1",
            "permissionMode": "dontAsk",
            "cwd": "cwd",
            "claude_code_version": CLAUDE_VERSION,
        },
        "result_subtype": "success",
        "is_error": False,
        "num_turns": 1,
        "tool_use_blocks": 0,
        "tool_result_blocks": 0,
        "transcript_path": "T/session.jsonl",
        "start_context_chars": 0,
        "start_context_sources": [],
        "evidence_gaps": [],
        "token_difference_estimated": 3,
        "timeout_cleanup": None,
        "system_prompt_chars": len(instructions),
        "input_chars": 10,
        "estimated_input_tokens": 5,
        "isolation_hash": "a" * 64,
        "recipe_version": "aaaaaaaa",
    }
    return rec | changes


def codex_record(instructions: str, **changes) -> dict:
    """A complete start record as the direct Codex reviewer stored it for a ``course`` call."""
    rec = {
        "reviewer_kind": "codex_cli",
        "comparison_kind": "course",
        "argv": ["codex"],
        "cwd": "cwd",
        "cwd_before": [],
        "cwd_after": [],
        "cli_version": VERSION,
        "isolation": "acl_lock",
        "lock": ARCHIVED_LOCK,
        "lock_bound": True,
        "sandbox": "read-only",
        "model": "m-1",
        "effort": "high",
        "thread_id": "s-1",
        "rollout_path": "R/rollout.jsonl",
        "transcript_path": "R/rollout.jsonl",
        "result_subtype": "success",
        "is_error": False,
        "num_turns": 1,
        "tool_events": 0,
        "tool_events_denied": 0,
        "read_events": 0,
        "write_events": 0,
        "tool_calls": 0,
        "tool_outputs": 0,
        "workdir_changed": [],
        "tools_available": ["exec"],
        "start_context_chars": 1000,
        "start_context_sources": [{"type": "model.base_instructions", "chars": 1000}],
        "evidence_gaps": [],
        "token_difference_estimated": 3,
        "timeout_cleanup": None,
        "warnings": 0,
        "system_prompt_chars": len(instructions),
        "input_chars": 10,
        "estimated_input_tokens": 5,
        "isolation_hash": "c" * 64,
        "recipe_version": "cccccccc",
    }
    return rec | changes


def make_result(rin: dict, text="", status="completed", reason=None, session="s-1", record=None, **changes) -> dict:
    """A review result in ``REVIEW_RESULT_FORM``; ``record`` changes the start record."""
    usage = {
        "input_tokens": 100,
        "output_tokens": 10,
        "cache_write_tokens": 0,
        "cache_read_tokens": 0,
        "reasoning_tokens": None,
    }
    result = {
        "run_status": status,
        "text": text,
        "started_at": NOW,
        "first_output_at": NOW,
        "finished_at": NOW,
        "usage": usage,
        "status": {"cost": "derived"},
        "abort_reason": reason,
        "session_ref": session,
        "model": "m-1",
        "turns": 1,
        "provider": PROVIDER,
        "price_version": f"{PROVIDER} {VERSION} 2026-11-07",
        "cost": 0.01,
        "currency": "USD",
        "start_record": complete_record(rin["instructions"], **(record or {})),
    }
    return result | changes


def claude_result(rin: dict, text="", session="s-1", record=None, **changes) -> dict:
    """A stored result of the direct Claude reviewer; ``record`` changes the start record."""
    return (
        make_result(rin, text, session=session)
        | {
            "provider": "claude-code-cli",
            "price_version": f"claude-code-cli {CLAUDE_VERSION} 2026-11-07",
            "start_record": claude_record(rin["instructions"], **(record or {})),
        }
        | changes
    )


def codex_result(rin: dict, text="", session="s-1", record=None, **changes) -> dict:
    """A stored result of the direct Codex reviewer: no cost; ``record`` changes the start record."""
    return (
        make_result(rin, text, session=session)
        | {
            "provider": "codex-cli",
            "cost": None,
            "currency": None,
            "status": {"cost": "not_observed"},
            "price_version": f"codex-cli {VERSION} 2026-11-07",
            "start_record": codex_record(rin["instructions"], **(record or {})),
        }
        | changes
    )


class ScriptedReviewer:
    """Calls ``behave(rin, role, run_dir, n)`` (n counts from 1) and records every call."""

    KIND = "modelquorum"
    cli_version = VERSION
    BAIT_INSTRUCTIONS = ModelQuorumReviewer.BAIT_INSTRUCTIONS

    def __init__(self, behave=None):
        self.behave = behave or (lambda rin, role, run_dir, n: {})
        self.calls = []

    def review(self, reviewer_input: dict, role=None, run_dir=None, run_context=None) -> dict:
        self.calls.append(
            {"rin": copy.deepcopy(reviewer_input), "role": role, "run_dir": run_dir, "run_context": run_context}
        )
        changes = self.behave(reviewer_input, role, run_dir, len(self.calls)) or {}
        record = changes.pop("record", None)
        return make_result(reviewer_input, session=f"s-{len(self.calls):03d}", record=record) | changes

    @property
    def run_dirs(self):
        return [Path(c["run_dir"]) for c in self.calls if c["run_dir"] is not None]
