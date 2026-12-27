# ModelLedger interface contracts

Use this index in a complete source checkout to check compatibility before reading or writing review data. To track a project, start with [Settings](#settings) and [Round import](#round-import). To compare reviewers on fixed cases, start with [Scoring](#scoring).

The [package contracts](modelledger/CONTRACTS.md) define the data formats and counting rules. The [command reference](modelledger/README.md#command-reference) describes how to use them. See the [glossary](CONTEXT.md) for terms such as *run* and *attempt*.

Check the [Python release](pyproject.toml) and [npm release](npm/package.json) separately from each record's schema and each input's format version.

## Assessment

Record decisions about findings while preserving earlier assessments.

- Detail and compatibility — Use [experiment assessments](modelledger/CONTRACTS.md#16-replacement-rule-and-assessment) for `assess` and [house rounds](modelledger/CONTRACTS.md#20-house-rounds) for `house-assess` and `house-settle`.
- Validation — For a project, [assess the findings](README.md#3-assess-the-findings) by ID. Settlement also checks the scope, duplicate chains, required defect classes, and evidence of repairs or accepted risks.
- Failure — A saved assessment can leave a finding open. For example, `unclear` blocks settlement. If `house-assess` returns 3, check both `open:` and `audit:` lines. A missing required defect class produces `open:`. An audit gap produces `audit:`. Decisions are saved except for R8, which prevents the write. Earlier round imports can remain even if settlement fails.
- Verification — [Assessment history](modelledger/tests/test_report.py), [settlement and duplicates](modelledger/tests/test_house_settle.py), and [classification checks](modelledger/tests/test_house_required.py).

| `house-settle` exit code | Meaning |
| --- | --- |
| 0 | Settlement completed. |
| 1 | Other operational error. |
| 2 | Invalid input, a gap in the required rounds, or no recorded attempt. |
| 3 | Open findings or an audit issue. No assessments or repairs from the settlement file are recorded. |
| 4 | Conflicting round evidence or repair ID. |
| 5 | Incomplete round evidence that blocks settlement. |

## Ledger record

Store one typed record per line in a hash chain.

- Detail and compatibility — [Record fields](modelledger/CONTRACTS.md#1-field-set-10-by-record_type), [accepted schema versions](modelledger/CONTRACTS.md#3-required-fields-and-conditional-exceptions), [numeric status](modelledger/CONTRACTS.md#4-status-of-each-number), and [schema extensions for imported rounds](modelledger/CONTRACTS.md#20-house-rounds).
- Validation — Check [field constraints](modelledger/contracts.py), [chain rules](modelledger/CONTRACTS.md#5-ledger-row-and-chain), and [locking](modelledger/CONTRACTS.md#6-lock).
- Failure — The [general writer](modelledger/ledger.py), `house-assess`, and `house-repair` refuse to append after an incomplete final line. The [round writer](modelledger/house_round.py) can remove that tail after validating the proposed rows for `import-round`, `import-rounds --apply`, `house-settle`, or `house-refresh --apply`. A panel import uses the same round writer.
- Verification — [Record validation](modelledger/tests/test_contracts.py), [concurrent writes and truncation](modelledger/tests/test_ledger.py), and [interrupted imports](modelledger/tests/test_house_round.py).

## ModelQuorum result

Read an individual review result or a run log entry produced by ModelQuorum.

- Detail and compatibility — [Accepted formats and required fields](modelledger/CONTRACTS.md#19-result-of-modelquorum-mq_result).
- Validation — The [reader](modelledger/mq_result.py) checks the structure required by the input format. The producer remains responsible for the meaning of the reported values.
- Failure — A missing or unsupported format version makes the input invalid. Keep the original result for diagnosis.
- Verification — [Result and log reader tests](modelledger/tests/test_mq_result.py).

## npm metadata

The npm module exports installation metadata for JavaScript callers.

- Detail and compatibility — [Named exports](npm/index.js) and [npm version and Node.js requirements](npm/package.json).
- Validation — Compare `name` and `version` with the npm manifest. Compare `pythonPackage` with `project.name` in the [Python manifest](pyproject.toml). The `install` string must contain `pip install` followed by that Python name.
- Failure — If the import fails or a value differs, check which package tree is loaded before relying on the installation hint.
- Verification — From the repository root, run the command below and compare the four values. It prints the hint without installing anything.

```sh
node --input-type=module -e "import {name,version,pythonPackage,install} from './npm/index.js'; console.log({name,version,pythonPackage,install})"
```

## Round import

Import existing ModelQuorum evidence into a project ledger without rerunning the review.

- Detail and compatibility — [Round evidence and import rules](modelledger/CONTRACTS.md#20-house-rounds) and [the panel workflow](README.md#2-run-the-four-commands).
- Validation — For `import-panel`, the [panel importer](modelledger/panel_import.py) cross-checks the lineup file, output folder, and run log. For `import-round`, the [round importer](modelledger/house_round.py) checks the round file against the run log and individual results. Repeating an import with identical evidence does not duplicate records.
- Failure — Conflicting evidence returns 4 and incomplete evidence returns 5. For exit 3, read the audit message. R8 reports that a ledger no longer contains all records of its mirror. It blocks the write to that ledger. Other audit findings can leave records in place. If only the ledger write failed, keep the local panel evidence and retry after correcting the cause.
- Verification — [Panel checks and retries](modelledger/tests/test_panel_import.py), [round import tests](modelledger/tests/test_house_round.py), and [audit and mirror tests](modelledger/tests/test_house_audit.py).

## Scoring

Score an experiment against a reference list of known defects.

- Detail and compatibility — [Counting modes](modelledger/CONTRACTS.md#9-counting-modes) and [evaluation packages](modelledger/CONTRACTS.md#14-evaluation-package). The input files are defined under [data forms](modelledger/CONTRACTS.md#7-data-forms) (cases, references, and assignments) and [experiment files](modelledger/CONTRACTS.md#12-experiment-files) (plans and results).
- Validation — Two evaluations can be compared only if their cases, case versions, reference hash, assignment rule, and parser match. A metric with a zero denominator is undefined. Project reports use a separate [acceptance rate](modelledger/CONTRACTS.md#20-house-rounds).
- Failure — If one of these values differs, the comparison stops and names the difference. Retain the original evaluation and its references.
- Verification — [Scoring tests](modelledger/tests/test_scoring.py), [case and reference files](modelledger/tests/test_cases.py), [comparison checks](modelledger/tests/test_report.py), and [counting and assignment rule compatibility](modelledger/tests/test_further_defects.py).

## Settings

Configure an evaluation project or the storage location for imported rounds.

- Detail and compatibility — [Project settings](modelledger/README.md#settings) and [template](modelledger/templates/review-metrics.json). The [house home](modelledger/CONTRACTS.md#20-house-rounds) has separate settings.
- Validation — The [project loader](modelledger/settings.py) checks the keys for this source version. For imported rounds, [`init`](modelledger/home_setup.py) creates missing setup files and preserves existing settings.
- Failure — An unknown setting fails validation in both settings files. If existing house settings lack `rounds_dir`, correct them before importing a panel. Repeating `init` will not overwrite them.
- Verification — [Settings validation](modelledger/tests/test_settings.py), [reference tables](modelledger/tests/test_docs.py), and [initialization tests](modelledger/tests/test_home_setup.py).
