# ModelLedger architecture

ModelLedger helps a review lead ask what a second reviewer contributed, which findings held up and what the work cost. It also lets a maintainer account for a completed review without calling the reviewers again. This guide describes the [Python source package](pyproject.toml) and the separate [npm entry point](npm/package.json).

Start with [the two workflows](#context-and-scope) or [import and recovery](#runtime-view). The [package guide](modelledger/README.md) explains the commands. The [package contracts](modelledger/CONTRACTS.md) define the data and counting rules.

## Introduction and Goals

| Priority | Who needs what | Consequence for the design |
| --- | --- | --- |
| 1 | A maintainer needs a traceable history even if an import stops halfway through. | Keep evidence identifiers, link records in order and reconcile the same attempt before adding more rows. |
| 2 | An analyst needs comparable results. | Preserve the plan, reference cases, counting method and the distinction between an absent value and zero. |
| 3 | A review lead needs to understand both value and effort. | Keep the reviewer's verdict, each finding's assessment and usage or cost evidence separate. |

## Architecture Constraints

- [Python 3.12 or later](pyproject.toml) runs the measurement code without third-party runtime dependencies. The [npm module](npm/index.js) exports metadata and an installation hint. Installing it alone does not provide the measuring instrument.
- External evidence has its own formats. The [ModelQuorum reader](modelledger/mq_result.py) checks supported versions, required fields and the values it consumes. It relies on the producing tool to check the original guest call.
- Writers must coordinate access to local files. A multirow import can stop after writing some rows. Recovery must work with a valid partial history.

## Context and Scope

Choose between [two ways to use ModelLedger](README.md#two-ways-to-use-it). An experiment compares reviewers on fixed cases. A project report shows what happened in actual reviews. Live experiments and the standalone `probe` command with a live reviewer make model calls. Replay and importing saved rounds do not.

### Which reviewer finds more of the known problems?

```mermaid
flowchart TD
    A["1. Select the same test cases for all reviewers"] --> B{"How will you get the answers?"}
    B -->|Replay| C["2. Read saved answers"]
    B -->|Live review| D["2. Request new answers through ModelQuorum"]
    C --> E["3. Match findings to known defects"]
    D --> E
    E --> F["4. Check coverage and compare results by reviewer"]
```

Supply your own cases and reference list for a new comparison. Keep the references separate from the material the reviewer sees. Measure the share of known defects found (recall) and the share of reported findings that match the reference (precision). See [scoring](CONTRACTS.md#scoring) for the counting rules.

### What happened in a completed review?

```mermaid
flowchart TD
    A["1. Finish a ModelQuorum panel"] --> B["2. Check saved results against the lineup and run log"]
    B --> C["3. ModelLedger records the round"]
    C --> D{"Any findings?"}
    D -->|Yes| E["4. The review lead assesses each finding"]
    E --> F["5. Record decisions and any follow-up work"]
    D -->|No| G["6. Generate the project report"]
    F --> G
    C -.->|Optional| H["View the current report"]
```

You can request an interim report as soon as the round is recorded. If the lead confirms three findings and rejects two, the acceptance rate is 60%. Confirmed and rejected duplicates count like other findings. Pending and unclear findings stay out of the denominator. With no confirmed or rejected findings, the rate is `not observed`. A project report cannot tell you how many problems the reviewers missed.

### Which systems exchange data?

| Workflow | What crosses the boundary | Who controls it |
| --- | --- | --- |
| Experiment | [Replay](modelledger/reviewer_replay.py) reads saved answers. The [live adapter](modelledger/reviewer_modelquorum.py) sends selected material in a `modelquorum ask` question. The guest may send it to a provider. | The analyst chooses the reviewer and authorizes the input. ModelQuorum controls guest isolation. |
| Project review | [Round import](CONTRACTS.md#round-import) reads evidence from a saved ModelQuorum panel or a runner's round file without calling a model. | The operator retains the source files. The review lead supplies decisions and repair references. |
| Storage | Experiments and project reviews use separate storage. An optional [mirror](modelledger/house_mirror.py) copies project ledgers and settings. | The operator protects [both locations](SECURITY.md#data-handling) and writes only to primary storage. |
| Session record | A configured [local program](modelledger/session_link.py) connects runs to session records. For live experiments with Codex or Claude Code, ModelLedger asks it to ingest the guest's session file and then looks up the session. Imports and `house-refresh` only look up a session ID. | The operator selects the program with `session_link` and treats it as trusted code. |

ModelLedger does not block the guest from reading the reference store. A passed bait probe alone cannot establish isolation. Check the [reviewer path](modelledger/README.md#reviewer-path-modelquorum) and [reference data boundaries](modelledger/CONTRACTS.md#7-data-forms) before relying on live results.

## Solution Strategy

| Design choice | Benefit | Trade-off |
| --- | --- | --- |
| Keep a reviewer's report, the maintainer's assessment and the analyst's counting rules separate. | A rejected claim remains traceable without counting as a confirmed issue. | Readers must distinguish reported findings from confirmed issues when comparing totals. |
| Record cases, reviewer configurations and repetitions for controlled experiments. | A reference set lets analysts measure how many known problems a reviewer missed. | Building and maintaining reference cases takes work. Routine project reports alone cannot establish that rate. |
| Import saved review evidence and identify each attempt during [recovery](#importing-a-completed-round). | A retry can complete a partial import without duplicating rows or calling a reviewer again. | The operator must preserve the inputs and resolve conflicting records before retrying. |

## Building Block View

| Responsibility | Input and output | Source |
| --- | --- | --- |
| Dispatch and configure | Command and project settings select an operation and its storage. | [CLI](modelledger/__main__.py), [settings](modelledger/settings.py) |
| Run an experiment | Cases, references and a plan become run files and recorded evidence. | [Pipeline](modelledger/pipeline.py), [cases](modelledger/cases.py) |
| Obtain reviewer output | A stored answer or a call to ModelQuorum becomes a result that can be assessed. | [Replay](modelledger/reviewer_replay.py), [live adapter](modelledger/reviewer_modelquorum.py) |
| Prepare a project import | Initialize the ledger home and convert panel evidence into a round file and local results. | [Setup](modelledger/home_setup.py), [panel importer](modelledger/panel_import.py) |
| Import, settle and report | Round evidence and later decisions become project records and the project report. An audit compares the records with their sources. | [Round processing](modelledger/house_round.py), [audit](modelledger/house_audit.py) |
| Link a guest session | When enabled, a lookup by guest session ID can link a run to a local session record. An unsuccessful lookup can leave the link pending. | [Session lookup](modelledger/session_link.py) |
| Preserve records | A writer appends linked JSON records. An optional mirror copies project history and settings. | [Ledger](modelledger/ledger.py), [mirror](modelledger/house_mirror.py) |
| Evaluate an experiment | Run results and references feed counts, rates and a Markdown report. | [Scoring](modelledger/scoring.py), [metrics](modelledger/metrics.py), [reports](modelledger/report.py) |

See the [contract index](CONTRACTS.md) for individual interfaces and the [data model](modelledger/contracts.py) for record requirements.

## Runtime View

### Importing a completed round

Start with [`init`](README.md#2-run-the-four-commands) to create missing setup files. It preserves existing settings. For a saved panel, `import-panel` checks the lineup file, output folder, and run log before publishing local result copies and a round file. If all seats were refused, there is nothing to import. A runner that already supplies a round file can use `import-round`. Both paths use the same round writer.

```mermaid
flowchart TD
    A["Read round file, results, and run log"] --> B{"Complete and consistent?"}
    B -->|No| C["Report the gap or conflict"]
    B -->|Yes| D["Check identities under lock"]
    D -->|Conflict| C
    D -->|Already complete| E["Keep existing records"]
    E --> H["Inspect audit and mirror status"]
    D -->|New or partial| F["Append missing rows"]
    F -->|Interrupted| G["Retry from the same evidence"]
    G --> A
    F -->|Complete| H
```

A project, package, and gate identify the review sequence. One round can have several attempts. Each seat that starts can produce one run per attempt. A recorded attempt is void if no voting seat started. Keep the inputs to distinguish a retry of the import from another execution of the review.

Repeating a complete import with identical evidence adds no duplicate rows. If only the ledger write fails, preserve the local panel evidence. For an incomplete last line, follow the [writer-specific recovery rules](CONTRACTS.md#ledger-record). For exit 3, read the audit message before retrying. R8 blocks the write to the affected ledger. Other audit findings can leave valid rows in place.

### Why the panel state and the recorded verdict can differ

ModelQuorum tells its caller how to proceed. ModelLedger derives `round_verdict` from voting seats independently of the panel state. A void attempt has no verdict. In a nonvoid attempt, any vote to revise yields `REVISE`. Unanimous approval yields `APPROVED`. Otherwise the summary is null. The examples below use ModelQuorum 0.4.2 and the [round verdict rules](modelledger/CONTRACTS.md#20-house-rounds).

| Voting evidence | ModelQuorum panel state | Recorded round verdict |
| --- | --- | --- |
| All approve | `approved` | `APPROVED` |
| One approves and one requests revision | `escalate` | `REVISE` |
| All request revision through round 4 | `revise` | `REVISE` |
| All request revision from round 5 onward | `escalate` | `REVISE` |
| One requests revision and another has no verdict | `not_conducted` | `REVISE` |
| One approves and another has no verdict | `not_conducted` | `null` |

Use the panel result for the review workflow. `import-panel` does not record the panel state, so the project report shows `state not observed`. A recorded verdict cannot authorize a merge. Findings from advisory seats can still require assessment.

### Settlement and reporting

Use [`house-assess`](README.md#3-assess-the-findings) to record decisions. On exit 3, check both `open:` and `audit:` lines. A missing required defect class or an audit gap can leave decisions saved. R8 prevents the write. In contrast, `house-settle` first imports round evidence and then checks proposed assessments and repairs together. On exit 3 it withholds those changes. Earlier imports remain. See [assessment outcomes](CONTRACTS.md#assessment) before automating a retry.

### Comparing reviewers in a controlled experiment

The analyst chooses cases, review instructions (*arms*), and repetitions. Each combination defines [one run](modelledger/README.md#experiment-plan-and-unit-of-a-run). An experiment uses one reviewer configuration. To compare reviewers, run a separate experiment for each.

A live experiment starts with an isolation probe and a bait probe. If a probe fails or lacks evidence, the command exits with 2 and writes no plan or ledger records. The [pipeline](modelledger/pipeline.py) then saves the plan before running the cases. Replay reads saved answers and needs no probes. A live run requests new answers through ModelQuorum. A retry skips the probes but checks the isolation evidence of each call again.

```mermaid
flowchart TD
    A["Run the planned cases"] --> B{"Any runs marked failed?"}
    B -->|No| S["Match findings to known defects"]
    B -->|Yes| D{"Does the analyst request a retry?"}
    D -->|No| S
    D -->|Yes| E{"Do the inputs and reviewer still match the plan?"}
    E -->|No| F["Stop before a new call and check the differences"]
    E -->|Yes| G["Retry failed runs once and save the new attempts separately"]
    G --> S
    S --> C["Score the available results"]
    C --> H["Report the scores and any gaps"]
```

For example, if nine runs finish and one fails, the analyst can use `run --retry-failed` with the experiment ID. The nine completed runs stay untouched. The command retries only `failed` runs. It skips `aborted` and `invalid` runs and refuses a second retry. The original plan and first attempts remain available. See the [retry tests](modelledger/tests/test_integration.py).

[Scoring](CONTRACTS.md#scoring) reads the matches from `assignments.json`, which the analyst supplies. It uses the latest attempt for quality and retains the status and effort of each attempt. Check coverage first. `report --compare` requires an evaluation package from each experiment, created with `score --reevaluate`. The cases, case versions, reference hash, assignment rule, and parser must match.

## Deployment View

| Location | Contents | Operating rule |
| --- | --- | --- |
| Python environment | Measurement code and command entry point | Use the [Python manifest](pyproject.toml) for requirements. The source checkout also supplies tests excluded from the wheel. |
| Live experiment | A local [adapter](modelledger/reviewer_modelquorum.py) calls the ModelQuorum CLI on the host. | Install ModelQuorum and its selected guest tool. Configure provider access and check where the material is processed. Replay and round import need no live model connection. |
| Experiment directory | Probes, plan, run files, raw evidence, scores and reports | Keep the evidence and its plan together. Restrict access to inputs, outputs and backups. |
| [Round storage](README.md#where-your-data-is) | Settings, the ModelQuorum run log, panel evidence, round files, a shared key lock, and a ledger per project | Keep one authoritative location for writes. The default home is `.modelledger` in the user's home directory. Keep it outside the review workspace. |
| Optional mirror | A copy of the project ledgers and `house-rounds.json` | Protect the settings and records together. Only the ledger writer should update the mirror. |

Before changing versions, stop writers and back up the primary records and their settings together. Keep a recoverable backup independent of the mirror. Check the [reader contracts](modelledger/CONTRACTS.md) before resuming with another build. If the histories diverge, preserve both. Resolve the discrepancy before restoring a compatible set and verifying it.

## Crosscutting Concepts

- **Configuration.** Experiments use [project settings](CONTRACTS.md#settings) in `review-metrics.json`. Round imports use `house-rounds.json` in the selected home. Treat settings that select executable commands as trusted code.
- **Session records.** Fresh `init` settings disable session lookup and mirroring. With `session_link` set to `false` in `house-rounds.json`, no program starts and a supplied guest ID yields `not_supported`. Omitting the setting enables defaults. With lookup enabled, `house-refresh --apply` can retry pending links. Experiments have their own `session_link` setting in `review-metrics.json`, which does not accept `false`. If the program fails, the round or run remains recorded without a link. See [guest session states](modelledger/CONTRACTS.md#20-house-rounds).
- **Identity and concurrency.** An import checks keys across project ledgers under a shared lock. The target writer also holds its ledger lock. A retry reuses identifiers. Creating fresh identifiers would describe a different attempt. A round import reads all project ledgers in the same home. Use separate homes for projects that require isolation.
- **Access and attribution.** File permissions control access. The assessment check in `modelledger/matching.py` requires a nonempty `decided_by` value. A recorded name and an intact ledger chain cannot establish who signed in or had authority to approve a change. See [credential handling](SECURITY.md#credential-handling) for live reviews.
- **Integrity.** Run `python -m modelledger verify-ledger <file>` to check the chain explicitly. An import or a report is no substitute. The unkeyed hashes do not authenticate the writer. See [ledger records](CONTRACTS.md#ledger-record).
- **Operational evidence.** [Imported runs](modelledger/CONTRACTS.md#20-house-rounds) can record duration and input, output, cached input, and cache creation tokens. Keep missing values distinct from zero. Summing guest durations measures review effort. Concurrent calls can overlap in elapsed time. The reporting path needs no telemetry exporter.
- **Retention.** Keep review inputs until the result is reconciled. Removing an input leaves records, reports, logs, mirrors and backups to manage separately. Follow [data handling](SECURITY.md#data-handling) for each copy.
- **Independent versions.** Python and npm each have a package version. Stored record formats and accepted input formats have separate compatibility rules.

## Architecture Decisions

These tradeoffs are inferred from current behavior. No formal decision records are included in this repository.

| Decision | Consequence | Evidence |
| --- | --- | --- |
| Append follow-up decisions | Earlier observations remain inspectable. A reader must resolve which later assessment applies. | [Assessment and replacement rules](modelledger/CONTRACTS.md#16-replacement-rule-and-assessment) |
| Keep import independent from live review | An operator can repeat an import without paying for another call. Recovery depends on retaining the original evidence. | [Import checks](modelledger/house_round.py) |
| Separate counting from presentation | Reports can show percentages without rounding intermediate rates. Readers must still know which cases counted. | [Metrics](modelledger/metrics.py) and [reporting](modelledger/report.py) |

## Quality Requirements

| Goal and metric | Scenario | Pass criterion | Verification |
| --- | --- | --- | --- |
| 1. Integrity, detected changes | A writer changes one middle row without updating the chain. | Verification reports the inconsistency. | [Ledger tests](modelledger/tests/test_ledger.py) |
| 1. Recovery, duplicate records per retry | Import stops after the attempt row. | Retrying with the same evidence restores the missing records with zero duplicate attempts. | [Round tests](modelledger/tests/test_house_round.py) |
| 2. Comparability, invalid comparisons | The reference hash differs between evaluations. | The comparison stops and identifies the difference. | [Report tests](modelledger/tests/test_report.py) |
| 2. Scoring, undefined rates | A metric has a zero denominator. | The rate remains undefined. | [Metric tests](modelledger/tests/test_metrics.py) |
| 3. Value, acceptance rate | No finding has been confirmed or rejected. | Report `not observed` for the rate. | [Reporting rules](modelledger/CONTRACTS.md#20-house-rounds) |
| 3. Effort, review time per provider | Several guest runs report durations. | Sum the recorded durations for that provider. | [Report definitions](modelledger/CONTRACTS.md#20-house-rounds) |

These checks cover data quality and recovery. To evaluate savings, compare equivalent tasks, include retries once, and measure elapsed time separately. Compare cache reads and writes under the provider's accounting rules. A cache hit alone cannot establish a cost reduction.

## Risks and Technical Debts

These priorities reflect potential impact. Likelihood is unknown. The sources document constraints and test scenarios. No incident is inferred.

| Priority | Risk or technical debt | Impact | Mitigation | Residual risk | Review trigger |
| --- | --- | --- | --- | --- | --- |
| High | A misconfigured workspace could expose the reference store. [Isolation constraint](modelledger/README.md#reviewer-path-modelquorum) | The analyst may overestimate reviewer quality. | Restrict guest access and check isolation evidence. | A bait probe can miss access. | Guest tool or workspace permissions change. |
| High | A mirror update fails after a valid write. [Mirror and audit checks](modelledger/tests/test_house_audit.py) | Restoring only the copy can lose recent records. | Check for `mirror: not written:` even on exit 0. Keep independent backups. | `house-audit` does not flag a lagging mirror. | Storage or synchronization changes. |
| Medium | A caller treats an audit warning as an empty import. [Import rules](CONTRACTS.md#round-import) | Operators may repeat work or miscount attempts. | Inspect the ledger and retry with the same evidence. | Recovery depends on retaining the inputs. | An integration automates retries. |
| Medium | A session lookup remains pending. [Lookup rules](modelledger/CONTRACTS.md#20-house-rounds) | Analysts may compare incomplete records. | Check coverage and refresh pending links. | Missing source records can leave permanent gaps. | Session readers or formats change. |

## Glossary

Use the [project glossary](CONTEXT.md) for attempts within a round, runs, findings, assessments and verdicts. The [detail contract](modelledger/CONTRACTS.md) governs field values.
