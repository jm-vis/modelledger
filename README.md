<img src="https://raw.githubusercontent.com/jm-vis/modelledger/main/docs/assets/banner.png" width="100%" alt="ModelLedger banner">

# ModelLedger

Records and measures AI review runs.

What does a review by a second model add? ModelLedger answers that with numbers from your own reviews: what each
reviewer found, how much of it you confirmed, how long it took and how many tokens it used. On cases with known defects
it also measures precision and recall.

MIT licensed, Python, on PyPI as `vis-modelledger`.

## Install

You need Python 3.12 or later.

```bash
pip install vis-modelledger
python -m modelledger selftest
```

The self-test runs the included demo cases with stored answers, so it calls no model. It keeps its work folder and prints
where that is. The distribution is named `vis-modelledger`, the import name is `modelledger`.

## Two ways to use it

| | A. Compare reviewers on fixed cases | B. Track the reviews of your project |
|---|---|---|
| Question | How many of the known defects does a reviewer find, and how much of what it reports is right? | What do the reviews find in my project, how much of it was confirmed, and how much review time and how many tokens do they use? |
| Input | Fixed test cases with a reference list of the known defects. Demo cases are included; for your own cases you provide both. | Finished panels of ModelQuorum, no other kind of review. |
| Result | Precision and recall per review instruction (an "arm"); `report --compare` sets two evaluations side by side. | Findings, your assessments, review time and tokens. A missing measurement is counted as `not observed`, never as 0. |
| You need | Python. A replay of stored answers calls no model. Only a live review also needs Node.js, ModelQuorum and a signed-in reviewer. | See [What you need](#what-you-need). |
| Start | `python -m modelledger selftest` runs the demo cases without a model. | The four commands [below](#2-run-the-four-commands). |

Only way A gives recall, because recall needs the list of known defects. On both ways a person, or a tool of theirs,
judges the findings: on way A by matching them to the known defects, on way B by confirming or rejecting them.
ModelLedger only does the counting; until a finding is judged, the report of way B shows `assessment pending`.

## From a review to a report

[ModelQuorum](https://github.com/jm-vis/modelquorum) lets another AI coding tool review your files.
ModelLedger books the result and reports on it.

### What you need

- Python 3.12 or later and ModelLedger 0.1.0 or later (see [Install](#install)).
- Node.js 20 or later and ModelQuorum (`npm install -g modelquorum`).
- At least one reviewer that is installed and signed in: Claude Code, Codex or Mistral Vibe. Codex works as
  a reviewer on Windows only. Vibe does not review a folder that holds `.vibe` or `.agents/skills`; give it a
  fresh copy of the files to review. How to set up a reviewer: see the
  [README of ModelQuorum](https://github.com/jm-vis/modelquorum#readme).

### 1. Write the lineup file

Save this as `lineup.json` next to your project folder, not inside it, as UTF-8 without a byte order mark
(ModelQuorum refuses the file otherwise):

<!-- lineup-example -->
```json
{
  "type": "review",
  "mode": "parallel",
  "question": "Review src/app.py for bugs and missing edge cases.",
  "paths": ["src/app.py"],
  "seats": [
    {"id": "reviewer-1", "tool": "codex", "role": "voting"}
  ]
}
```
<!-- /lineup-example -->

Set `tool` to your reviewer (`claude`, `codex` or `vibe`), and `question` and `paths` to what you want reviewed.

### 2. Run the four commands

Run them in the project folder:

<!-- first-use -->
```bash
python -m modelledger init
modelquorum panel --request ../lineup.json --root . --out ../review-1 --log "$HOME/.modelledger/runs.jsonl" --round 1
python -m modelledger import-panel --lineup ../lineup.json --panel ../review-1 --project my-app
python -m modelledger house-report --project my-app
```
<!-- /first-use -->

`init` is needed once. It prints the path for `--log`. That path always counts: `$HOME` of your shell can differ from
the user folder Python uses.

`modelquorum panel` ends with one of these exit codes:

- 0, 10, 14 or 15: go on with the import.
- 2: no seat started. Correct the call and repeat it.

After 15 every seat may have been refused, and after any of the four a file the import needs may be missing because it
could not be written. `import-panel` then names what is missing and ends with exit code 5. If only `--log` pointed to
another file, no new review is needed: add the lines of that file to the run log named by `init` and import again.
Otherwise remove the cause and run the panel again with a new `--out`.

### 3. Assess the findings

The report lists the findings below their seat, one line per finding:

```text
- <finding_id> MUST <place>: assessment pending [<stem>, run <run_id>]
```

The report does not show the text of a finding. It is in `<seat>.ask.json` in the folder you named with `--out`, under
the same `finding_id`.

Decide on each finding and save your decisions as `assessments.json` next to your project folder, as UTF-8 without a
byte order mark. The file is a list with one entry per finding:

<!-- assessments-example -->
```json
[
  {
    "finding_id": "mq-20270104T091500012Z-0a1b2c3d-f001",
    "defect_id": null,
    "assessment": "confirmed",
    "duplicate_of": null,
    "decided_by": "Alex",
    "reason": "An empty title does give an empty slug."
  }
]
```
<!-- /assessments-example -->

- `finding_id`: copy it from your report.
- `assessment`: `confirmed`, `rejected` or `unclear`.
- `decided_by` and `reason`: who decided, and why. Neither may be empty.
- `defect_id` and `duplicate_of`: leave them at `null`.

Then book the decisions and show the report again:

<!-- assess -->
```bash
python -m modelledger house-assess --project my-app --assignments ../assessments.json
python -m modelledger house-report --project my-app
```
<!-- /assess -->

The report now shows your assessment instead of `assessment pending`. To change an assessment, edit the file and run the
two commands again. The changed assessment is a new row; the old one stays in the ledger.

If your data is at another place, add `--home` to both commands or set `MODELLEDGER_HOUSE_HOME`, see
[Where your data is](#where-your-data-is).

The example uses the default configuration created by `init`. If `defect_classes` is configured, see section 20 of the
[package contracts](https://github.com/jm-vis/modelledger/blob/main/modelledger/CONTRACTS.md) for required defect
classes and exit code 3.

### Good to know

- **Every review needs a new folder for `--out`**, for example `../review-2`. To repeat an import, use the folder that is
  there: nothing is booked twice, and an import that was stopped is completed.
- **Keep the lineup file of every panel unchanged** and name exactly that file in the import. The role and the limits of a
  seat (`timeout_ms`, `max_turns`) stand in no result file, so the first import cannot notice that they were changed. For
  a panel with another question or other seats, use a copy.
- **Choose the names before the first import.** `--project`, `--package` and `--gate` of an imported panel cannot be
  changed.
- **Counting.** Raise `--round` of `modelquorum panel` with every further round on the same subject; it takes 1 to 99. The
  report counts each round number once per package and gate if a voting seat started in it; attempts without a started
  voting seat are counted separately as void. For a new subject, add `--package <name>` to the import.
- **Run log.** The import finds a run only in the log that the setting `runs_log` names. If `--log` pointed elsewhere, the
  message of the import says so.

### Where your data is

All data is in one folder, `.modelledger` in your user folder:

| File or folder | Content |
|---|---|
| `house-rounds.json` | settings, written by `init` |
| `runs.jsonl` | run log, written by ModelQuorum |
| `panel/` | copies of the results, with the text of the findings |
| `rounds/` | one file per imported panel |
| `ledgers/` | the ledger, one file `<project>.jsonl` per project, with its lock file `<project>.jsonl.lock` next to it |
| `keys.lock` | lock file of the whole folder; like the other lock files it holds none of your review data and stays |

- **Another place:** `python -m modelledger init --home ../ledger-home` sets up the folder you name. Take a new or
  empty one. It must lie outside the project folder, because ModelQuorum refuses a `--log` inside `--root`. Add
  `--home ../ledger-home` to the other commands of ModelLedger too, or set the environment variable
  `MODELLEDGER_HOUSE_HOME`, and use the `--log` path that `init` prints.
- **Backup:** copy the whole folder, and every place outside it that you entered in `house-rounds.json`. The settings
  hold full paths; correct them if you restore it at another place.
- **Delete:** delete the folder. If you keep files of your own in it, move them out first. Your lineup files and the
  `--out` folders are yours and stay.

## Commands

| Command | What it does |
|---|---|
| `selftest` | runs the demo cases without a model |
| `init` | sets up the data folder |
| `import-panel` | books a finished panel of ModelQuorum |
| `house-report` | shows the reviews of a project, their findings and your assessments |
| `house-assess` | books your assessments |
| `house-repair` | books the fix and the test for a confirmed finding |
| `house-audit` | checks the ledgers against the run log and the stored results |
| `verify-ledger` | checks that the record chain of a ledger is intact |
| `run`, `score`, `report` | compare reviewers on fixed cases: review, count, report |

Run each one as `python -m modelledger <command>`. All commands with their switches and exit codes are in the
[package documentation](https://github.com/jm-vis/modelledger/blob/main/modelledger/README.md#usage).

## Data and privacy

- ModelLedger sends no telemetry and downloads nothing while it runs. With the settings `init` writes, the import and the
  report open no network connection. If you turn on `session_link` there, the import can start the program you name in it;
  whether that program uses the network is up to the program.
- A live comparison of reviewers starts ModelQuorum, which passes your code to the reviewer you chose and its provider.
- The data folder holds the text of the findings, your reasons, names from `decided_by`, file paths and session IDs in
  plain text. Restrict who can read it. [Where your data is](#where-your-data-is) lists every file.
- The [security policy](https://github.com/jm-vis/modelledger/blob/main/SECURITY.md) says how to report a vulnerability.

## Status

Version 0.1.0 is an alpha release and the first with the measuring tool itself. Commands and settings may still change
before 1.0; see the [changelog](https://github.com/jm-vis/modelledger/blob/main/CHANGELOG.md) before you update.

## Documentation

- [Usage](https://github.com/jm-vis/modelledger/blob/main/modelledger/README.md): commands, settings, reviewer paths.
- [Fields and counting rules](https://github.com/jm-vis/modelledger/blob/main/modelledger/CONTRACTS.md).
- [Architecture](https://github.com/jm-vis/modelledger/blob/main/ARCHITECTURE.md) and
  [glossary](https://github.com/jm-vis/modelledger/blob/main/CONTEXT.md).
- [Contributing](https://github.com/jm-vis/modelledger/blob/main/CONTRIBUTING.md).

## Related

ModelLedger belongs to a family of small tools by VISCONSULT:

- [ModelRoom](https://github.com/jm-vis/modelroom): which local model packages fit your machine.
- [ModelQuorum](https://github.com/jm-vis/modelquorum): let your AI coding tools consult each other.

## License

MIT, see [LICENSE](https://github.com/jm-vis/modelledger/blob/main/LICENSE).
