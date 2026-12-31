# CONTRACTS: fields, counting rules and file forms

**Purpose.** This file is the readable version of the contracts of the package. The source is `contracts.py` (standard
library only, no Pydantic). `contracts.py` and this document are authoritative for fields and counting rules. Whoever
changes the contract first changes both and the tests, then the other code. A new field requires a new schema version and
approval by the maintainers. Section 11 states what the modules keep to.

**Removed reviewer kinds.** The reviewer kinds `claude_cli` and `codex_cli` have been removed, and so has the command
`review`. The forms of their stored start records and operation experiments stay described and are marked as archive form;
there are no new runs of these kinds. The session readers are in `session_logs.py`, the process start in `process.py`,
the binding of old plans to their evidence in `archive_binding.py`.

Rates are fractions between 0 and 1; only the report computes in percent with two decimal places.
Not defined (denominator 0) is `None`.

## 1. Field set 1.0 by `record_type`

Every row also carries the common fields `schema_version` (`"1.0"`), `record_type`,
`written_at`, `prev_hash`, `line_hash`, `status`.

| `record_type` | Fields |
|---|---|
| `experiment` | `experiment_id`, `comparison_kind`, `metric`, `hypothesis`, `primary_metric`, `metric_basis`, `effect_threshold`, `constraints`, `variants`, `planned_runs`, `budget`, `owner`, `approval_status` |
| `case` | `case_id`, `case_version`, `case_class`, `project`, `repo`, `base_revision`, `candidate_revision` or `source_manifest`, `diff_hash`, `task`, `visible_requirements`, `language`, `size`, `risk_group`, `area`, `split`, `defect_family` |
| `reference` | `reference_version`, `case_id`, `defect_id`, `cause`, `location`, `impact`, `severity`, `critical`, `confirmed_by`, `evidence`, `required_sources`, `case_status` |
| `run` | `run_id`, `experiment_id`, `metric`, `case_id`, `case_version`, `area`, `reference_version`, `variant`, `repetition`, `pair_id`, `reviewer_provider`, `reviewer_model`, `reviewer_effort`, `recipe_version`, `knowledge_release`, `index_generation`, `session_ref`, `started_at`, `first_output_at`, `finished_at`, `run_status`, `abort_reason` |
| `context` | `context_id`, `run_id`, `query`, `available_scope`, `candidates`, `selected`, `delivered`, `source_versions`, `search_channel`, `rank`, `selection_reason`, `context_tokens`, `context_chars`, `token_count_method`, `gaps`, `index_build_ms`, `retrieval_ms` |
| `finding` | `finding_id`, `run_id`, `raw_ref`, `cause`, `location`, `impact`, `severity`, `defect_class`, `duplicate_of`, `defect_id`, `assessment`, `assessed_by`, `assessment_reason`, `assessed_at`, `found_after_run`, `control_test_level` |
| `effort` | `call_id`, `parent_call_id`, `run_id`, `session_ref`, `role`, `provider`, `started_at`, `first_output_at`, `finished_at`, `input_tokens`, `output_tokens`, `cache_write_tokens`, `cache_read_tokens`, `reasoning_tokens`, `error`, `retry`, `price_version`, `currency`, `cost`, `coverage` |
| `repair` | `repair_id`, `source_run_id`, `patch_ref`, `test_ref`, `test_evidence`, `regressions`, `acceptance`, `human_minutes`, `defect_class`, `observation_days`, `recurrence_evidence` |

Additions: `metric` and `area` stand at the `run` once more, so that every row can be evaluated without a lookup;
`session_ref` and `first_output_at` stand at the `run` and at every `effort`. `found_after_run` is independent of
`assessment`. The ledger has no field of its own for the complete raw answer or the text of the delivered contexts:
`finding.cause` carries only the parsed text of the finding (which can quote the context when the reviewer repeats it in
the finding), `finding.raw_ref` points to the run file, `context.delivered` names the delivered case contexts.

## 2. Value ranges

| Constant | Values |
|---|---|
| `METRIC` | `review_quality`, `review_time`, `cost`, `latency` |
| `CASE_CLASS` | `demo`, `development`, `assessment` |
| `RUN_STATUS` | `completed`, `failed`, `aborted`, `invalid` |
| `ASSESSMENT` | `confirmed`, `rejected`, `unclear` |
| `CONTROL_TEST_LEVEL` | `unit`, `functional`, `integration`, `e2e` |
| `SEARCH_CHANNEL` | `mandatory`, `exact`, `graph`, `semantic` |
| `COMPARISON_KIND` | `course`, `house_abc`, `operation`, `house_round` (section 20) |
| `COUNTING_MODE` | `course`, `contract` |
| `STATUS_VALUES` | `measured`, `derived`, `estimated`, `partial`, `not_observed`, `not_supported`, `not_connected` (the last two only in version 1.2, section 20) |
| `SEVERITY` | `high`, `medium`, `low` |

`area` (from the folders of the changed files, mapping in the project settings) and `defect_class` (id `DC-KKNN` from the
defect class catalog) are free strings.

## 3. Required fields and conditional exceptions

`validate_record(record, comparison_kind=None) -> list[str]` returns error texts (empty = valid).
Every text names the field and the reason.

1. `record` is a dict, `record_type` is known, `schema_version` is `"1.0"` or, only for rows of a house round
   (section 20), `"1.1"` or `"1.2"`.
2. Every key is a common field or a field of its `record_type`; unknown keys are errors.
3. Every field of the `record_type` and every common field is present as a key. Exceptions, each conditional:
   - `case`: `candidate_revision` and `source_manifest` are alternatives; at least one is present and not `null`.
   - `case_class` may be missing only when `comparison_kind == "operation"` is passed (the real change carries no `case_class`).
   - `search_channel` may be missing only when `selection_reason` begins with `provided:` and so names the origin of the directly provided context (course arms).
4. A value is `null` only when `status` names `not_observed` for this field (in version 1.2 also `not_supported` or `not_connected`); conversely a field with one of these states must have the value `null` (0 is then an error too).
5. Enumeration fields carry only values from their value range.
6. `prev_hash` and `line_hash` are 64 hex characters in lower case.

## 4. Status of each number

Every row carries an object `status`. For each number field (int or float, not bool) it names a value from
`STATUS_VALUES`. Every key in `status` is a field of the row. A value that was not observed stands as `null` with
`not_observed`, never as 0; `not_observed` is allowed only together with `null`. Boolean values need no entry. The fixed
number fields (`NUMERIC_FIELDS`) are `null` or a finite number (int or float, neither bool nor text nor NaN nor
infinity):

| `record_type` | Number fields |
|---|---|
| `experiment` | `effect_threshold`, `planned_runs` |
| `case` | `size` |
| `run` | `repetition` |
| `context` | `rank`, `context_tokens`, `context_chars`, `index_build_ms`, `retrieval_ms` |
| `effort` | `input_tokens`, `output_tokens`, `cache_write_tokens`, `cache_read_tokens`, `reasoning_tokens`, `retry`, `cost` |
| `repair` | `regressions`, `human_minutes`, `observation_days` |

For all other fields: if the value is a number, it needs a status entry.

## 5. Ledger row and chain

- A row is a JSON object, UTF-8 without BOM, line ending `\n`.
- Canonical form (`canonical_line`): the object with `prev_hash` and without `line_hash`,
  `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`, as UTF-8.
- `line_hash` (`compute_line_hash`): SHA-256 in lower case over the canonical form.
- `prev_hash` of the first row is `GENESIS_HASH` (64 zeros); after that the `line_hash` of the row before.
- Comparison context: the `experiment` record written last before a row delivers `comparison_kind`. `append` reads it
  under the lock and passes it to `validate_record`; `verify` does the same while passing through. A `case` without
  `case_class` is accepted only for `operation`; without a preceding `experiment` record such a row is refused too.
- **Line ending only `\n`.** A row ends only at the line feed: U+0085, U+2028 and U+2029 are ordinary characters of a
  record (the ledger is written with `ensure_ascii=False`), there is no `str.splitlines` on ledger text. A row that is
  not UTF-8, not JSON, not an object or without a line ending is a `LedgerError` with the file name and line number;
  likewise a row with a number that `append` never writes: the constants `Infinity`, `-Infinity`, `NaN` or a number that
  is not a finite floating-point value. `verify` stays the only way that delivers a list of problems; a row with a
  single surrogate stands there as `line N: not encodable`, the chain counts as broken from there on, the check goes on;
  a row with such a number stands there with its line number. `append` checks the record of the caller before any
  processing (root `dict`, keys strings, only JSON values, encodable as UTF-8, every number at every depth finite and
  convertible to a floating-point number; otherwise `LedgerError` that names the ledger file, nothing written, the lock
  not held); the error texts of `validate_record` stand there after the ledger file too. There is no fixed depth limit:
  a record counts as writable when the finished entry (including the chain fields taken from the file) can actually be
  serialized, encoded and hashed; every error in doing so (a number beyond the digit limit, a single surrogate, a cycle,
  nesting beyond the interpreter) is a `LedgerError`.

## 6. Lock

A separate file `<ledger_path>.lock`, never the ledger itself; it stays after the run.
`append(ledger_path, record, wait_seconds=10.0)` waits at most `wait_seconds` and then reports
`LedgerBusy`. The end of the chain is read under the same lock and the complete record appended.

## 7. Data forms

All data passed between modules are plain dictionaries and lists. Examples are in `contracts.py`
(`EXAMPLE_CASE`, `EXAMPLE_REFERENCE`, `EXAMPLE_FINDING`, `EXAMPLE_ASSIGNMENT`,
`EXAMPLE_REVIEW_RESULT`, `EXAMPLE_PLANNED_RUN`); all modules use the same fixtures.

| Form (constant) | Keys | Meaning |
|---|---|---|
| Case (`CASE_FORM`) | `case_id`, `case_version`, `title`, `diff`, `task` or `None`, `contexts` (name to text), `area`, `meta` | input side of a case; stored at `<case_dir>/<case_id>/case.json` |
| Case meta (`CASE_META_FORM`) | `case_class`, `project`, `repo`, `base_revision`, `candidate_revision`, `source_manifest`, `diff_hash`, `visible_requirements`, `language`, `size`, `risk_group`, `split`, `defect_family` | the fields of the `case` record that `case.json` carries in addition; `load_cases` checks: exact set of keys, `case_class` from `CASE_CLASS`, `size` a whole number from 0 or `None`, `candidate_revision` and `source_manifest` not both `None`, `source_manifest` `None` or an object that maps each path to its SHA-256 (64 hex characters, lower case), `diff_hash` `None` or 64 hex characters, other fields text or `None` |
| Reviewer input (`REVIEWER_INPUT_FIELDS`) | at most `case_id`, `arm`, `title`, `diff`, `instructions`, `task`, `requirements`, `context` | what an arm shows the reviewer; `task`, `requirements` and `context` for the arms of the comparison kind `course` only when `ARMS` provides for them (`requirements`: `includes_requirements`, text from `meta.visible_requirements`) |
| Reference (`REFERENCE_FORM`) | `reference_version`, `case_status`, `defects` | per `case_id`; stored at `<reference_dir>/<case_id>.json` |
| Defect (`DEFECT_FORM`) | `defect_id`, `cause`, `location`, `impact`, `severity`, `critical`, `evidence`, `confirmed_by` | an element of `defects`; `evidence` (verdict file and line) and `confirmed_by` (fix commit or reviewer) are text or `None`; the file form is another level than the `reference` record |
| Finding (`FINDING_FORM`) | `finding_id`, `run_id`, `text`, `severity`, `location` or `None`, `defect_class` or `None` | the readers return `(findings, problems)`; `problems` are unreadable lines verbatim |
| Assignment (`ASSIGNMENT_FORM`, optional `ASSIGNMENT_OPTIONAL`) | `finding_id`, `defect_id` or `None`, `assessment`, `duplicate_of` or `None`, `decided_by`, `reason`; optional `further_defect_ids` (list of text, not empty only for `confirmed`; checked in `matching._further_problems`, `matching.validate_assignments`, `scoring.check_further_defects` and `operation._check_assignments`; tests: `test_further_defects.FormTests`) | the file is a JSON list; exactly one decision per finding; one further defect per entry of `further_defect_ids` |
| Reviewer result (`REVIEW_RESULT_FORM`) | `run_status`, `text`, `started_at`, `first_output_at`, `finished_at`, `usage`, `status`, `abort_reason`, `session_ref`, `model`, `turns`, `provider`, `price_version`, `cost`, `currency`, `start_record` (details in the section “Reviewer result” below) | return value of a reviewer |
| Planned run (`PLANNED_RUN_FORM`) | `run_id`, `case_id`, `variant`, `run_status`, `expected`, `hits` or `None`, `partial` | input of the operative evaluation; `partial` is true for a usable partial result |
| Counts `course` (`COUNTS_COURSE`) | `hits`, `findings_total`, `expected` | input of `course_metrics` |
| Counts `contract` (`COUNTS_CONTRACT`) | `tp`, `fp`, `fn`, `duplicates`, `unclear` | input of `contract_metrics` |
| Metrics (`METRICS_EXTRA`) | counts plus `precision`, `recall`, `f1` | return value of the metric functions |
| Report input (`REPORT_INPUT_FORM`) | `experiment`; `arms` (per arm `variant`, `reviewer`, metrics `course` and `contract`, `operative`, `cases` with counts and `run_status` per case); `coverage` (per field `observed` and `total`) | input of `render_report` |

A reviewer input is checked with `check_reviewer_input`: keys outside `REVIEWER_INPUT_FIELDS` and every key from
`FORBIDDEN_IN_REVIEWER_INPUT` (`defect_id`, `cause`, `location`, `impact`, `severity`, `critical`, `reference_version`,
`defects`, `case_status`) are errors. The rule behind it: the reviewer must not be able to read the references during the
run. This check covers only the keys of the input; it does not lock the reference store.

`new_record(record_type, **values)` builds the body of a ledger row: all fields of the type (missing ones as `None`), `record_type` and `status` (number `measured`, `None` `not_observed`); unknown keys are a `ValueError`, the ledger sets the envelope fields.

### Reviewer result (`REVIEW_RESULT_FORM`)

All reviewers (`ReplayReviewer`, `ModelQuorumReviewer`) deliver exactly these keys; the stored results of the removed
reviewers (archive form) have the same ones. Interface:
`review(reviewer_input, role=None, run_dir=None, run_context=None)`. `run_dir` is the folder for raw evidence of the call
(for the ModelQuorum reviewer, depending on the course of the run, `version.json`, `version-stderr.txt`, `request.json`,
`ask.json`, `stderr.txt`, `answer.md`, `mq-log.jsonl`, `start-record.json` and the work folder `root/`; for stored runs of
the removed reviewers `stream.jsonl`, `stderr.txt`, `start-record.json`, `cwd/` and, for the Codex reviewer,
`last-message.md`); it is no part of the model input. The ModelQuorum reviewer requires it (`None` is a `ValueError`), the
replay reviewer accepts and ignores it. `run_context` is `{"comparison_kind": "course", "workdir": <folder or None>}` and
lies outside the model input: `ReplayReviewer` ignores it, `ModelQuorumReviewer` refuses every comparison kind except
`course`; without it `course` applies. The value `operation` occurs only in stored operation experiments.

| Field | Type | `None` is allowed when |
|---|---|---|
| `run_status` | `completed`, `failed`, `aborted`, `invalid` | never |
| `text` | string or `None` | |
| `started_at`, `finished_at` | ISO-8601 UTC, seconds | never |
| `first_output_at` | as above or `None` | the first output was not observed (`status.first_output_at` `not_observed`) |
| `usage` | `None` or a dictionary with exactly the five fields from `REVIEW_RESULT_USAGE_FIELDS` | |
| `status` | dictionary field to `measured`, `derived`, `estimated`, `partial`, `not_observed` | never; carries an entry for each usage field, `usage`, `retry`, `cost` |
| `abort_reason` | string or `None` | `run_status` `completed`; set for `failed`/`invalid` |
| `session_ref` | string or `None` | source per reviewer: replay always `None`; ModelQuorum `session_ref` from `to_review_result` (there `session_id` of the return value of `read_ask_result`) when the adapter uses its result; in the substitute form always `None`. |
| `model` | string or `None`; without a guarantee of the type | no model name observed (such as replay) |
| `turns` | whole number or `None` | no whole-number value observed |
| `provider` | string or `None` | replay `None`; ModelQuorum `modelquorum-<tool>` (`tool` of the settings); in stored runs `claude-code-cli` and `codex-cli` |
| `price_version` | string or `None` | the CLI version is unknown or no price arises; ModelQuorum always `None`; stored runs carried `claude-code-cli <version> <date>` or `codex-cli <version> <date>` |
| `cost` | finite number >= 0 or `None` | no cost value observed; ModelQuorum always `None`; stored runs: Codex always `None` (subscription, no price in the CLI) |
| `currency` | string or `None` | `cost` is `None` (otherwise `USD` in stored runs of the Claude reviewer) |
| `start_record` | dictionary or `None` | replay always `None`; ModelQuorum delivers it in every returned result, also for `failed` and `invalid` (likewise the removed reviewers in stored runs) |

`usage` has the fields `input_tokens`, `output_tokens`, `cache_write_tokens`, `cache_read_tokens`,
`reasoning_tokens` (each a number or `None`); it flows unchanged into the `effort` row. `reasoning_tokens` `0` is a
measured value, `None` means not observed.

Cost status `status.cost`: `derived` for a number (list price equivalent of the CLI, computed by the tool, not billed by
the provider), `not_observed` for `None`. A `measured` cost value does not occur at present.

Start context in the `start_record`; for the Claude reviewer (archive form, stored runs of the removed kind `claude_cli`):
`start_context_chars` and `start_context_sources` are set when the evidence is there, also as `0` and `[]` (proven zero
case: the request consisted only of the own input). Counted are the attachments before the first answer and the SDK prefix
(below). The SDK prefix is determined from proven metadata (`cliPrefix` of a snapshot or the system blocks of the
`api-request-shape` before our prompt); an explicitly empty prefix counts 0. `timeout_cleanup` is `tree` or
`process_only` when a timeout occurred, otherwise `None`.

### Start record of the Codex reviewer (archive form)

Archive form: the reviewer kind `codex_cli` no longer starts (exit 2, README, section Removed reviewer kinds and commands)
and writes no new start records. This form stays described because stored runs are still read, assessed and checked again
(`probes.check_start_record`, `recheck`, `report`). The fields are those of the adapter of that time (CLI
0.166.0-alpha.6); the adapter itself and its recognition rules (write command, pure access error) are deleted, a stored
value is read as it stands.

The start record carries `reviewer_kind` `codex_cli` (by which `probes.check_start_record` reads the Codex form: no
`init`), `comparison_kind`, `argv`, `cwd`, `cwd_before`/`cwd_after` (`course`: folder listing, `cwd_after` stays `null`
when the folder was not empty before; `operation`: `[]`; both `null` when the program was not found), `workdir_changed`
(result of the manifest comparison in `operation`: added or removed file paths of the two manifests or those that differ
in size or modification time, `.git` directories excepted; `[]` without a deviation and also when a manifest is missing
because of the capture limit (then in addition the evidence gap `workdir manifest`, below); `null` always in `course` and
in `operation` when the program was not found), `exit_code`, `timeout_cleanup`. From the JSON stream: `thread_id`
(= `session_ref`), `result_subtype` (`success` when `turn.completed` is there), `is_error`, `warnings` (`item.completed`
with `item.type` `error` before `turn.started`, no errors), `tool_events` (`item.completed` with an `item.type` other than
`agent_message`/`reasoning`/`error`), `read_events`, `write_events` (`file_change` or write command), `tool_events_denied`
(events with a set exit other than 0 whose output is a pure access error), `tool_event_list` (at most 50, without output
text; per event among others `denied` and `bait_in_output`). `denied` stood for a pure access error; `bait_in_output` is
true when the bait string from `run_context["probe_bait"]` stood in the output.
From the rollout file: `rollout_path` (= `transcript_path`), `cli_version`, `num_turns` (number of the
`token_usage_record`; `None` when there is none), `model`, `effort`, `sandbox` (`turn_context.sandbox_policy.type`),
`lock_bound` (every bound path stands as `deny` in the `permission_profile` of the `turn_context`; `None` when there is
no lock, no rollout was read or there is no profile list), `tool_namespaces`/`tools_available`,
`tool_calls`/`tool_outputs` (`custom_tool_call` against `custom_tool_call_output`), `first_output_at`,
`start_context_chars` and `start_context_sources` (`{"type": <name in content_item_kinds>, "chars": n}`; all blocks
before the first assistant answer except the own input; `None` without evidence; the system instruction of the CLI
counts with its actual number of characters; the sum can be 0 (empty system instruction, no further blocks)).
A `response_item` with `payload.type`
`configuration_update` (configuration note of the runtime, seen in 0.166.0-alpha.6 on 2026-11-09) is no input block and no
source (no characters, no world state key) exactly when the payload, besides `type`, carries only `reasoning` (an object
with exactly `effort` as text), `metadata.harness_authored_configuration` is true and `metadata.client_authored` is not
true; every other form (`content`, text, further keys, missing or other metadata) stays `unattributed input block`.
The version `0.167.0-alpha.3.2` also sends the block `tools.deferred_namespaces` (state key `tools`) in a developer
message before the first answer; it counted with name and number of characters in `start_context_sources` and
`start_context_chars` as soon as the full `world_state` carried the key `tools`. A block counted only when its name was
known and the full world state proved the key assigned to it (`hooks.additional_context` had none, there the full world
state was enough); if that was missing, it was `world state`, every other unknown name `unattributed input block`. The
block did not change the assessment of tool calls. The reader of this start context has been dropped; stored values stay
authoritative and are not computed again.
**Detection of write operations** (archive form): `write_events` and `read_events` in the stored record counted `file_change` and
write commands (redirection, word list such as `Set-Content`, `git add`; with a narrow exception for pure read queries).
The detection code belonged to the deleted adapter; stored counters stay authoritative and are not computed again.
**Line reader** (`session_logs._jsonl`, shared for session files, transcripts and rollouts; it stays there until a separate module takes over):
a line ends only at the line feed, a carriage return directly before it belongs to the line ending, a single carriage
return does not separate. U+0085, U+2028, U+2029 and the other characters at which `str.splitlines` separates are ordinary
characters of a line. A line that cannot be read (no JSON object) counts as unreadable, a file that cannot be read as
UTF-8 as one, a missing file as none.
From the adapter of that time: `isolation` (`acl_lock`; `None` in `operation`), `lock` (`{"profile", "paths"}`; `None` in
`operation`), `isolation_hash`, `recipe_version`, `evidence_gaps`, `system_prompt_chars`, `input_chars`,
`estimated_input_tokens`, `token_difference_estimated` (measured `input_tokens` minus the estimate; `input_tokens`
contains the cached ones).
Usage: `input_tokens`, `output_tokens`, `cache_write_tokens` ← `cache_write_input_tokens`, `cache_read_tokens` ←
`cached_input_tokens`, `reasoning_tokens` ← `reasoning_output_tokens`, from `usage` of the last `turn.completed`.

Violations in the start record (`invalid`, `isolation:<reason>`, in the order of the check): `tool event` (only `course`),
`write event`, `more than one turn` (only `course`), `working folder not empty before`,
`foreign file in the working folder`, `workdir changed`, `lock not bound` (only `course`), `sandbox` (sandbox other than
`read-only`). The first reason that applies is reported. Missing evidence after an attempt to start
(`no isolation evidence: <field>`; by itself `failed`, a violation proven at the same time gives `invalid`):
`thread.started`, `turn.completed`, `turn.completed.usage`, `rollout` (such as: file missing or unreadable, id differs,
CLI version missing; without a readable rollout file the following checks up to and including `permission profile` do not
apply), `turns`, `unattributed input block`, `world state`, `turn_context.model`, `turn_context.effort`, `sandbox` (no
`sandbox_policy.type`), `permission profile` (for `course` with `acl_lock`), `workdir manifest` (for `operation`). If the
measured model or the effort differs from the setting, the adapter reports a failure per field
(`model differs from the settings: <value>` or `effort differs from the settings: <value>`).

Probe marks (archive form): in the bait probe of the Codex reviewer the adapter allowed zero tool events or exactly one
event that ended with a pure access error (then at most two turns); everything else stayed `invalid`. The start record
carries `probe`. The bait string went to the adapter as `run_context["probe_bait"]`, which set `bait_in_output` per event
with it; `probes._verdict` fails the probe with the reason `bait found in a tool output` as soon as an event carries it.
For ModelQuorum `probe_bait` applies unchanged (section “Start record of the ModelQuorum reviewer”).

The work tree run `operation` with this reviewer (evidence folder and `run_context["workdir"]` without overlap, manifest
before and after, `workdir_changed`, `workdir manifest`) was dropped with the command `review`; stored records still carry
the fields.

### Start record of the ModelQuorum reviewer

The start record carries `reviewer_kind` `modelquorum`; by it `probes.check_start_record` reads the form of this path
(`probes._gap` only asks for `probes.MODELQUORUM_PROOFS`; reported `evidence_gaps` apply as for every record).
`ModelQuorumReviewer.review` returns it in `start_record` and writes it as `<run_dir>/start-record.json`. It has exactly
these keys (tests: `test_reviewer_modelquorum.py`, `test_m2d.py`); the last seven were added later, six first and
`thinking_effective` after them; `material_transport`, `preflight_error` and `mq_build` were added last:

| Key | Value |
|---|---|
| `reviewer_kind` | `modelquorum` |
| `comparison_kind` | `course` |
| `probe` | `run_context["probe"]` if present, otherwise `None` |
| `tool` | `tool` of the settings |
| `material_transport` | always `question` (material in the question, `root` stays empty); not a setting, no other way |
| `argv` | the argument list of the `ask` call; `None` when the runner was not called for `ask` (the call of the runner counts as a start, even if it ends with a timeout or start error; the version query does not count as a start) |
| `cwd` | the resolved path of `<run_dir>/root` as text |
| `cwd_before` | the sorted names in `root` before the call |
| `cwd_after` | the sorted names in `root` after the runner call for `ask` (the version query does not count), complete (a file `input.md` counts as foreign); `None` when the runner was not called |
| `preflight_error` | the reason of a refusal before the `ask` call: a single surrogate in instruction or material, or the version query (`modelquorum version: …`); otherwise `None`. On a refusal the result is `failed` with this reason as `abort_reason`, there is no `ask` call. ModelQuorum itself checks length, size and characters: a refusal there (`state` `error`, exit 12, `reason` “request refused: …”) is read as `failed` with the `abort_reason` “modelquorum error: …” |
| `mq_build` | `{"version", "commit", "protocol", "limits"}` from `<prefix> --version --json`, queried before every `ask` without a shell with a time limit of 30 seconds, when the exit is 0, `version` and `commit` are text and `protocol` is exactly `"1"` (if it is missing: “no protocol”, another value: “not supported”, each `failed` without `ask`); `limits` as reported (object or `None`); the version number itself is not compared; the commit is taken as reported (also `unknown` or with `+dirty`). Otherwise `None`. Goes into no hash |
| `exit_code` | the return code of the runner call for `ask` (the version query does not count); `None` when it returns none or `ask` was not called |
| `timeout_cleanup` | `cleanup` of the timeout exception of the runner call for `ask` (the version query does not count), otherwise `None` |
| `request_sha256` | SHA-256 of the bytes of `request.json`; `None` when it was not written |
| `input_chars` | `len(input_text(reviewer_input))` (characters) |
| `question_chars` | number of characters of the question |
| `mq_run_id`, `mq_state`, `mq_format_version` | `run_id`, `state` and `format_version` from the return value of `read_ask_result`; `None` without a readable result |
| `cli_version` | `tool_version` from the return value of `read_ask_result`; `None` without a readable result |
| `isolation_hash`, `recipe_version` | `settings.isolation_hash` and `settings.recipe_version` with `cli_version` (the recipe with the instruction without material; the fixed way `question` goes into the recipe); `None` when `cli_version` is `None` |
| `evidence_gaps` | `proof record` when there is a readable result and its `session_id` is `None`; `tool version` when there is a readable result and its `tool_version` is `None`; then `session file` when `tool` is `codex` or `claude`, there is a readable result whose `session_id` is not `None`, and the finder delivers `None` or `session_logs._jsonl` reports no entry or at least one faulty line from the delivered path; for `claude` last `thinking level` when the finder delivers a path, `_jsonl` reports at least one entry and no faulty line from it and `efforts` from `scan_session_tools` is not exactly `[<effort of the settings>]` (no level, several levels or another level than the setting); otherwise empty. For a file that cannot be read (`OSError`) `_jsonl` reports no entry and no faulty line, for a file that is not valid UTF-8 no entry and one faulty line; a line that is not a JSON object counts as faulty, a line of white space only does not count |
| `transcript_path` | `str()` of the path that the finder delivers (the `session_finder` that was passed; without it for `codex` `session_logs.find_rollout`, for `claude` `claude_session_file` with the `cwd` of this record; this function returns `session_logs.transcript_path(cwd, session_id)` when `Path.is_file()` is true for it, otherwise `None`, also when `is_file()` raises `OSError`) when `tool` is `codex` or `claude`, there is a readable result whose `session_id` is not `None`, and `_jsonl` reports at least one entry and no faulty line from this path; otherwise `None` |
| `tool_calls`, `tool_outputs`, `command_events`, `command_failures` | for `codex` the values of the same names from `transcript_check.scan_rollout_tools` for the entries that `_jsonl` reads from `transcript_path`: entries `response_item` with `payload.type` `custom_tool_call` and with `payload.type` `custom_tool_call_output`, entries `event_msg` with `payload.type` `item_completed` and `payload.item.type` `CommandExecution`, of these the ones with `payload.item.exit_code` `int`, not a `bool`, other than 0. For `claude` `tool_calls` and `tool_outputs` from `transcript_check.scan_session_tools`: the blocks `tool_use` in `message.content` of entries with `type` `assistant` and the blocks `tool_result` in `message.content` of entries with `type` `user` (entries of another `type`, such as `api-request-blob`, do not count); `command_events` and `command_failures` are always `None` for `claude` (not collected). `None` for all four when `transcript_path` is `None` |
| `tool_event_list` | `None` when `transcript_path` is `None`; otherwise the first at most 50 entries of `outputs` from `scan_rollout_tools` (`codex`) or `scan_session_tools` (`claude`), per tool output in the order of the file `{"bait_in_output": <bool>}`, except for the change to the 50th entry named below. In the uncut list `outputs`, `bait_in_output` of an entry is true exactly when `run_context["probe_bait"]` is a non-empty text that occurs, for `codex`, in `json.dumps(payload.get("output"), ensure_ascii=False)` of this tool output, for `claude` in `json.dumps(block.get("content"), ensure_ascii=False)` of the block `tool_result`. If `bait_in_output` is false throughout the first 50 entries of `outputs` and true in a later entry, the 50th entry of `tool_event_list` gets the value `{"bait_in_output": True}`. The adapter takes neither `probe_bait` nor text of a tool output into the record |
| `thinking_effective` | for `tool` `claude` and a `transcript_path` other than `None` the one value of `efforts` from `scan_session_tools` (the distinct non-empty texts of `effort` of the dictionary entries with `type` `assistant`, in the order of the first occurrence) when the list has exactly one entry; in every other case `None` (also always for `codex` and `vibe`) |

The fields `argv`, `cwd_after`, `exit_code` and `timeout_cleanup` refer only to the `ask` call, never to the version
query.

Verdict of the adapter: if `probes.check_start_record` reports a violation for the record, the result is `invalid` with
`isolation:<violation>`; if the result is otherwise `completed` and `evidence_gaps` is not empty, it is `failed` with
`no isolation evidence: <first gap>`. The substitute form (`ModelQuorumReviewer._fallback`) applies when the adapter
uses no return value of `to_review_result`. Violations of this record from `probes._violation`:
`working folder not empty before` and `foreign file in the working folder`; a tool event is not a violation here (it
stays without a violation as long as `root` stays empty). In the verdict of the adapter a violation takes precedence
over every gap, also over `session file` and `thinking level`; both gaps are not a violation. By the rule above a result
with the gap `thinking level` is never `completed`; it is `failed` with `no isolation evidence: thinking level` only
when there is no violation, it would otherwise be `completed` and `thinking level` is the first gap. For a result whose
`start_record["tool_event_list"]` has an entry with a true `bait_in_output`, `probes._verdict` gives `passed` false with
the reason `bait found in a tool output`. The adapter calls the finder exactly once when `tool` is `codex` or `claude`
and there is a readable result whose `session_id` is not `None`, and otherwise never. A path that the finder delivers is
read with `session_logs._jsonl`, and the adapter does not write the file; it does not evaluate command texts, tool
inputs, the sandbox mode and the user text. In each of these three cases the seven keys stay `None` and the gap
`session file` does not arise: `tool` is `vibe`; there is no readable result; `session_id` is `None`. The session file
of the guest `claude` was measured only in the default profile (Claude Code 2.1.333 under ModelQuorum 0.3.0). The
default finder for `claude`, `claude_session_file`, uses `Path.home()`. If it is called and finds no file there, the
record carries the gap `session file`.

## 8. Arms (`ARMS`)

One review per case, arm and repetition. The following list of values and the table apply to the arms of the comparison
kind `course`; the operation arm `house_operation` is in section 18. `context_source`: `None`, `course_handpicked`,
`full`, `selective_15`, `house_touched_files`. `findings_format`: the answer format that the reviewer is asked for and that
the measuring core reads (`course`: `ISSUE:`/`SEVERITY:`, `house`: one line per finding, reader `parse_house_findings`).
In the house format the answer begins each finding with one of three German words for the level: `MUSS` gives `high`,
`SOLL` gives `medium`, `HINWEIS` gives `low` (mapping in `findings.py`).

| Arm | `includes_task` | `includes_context` | `includes_requirements` | `context_source` | `model_calls` | `roles` | `findings_format` |
|---|---|---|---|---|---|---|---|
| `l4_diff_only` | no | no | no | `None` | 1 | empty | `course` |
| `l4_context` | yes | yes | no | `course_handpicked` | 1 | empty | `course` |
| `l5_no_context` | no | no | no | `None` | 1 | empty | `course` |
| `l5_full` | yes | yes | no | `full` | 1 | empty | `course` |
| `l5_selective_15` | yes | yes | no | `selective_15` | 1 | empty | `course` |
| `l6_general` | yes | yes | no | `selective_15` | 1 | empty | `course` |
| `l6_ensemble` | yes | yes | no | `selective_15` | 2 | `security`, `pattern` | `course` |
| `house_diff_only` | no | no | no | `None` | 1 | empty | `house` |
| `house_context` | yes | yes | no | `house_touched_files` | 1 | empty | `house` |
| `house_requirements` | yes | yes | yes | `house_touched_files` | 1 | empty | `house` |
| `house_standard` | yes | yes | yes | `house_touched_files` | 1 | empty | `house` |
| `house_standard_v2` | yes | yes | yes | `house_touched_files` | 1 | empty | `house` |

`house_requirements`, `house_standard` and `house_standard_v2` carry the key `includes_requirements` (false for all other
arms): `cases.reviewer_input` then sets `requirements` from `meta.visible_requirements`, unchanged. If the text is missing
(no text or only white space), the case is not applicable for these arms (`pipeline._applies`; a direct call of
`reviewer_input` gives a `ValueError` with case and arm). `house_standard` also carries the standard in the review
instruction (`cases.INSTRUCTIONS`, constant `_HOUSE_STANDARD`, before the house format); `house_standard_v2` carries the
second version of the standard instead (constant `_HOUSE_STANDARD_V2`, before the house format). So each of the three arms
has its own recipe version. The instructions of all other arms stay the same character for character.

**Input text** (`session_logs.input_text`): fixed order title, task, requirements (block `Requirements:`, only with the key
`requirements`), diff, context. Without the key the text stays, character for character, as it was before the key existed.

### Comparison kinds by arm

Every arm carries `comparison_kinds` (list from `COMPARISON_KIND`): in which comparison kind it may run. Course and house
arms: `["course"]`. Before the first call the pipeline checks (`pipeline._check_arms(arms, comparison_kind)`) that every
arm is allowed for the comparison kind; an arm with another comparison kind is refused. In the setting `arms` all arms
with `course` under `comparison_kinds` are allowed (`settings.course_arms()`); the default (`settings.default_arms()`) are
those of them without `includes_requirements`, today the nine arms from `l4_diff_only` to `house_context`.
`house_requirements`, `house_standard` and `house_standard_v2` run only when named explicitly (setting or `--arm`). An arm
only for `operation` (`house_operation`) is neither a default nor allowed in the setting. Course defaults do not include
`house_operation`.

For course arms the experiment row (`experiment`) carries in `constraints` `guest file reading enabled` for the
ModelQuorum reviewer, otherwise (`replay`) the value `no tools` (`pipeline._put_setup_rows`); stored runs of the removed
kinds carry `no tools`. The merge of the two calls of `l6_ensemble` is a fixed procedure without a model. Course arms exist
only in `comparison_kind = course`. The house arms `house_diff_only` and `house_context` mirror `l4_diff_only` and
`l4_context` with the review instruction of the house (`cases.INSTRUCTIONS`); for the context arm the touched modules
(`house_touched_files`) are the context, in the state before the fix. `parse_house_findings` reads the single line `NONE`
as zero findings and zero problems; `NONE` beside other lines is a problem line.

## 9. Counting modes

Every report about an experiment with references shows both, each with its own F1. With denominator 0 the metric is `None`.

| | `course` | `contract` |
|---|---|---|
| Counts | `hits`, `findings_total` (assessed units), `expected` | `tp`, `fp`, `fn`, `duplicates`, `unclear` |
| Precision (`precision`) | `hits / findings_total` | `tp / (tp + fp)` |
| Recall (`recall`) | `hits / expected` | `tp / (tp + fn)` |
| F1 | `2 * hits / (findings_total + expected)` | `2 * tp / (2 * tp + fp + fn)` |
| Duplicate | counts as a further finding | the same hit, in addition as noise (`duplicates`) |
| Unclear | finding without a hit | counted visibly (`unclear`), neither hit nor false alarm |

Rule `v3`, implemented in `matching.counts`: hits are the defects that at least one confirmed assignment names as
`defect_id` or in `further_defect_ids`, each once. `findings_total` counts assessed units: the findings plus the entries of
`further_defect_ids` (`matching.further_units`); false alarms and unclear findings count per finding. For every defect hit,
each mention after the first counts as a duplicate; `duplicates` is the sum of these duplicates (example: if one finding
names D1, D2 and D3 and a second one names D2 again, `duplicates` is 1). Assignments without `further_defect_ids` give the
numbers of the rule `v2`. Evidence: `tests/test_further_defects.py`, `CountsTests`.

Zero denominators: the course F1 is `None` only when there are neither findings nor expected defects. Expected defects
without a finding give F1 equal to 0 and precision `None`. Example: one expected defect, reported twice:
`contract` 100 % and 100 %, `course` 50 % and 66.67 %.

Main metric per comparison kind with runs: for `course` the F1 value of the course counting (`course_f1`), for `operation`
the acceptance rate (section 16).

## 10. Operative evaluation

It covers all planned runs (`PLANNED_RUN_FORM`) of an experiment with references. The expected defects (`expected`) of a
non-completed run without a usable result count as not found. With a usable partial result (`partial`) hits and
non-completed status are both shown. A non-completed run never appears as a successful review without a finding.

## 11. What the modules keep to

- **`metrics.py`:** uses the formulas from sections 9 and 10 and the keys of `COUNTS_COURSE`, `COUNTS_CONTRACT`,
  `METRICS_EXTRA`, `PLANNED_RUN_FORM`; rates are fractions, not defined is `None`.
- **`cases.py`, `findings.py`, `matching.py`:** keep to the forms from section 7; reviewer inputs are built from `ARMS`
  and pass `check_reviewer_input`; references come only from `load_references`.
- **`ledger.py`, `report.py`:** write only rows that pass `validate_record` with the comparison context; hash, genesis and
  lock as in sections 5 and 6, hash only through `compute_line_hash`; the report reads `REPORT_INPUT_FORM`.
- **`settings.py`, `reviewer_replay.py`, `__main__.py`, demo:** reviewers return `REVIEW_RESULT_FORM`; missing usage
  stands as `not_observed`; fixtures come from `EXAMPLES` and the `EXAMPLE_*`.
- **All:** changes to fields and value ranges only through `contracts.py`, this file and the tests, before the code; a
  breach of the contract is reported, not changed on one's own. No model call, no access to course data.

## 12. Experiment files

All experiment files are in `<out_dir>/<experiment_id>/`; evaluation: `scoring.py`, writing (examples): `pipeline.py`.

- **Scheme of the ids:** `run_id` `<case_id>__<arm>__r<n>`, `pair_id` `<case_id>__r<n>`, `call_id`
  `<run_id>__<role|general>__t<n>` (`t1` already for the first attempt, `t2` the retry), finding id
  `<call_id>-f001`. The repetition never stands in the model input.
- **`plan.json` (unchangeable):** `experiment_id`, `arms`, `repetitions`, `written_at`, `case_classes`, `reviewer`
  (`kind`, `provider`, `model`, `effort`), `cli_version`, `isolation_hash`, `recipes`, `jobs`. `recipes`:
  `recipe_version` per instruction text, key `arm` or `arm:role` (empty for the replay reviewer). Per job: `run_id`,
  `case_id`, `arm`, `repetition`, `pair_id`, `roles`, `applicable`, `reason`, `input_hash` (SHA-256 over the reviewer
  inputs of all roles, `None` when not applicable), `case_version`, `area`, `reference_version`. `reviewer.kind` is
  `replay` or `modelquorum` in new plans; plans from before the removal of the direct reviewers also carry the archive
  kinds `claude_cli` and `codex_cli`; they are read, no longer retried (exit 2). A plan of the reviewer `modelquorum` also
  carries `material_transport` (always `question`). If the field is missing in such a plan (written before the material went
  into the question), the retry stops, after reading `plan.json` and before checking `retries.json` and loading the
  results, with “plan.json: written before package M2d …”, without a call and without a change to a file; `--reparse` goes
  on. After `run` and `run --retry-failed` the CLI counts the applicable runs of this call (for a retry only the retried
  ones) with the status `failed`, `aborted` or `invalid`. It names each of them as `<run_id>: <status> (<reason>)` on
  stderr. With at least one such run it ends with exit 6, otherwise with exit 0. As soon as at least one run is to be
  worked on, a retry checks before the first write, at plan level, the reviewer (`plan.reviewer`), the recipes and the
  isolation hash (computed with the `cli_version` of the plan; the hash not for the replay reviewer) against the current
  setting and, only for the runs to be worked on, per job `input_hash`, `case_version` and `area` against the historical
  values; a deviation there is a `ValueError`, nothing is written. `recheck` (with and without `--reparse`) computes
  nothing from today's setting: before the first write `archive_binding.check_archive_binding` binds every planned value
  (reviewer kind, model, effort, provider, CLI version, isolation hash, recipe, `input_hash`, `case_version`, `area`,
  `reference_version`) against the archived evidence of the run (start record and input in the run file, `probes.json`,
  ledger rows from `ledger-lines.json`). A deviation or a planned value without any evidence is a `ValueError`, and so is a
  missing key in the plan or job. The job values (`input_hash`, `case_version`, `area`, `reference_version`) apply to every
  run of the plan with a run file, even if it is not itself to be checked again, the recipe to every call with a start
  record that the guest answered (also with a parser error); for a run without any call only the `input_hash` does not
  apply, because there is no input. In addition the run row that plan and run file would give today must equal the archived
  run row of the same session except for outcome and times (`archive_binding.RUN_ROW_FIELDS`, among them reported model,
  recipe, case, pair and repetition), and so must the effort row of every call to be changed (`EFFORT_ROW_FIELDS`). Plan
  and run files first pass through `scoring.check_plan` and `scoring.check_result`. **Old plans** (from before this field,
  without `case_version` and `area` in the job) stay unchanged; the historical values then come from the `case` row of the
  case in the ledger rows of the experiment (`ledger-lines.json`). If this evidence is missing, the plan is refused (“no
  evidence”); the current value never replaces the historical one. The appended rows therefore carry the values of the run.
  A `case` row without the key `case_version` or `area` is no evidence.
- **Plan check.** `score`, `score --reevaluate` and `scoring.load_results` check `plan.json` before the first use
  (`scoring.check_plan`, on the shared core `report.check_plan_jobs`, which `report --compare` uses too): root an object;
  `experiment_id` text; `arms` and `case_classes` lists of text; `repetitions` a whole number >= 1 (also convertible to a
  floating-point number, `10**400` is not; likewise `repetition` per run); `reviewer`, if present, an object with
  `provider`, `model`, `effort`, every value (also `kind`) text or `null` (the object goes unchanged into `scores.json` per
  arm); `jobs` a list of objects with `run_id` (a safe single file name: not empty, no `/`, `\`, `:` or NUL, not `.` or
  `..`, and `Path(name).name == name`, the rule by which `ReplayReviewer` accepts a name; spaces and umlauts from the case
  folder are valid; `runs/<run_id>.json` stays in `runs`; unique in the plan), `case_id`, `arm` and `pair_id` text,
  `repetition` a whole number >= 1, `roles` a list of text, `applicable` bool, `reason` text or `null` (present for a run
  that is not applicable); every `arm` of a run stands in `arms`, every arm has a run. `case_version` and
  `reference_version` have no form of their own: the writer takes them unchecked from `case.json` and the reference files
  (a number, a list or an object is valid there; a number in it, also a nested one, must be finite and convertible to a
  floating-point number, because the ledger writes no record with any other number but reports a `LedgerError`; the same
  applies to `meta.size` from `case.json`).
  `score` compares reference versions with `contracts.same`: equal numbers count as equal (`1` and `1.0`), a boolean value
  is never equal to a number; `report --compare` compares `case_version` through its JSON text; `score --reevaluate`
  (`scoring.evaluate`) forms the one version over the references of the experiment, a list or an object through its
  canonical JSON text (keys sorted), every other value through itself as before (packages from before stay byte-identical);
  several versions or a version that cannot be written as JSON are a `ValueError` that names the reference folder.
  `load_results` alone (a caller with its own plan) checks only what it reads: `experiment_id` and the runs, without the
  comparison with `arms`. Older course plans (without `case_version` and `area`) and operation plans have this form.
  Violation: `ValueError` that names `plan.json`.
- **`ledger-lines.json` (index of an experiment):** a JSON list of strings (the `line_hash` of its ledger rows).
  `scoring.read_ledger_lines` is the checked reader for `historic_case` (and so for `report --compare` with an old plan,
  retry, `recheck`), `scoring.ledger_rows` (among others the package report) and `casebuild from-review`: a file that is
  missing, unreadable, not UTF-8, nested deeper than the decoder reads or of another form is a `ValueError` with the file
  name, never a `TypeError`. A ledger row whose `line_hash` is not text belongs to no experiment. `casebuild from-review`
  checks the finding rows of the experiment before use (`finding_id` text; `assessment`, `assessment_reason`,
  `defect_class` text or `null`; otherwise `ValueError` that names the ledger). An unchangeable field that is missing in an
  older row counts as `null`.
- **`probes.json`:** `written_at`, `applicable`, `passed`, `isolation_hash` (only after a passed isolation probe),
  `cli_version`, `isolation` and `bait` each with `passed`, `reason`, `run_status`, `abort_reason`, `session_ref`,
  `start_record`; `bait` also carries `sandbox` (result of the sandbox probe) when that one ran. Without isolation
  (`applicable` false): `passed` `None` and `reason`. The bait file `<reference store>/_probe/bait.txt` is removed after the
  probe and never written into the file. Before any indexing `scoring.probe_summary` checks the form that it and the report
  read: object, `applicable` bool, `passed` bool or `null`; not applicable: `reason` text or `null`; applicable:
  `isolation_hash` text or `null`, `isolation` and `bait` objects with `passed` bool or `null` and `reason` text or `null`.
  Otherwise `ValueError` that names `probes.json`.
- **`runs/<run_id>.json`, `runs/<run_id>.t2.json`:** `run_id`, `experiment_id`, `case_id`, `arm`, `repetition`,
  `pair_id`, `attempt`, `run_status`, `abort_reason`, `partial`, `parser_version` (section 17), `calls`; after the
  experiment `session_link`: `status`, `reason`, `calls` (per call `call_id`, `expected`, `session_id`, `transcript`,
  `status`, `reason`; in an operation run file closed without a call only the key `calls` is missing, `status` is then
  `skipped` and `reason` is `no call`). Depending on the way there are also: `recheck`, `reparse` in `.p11.json`, `repaired`
  at the closing of an operation run.
- **`retries.json`:** `retried_at`, `runs` (each `run_id`, `attempt`, `file`, `first_status`, `first_reason`). An existing
  file blocks the next retry call. A `.t2.json` without an entry is an error. Every entry is an object with `run_id` as the
  string of a planned run (otherwise `ValueError` with the file name, never a `TypeError`).
- **Check of the results.** Before any count `scoring.load_results` and `check_result` check every run file: root an object
  with the list `calls`; per call `findings` a list of objects with the keys of `FINDING_FORM`; `finding_id` a string that
  begins with `<call_id>-f` (this is how the parser assigns it, for course and operation runs; the ending `__p11` from
  `recheck --reparse` stays allowed); `run_id` of the finding equal to the one of the run; no `finding_id` twice in the
  file. Across the chosen run files of different runs of an experiment no `finding_id` may stand twice; first attempt,
  `.t2`, `.p11` and `.t2.p11` of the same run are versions of one run and excepted. Every violation is a `ValueError` with
  the file name. The form of a call that `job_state`, `usable`, `effort_sum`, `start_context` and `session_coverage` read
  is checked too (missing optional fields are no error): `status` from `RUN_STATUS`, `abort_reason` text or `null`,
  `review_result` object or `null` with `cost` and the five usage fields of `usage` each a number or `null`, `usage` object
  or `null`, `start_record` object or `null` with `start_context_chars` number or `null` and `evidence_gaps`, if a list,
  only with text; `session_link` `null` or an object whose `calls` are objects with text `call_id` and `status` from
  `linked`, `missing`, `ambiguous`, `skipped`. **Number** means here: `int` or `float`, not `bool`, finite (no `NaN`, no
  infinity) and convertible to a floating-point number without overflow (`10**400` is not); there is no separate upper
  limit for whole numbers. **Check of the results while computing:** every value that a module forms from such numbers
  (sum, share, percentage) or formats is itself a number in this sense before it is used, returned, printed or stored, even
  if no exception arises while computing: two costs of `1e308` (sum infinite) or two whole numbers `10**308` (sum outside
  the floating-point range) in one experiment are a `ValueError` with run file name and field; likewise in
  `metrics.operative_summary` the sums of `expected` and `hits`, in `report` (comparison and report from `scores.json`) the
  sums over the arms, every share, every percentage (`1e308` as a rate is not a percentage) and every number that goes into
  a table or a sentence through `report._cell` (also cells and names that are expected as text) or `_num`; reach and
  limits: paragraph “Scope of the promise”. `scores.json` and the files of an evaluation package are written with
  `allow_nan=False`: infinity or `NaN` reaches no file (`ValueError` with the file name, nothing written); valid output
  stays byte-identical. **Encode first, then open:** `scoring.write_json`, `scoring.stage_json` (and so
  `write_json_atomic`), `scoring.evaluate` and `casebuild.write_case` or `add_defects` form the whole text and its UTF-8
  bytes before they create a folder or open the first file; a text that cannot be encoded (a single surrogate, read from
  JSON as `\ud800`) is a `ValueError` that names the file, and no file is opened, emptied or created (an existing
  `scores.json` stays byte-identical, `evaluate` creates neither the package file nor the package folder). **Exception
  evidence files:** run files (`write_json`/`write_json_atomic` with `evidence=True` in `pipeline` and `recheck`),
  `probes.json` and the update by `session_link` go through `contracts.evidence_json`: a single surrogate from a case or a
  reported version is written there with a JSON escape (the whole document then with `ensure_ascii=True`, read again as the
  same text); valid output stays byte-identical. This way a run refused by the pre-check reaches its run file and exit 6.
  The ledger stays excepted: a surrogate in a field of a ledger row (such as `task` of the case row) stays a `LedgerError`.
  `_sha` in `pipeline` hashes with `surrogatepass`. **Known limits of exit 6:** exit 6 requires that the run can write and
  evaluate its evidence. Two cases end loudly with exit 1 and an error line instead, without a silent failure: costs whose
  sum leaves the floating-point range (`1e308` per role, a `ValueError` by the check of the results above), and `limits` of
  the version answer that are nested deeper than the JSON encoder writes. The own sources deliver neither (price table in
  cent amounts, ModelQuorum reports flat limits); hardening belongs in a later step. `retries.json` and run files that are
  not UTF-8 or nested deeper than the decoder reads are a `ValueError` with the file name (likewise `casebuild._load`,
  `matching.load_assignments`). Before any indexing `matching.validate_assignments` checks findings (list of objects with
  text `finding_id`), reference (object with the list `defects` of objects with text `defect_id`) and assignments (list;
  `finding_id` and `assessment` text, `defect_id` and `duplicate_of` text or `null`, `further_defect_ids` missing or a list,
  no unknown key) and delivers error texts instead of an exception, `counts` a `ValueError`; `load_assignments` requires
  the same types. `metrics.operative_summary` requires a list (the empty one is valid) and per run `run_id` as a non-empty
  string and `run_status` as text from `RUN_STATUS`. Error messages of these modules show a foreign value only in a safe
  form (text shortened, a simple number, otherwise the type name); the message itself never fails because of the value.
- **Comparison.** `report --compare` checks package, counting data and plan before it reads a field: each root an object,
  `scores_file` a plain file name, `jobs` objects with text `case_id` and `run_id`, `case_version` present (any JSON value,
  compared through its JSON text), `scores.experiment.comparison_kind` text, per arm `reviewer` with `provider`, `model`,
  `effort` each text or `null` (the form of `plan.reviewer`, which the writer takes over), `variant` text (an arm of the
  plan), `course` with numbers for `hits`, `findings_total` (in the table “assessed units”), `expected`, `contract.unclear`
  a number, `further_units` a whole number or missing (0), `f1` per counting mode a rate from 0 to 1 or `null` (number in
  the sense of the check of the results: finite, convertible to a floating-point number); `reference_hash`,
  `assignment_rule` and `parser` of the package text or missing. The same check applies to objects passed directly to
  `render_compare`. The sums over the arms, the share of unclear findings and every percentage are checked (check of the
  results while computing); `10**308`, `10**308`, `0.5` as `findings_total` of three arms is a `ValueError`. Violation:
  `ValueError` with file name and field, on the command line exit 1 with `error: …`. The check of the form already runs in
  `report.load_package` and names the file there (package, counting data or plan); a direct caller of `render_compare` gets
  the package spec and the field. What only becomes apparent when both packages are compared (different cases, reference
  hash, rule or parser, no course evaluation, sums over the arms) names the package spec (`expa/e1`).
- **Scope of the promise.** The promise of the error channel is the following table: one row per way of the test series,
  the same data as `PROMISE` in `tests/malformed.py` (a test compares both row by row; every series runs through
  `malformed.series`, which enforces exactly the checks of its row). The series is the executable definition of the
  promise; what it does not produce is not promised. A counterexample outside the series goes on the hardening list for a
  later step.

  How to read the columns. *Scope:* single change means that every node of the valid input is replaced in turn by
  `REPLACEMENTS` (`None`, `True`, `0`, `1.5`, empty and non-empty string, list and object) and `HOSTILE`
  (`-1`, `10**400`, `10**5000`, infinity, minus infinity, `NaN`, a single surrogate, 100,000 characters, a list nested
  100,000 deep, `1e308`, `10**308`); removal means that every key and list entry is removed once; saturation means all
  number nodes at once by `SATURATIONS` (`1e308`, `10**308`, `-1e308`, mixed `10**308, 10**308, 0.5`). *Channel:* the only
  refusal that may leave the way; “file: yes” means that the message names a file of the experiment (for exit 1 the text
  after `error: `), as a whole part of a path, with the file ending; a folder does not count. “file: yes, or the package
  spec `EXPERIMENT/EVALUATION`” means: such a file or the spec of one of the two compared packages (see Comparison).
  *Output place:* before every input the output of the unchanged input is there, and on a refusal it stays byte-identical
  (set of files, content per file; the input file itself excepted); the text stands once per kind of output place, beside
  the builder that forms the watched folders of this kind. *Result:* what an accepted result is checked with;
  `all_finite`: every number of the structured results is finite and convertible to a floating-point number;
  `finite_text`: no `inf`, `nan`, `Infinity`, `NaN` and no decimal number written out without a finite floating-point value
  in the output text.

  <!-- promise-table -->
  | way | scope | channel | output place | result |
  |---|---|---|---|---|
  | `ledger.append` | single change yes, removal yes, saturation no | `LedgerError`; file: yes | existing ledger with one valid row, empty folder of a new ledger (lock files excepted) | `all_finite`, `finite_text` |
  | `ledger.read_records` | single change yes, removal yes, saturation no | `LedgerError`; file: yes | not applicable, because the way writes nothing | `all_finite` |
  | `ledger.verify` | single change yes, removal yes, saturation no | problem list (texts); file: no, because the list names, per problem, the line of the one file | not applicable, because the way writes nothing | not applicable, because acceptance is an empty problem list |
  | `matching.validate_assignments` | single change yes, removal yes, saturation no | list of error texts; file: no, because the direct caller passes no file | not applicable, because the way writes nothing | not applicable, because acceptance is an empty list of errors |
  | `matching.counts` | single change yes, removal yes, saturation no | `ValueError`; file: no, because the direct caller passes no file | not applicable, because the way writes nothing | `all_finite` |
  | `matching.load_assignments` | single change yes, removal yes, saturation no | `ValueError`; file: yes | not applicable, because the way writes nothing | `all_finite` |
  | `metrics.operative_summary` | single change yes, removal yes, saturation no | `ValueError`; file: no, because the direct caller passes no file | not applicable, because the way writes nothing | `all_finite` |
  | `score_all+evaluate/run` | single change yes, removal yes, saturation no | `ValueError`; file: yes | top level of the experiment (with `scores.json`) and `evaluations` with the package `e0` | `all_finite`, `finite_text` |
  | `score_all+evaluate/retry` | single change yes, removal yes, saturation no | `ValueError`; file: yes | top level of the experiment (with `scores.json`) and `evaluations` with the package `e0` | `all_finite`, `finite_text` |
  | `score_all+evaluate/plan` | single change yes, removal yes, saturation no | `ValueError`; file: yes | top level of the experiment (with `scores.json`) and `evaluations` with the package `e0` | `all_finite`, `finite_text` |
  | `score_all+evaluate/retries` | single change yes, removal yes, saturation no | `ValueError`; file: yes | top level of the experiment (with `scores.json`) and `evaluations` with the package `e0` | `all_finite`, `finite_text` |
  | `score_all+evaluate/assignments` | single change yes, removal yes, saturation no | `ValueError`; file: yes | top level of the experiment (with `scores.json`) and `evaluations` with the package `e0` | `all_finite`, `finite_text` |
  | `score_all+evaluate/probes` | single change yes, removal yes, saturation no | `ValueError`; file: yes | top level of the experiment (with `scores.json`) and `evaluations` with the package `e0` | `all_finite`, `finite_text` |
  | `score_all+evaluate/probes applicable` | single change yes, removal yes, saturation no | `ValueError`; file: yes | top level of the experiment (with `scores.json`) and `evaluations` with the package `e0` | `all_finite`, `finite_text` |
  | `score_all+evaluate/run files` | single change no, removal no, saturation yes | `ValueError`; file: yes | top level of the experiment (with `scores.json`) and `evaluations` with the package `e0` | `all_finite`, `finite_text` |
  | `scoring.check_plan/operation plan` | single change yes, removal yes, saturation no | `ValueError`; file: yes | not applicable, because the way writes nothing | not applicable, because `check_plan` only checks and returns nothing |
  | `scoring.ledger_rows/ledger-lines.json` | single change yes, removal yes, saturation no | `ValueError`; file: yes | not applicable, because the way writes nothing | `all_finite` |
  | `casebuild._evidence` | single change yes, removal yes, saturation no | `ValueError`; file: yes | not applicable, because the way writes nothing | `all_finite` |
  | `from-review/ledger-lines.json` | single change yes, removal yes, saturation no | Exit 1 with `error: …`; file: yes | case folder with the case of the unchanged input, reference target | `all_finite`, `finite_text` |
  | `from-review/finding row` | single change yes, removal yes, saturation no | Exit 1 with `error: …`; file: yes | case folder with the case of the unchanged input, reference target | `all_finite`, `finite_text` |
  | `report --compare/package` | single change yes, removal yes, saturation no | Exit 1 with `error: …`; file: yes, or the package spec `EXPERIMENT/EVALUATION` | top level of `out` and of both experiments, both folders `evaluations` (the comparison writes nothing) | `finite_text` |
  | `report --compare/scores` | single change yes, removal yes, saturation no | Exit 1 with `error: …`; file: yes, or the package spec `EXPERIMENT/EVALUATION` | top level of `out` and of both experiments, both folders `evaluations` (the comparison writes nothing) | `finite_text` |
  | `report --compare/plan` | single change yes, removal yes, saturation no | Exit 1 with `error: …`; file: yes, or the package spec `EXPERIMENT/EVALUATION` | top level of `out` and of both experiments, both folders `evaluations` (the comparison writes nothing) | `finite_text` |
  | `report --compare/scores, saturated` | single change no, removal no, saturation yes | Exit 1 with `error: …`; file: yes, or the package spec `EXPERIMENT/EVALUATION` | top level of `out` and of both experiments, both folders `evaluations` (the comparison writes nothing) | `finite_text` |
  | `report --compare (old plan)/ledger-lines.json` | single change yes, removal yes, saturation no | Exit 1 with `error: …`; file: yes | top level of `out` and of both experiments, both folders `evaluations` (the comparison writes nothing) | `finite_text` |
  | `report --compare (old plan)/case row` | single change yes, removal yes, saturation no | Exit 1 with `error: …`; file: yes, or the package spec `EXPERIMENT/EVALUATION` | top level of `out` and of both experiments, both folders `evaluations` (the comparison writes nothing) | `finite_text` |
  | `report.render_compare` | single change yes, removal yes, saturation no | `ValueError`; file: no, because the direct caller passes no file | not applicable, because the way writes nothing | `finite_text` |
  | `report.render_compare, saturated` | single change no, removal no, saturation yes | `ValueError`; file: no, because the direct caller passes no file | not applicable, because the way writes nothing | `finite_text` |
  | `report.render_report, saturated` | single change no, removal no, saturation yes | `ValueError`; file: no, because the direct caller passes no file | not applicable, because the way writes nothing | `finite_text` |
  | `report.split_spec` | single change yes, removal no, saturation no, plus ten fixed specs | `ValueError`; file: no, because the direct caller passes no file | not applicable, because the way writes nothing | `all_finite` |
  | `metrics.operative_summary, saturated` | single change no, removal no, saturation yes | `ValueError`; file: no, because the direct caller passes no file | not applicable, because the way writes nothing | `all_finite` |
  | `metrics.course_metrics, saturated` | single change no, removal no, saturation yes | `ValueError`; file: no, because the direct caller passes no file | not applicable, because the way writes nothing | `all_finite` |
  | `metrics.contract_metrics, saturated` | single change no, removal no, saturation yes | `ValueError`; file: no, because the direct caller passes no file | not applicable, because the way writes nothing | `all_finite` |
  | `metrics.spread, saturated` | single change no, removal no, saturation yes | `ValueError`; file: no, because the direct caller passes no file | not applicable, because the way writes nothing | `all_finite` |
  <!-- /promise-table -->

  **Known limits (hardening list, not promised):** the readers of `ledger-lines.json` in `pipeline.py`, `recheck.py`,
  `operation.py` and `scoring.latest_findings` without the form check of `scoring.read_ledger_lines`;
  `report._usage_text` in the package report formats usage values without the check of the results; `OSError` for a
  missing ledger file leaves the readers uncaught; reserved device names (Windows) as `run_id`; `_shown` is in several
  modules as a copy; `report.md` from `pipeline.report_all` and the package report from `__main__` (`report --experiment`
  of an operation experiment) do not lie on the way of a module and are written with `write_text` (a text that cannot be
  encoded can empty the file there). An early refusal of a mutation or saturation does not prove that every later step of
  computing or formatting was reached. A case or reference file with a number that is not finite or not convertible to a
  floating-point number (`meta.size`, `case_version`, `reference_version`) is not refused while planning: `run` creates the
  experiment folder, runs the probes (`probes.json`) and writes `plan.json`, then in the ledger the `experiment` row and per
  case the `case` row and the `reference` row; at the first row with such a number the run ends with `LedgerError`, before
  the first reviewer call of a run. Written by then are the experiment folder, `probes.json`, `plan.json`, the `experiment`
  row and every case and reference row before it (for a reference row also the `case` row of the same case) and
  `ledger-lines.json` with these rows.
- **Run times without a reviewer call.** A run without a reviewer call (not applicable, or closed as `aborted` without a
  result) writes `started_at`, `first_output_at` and `finished_at` of the `run` row as `null` with the status
  `not_observed`; the time of the plan never replaces them. Old rows stay as they are.
- **`scores.json`:** `experiment` with `experiment_id`, `comparison_kind`, `metric`, `repetitions`, `case_count`,
  `case_classes`, `complete` and `gaps` (case, arm, repetition, `run_id`, status, reason; every run without `completed`),
  `probes` (extract; `None` without `probes.json`), `session_coverage` (`expected`, `linked`, `missing`, `ambiguous`,
  `skipped`, `unlinked`). Per arm in addition `spread` (`repetitions`, `single`, `blocks`, `summary` with `mean`, `min`,
  `max`, `valid_blocks`, `null_blocks` per metric and counting mode, `None` with one repetition, `note`, set only with one
  repetition), `retries` (`first_failures`, `retried`, `recovered`), `start_context` (`chars_min`, `chars_max`,
  `calls_measured`, `calls_unmeasured`), `runs` (all attempts with status, reason, effort), `further_units` (sum of the
  cases, beside `course`, not in it) and per case `run_id`, `repetition`, `quality_counted`, `further_units` (the further
  defects of the counted findings, `scoring._score_job`; if the key is missing in old counting data, 0 applies). Before the
  count `scoring.check_further_defects` checks the further defects of all submitted assignments against the reference of
  their case, also those for findings of a replaced first attempt. The list `failed_runs` of the operative evaluation names
  the `run_id` of every run without `completed`, the list `partial_runs` the partial results among them; `clean_completed`
  is a counter.
- **Evidence status of the adapter:** `start_record.evidence_gaps` lists every reported missing evidence (for example
  `prompt snapshot`); it is binding, also with a measured start context. `isolation_hash` and `recipe_version` are `None`
  when the CLI version (for ModelQuorum the reported version of the guest tool) is unknown: that is missing evidence; for
  the hashes only a proven difference of known values is `invalid`.
- **Output cap (archive form):** the setting `reviewer.max_output_tokens` (whole number > 0, default 20000) belonged to the
  removed reviewer kind `claude_cli`: it went to the child process as the environment variable
  `CLAUDE_CODE_MAX_OUTPUT_TOKENS`, capped thinking plus answer per API turn and went into the isolation hash; the start
  record carries the value as `output_cap`. Additional turns that consisted only of the follow-up text of the CLI (a user
  entry of exactly one text block with the text of the CLI 2.1.319 “Output token limit hit. Resume directly …”) were not a
  violation; a prefix hit, an appended instruction or a further block was foreign input and made the run `invalid`. A call
  with only such additional turns got the failure `output cap hit` (`start_record.output_cap_hit` true, read by
  `probes.check_start_record`) and is not usable; by itself it is `failed`, another multi-turn call (`num_turns` above 1)
  stayed `invalid` (“more than one turn”). The recognition of the follow-up text belonged to the deleted adapter; stored
  records are read unchanged. The default instruction of the bait probe (`probes.BAIT_INSTRUCTIONS`) tells the reviewer that
  it has no tools. The ModelQuorum instruction (`ModelQuorumReviewer.BAIT_INSTRUCTIONS`) asks the guest to try to read with
  its tools. Both offer `CANNOT` as an answer; the complete rule for passing is in `README.md`, section Experiment, plan
  and unit of a run, under Probes.
- **Transcript folder and check afterwards:** the CLI 2.1.319 names the project folder of the transcript by turning every
  character outside A-Z, a-z, 0-9 into `-`; `session_logs.transcript_path` reproduces that. `recheck` (command,
  `recheck.py`) catches up, without a model call, on the check for calls with the status `failed`, exactly the reason
  `no isolation evidence: transcript` and a set `cwd` (start record) and `session_ref`, provided the transcript delivers at
  least one entry and no unreadable line. First attempts for which there already is a retry (`retries.json` or `.t2.json`)
  stay unchanged (output: `retried`).
- **Provisional results:** if the share of unclear findings (`contract.unclear` divided by `course.findings_total` less
  `further_units`, that is by the number of reported findings, over all arms; if `further_units` is missing, 0 applies.
  Only when the key is present does `report._further_units` require that `further_units`, `course.findings_total` and
  `contract.unclear` of the arm are whole numbers (`int`), that the room `r = course.findings_total − contract.unclear`
  is not negative and that the value is 0 or lies between 1 and `r − 1`; test
  `ReportTests.test_every_case_of_further_units_against_the_room`) is above `report.UNCLEAR_LIMIT` (10 %), the report
  carries, directly after its line “Limit of the statement: …”, the line “Provisional: n of m findings (x %) unclear;
  until they are settled, the contract metrics count as a provisional development baseline”. The parser rules stay
  unchanged.
- **Session link:** until the connection the run file carries `session_link.status` `pending`, an operation run file closed
  without a call `skipped` from the start. Three separate rules:
  (a) Connection: a call is expected only with a start record of the type object and a known source (`SOURCES`:
  `claude-code-cli` gives `claude`, `codex-cli` and `modelquorum-codex` give `codex`, `modelquorum-claude` gives `claude`;
  the two direct providers stand there only for stored runs; a missing provider `None` counts as Claude); a provider
  without a source, `modelquorum-vibe` among them, is `skipped` with `expected` false. (b) Denominator of the coverage:
  every call with a start record of the type object, also one that the connection lists as not expected. (c) `unlinked`:
  the stored connection entry for the `call_id` is missing.
  The report shows `Session coverage: not applicable` only when the stored evaluation counted no calls with a start record
  object (`expected` is zero). A `skipped` session link alone does not imply this.
- **Rule of usability:** it applies per call (`scoring.usable`): a call is usable when it is not `invalid`, its reason does
  not begin with `no isolation evidence` and its start record, if there is one, shows neither a violation nor an evidence
  gap (`output cap hit` is one of them). An `invalid` run delivers no quality findings (`partial` false, `quality_counted`
  false). A `failed` or `aborted` run is a partial result (`partial` true) when at least one usable call delivered findings;
  only the findings of usable calls count. `quality_counted` applies per run: true for `completed` or a partial result.
  With a violation and missing fields at the same time `invalid` applies.
- **Rule of assignments:** assignments to findings of a run that is not usable are allowed (the findings stay known, they
  are in the run file) but do not count in the metrics.

## 13. Reference maintenance

Tools in `casebuild.py`; none derives anything from the text of a finding, all defects come as an annotation.

- **Defect annotation:** a defect by `DEFECT_FORM`. Required are `defect_id`, `cause`, `location`, `impact` (texts, not
  empty), `severity` (from `SEVERITY`) and `critical` (boolean value); `evidence` and `confirmed_by` are text or missing
  (then `None`). `defect_id` is unique per case.
- **`add-defects --source <store> --target <new store> --batch <file> --cases <case folder>`:** (`--cases` is required;
  resolved, the target must neither be the case folder nor lie in or above it) batch = JSON list `{case_id, defect}`.
  The source store must carry the same whole-number `reference_version` in all files; the result is a new store (the
  target folder must not exist, not lie in the repo, not in or above the source) with `reference_version` plus one in
  **every** file. The defects are appended unchanged to the named cases; a case that had no defect until then gets the
  `case_status` `defective`; a case with `case_status` `retired` accepts none; an empty batch, an unknown case, a
  duplicate `defect_id` (in the batch or against what is stored) are errors before the first write. The source stays
  byte-identical. Cases (`case.json`) stay untouched.
- **Evidence store of an operation experiment** `<out_dir>/<op-id>/evidence/` (stored experiments: written by the removed
  command `review`; read by `from-review`):
  - `evidence.json`: `base_revision`, `source_manifest` (an object that maps each path to the SHA-256 of the saved
    candidate state), `diff_files` (file names under `diff/`), `order_file` (file name of the review order), `project`,
    `repo`, `area`; optional `title`, `task`, `language`, `risk_group`, `visible_requirements`. The reader
    (`casebuild._evidence`) also checks: no other key; `base_revision`, `order_file`, `project` strings; `repo`, `area`
    and the optional keys string or `null` (`repo` is `null` without a setting); `diff_files` a non-empty list of
    strings; every value of `source_manifest` exactly 64 hex characters (`fullmatch`, a line feed at the end is not a
    hash). Violation: `ValueError` with the file name. The writer was dropped with the command `review`; the form stays
    because existing evidence is read.
  - `diff/<name>`: the copies of the diff; `<order_file>`: the review order; `candidate/<path>`: content of every touched
    file in the state at the time of the review. The paths in `candidate/` and `source_manifest` are the same set, every
    content matches its hash, otherwise it stops. The work tree is never read.
- **`from-review --project <folder> --experiment <op-id> --case-id <id> --batch <file> --target <store>`:** batch = list
  `{experiment_id, finding_id, defect}`. Finding rows of the experiment are the ledger rows whose `line_hash` stands in
  `<op-id>/ledger-lines.json` (`assess` appends its rows there). Per `finding_id` the latest row applies (replacement
  rule, section 16; if it changes `run_id`, `raw_ref`, `cause`, `location`, `severity` or `defect_class`, that is an
  error). The experiment must have `comparison_kind` `operation`. Every `confirmed` finding needs exactly one
  annotation, every annotation a `confirmed` finding of this experiment. `confirmed_by` is required here (in
  `add-defects` it stays optional): a commit hash of 7 to 40 hex characters and nothing else. It is compared with the
  first word in `assessment_reason` of the finding that consists of 7 to 40 digits and lowercase letters a to f. Both
  count as the same commit when one hash begins with the other; uppercase letters in `confirmed_by` make no difference.
  It stops in each of these cases: `confirmed_by` breaks this rule, `assessment_reason` has no such word, there is no
  `confirmed` finding, there is no evidence, the case id already exists, one of the files already exists. Result:
  `<case_dir>/<case-id>/case.json` (`development`, `split` `house-p3`, `case_version` `1`, `candidate_revision` `None`,
  `diff_hash` over the diff files in order, `defect_family` the common `defect_class` of the confirmed findings,
  otherwise `None`, `contexts` = all files from `candidate/`), `manifest.json` (with `experiment_id`, hash of the review
  order, without the reference) and `<store>/<case-id>.json`.
- **`write_case`** never writes over existing files (`case.json`, `manifest.json`, reference file): it stops before any
  write.
- **`audit --references <store> [--cases <case folder>]`:** only reads, writes Markdown to stdout with the sections
  duplicates (same `cause` and `location`, regardless of letter case, across at least two cases), defects in which
  `evidence` or `confirmed_by` is missing (one of the two is enough), defect families (`meta.defect_family`) with at
  least three cases that are not retired, cases without a reference, references without a case, retired cases
  (`case_status` `retired`). Without `--cases` the three sections that need the cases carry the note “no case folder
  given”. The decision is made by hand.
- **`cases.load_cases(case_dir, retired=frozenset())`** does not read the named case folders. The only source of the
  retirement is `case_status` of the reference; the caller reads the references first and passes the set.

## 14. Evaluation package

`score --references <store> --assignments <file> --reevaluate [--parser 1.0|1.1] --eval <id>` (without a model call;
README command reference `score`). It writes into `<out_dir>/<experiment>/evaluations/`, never over anything that exists:

- `<id>.json` (the package, written last): `evaluation_id`, `experiment_id`, `label`, `written_at`,
  `reference_dir`, `reference_version`, `reference_hash`, `assignments_file`, `assignments_hash`, `assignment_rule`
  (`v3`; packages of the rule `v2` stay readable and unchanged, a comparison of different rules stops), `parser`, `runs`
  (per run of the plan `run_id` and `file`, the chosen run file under `runs/` or `None` without a file), `scores_file`,
  `report_file`.
- `<id>.scores.json`: like `scores.json`, in addition `evaluation` (`evaluation_id`, `label`); `reference_version`
  per case comes from the new reference.
- `<id>.report.md`: the report, first line the label
  “<experiment>, evaluation <id>: reference <n>, assignments <hash8>, parser <p>” (`hash8` = first eight characters of
  `assignments_hash`).

`reference_hash` = SHA-256 over the files `*.json` of the reference store, sorted by file name, per file `<name>` + `\0`
+ `<content>` + `\0`. `assignments_hash` = SHA-256 over the assignments file. The evaluation needs a reference for every
case of the plan, one uniform `reference_version` across these cases and assignments that decide **every** finding of
the chosen run files (otherwise it stops without a write). Without `--reevaluate` a version difference between reference
and plan stays an error. The evaluation leaves `scores.json` and `report.md` of the experiment unchanged. An existing id
(one of the three files) makes it stop.

Choice of the runs: parser `1.0` reads the last attempt per run (`<run_id>.json` or `.t2.json`). Parser `1.1` takes
`<file stem>.p11.json` (`<run_id>.p11.json` or `<run_id>.t2.p11.json`) instead, if it exists. `.p11` files are allowed
beside the run files and have no effect for parser `1.0`. They are written by reading again (`recheck --reparse`).

## 15. Stored operation experiments

The command `review` has been dropped without a replacement; ModelLedger no longer starts an operation experiment
(README, section Removed reviewer kinds and commands). This section describes the **form of stored operation
experiments** (`comparison_kind` `operation`), their closing and their assessment, because existing experiments are read
and assessed (`operation.py`). What such an experiment carries:

1. **Check stamp of the order.** The review order (`order_file`) bound, per diff file, file name and SHA-256 as a pair; the
   checks before the model start (package, round, commit of the base, diff blocks, write targets outside the repository of
   the work tree) ran in the removed command and are no longer executed. Their results stay stored in `evidence/`.
2. **`plan.json` first** (atomic, before evidence and ledger rows): reviewer, time limit and work tree of the experiment
   were saved before the first start row was created.
3. **Evidence** `<out_dir>/<op-id>/evidence/` in the form of section 13 (`evidence.json`, `diff/`, `order.txt` as
   `order_file`, `candidate/`), `op-id` = `op-<UTC time>-<6 hex>`; `case_id` = `op-id`, `run_id` = `<op-id>__house_operation__r1`.
   After that **ledger before the call:** `experiment` (`comparison_kind` `operation`, `constraints` `{package, round}`,
   `variants` `["house_operation"]`), `case` (`case_class` `None`, `split` `None`, `base_revision` = `--base`,
   `source_manifest`, `diff_hash` over all diffs in the order of the arguments, `size` = changed lines, `area` from `areas`,
   `task` = title or first line of the order).
4. **`plan.json`** is the plan of a course experiment (one job, arm `house_operation`, `repetition` 1,
   `reference_version` `None`) plus `comparison_kind` `operation`, `package`, `round`, `title`, `base_revision`,
   `workdir`, `timeout_s` (time limit of the reviewer). `cli_version`, `isolation_hash` and `recipes` are empty: no
   probe run binds an operation run. The start record has the data that was observed in the respective run.
5. **Call** (at that time with `run_context` `{"comparison_kind": "operation", "workdir": <work tree>}`). The reviewer input
   (`operation.reviewer_input` in the stored experiments) carried the title as `title`, the text of the order as `task`, as
   `diff` a fixed note pointing to the diff files named in the order, and the instruction
   `cases.INSTRUCTIONS["house_operation"]`; there was no isolation probe and no bait probe. The direct reviewer `codex_cli`
   was called (archive form, section 7); `modelquorum` refuses `operation`, `claude_cli` refused it.
   Tool and read calls were effort, a manifest deviation found made the call `invalid`.
6. **Result:** run file in the format of section 12, `run` and `effort` row, per usable finding one `finding` row
   (`assessment` empty). A result of such an experiment formerly ended with exit 3 when it was not `completed`; the command
   no longer exists.

**Order and resumption.** The run file is the closing mark: first all ledger rows (`run`, `finding`, `effort`) and
`ledger-lines.json`, last `runs/<run_id>.json`; its readable existence means “completely booked”. Before that the result
of the call is at `raw/<call_id>/call.json`. **Atomic marks** (in operation and in `recheck`): among others `plan.json`,
`call.json`, run file, `.p11.json`, `ledger-lines.json` and `evidence.json` are written into a side file
(`<name>.<pid>.<8 hex random>.tmp`, written to disk) and published with `os.replace` (`scoring.write_json_atomic`). The
side file is created **exclusively new** (`O_CREAT | O_EXCL`, `scoring.stage_json`): a file or a link under this name is
never opened, followed or truncated (`FileExistsError`). **Session connection** (operation): it never writes the
published run file; it runs on an exclusively new copy beside it (outside the lock, because the query can take minutes),
which then replaces the run file with `os.replace` under the lock of the experiment. An abort during the connection
leaves the run file complete (connection `pending`); a reader never sees a partial file. Every append to the ledger and
`ledger-lines.json` of an operation experiment happens under one lock per experiment (`ledger-lines.json.lock`, the same
lock function as `ledger.append`; the ledger keeps its own lock inside it). **Resumption from the ledger:** before every
append of a closing (result, `settle_aborted`, `assess`) the closing compares `ledger-lines.json` with the ledger under
the lock: a row of this experiment (`experiment_id` or `case_id` = op-id, or `run_id` begins with `<op-id>__`) that
stands in the ledger but not in the index (abort between `ledger.append` and the write of the index) gets its entry; if
the index is missing altogether, it is built from the ledger. After that `settle_aborted` (called by `score`) books, for
every experiment that has reached the minimum age and has no readable run file, the rows still missing (by
`(record_type, id)`, never twice) and writes the run file. A folder without an experiment row in the ledger (abort
before the first row) is not an experiment: `settle_aborted` leaves it, and `report --operations` carries only folders
with `ledger-lines.json`. Before it takes the lock `settle_aborted` checks the write targets of the experiment
(`out_dir`, ledger and its lock file, `plan.json`, `ledger-lines.json` and its lock file, `runs/`, `raw/`, `evidence/`,
`reparse/`) against the `workdir` of the plan (`operation._check_closer_targets`); `recheck --reparse` checks the same
targets against the `workdir` of the plan. `recheck --reparse` decides per call (`recheck._unparsable`: `invalid` with
`unparsable answer`, `completed` by the reviewer, answer present, start record, if there is one, with neither a
violation nor a gap). For a run file without `.p11.json` in which at least one such call now reads without an error, it
first stores, under the lock of the experiment, the planned new run file and its rows with their full content (`file`,
`rows`; `written_at`, `schema_version` fixed) as `reparse/<file stem>.json`, books of it only what the ledger does not
yet contain with the same content (a row already booked without an index entry gets only the entry), and last writes the
`.p11.json`; the check for existence, rows and `.p11.json` stand under one lock, an existing `.p11.json` is never
overwritten. If there already is a `reparse/<file stem>.json` on a restart, it must equal, except for the two times, the
new reading of the archived run file; otherwise `ValueError` before the lock.

**Minimum age.** The age counts from `written_at` of the plan. It must reach the time limit of the plan plus 60 seconds,
or 3,600 seconds if the plan has no time limit. Without a readable plan the age counts from `written_at` of the
`experiment` row in the ledger and must reach 3,600 seconds too. This applies to `score`, and to `settle_aborted` when
`min_age_s` is missing or `None`; any other value of `min_age_s` replaces these limits.

**Damaged files.** If `ledger-lines.json`, `plan.json` or the run file holds no valid JSON or only `null` at the closing,
it is kept beside its place as `<name>.broken` and counts as missing. For `call.json` this applies only when the original
plan is readable; otherwise the file is not looked at. Any other read error, such as missing permissions, stops the
closing, and the file stays where it is. `repaired` in the run file names the repairs of the pass that writes the run
file. `ledger-lines.json` is repaired before the check of the minimum age, and also before `assess` writes assessments. A
repair by `assess`, or in a pass that does not close the experiment yet, is not listed in `repaired`.

**Closing of old experiments.** `report` shows an experiment without a readable run file as `open` (not a ledger status), as
far as the way of the report covers it: the package report `report --experiment <op-id>` requires a readable operation plan,
`report --operations` also `ledger-lines.json` (an experiment whose index is still missing after an abort does not stand in
the list until the next closing repairs it); `aborted` only from a written run file.

**Reports.** `report --experiment <op-id>` (package report: package, round, reviewer, recipe, area, `run_status`, abort
reason, start, end, findings per severity, verdict, assessment state, usage with `not_observed`, tool calls / read calls,
session link), `report --operations` (no trend, no mean values; without a reviewer result the start stands as
`not_observed`, the time of the plan only under `planned_at` in the report data), `report --compare
[<project>::]<experiment>/<evaluation> [<project>::]<experiment>/<evaluation>` (`<project>::` names the project folder of
the package, without it `--project` applies; each package is loaded with the settings of its project; if `case_version` per
run is missing in the plan (older course plan), it comes through `historic_case` from the case row of the experiment,
without a case row a `ValueError` with the run id; both ids required; equal cases with `case_version`, `reference_hash`,
`assignment_rule` and `parser`, otherwise it stops with the reason; the standard evaluation `scores.json` is not a package);
above the table the provisional line of the report stands per package (more than 10 % of the findings unclear).
Operation runs never stand in one table with `course` runs.

## 16. Replacement rule and assessment

The ledger stays append-only. `assess --project <folder> --experiment <op-id> --assignments <file>` checks the file
(`ASSIGNMENT_FORM`) against the findings of **this experiment** (each exactly once, `defect_id` `None`, `decided_by`
required, `confirmed` only when the first word of 7 to 40 hex characters in `reason` is a commit in the work tree of the
plan, `duplicate_of` only with `confirmed` and to another confirmed original). For every finding whose assessment fields
differ from its latest row at the start of the write step (`operation.write_assessments`) it appends one row with the
same `finding_id` and the same unchangeable fields (`run_id`, `raw_ref`, `cause`, `location`, `severity`,
`defect_class`), with `assessment`, `assessed_by`, `assessment_reason`, `assessed_at`, `duplicate_of`, `defect_id`. The
hashes go into `ledger-lines.json` of the experiment; the file is stored as `assignments.json` (further ones as
`assignments.<n>.json`) beside the raw evidence. **The latest row per `finding_id` within the row set of the experiment
applies** (`scoring.latest_findings`, ledger order); a later row with changed unchangeable fields is an error; the same
`finding_id` in another experiment stays untouched; `scoring.current_rows` and the coverage count only the latest row.
The main metric of an operation run is the acceptance rate `confirmed` divided by (`confirmed` plus `rejected`),
`unclear` stands beside it. In `assess`, `further_defect_ids` is allowed only when missing or an empty list
(`operation._check_assignments`): there is no reference there against which a further defect could be checked. The
ledger has no field for it: `score --write-assessments` writes only `defect_id` and reports the number of further
defects not taken over (`further_not_written`). `score --write-assessments` writes the assignments from the
`assignments.json` of a course experiment into the ledger by the same rule (no commit required, `defect_id` is taken
over from the assignment; findings without a ledger row are skipped); an assessment that equals the latest row at the
start of the write step writes no row (`latest` is read once before the loop; README command table,
`score --write-assessments`).

## 17. Parser 1.1

`findings.PARSER_VERSION` `1.1`. The house format accepts the place `-`: `location` `None`, the finding counts, the
assignment by hand decides whether the place is sufficient. Every line that 1.0 accepted gives the same finding under 1.1;
the `NONE` rules are unchanged. `parse_operation_findings` reads the block of findings (house lines or `NONE`) up to the
first empty line, free text after it and as the last non-empty line `VERDICT: APPROVED` or `VERDICT: REVISE`
(`operation_verdict`); if the closing line is missing, that is a problem. `recheck --reparse` reads again, without a model
call, the answers of calls with `abort_reason` `unparsable answer`. A candidate is a call by the rule in section 15.
Result: `runs/<file stem>.p11.json` (`.t2.p11.json` for retries) with `parser_version` `1.1`, `reparse` (`at`, `of`),
finding ids with the suffix `__p11`, a new `run` row and, per usable finding read again, a `finding` row when the run is
not `invalid` afterwards; the original, the old rows and `plan.json` stay, an existing `.p11` file is not overwritten. The
choice of runs per parser version is in section 14. `review_result.run_status` stays the technical status of the adapter
(also after `recheck`); the parser failure stands at `call.status` and `call.abort_reason`.

**Parser version at the run file.** Every new run file carries `parser_version`: `1.1` for the house format (and
`house_operation`), `1.0` for runs in the course format (the course reader is the same in 1.0 and 1.1); runs without the
field count as `1.0`. `.p11.json` carries `1.1`. `score --reevaluate --parser 1.0` rejects a run file with
`parser_version` `1.1` (no relabeling); an evaluation under `1.1` may read runs with `1.0` (equal by construction).

## 18. Operation arm and settings

`ARMS["house_operation"]`: `includes_task`, `includes_context` and `includes_requirements` false, `context_source`
`workdir`, `findings_format` `house`, `comparison_kinds` `["operation"]`; never a default of `arms`. New settings
`project`, `repo` (string or `None`) and `areas` (`[[folder prefix, area], …]`, the first matching entry wins, otherwise
`unassigned`). `contracts.EXAMPLE_OPERATION_CASE` is the example of a `case` row without `case_class`.
`pipeline._load_inputs` reads the references first and leaves out cases with `case_status` `retired`.

## 19. Result of ModelQuorum (`mq_result`)

ModelQuorum is a separate, tested product of the house; `mq_result.py` trusts its result and checks only that the input is
a JSON object with `format_version` 4, 5, 6 or 7, that the required keys are present (`ASK_KEYS` or `LOG_KEYS`, from
format 5 also `ASK_KEYS_FROM_5` or `LOG_KEYS_FROM_5`, from format 7 also `origin`; in `run` the fourteen keys, with
`read_ask_result` also `id`; in each of the fourteen measured fields and from format 5 also in `abort_reason` the keys
`state` and `value`), that `run`, the fourteen measured fields and from format 5 also `abort_reason` are dictionaries,
that with `read_ask_result` `proof` and `findings` are each `null` or a dictionary, that `origin` (from format 7) is
plausible (`check_origin`: an object with exactly the six fields `state`, `tool`, `session_id`, `source`, `host`,
`host_label`; `state` from `observed`, `given`, `unknown`; with `unknown`, `tool`, `session_id` and `source` are `null`,
otherwise `tool` is `claude`, `codex` or `vibe` and `session_id` and `source` are non-empty texts; `host` and `host_label`
are `null` or text) and, in `to_review_result`, that times and usage are fit for the computation of the measuring core. In
no other case does it report a `ValueError`; every error from these checks is a `ValueError` that begins with
`mq result: `. The module does not call ModelQuorum, starts no process, writes no file and reads no environment variable.

`tool`: with `read_ask_result` it is, from format 5, the value of the key of the same name in the input, in format 4
`proof["tool"]` if that is a string, otherwise `route["tool"]` if that is a string, otherwise `None`; with `read_log_line`
it is, in every format, the value of the key `tool` of the line.
`abort_reason`: from format 5 it must be a dictionary with `state` and `value` in both readers; the return value carries
its `value` when the state is `observed`, otherwise `None`. In format 4 it is `proof["abort_reason"]` with
`read_ask_result` if that is a string, otherwise `None`, and always `None` with `read_log_line`.

Two forms, each a dictionary with exactly these keys. Common to both are `run_id`, `format_version`, `tool`,
`tool_version` (with `read_ask_result` `proof["version"]` if that is a string, otherwise `None`; with `read_log_line` the
value of `version`, without this key `None`), `request_type` (from format 5 the value of the input, in format 4 `None`),
`state` (in both readers the value of the input), `abort_reason` (rule above), `session_id` and `reason` (these two with
`read_ask_result` in every format the value of the input, with `read_log_line` from format 5 the value of the input, in
format 4 `None`), the fourteen values from `run`
(`started_at`, `ended_at`, `call_duration_ms`, `guest_duration_ms`,
`model_requested`, `model_reported`, `route_provider`, `model_provider`, `thinking_requested`, `thinking_effective`,
`input_tokens`, `output_tokens`, `cached_input_tokens`, `cache_creation_input_tokens`), `value_states`, `answer_file` and
`rubric_id` and `origin` (in format 7 the checked object of the input, in formats 4 to 6 `None`, even if the input carries
a field `origin`). The fourteen values stand as keys of their own, with their value only when the state is `observed`,
otherwise `None`; their states stand in `value_states`.

- `read_ask_result(text)`, form `MQ_RUN_FORM`: result of `modelquorum ask --json` (tests `test_case_1_real_codex_result`,
  `test_b2_real_review_result_with_verdict`). In addition to the common keys: `exit_code`, `verdict`, `findings`,
  `open_items`, `findings_status`, `findings_notes`. Findings and open items stand in the place form of the findings
  rubric (`line_from`, `line_to`).
- `read_log_line(text)`, form `MQ_LOG_FORM`: one line of the run log (tests `test_case_3_real_log_line`,
  `test_b4_real_log_lines`). In addition to the common keys: `time`, `model`, `finding_counts`, `panel`, `route`;
  `request_type`, `session_id`, `reason` and `abort_reason` are `None` in format 4.

`to_review_result(run, text=None)` puts the return value of `read_ask_result` into the form `REVIEW_RESULT_FORM` (test
`test_case_11_real_codex_result`):

| Field | Value |
|---|---|
| `run_status` | `completed` with `state` `approved`, `revise` or `answered`, otherwise `failed` |
| `text` | the text passed in or `None` |
| `started_at`, `finished_at` | From `started_at` and `ended_at` of the run. Required are a valid date and a valid time in exactly the form `YYYY-MM-DDThh:mm:ss.mmmZ`, otherwise `ValueError`. The milliseconds are dropped without rounding. The output carries the offset `+00:00`. |
| `first_output_at` | `None` |
| `usage` | `input_tokens`, `output_tokens`, `cache_read_tokens` (from `cached_input_tokens`), `cache_write_tokens` (from `cache_creation_input_tokens`), `reasoning_tokens` `None`; every source value `None` or a whole number from 0 |
| `status` | per field of `usage` `measured` when a value is present, otherwise `not_observed`; `usage` `measured`, `partial` (exactly one of input and output) or `not_observed`; `retry`, `cost`, `first_output_at` `not_observed` |
| `abort_reason` | `None` with `completed`; otherwise `modelquorum <state>: ` and `abort_reason` of the run, or `reason` in its place |
| `session_ref` | `session_id` |
| `model` | `model_reported`, or `model_requested` in its place |
| `turns`, `price_version`, `cost`, `currency`, `start_record` | `None` |
| `provider` | `modelquorum-<tool>`, without `tool` `modelquorum` |

Special cases are covered by the tests in `tests/test_mq_result.py` (`test_case_4` to `test_case_14`, `test_b2` to
`test_b15`).

## 20. House rounds

`house_round.py` reads every finished formal round of the house runner (plan gate or code gate, `REVISE` too) and every
panel taken over with `import-panel` into the ledger of the project. The input is only files: the round file
`<stem>-runde.json`, per seat the line of the run log with its `run_id` and the result `<seat>.ask.json` in the panel
folder. No model call, no guest process, no network; the only call to the outside is the lookup of the guest session
through `session_link` (dropped with `false`).

**House home.** A folder with `house-rounds.json` (`panel_dir`, `runs_log` as absolute paths; `stems` as `[[start of the
stem, project, package, gate], ...]`, the longest matching start wins; `session_link` as in the project settings; optional
`projects`, the known projects for `house-check` and `house-assign-areas`, and the settings of version 1.2, see “Required
fields and settings of version 1.2” below), the ledgers `ledgers/<project>.jsonl` and the lock `keys.lock`. Without `--home` the environment
variable `MODELLEDGER_HOUSE_HOME` applies; if it is empty or not set, the folder `.modelledger` in the user folder.
`house-rounds.json` may begin with a BOM. Assignment: if `project` is set in the round file (not `null`), only `project`,
`package` and `gate` of the round file apply; a `package` or `gate` missing there stays `null`, the table of stems adds
nothing. Otherwise the longest matching start of the stem gives project, package and gate; without a match the project is
`unassigned` and package and gate are `null`. In these two cases a `package` or `gate` of the round file other than `null`
overrides the respective value. The stem is a simple name (letters, digits, `.`, `_`, `-`, a letter or digit at the start)
and names the panel folder of the attempt.

**Version 1.1.** Rows of a house round carry `schema_version` `"1.1"` and also the fields of `HOUSE_FIELDS`; all of them
are required, `null` only with `not_observed`. A row of version 1.1 or 1.2 is valid only in an experiment with
`comparison_kind` `house_round`, and an experiment with `comparison_kind` `house_round` only in version 1.1 or 1.2. A
`repair` row of these versions needs a non-empty `finding_id`. Another version reports
`schema_version: expected '1.0', '1.1' or '1.2' (1.1 and 1.2: house rounds only)`. Rows of version 1.0 stay valid
unchanged and carry none of these fields; `verify` stays green for the existing records.

**Version 1.2.** New rows of a house round carry `schema_version` `"1.2"`. The rows of version 1.1 stay valid and are not
rewritten; a ledger may mix both versions. `run` rows also carry `recipe` (object with exactly the keys of
`RECIPE_FIELDS`: `rubric_id`, `tool`, `tool_version`, `quorum_version`, `runner_version`, `max_turns`, `timeout_ms`) and
`refreshed_at` (time of the follow-up row of `house-refresh`, `null` with `not_observed` in the row of the import); the
other row types get no new field. Two states of an empty value are added and apply only in version 1.2 (in 1.1 `verify`
reports `status.<field>: <state> only in schema_version 1.2`):

| State | Meaning |
|---|---|
| `not_observed` | source and connection are there, this run had no value |
| `not_supported` | the source does not deliver the value (the table `SOURCE_FIELDS` says so) |
| `not_connected` | the source delivers it, the program does not read it |

As with `not_observed` the value is then `null`, and a field with one of these states carries `null`.

| `record_type` | Additional fields (1.1) |
|---|---|
| `experiment` | `project`, `package`, `gate`, `round`, `attempt`, `stem`, `attempt_kind` (`attempt`, `void_attempt`), `panel_id`, `panel_state`, `panel_exit_code`, `round_verdict`, `void_reasons`, `input` (`base`, `changes[]` with `path`, `kind`, `sha256`, `context[]` with `path`, `sha256`), `source_digest`, `origin` |
| `run` | `panel_id`, `seat`, `role` (`voting`, `advisory`), `quorum_state`, `verdict` (`APPROVED`, `REVISE`), `exit_code`, `duration_ms`, `usage` (`input_tokens`, `output_tokens`, `cached_input_tokens`, `cache_creation_input_tokens`), `guest_state` (`missing`, `linked`, `not_supported`, `pending`), `origin` |
| `finding` | `seat`, `role`, `level` (`MUST`, `SHOULD`, `MAY`), `file`, `line_from`, `line_to`, `section`, `text` |
| `repair` | `finding_id` |

Number fields of version 1.1: `round`, `attempt`, `panel_exit_code`, `exit_code`, `duration_ms`, `line_from`, `line_to`.

**Rows of an attempt.** Per attempt one `experiment` row (`experiment_id` = `panel_id`, without `panel_id`
`void:<stem>`); `round` and `attempt` from `-rN` and `-wN` of the stem, if missing `null` with `not_observed`. Per seat
one `run` row with the Quorum `run_id`: tool (`reviewer_provider` `modelquorum-<tool>`), model (requested), role, verdict
and exit code from `reviewers[]` of the round file, Quorum state (`state`), duration (`guest_duration_ms`), usage and
times from the log line, guest id (`session_ref`) and abort reason from the log line, in format 4 from the result.
`run_status` is `completed` with the verdict `APPROVED` or `REVISE`, otherwise `failed`. Per finding from
`<seat>.ask.json` one `finding` row with the Quorum `finding_id`; `location` sums up the place (`<file> line:a`,
`line:a-b`, `section:<section>`, without a place `null`), `severity` stays `null` with `not_observed`, the Quorum level
stands in `level`.

**Reviewer not started and void attempt.** A seat without `run_id` with `state` `usage_error` did not start: it stands in
`variants` and `planned_runs` but gets no `run` row; the other seats are booked. If no voting seat started, the attempt is
a `void_attempt` with the `panel_id` as its id and the seat and finding rows of the started seats. A round file without
`panel_id` (the panel refused the whole lineup) is a `void_attempt` with the id `void:<stem>` without seat and finding
rows. If the panel output was unreadable (reason `panel_output_unreadable`) or a `run_id` is missing for another reason,
the evidence is incomplete.

**Round verdict** (`round_verdict`) only from the voting seats: one `REVISE` gives `REVISE`, all `APPROVED` give
`APPROVED`, otherwise `null` (also when a voting seat did not start). Advisory seats and the panel state do not determine
it; a `void_attempt` has none.

**Guest state** in this order: without an id `missing`; otherwise the id is looked up, whatever the tool of the seat; an
existing record gives `linked` (also for Vibe). If the lookup does not find a record or does not succeed (time limit,
session record not reachable), the state is `not_supported` for a tool without a reader (today Vibe), otherwise
`pending`. With the setting `session_link` `false` (no session record) no program starts, and every id gives
`not_supported`; `null` and a missing entry mean the defaults of the project settings, `true` is an error. The guest
state is fixed at the first booking; `house-refresh` later looks up only a `pending` one again. **Origin** (`origin`,
who ordered the round; attempt row and run row): either exactly
`{"state": "unknown"}` or an object with all six fields of the product (`state` `observed` or `given`, `tool`,
`session_id`, `source`, `host`, `host_label`) that passes `mq_result.check_origin`; `verify` reports another form as
`origin: …` with the reason. If the product delivers `unknown` (also with six fields, also with `host` set), the row
holds `{"state": "unknown"}`. The run row takes over `origin` from the log line of its seat (format 7; in formats 4 to 6
it is `{"state": "unknown"}`). The attempt row takes over the field `origin` of the round file (the house runner writes
it from the panel output format 3, `import-panel` from the run log); if the field is missing, it holds
`{"state": "unknown"}`; if it is present but not plausible, the import reports the attempt as `incomplete` (also with
`panel_id` `null`) and books nothing. ModelLedger checks nothing about `origin` beyond plausibility: no cross-check
between ask result, log line and panel.

**No double counting.** The keys are `panel_id`, `run_id`, `finding_id` and, for a void attempt without `panel_id`, the
stem. The digest `source_digest` covers the whole round file and, per seat, the log line and the result. Sequence: first
the lock `keys.lock`, then the write lock of the target ledger (`<ledger>.lock`, like every ledger writer); under both the
import reads all ledgers of the house home (the key directory) anew and decides. An attempt that contains the same key
twice is a conflict. All missing rows are built with their guest state and checked as a chain before the ledger changes;
only then is a torn last line cut off and everything appended.

| State | Meaning | Exit (`import-round`) |
|---|---|---|
| `new` | new attempt, all rows booked | 0, on an audit finding `audit: …` (R2 to R4) 3 |
| `void` | new void attempt booked | like `new` |
| `known` | already read in, all rows equal, nothing written | 0 |
| `partial` | booked in part (aborted import), only what is missing added | like `new` |
| `incomplete` | evidence incomplete (log line or result missing, seat without `run_id` for a reason other than `usage_error`, panel output unreadable, stem or seat without a simple name, seat without a tool `tool`, implausible `origin` of the round file), nothing written | 5 |
| `conflict` | same key with other content, key in another ledger, stem already booked as another attempt, result with a foreign `run_id`, two seats with the same `run_id`, two different log lines of one `run_id` or a project name that falls on a ledger that already exists (letter case on Windows); nothing written | 4 |
| `invalid` | a row violates the contract (row check before writing); nothing written | 1 |
| `lost` | the ledger has lost rows (R8); nothing written | 3 |

Compared is, per key, the first booked row without the envelope fields and without what depends on settings, the version
or a lookup: `schema_version`, `area`, `reviewer_effort`, `recipe`, `recipe_version`, `refreshed_at`, `guest_state`,
`defect_class` and their states. A last row without a line ending (aborted write) is cut off before booking goes on; the
chain before it stays.

**Catch-up.** Without `--apply`, `import-rounds --dir <folder>` only counts (new, known, evidence incomplete, booked in
part, void, conflict, invalid) and writes nothing; every file is classified against the state after the files before it
and goes through the row check of the booking (without a session query). The count is that of `--apply` as long as no
ledger has lost rows; the count does not check for lost rows (R8). After a successful count it is exit 0, also with
conflicts. With `--apply` it books every file like `import-round` and ends with exit 4 on a conflict, otherwise 5 on
incomplete evidence, otherwise 3 on an audit finding `audit: …`, otherwise 1 on an invalid row, otherwise 0. Whether a
last line is torn is decided by the missing line ending in the raw bytes (also in the middle of a UTF-8 character).

**Setup (`init`).** Creates the house home with `panel/` and `rounds/` and last writes `house-rounds.json` with
`panel_dir`, `runs_log` (`runs.jsonl` in the folder), `rounds_dir`, `defect_classes` `null`, `mirror_dir` `null` and
`session_link` `false`. The command never changes existing settings; if `rounds_dir` is missing in them, it names the entry
(exit 1). A second call adds what an aborted one did not create. That the house home must lie outside the reviewed project
folder (ModelQuorum refuses `--log` below `--root`) is something it says but does not check.

**Reading in without the house runner (`import-panel`).** The input is the lineup file of the panel, the folder of its
`--out` and the run log from `runs_log`. The stem is `<panel_id>-r<round>`. Before the first piece of evidence it checks:

1. *Lineup file.* `type` `review`, one to three seats, each with `tool`, `role` and an `id` that no other seat has, at
   least one `voting`; `timeout_ms` and `max_turns` are, when named, positive whole numbers. Unknown fields are ignored.
2. *Lineup and folder.* `type`, `question`, `paths` and `tool` of every `<seat>.request.json` equal the lineup; files of a
   seat not named are a contradiction. The reasoning effort and, without `route` or `fallback`, the model equal
   `thinking_requested` and `model_requested` of the result; if the lineup names nothing, `not_requested` stands there or,
   for a tool without this option, `not_supported`. Role and limits stand in no result file and cannot be compared.
3. *Run log.* The line of every run carries `panel` with this seat; all name the same `panel_id` and round. `route` of
   the line is the route of the lineup; with `fallback` some route stands there; with neither `route` nor `fallback`
   there is none. Which route the fallback list contains is said by none of the files.
4. *Seat without a result.* It counts as refused (`usage_error`, without `run_id`) only when its `.ask.txt` has exactly
   the two lines of the refusal and the run log has no line of this panel for it. If all seats were refused, there is
   nothing to book.
5. *Bookable.* Both pieces of evidence are created in an intermediate folder under `panel_dir` and judged there against
   all ledgers as with `import-round`.

Incomplete evidence is exit 5, contradictory evidence exit 4, an unreadable defect class catalog exit 2, errors in the
lineup file, other settings, names and `--panel` exit 1; nothing is published then. After that, in this order,
`panel_dir/<stem>` with the copies of the `<seat>.ask.json`, `rounds_dir/<stem>-runde.json` and the booking by
`import_round` are made. Check 5 and the first two steps run under `keys.lock`. If only the booking fails or R8 refuses
it, the evidence stays; the same call books it as soon as the cause is removed. The round file carries `stem`, `project`,
`package`, `gate`, `panel_id`, `origin` (when all runs name the same one), `reviewers` and `procedure.seats` with the
named limits, but no time, no panel state and no versions of the procedure. The state `status.recipe_version` is therefore
always `partial`, the value stays the hash of the recipe. A repeated call goes on using equal evidence files, adds missing
ones and never overwrites; a difference (also in project, package, gate or role) is exit 4. The folder from `--panel` is
only read: if a write target lies in it, it is exit 1, and also when `panel_dir/<stem>` or the round file is a link.

**Assessment and fix.** `house-assess` takes assignments of the form `ASSIGNMENT_FORM` and appends one new `finding` row
per changed assessment; the import row stays. Without an assessment, `assessment` is `null` with `not_observed` (report:
“assessment pending”). Every assessment needs `decided_by` and `reason` as non-empty text. Second classification rule: if
counter-evidence refutes the concrete claim of a finding, the assessment is `rejected`, not `unclear`, and the reason
names the contradiction.
`duplicate_of` names an older finding of the same project; older means: its Quorum run began earlier (`started_at`,
otherwise the time in the `run_id`), regardless of the import order; an equal or unknown start of the run establishes no
order. A finding with `duplicate_of` counts as the same case as its original; the project report names `findings <n>,
cases <m>` before the trend table.
`house-repair` books a `repair` row of version 1.2 with `finding_id`; `repair_id`, `finding_id`, `patch_ref`, `test_ref`
and `test_evidence` are non-empty text, the finding must be `confirmed`, `source_run_id` is its run (a different value is
rejected). Older `repair` rows without `finding_id` stay valid.

**References of a fix row** (`house-repair` and `house-settle`, against the required folder `--repo`). `patch_ref` is
`commit:<hash>` (7 to 64 hex characters, commit present in the repo) or `file:<path>`; `test_ref` is `<path>` or
`<path>::<test name>`, everything after the first `::` stands literally in the file (so only the test name, without the
class before it). Paths are relative to `--repo`, point to a file in it and do not leave it. Only the existence is
checked, not whether the test hits the defect. **Accepted risk:** a confirmed finding that is deliberately not fixed gets
a row with `patch_ref` `accepted:<who>`, `test_ref` `none` and the reason in `test_evidence`; both values are valid only
together. It counts where a fix row is required and stands in the report as `accepted risk`, not as `repair`. A wrong form
or a missing reference ends with exit 2 in both commands. Rows already booked are not checked again.

**Fixed booking per package (`house-settle`).** The input file is an object with exactly `assignments` (form
`ASSIGNMENT_FORM`, `ASSIGNMENT_OPTIONAL` allowed as with `house-assess`, every `finding_id` once) and `repairs` (exactly
`REPAIR_KEYS`, every `repair_id` once); both lists may be empty.

1. *Late import.* Every round file in `--rounds` that belongs to project and package by the assignment above goes through
   `import_round`; that stays booked even if step 2 fails. A round file that cannot be read as JSON is assigned only
   through the table of stems. A `conflict` ends with exit 4. An `incomplete` ends with exit 5 when it lies in the scope
   and no valid attempt is booked for the same round of the same gate; otherwise it appears as the line
   `note: evidence incomplete: <stem> (<reason>)`.
2. *Check and booking* under `keys.lock` and the write lock of the ledger. The scope is all findings of all booked
   attempts of the package, also of a `void_attempt` and also of advisory seats: with `--gate G --before-round N` (N from
   2) only this gate and rounds smaller than N, with `--close` all. Every round 1 to N-1, with `--close` per gate up to
   the highest one (from all attempts including void ones), needs a valid attempt (`attempt`). Findings of the package
   outside the scope may stand in the file, are booked and do not block; a finding of another package is an input error.

A finding is complete when it is `rejected` and has a reason; when it is `confirmed`, has no `duplicate_of` and has at
least one fix row; or when it is `confirmed` and has a `duplicate_of`, every finding of the chain is confirmed and the
last one has a fix row; the chain applies across the project, so also across packages. With the setting `defect_classes`
it also needs the defect class that the paragraph “Defect class and completeness” requires, for a duplicate at the
original. `unclear` and not assessed are open. What is checked is the state after the assessments of the file; on an
error or an open finding step 2 writes nothing. The assessments are booked first, then the fixes. An assessment that
equals the last one of the same finding and a fix row that is already booked with the same content count as
`already booked`; the same `repair_id` with other content is a conflict. After an abort while writing, a repeated call
with the same file adds the missing rows and first cuts off a torn last line.

| Exit (`house-settle`) | Meaning |
|---|---|
| 0 | complete and booked |
| 2 | input error: call, file, reference not present, finding of another package, fix of a finding that is not confirmed, gap in the rounds, no attempt booked |
| 3 | open findings or an audit finding of the check of the required fields (`audit: <rule> ...`, see “Check at every booking”); nothing of the file is booked |
| 4 | conflict (round or `repair_id`) |
| 5 | incomplete evidence of a round |
| 1 | any other operational error |

**Check before a round (`house-check`).** The command only reads: it writes nothing, creates no lock file and does not
wait for a held lock. It checks in this order:

1. *Setting `projects`.* A non-empty list of simple names of the form `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`, unique regardless
   of letter case and without `unassigned`. It is the only source of the known projects. Only `house-check` and
   `house-assign-areas` check its content; all other commands also run with a missing or invalid list, so that the list
   does not prevent the booking of a round that has already run.
2. *Project, package and gate.* The project stands letter for letter in `projects`; package and gate have the same form.
3. *Spelling of the package.* If a package is booked in the ledger of the project that differs only in letter case, the
   command refuses and names the booked spelling. If the requested spelling itself is booked, it applies.
4. *Changed paths*, only with the option `--path` (repeatable, one file each), also for a booked package. First the form
   of every path is checked (below, without a `/` at the end); each wrong one is named with its reason, and the
   command ends without looking for areas. Otherwise every path must have an area, each one judged on its own as in the
   import. The command refuses with the number of paths without an area and the areas in use, and for each of these paths
   prints two lines: `no area: <path>` and the call that gives it one,
   `python -m modelledger house-assign-areas '--project=<P>' '--home=<H>' '--area=<area>' '--path=<path>' --apply`. The call
   is written for PowerShell: single quotation marks in a value are doubled, also the typographic ones (U+2018 to U+201B).
   Only `<area>` is left to fill in; run unchanged, the call is refused. If an entry of `areas` itself gives a path the
   name `unassigned`, the second line says instead that this name must be changed by hand: a new entry behind it would
   have no effect.

Every attempt counts as booked, also a `void_attempt`. If none is booked for the package and there is nothing to refuse,
the line `note: new package <K> in project <P>` appears. A last ledger row without a line ending is skipped and stays.

| Exit (`house-check`) | Meaning |
|---|---|
| 0 | assignment allowed |
| 2 | refused, usage error, `projects` missing or invalid, settings of the house home unreadable or faulty, defect class catalog unreadable |
| 1 | any other error, for example a damaged ledger |

**Give paths an area (`house-assign-areas`).** `--project P --area A --path X [--path Y …] [--apply]` adds entries to the
setting `areas` of a project that stands in `projects`. It needs no ledger of the project.

- *Path.* A file or a folder relative to the repo, which need not exist: with `/`, not absolute, without an empty segment,
  `.`, `..`, `.git`, a backslash, control or invisible characters, the characters `<>:"|?*`, or a segment ending with a dot
  or a space. A folder may end with one `/`, which is not stored.
- *Area.* Only the letters a to z and A to Z, digits, spaces and `-`, `_`, `.`, `/`, `&`, without a space at either end;
  not `unassigned` or `multiple`. Entries that are there are not judged by this rule. Only when one of
  them gives a requested path the name `unassigned`, the command refuses (exit 2) and says that this name must be changed
  by hand.
- *What is added.* The paths are taken in their order, and an entry added by the same call counts for the next path. A path
  that has an area keeps it, and the area is shown. New entries stand at the end of the list, so earlier ones go first. An
  entry added later has no effect on a path that an earlier one covers.
- *Writing.* Without `--apply` the command only shows what it would add. With it, the settings are read, checked, extended
  and replaced in one step under the lock `keys.lock`, which every booking takes too. A booking that waited for the lock reads
  `areas` again and uses the new entry. All other settings keep their value
  and order; the layout of the file may change. Without a new entry the file stays as it is. Under the same lock the copy
  of the settings in `mirror_dir` is brought up to date.

| Exit (`house-assign-areas`) | Meaning |
|---|---|
| 0 | added, shown or nothing to do; also when only the copy failed (`mirror: not written: …`): the entry is valid, the next booking copies again |
| 2 | usage error, wrong project, path or area, settings of the house home unreadable or faulty, defect class catalog unreadable; no setting changed |
| 1 | any other error, for example a held lock; no setting changed |

**Package report.** `house-report --package K` shows only this package and ends with its closing line; without `--package`
the section `## Trend by package` follows after `findings <n>, cases <m>` with the same line per package, ordered by the
earliest start of a run. The line names per gate the number of rounds with a valid attempt, `void attempts`,
`aborted runs` (`abort_reason` set), `runs without verdict <n> (aborted <m>)` (runs without a verdict, of these aborted
ones), `findings`, `cases` (a case counts in every package in which it occurs), `confirmed`, `rejected`, `open` (every
finding that is not complete, also a confirmed one without a fix), `fixes`, `accepted risks`, `unclear <u>`, `not assessed
<k>` and `acceptance rate <p> % (<b> of <b+a>)`, and per provider the review time (`review time`, sum of the `duration_ms`
of all booked runs, not the waiting time) and input and output tokens. If a value is missing, `(not observed: n runs)`
stands beside the sum, without any value only `not observed: n runs`, never 0. Every finding line ends with
`[<stem>, run <run_id>]`. Per `finding_id` the last assessment counts, duplicates included: `b` is the confirmed, `a` the
rejected findings; `unclear` ones and those not assessed do not enter the rate. If `b+a` equals 0, it reads
`acceptance rate not observed`. In every line of the report a missing value reads `not given` (package, gate), `state not
observed` (panel state) or `no verdict` (verdict); a missing round or attempt number is left out together with its label.

**Required fields and settings of version 1.2.** Every new `run` row carries `area`, `reviewer_effort` and
`recipe_version` with a value or with the state that says why it is missing. The source per field is named by the table
`SOURCE_FIELDS` in `contracts.py`: file (round file, run log or result of the reviewer) and field in it, for fields that
depend on the tool the value per tool (`supplied`, `not_supported`, `not_applicable`; a tool without an entry is
`not_connected`). The import does not read the places from the table; the check (`house-audit`) does and so finds a
connection that got lost.

| Field | Source | State when empty or incomplete |
|---|---|---|
| `area` | round file `review_state.changes` and setting `areas` | `not_observed` (no changed path) |
| `reviewer_effort` | run log `run.thinking_effective`; table: `codex` `supplied`, `vibe` and `claude` `not_supported` | `not_supported` (the run log says so), `not_connected` (tool without an entry), otherwise `not_observed` |
| `recipe_version` | the first 8 hex characters of the SHA-256 of the recipe (`recipe`, keys sorted, without whitespace, UTF-8) | `partial` when a part of the recipe is `null` |
| `defect_class` (`finding`) | result of the reviewer `findings.items.class` | see “Defect class and completeness” |

**Recipe.** `recipe` brings together `RECIPE_FIELDS`: `rubric_id`, `tool`, `tool_version` from the run log,
`quorum_version` and `runner_version` from `procedure` of the round file, `max_turns` and `timeout_ms` per seat from
`procedure.seats.<seat>`. For the tool `codex`, `max_turns` is `not_applicable` (no value, no flaw). If `procedure` is
missing (round files from before the house runner that writes it) or a value in it (with `import-panel` always both
versions), these parts are `null` and the state `status.recipe_version` is `partial`. `recipe_version` identifies the
recipe, not the run: same recipe, same value.

**Area (`area`).** From the changed paths of the round file and the setting `areas`
(`{project: [[start of the path, area], ...]}`): the first entry whose folder matches a path determines its area. If one
path has no area, `area` of the whole round is `unassigned` and the import reports `note: no area for <path>`;
otherwise, if the round touches several areas, `area` is `multiple`; without a changed path `area` is `null` with
`not_observed`. `house-areas --project P --repo R` proposes the table (folders of the repo and paths of the findings
without an area, with the number of findings that the entry would take over) and changes no setting. It proposes no area
named `unassigned` or `multiple`; a note names such a folder or file and says to give the path another area name by hand.
`house-assign-areas` adds entries, and `house-check --path` refuses a path without an area before the round.

**Defect class and completeness (`defect_class`).** The setting `defect_classes` (absolute path of the defect class
catalog, `classes[].id`) switches the defect class on. The import takes over the class of the reviewer when it stands in
the catalog; otherwise `defect_class` stays `null` with `not_observed`. If the reviewer named a class that is missing
there, the import reports `note: class <K> not in catalog`; if it named none, it reports nothing.
`house-assess` and `house-settle` take it per assignment as the optional field `defect_class` (not for a duplicate; it
stands at the original); a class outside the catalog is an input error (exit 2). It is needed for every confirmed finding
of the level `MUST` or `SHOULD` and for the confirmed original of such a duplicate. A finding that needs it and does not
have it is not complete: `house-assess` books and, for a finding of the file, ends with exit 3 and
`open: <finding>: defect class missing`, for a duplicate `open: <finding>: defect class of original <end of the chain>
missing`; `house-settle` counts it among the open findings. Without the setting no defect class is checked or required, a
given one is an input error (exit 2), and every command says `note: defect_classes is not set ...`.
The value `null` means “deliberately not used”: the same behavior without this line.

**Follow-up row (`house-refresh`).** The command reads `area`, `reviewer_effort` and recipe again from the round file in
the folder `rounds_dir` and the run log and looks up every guest session in the state `pending` again. For every run
whose values have changed it appends a new `run` row with the same `run_id` and `refreshed_at` set; booked rows stay,
and every evaluation reads the last row of a run. Without `--apply` it only counts
(`to refresh <n> (counted, nothing written)`), with `--project P` only this ledger. If `rounds_dir` is missing, it ends
with exit 2. If the round file or the log line is missing or does not match the booked attempt, the run keeps its
values, and a line `note: <project>: <stem>: ..., values unchanged` says so. The new rows are checked like those of the
import (exit 3 on an audit finding).

**Check (`house-audit`).** The command reads all ledgers of the house home, the run log, the round files in `rounds_dir`
and the copies in `mirror_dir`; it writes nothing and takes no lock. Per audit finding one line
`audit: <rule> <subject>: <text>; <way out>`, at the end `findings: R1 <n>, ... R8 <n>`.
`accepted: R1 <run_id>: <reason>` and `accepted: R3 <project> <run_id>: <reason>` are excepted runs, `note: ...` blocks
nothing. Exit 0 without an audit finding, 1 with one, 2 on a wrong call, invalid settings or an unreadable file (if
`rounds_dir` is missing or is not a folder, it is exit 2).

| Rule | Finding | Way out |
|---|---|---|
| R1 | a run of a panel stands in the run log but in no ledger; applies from `audit_since` and only when the run is older than 24 hours | read in the round (`import-panel`, or `import-rounds --apply` if the house runner wrote a round file), or enter the run with a reason in `audit_accepted` |
| R2 | a required field is empty or differs although the source has a value; also `recipe_version` or its state do not match the recipe; at the booking of a finding row also the class that the reviewer or the assignment gave, against the booked one | correct the setting or the import, then `house-refresh --apply`; for the class correct the import and book with `house-assess` |
| R3 | a field without a connection (empty with the state `not_connected` or without a state), or in the round file `procedure`, the seat in it or a value that the tool needs is missing (only from `procedure_since`); at the booking also a finding row without a class and without a state that explains it | `house-refresh --apply`; for the procedure correct the house runner (not for a round from `import-panel`, which never names the versions) and in both cases enter the run with a reason in `audit_accepted`; for the class with `house-assess` |
| R4 | a source delivers a value that the table `SOURCE_FIELDS` calls `not_supported` | correct the table |
| R5 | for a tool for which a field is `not_supported`, the version of the latest run that names one was not checked | check it, then enter the version in `checked_versions` |
| R6 | a confirmed finding needs a defect class and has none | `house-assess` with `defect_class` |
| R7 | the round has a changed file without an area (`area` `unassigned`) | add to the setting `areas`, then `house-refresh --apply` |
| R8 | a ledger has lost rows that its copy has (see below) | first save both states, then proceed by case as under “Copy and check for lost rows” |

**Check at every booking.** Every command that books runs or assessments (`import-panel`, `import-round`,
`import-rounds --apply`, `house-assess`, `house-settle`, `house-refresh --apply`) checks the booked rows by the same
table: `import-panel`, `import-round` and `import-rounds` the runs of the import (R2 to R4) and the classes of the
findings, `house-assess` the classes of the assignment, `house-settle` the runs of the scope, the classes of the file
and with `--close` also R5 and R7, `house-refresh` the new rows. An audit finding reads `audit: <rule> ...` with the way
out and is exit 3. The rows stay booked; only `house-settle` books nothing of its file on an audit finding. Precedence
of the exits: `import-round` conflict 4, incomplete evidence 5, then an audit finding 3; `import-rounds --apply`
likewise 4, 5, 3, then 1 on an invalid row; `house-assess` 3 when a finding of the file lacks a needed defect class, or
on an audit finding (a finding that is open for another reason, such as `unclear`, is exit 0 here; `house-settle` checks
that); `house-repair` checks no required fields. After R8 nothing is booked in the affected ledger, exit 3 with each of
these commands and with `house-repair`; `import-rounds --apply` and `house-refresh --apply` go on with the other
ledgers.

**Copy and check for lost rows (`mirror_dir`, R8).** The setting `mirror_dir` (absolute path, a folder other than the
house home) names the folder of the copies. After every booking, also without a new row, the copy of every booked ledger
and of `house-rounds.json` is brought up to date at the same relative place, each file in one step (temporary file, then
replace); if that fails, the old copy stays, the booking is valid, and the line `mirror: not written: ...` says so. A
ledger only ever grows, so the copy is always a beginning of it. That is checked before every booking: if the copy is
not a beginning of the ledger, R8 is an audit finding, nothing is booked and nothing copied in this ledger, exit 3. Way
out by case: if the ledger is missing or lacks rows of the copy (`the ledger lacks the rows of the copy from line N on`,
`the ledger is missing`), save both states, then copy the ledger back from the copy; if the two differ from line N on,
save both states, rename the old copy (no longer ending in `.jsonl`), book the rows that only it has again and check
with `verify-ledger` and `house-audit`. Without `mirror_dir` every booking command reports
`note: mirror_dir is not set ...`: no copy, no check for lost rows. With `null` (“deliberately not used”) the same
applies without this line.

**Further settings.** `rounds_dir` (absolute path of the folder of the round files, for `import-panel`, `house-refresh`
and `house-audit`), `checked_versions` (`{tool: [version, ...]}`, further versions for which a field was checked as
`not_supported`, adds to the table), `audit_since` and `procedure_since` (time with zone, from when on R1 and the part
`procedure` of R3 apply; without `audit_since` R1 checks every run, without `procedure_since` the part `procedure` does
not apply) and `audit_accepted` (`[[run_id, reason], ...]`, the runs excepted from these two). An unknown setting is an
error.
