# Fixtures of the Codex session files (P3a)

Origin: preliminary run C of the main session, Codex CLI `0.166.0-alpha.6`, model `gpt-6-astra`, effort `high`,
2026-11-08 (log with the assignment table: `scripts/_work_rfc0029_messwerk/vorlauf-c/PROTOKOLL.md`, a historical source
path, not in the repo). The direct Codex reviewer was removed in package D. What stays are the files on which the tests
check the reading of Codex sessions:

| Run | Content | Files |
|---|---|---|
| `p4` | allowed reading of an unlocked file: one `command_execution`, 2 turns, without a lock | `p4.out`, `p4-rollout.jsonl` |

`<run>.out` is the `--json` stream (unchanged), `<run>-rollout.jsonl` the rollout from `~/.codex/sessions/`. The ids of
the user (`creator_user_id`, `creator_account_id`) were already blacked out in the preliminary run; paths of the
scratchpad of the main session stay as they are.

## Shortened rollouts

The rollouts were about 245 KB each. Every string over 300 characters was replaced by the fill character `x` of **the
same length**, except the run's own input and the answer of the model. This affects in particular:

- `session_meta.payload.base_instructions.text` (21,175 characters) and its copy as the developer message
  `model.base_instructions`,
- the tool descriptions in the entry `additional_tools` (the number of characters of the tool list is measured as its
  JSON length, so the fill characters there have the length of the JSON form of the replaced string),
- the large developer messages (skills, permissions, collaboration mode, plugin recommendations, multi-agent),
- the user message with `AGENTS.md` and `<environment_context>` and its copy in `world_state`,
- the encrypted reasoning block (`encrypted_content`) and the input of the tool call in `p4`.

The character count of the start context therefore stays the same (checked against the originals when the files were
created: characters per block and JSON length of the tool list agree). Structure, keys, `content_item_kinds`,
`world_state` (`full`, state keys), `turn_context`, `token_usage_record` and all short fields are unchanged.

## Use in the tests

`codex_events` in `tests/fixtures.py` reads the stream or the rollout of a run as a list of events; its user is
`test_transcript_tools.py`. No test calls `codex`, `claude`, `sitzungsbeleg` or the network.
