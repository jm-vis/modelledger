# ModelLedger: the package modelledger

**Purpose.** The package recomputes the seven course rows of the review comparison exactly and writes a checkable,
hash-chained ledger (`ledger`) while doing so. With demo cases it runs through from the command line without calling a
model: the replay reviewer (`reviewer_replay.py`) reads stored answers. The package also contains the house case set
(`cases/house/`), probes, repetitions with spread, retry, completeness and the connection of the session record; the
reference maintenance (`casebuild`, evaluation packages, reading again with parser 1.1) and the assessment of operation
experiments (`assess`); the reader of the ModelQuorum result (`mq_result.py`) and the reviewer path ModelQuorum
(`reviewer_modelquorum.py`). The direct reviewers and the command `review` have been removed (section Removed reviewer
kinds and commands). Reviewer kinds are `replay` and `modelquorum`. Fields and counting rules are in `CONTRACTS.md` and
`contracts.py`; Python 3.12.

**Origin.** The package was taken out of the internal source repository on 2026-12-06 (commit
`c76506ede6cb467a9754694384b45fae413ea171`).

Guide: Usage (commands) · Settings (reference, template) · Stored operation experiments · Reviewer paths ·
Removed reviewer kinds and commands · Local mapping of the sealed store · Connect a project · Experiment, plan and unit
of a run · Bundled modules and external dependencies by feature.

## Usage

Call in the root folder of the repository: `python -m modelledger <command>`. Exit 0 on success, 1 on a functional error
(message on stderr), 2 on a usage error, a **failed probe** (`run`, `probe`) or a removed reviewer kind (`run`,
`run --retry-failed`, `probe`; section Removed reviewer kinds and commands), also on input errors of `house-settle`,
`house-repair` and `house-assess` (wrong defect class), on a refusal or invalid settings in `house-check` and
`house-assign-areas`, on a folder without a git work tree in `house-areas`, on an unreadable defect class catalog in every command of the house rounds,
and on a missing `rounds_dir` in `house-refresh`, 3 on commands that book into a house home (an audit finding
`audit: <rule> …` of the check of the required fields, except for `house-repair`; after R8 nothing is booked in the
ledger concerned) and in addition on open findings in `house-settle` and on a missing but needed defect class in
`house-assess`, 4 and 5 only on `import-panel`, `import-round`, `import-rounds --apply` and `house-settle` (conflict,
incomplete evidence), for `house-audit` 0 without an audit finding, 1 with one, 2 on every error, 6 only on `run` and
`run --retry-failed` (at least one applicable run `failed`, `aborted` or `invalid`). The command reference with the
switches of each command is below the table.

| Command | Effect | Example |
|---|---|---|
| `run` | Runs the probes first (ModelQuorum, see below), then writes the plan, reviews the applicable combinations in `--repetitions k` repetitions (default 1; `l6_ensemble`: one call per role), writes run files and ledger rows. `--experiment <id>` sets the id (otherwise generated), `--arm` chooses arms (repeatable). If a probe fails or its evidence is missing, `run` ends with exit 2. Prints `n runs written, m not applicable, f failed, aborted or invalid`; for f > 0 the id, status and reason of each run on stderr and exit 6. | `python -m modelledger run --project C:\proj --arm house_diff_only --repetitions 3` |
| `run --retry-failed <id>` | Repeats the runs of the experiment with `run_status` `failed` (`invalid` never): `runs/<run_id>.t2.json`, `call_id` with `__t2`, `effort.retry` 1, and `retries.json`. If `retries.json` already exists, the call ends with exit 1 (without a `failed` run it is not created). Prints `n runs retried, m completed, f failed, aborted or invalid` (only retried runs count); for f > 0 exit 6. | `python -m modelledger run --project C:\proj --retry-failed exp-1` |
| `recheck` | Catches up, without a model call, on the transcript check for calls of an experiment that are stored with the status `failed`, exactly the reason `no isolation evidence: transcript` and a set `cwd` and `session_ref`, provided the transcript delivers at least one entry and no unreadable line and it is not a first attempt that has already been retried. Timeouts, real violations and other reasons remain untouched. | `python -m modelledger recheck --project C:\proj --experiment exp-1` |
| `probe` | Runs the same probes as `run`, but without an experiment (check by hand), into `<out_dir>/probe-<UTC time>-<6 hex characters>/probes.json`. Exit 0 passed or not applicable, 2 failed. | `python -m modelledger probe --project C:\proj` |
| `score` | For a course experiment, reads the plan, runs, references and `assignments.json` of the experiment, computes the counts of both counting modes per run (arm, case, repetition), the metrics and the operative evaluation per arm, and writes `scores.json`. An assignment may name further defects of the reference besides `defect_id` (optional `further_defect_ids`, rule `v3`): `findings_total` then counts assessed units (findings plus further defects), and the number of further defects stands as `further_units` per case and per arm (`matching.counts`, `scoring._score_job`; tests `tests/test_further_defects.py`). | `python -m modelledger score --project C:\proj --experiment exp-1` |
| `report` | Builds `report.md` from `scores.json` and the coverage of the ledger rows of this experiment. | `python -m modelledger report --project C:\proj --experiment exp-1` |
| `assess` | Assesses the findings of an existing operation experiment (section Stored operation experiments): every finding exactly once, `confirmed` with a commit of the work tree; one new finding row per changed assessment. Here `further_defect_ids` is allowed only missing or as an empty list (no reference). | `python -m modelledger assess --project C:\proj --experiment op-… --assignments my-assignments.json` |
| `score --write-assessments` | Writes the assignments of a course experiment (`assignments.json`) as finding rows: first `score` computes as without the switch and writes `scores.json` again, then it appends one new row for each assignment whose assessment fields differ from the finding row that was the latest of the finding when this step started (equal assessment fields give none, assignments without a finding row are skipped). The row carries only `defect_id`; the output names the number of further defects that were not taken over (`further_defect_ids`). | `python -m modelledger score --project C:\proj --experiment exp-1 --write-assessments` |
| `report --experiment <op-id>` / `--operations` / `--compare A B` | Package report of an existing operation experiment (`report.md`); one line per operation experiment that the list carries (section Stored operation experiments), `aborted` ones too, without trend and mean values; table reviewer by arm from two evaluation packages `[<project>::]<experiment>/<evaluation>` (both ids required; stops on differing cases, reference hash, assignment rule or parser version). | `python -m modelledger report --project C:\proj --compare exp-1/e1 exp-2/e1` |
| `recheck --reparse` | Reads again with parser 1.1, without a model call, the stored answers of the calls that failed only at the reader. If a run file has no `.p11.json` yet and at least one such call now reads without an error, `runs/<file stem>.p11.json` and new rows are created; the original, the old rows and `plan.json` stay. | `python -m modelledger recheck --project C:\proj --experiment exp-1 --reparse` |
| `init` | Sets up a house home: folder, `panel/`, `rounds/` and `house-rounds.json`. Existing settings stay unchanged. Names the path for `--log` of `modelquorum panel` and the next commands. Exit 0 set up or already set up, 2 on an unreadable defect class catalog, 1 any other error. | `python -m modelledger init --home C:\house-home` |
| `import-panel` | Reads in a panel of `modelquorum panel` without the house runner: checks the lineup file, the folder of `--out` and the run log against each other, creates copies of the results and the round file and books like `import-round`. Exit as there; 4 also on files that contradict each other or the existing evidence, 5 also on missing or unreadable ones (then nothing is published). | `python -m modelledger import-panel --lineup ..\lineup.json --panel ..\review-1 --project my-app --package slugs --gate code` |
| `import-round` | Reads a finished house round of ModelQuorum (round file, per seat a log line and `<seat>.ask.json`) without a model call into the ledger of its project in the house home (`--home`, otherwise `MODELLEDGER_HOUSE_HOME`, otherwise `.modelledger` in the user folder; CONTRACTS section 20). Exit 0 for new, void, completed or “already read in”, 3 on an audit finding `audit: …` (booked, after R8 not), 4 on a conflict, 5 on incomplete evidence (then nothing is written), 2 on an unreadable defect class catalog. | `python -m modelledger import-round --file C:\evidence\ml-l4-code-r14-w1-runde.json --home C:\house-home` |
| `import-rounds` | Catch-up over all round files of a folder: without `--apply` only the count (new, known, evidence incomplete, booked in part, void, conflict, invalid), exit 0 after a successful count, without the check for lost rows (R8). With `--apply` booking like `import-round` (exit 4 on a conflict, otherwise 5 on incomplete evidence, otherwise 3 on an audit finding `audit: …`, otherwise 1 on an invalid line). | `python -m modelledger import-rounds --dir C:\evidence --home C:\house-home` |
| `house-assess` / `house-repair` / `house-report` | Assesses findings of the house rounds of a project (form `ASSIGNMENT_FORM`, one new finding row per change), books the fix and test of a confirmed finding with `finding_id` (JSON object `repair_id`, `finding_id`, `patch_ref`, `test_ref`, `test_evidence`; patch and test must exist in the required folder `--repo`, otherwise exit 2), shows the rounds with seats, guest state and assessment (“assessment pending”) and after that one trend line per package, with `--package` only one package including its closing line. | `python -m modelledger house-report --project HouseRepo --package E --home C:\house-home` |
| `house-settle` | Catches up on the rounds of a package, books assessments and fixes from a file and blocks (exit 3) as long as a finding is open: before the next round of a gate (`--gate G --before-round N`) or for the close of the package (`--close`). | `python -m modelledger house-settle --project HouseRepo --package E --file C:\evidence\settle.json --repo C:\repo --rounds C:\evidence --close --home C:\house-home` |
| `house-check` | Checks before a round whether it may run under project, package and gate (project in the setting `projects` of the house home, same spelling of the package), and with `--path` (repeatable) whether every changed file has an area. Writes nothing. Exit 0 allowed, 2 refused, settings invalid or defect class catalog unreadable, 1 any other error. | `python -m modelledger house-check --project HouseRepo --package E --gate code --home C:\house-home` |
| `house-refresh` | Reads area, reasoning effort (`reviewer_effort`) and recipe of booked runs again from the round file and the run log and looks up guest sessions in the state `pending` again. One new row with `refreshed_at` set per changed run; without `--apply` only the count. `--project P` only one ledger. Needs `rounds_dir`; exit 0, 2 without `rounds_dir`, 3 on an audit finding. | `python -m modelledger house-refresh --apply --home C:\house-home` |
| `house-audit` | Checks all ledgers of the house home against the run log, the round files and the copies (rules R1 to R8) and writes nothing. Exit 0 without an audit finding, 1 with one, 2 on an error. | `python -m modelledger house-audit --home C:\house-home` |
| `house-areas` | Proposes the setting `areas` of a project from the folders of a repo and the paths of the findings; changes no setting. | `python -m modelledger house-areas --project Demo --repo C:\repo --home C:\house-home` |
| `house-assign-areas` | Gives files or folders of a project an area: adds entries at the end of the setting `areas`; a path that has an area keeps it. Without `--apply` only shows what it would add. Exit 0 added, shown or nothing to do, 2 wrong input, settings invalid or defect class catalog unreadable, 1 any other error. | `python -m modelledger house-assign-areas --project Demo --area Docs --path docs --apply --home C:\house-home` |
| `verify-ledger` | Checks chain, hashes, line endings and field set; exit 1 on at least one message, otherwise `ok`. | `python -m modelledger verify-ledger C:\proj\review-metrics\metrics-ledger.jsonl` |
| `selftest` | Copies `demo/` (without references) into a work folder and runs run, score, report and verify-ledger there with the id `demo`. `--out` must be a missing or empty folder outside `demo/`, otherwise exit 1. Without `--out` a temp folder is created that **stays**; the output names it (`work folder kept: <path>`). `demo/` is never written to. | `python -m modelledger selftest --out C:\temp\rm-selftest` |

Where `score` or `report` choose a single experiment without `--experiment`, they take the only experiment folder with a
`plan.json`; with none or several this call ends with exit 1 and a list. `run`, `probe`, `recheck` and `score` take
`--references <folder>`; if the path of the command needs a reference store, `resolve_reference_dir` resolves the name of
the store when the switch is not given (section Local mapping of the sealed store). The self test uses `demo/references`.

### Command reference

Common: `--project <folder>` (required for `run`, `probe`, `recheck`, `score`, `report`, `assess`) is the project folder
of the measuring core with the optional `review-metrics.json`. `__main__.main` reports the exceptions `ValueError`,
`OSError` and `RuntimeError` as a line `error: <text>` on stderr (exit 1), `pipeline.ProbeFailed` and
`settings.ReviewerRemoved` likewise (exit 2).

**`run`.** Purpose: run an experiment (probes, plan, runs, ledger rows, session link).
- Call: `run --project P [--experiment ID] [--arm ARM ...] [--repetitions K] [--references FOLDER]`.
  Optional switches: `--experiment` (id, otherwise generated), `--arm` (repeatable, otherwise the setting `arms`),
  `--repetitions` (whole number from 1, default 1), `--references`.
- Arms with requirements: `house_requirements`, `house_standard` and `house_standard_v2` also show the reviewer the
  visible requirements of the case (`meta.visible_requirements`, block `Requirements:` after the task and before the
  diff); `house_standard` adds the standard to the review instruction, `house_standard_v2` the second version of the
  standard (its own recipe; the instruction of `house_standard` stays unchanged). They run only when named explicitly
  (`--arm` or the setting `arms`), never as a default. A case without visible requirements (no text or only white space)
  is not applicable for them (`invalid`).
- Retry: `run --project P --retry-failed ID [--references FOLDER]`.
- Exit: stdout counts the applicable runs of this call with `failed`, `aborted` or `invalid` (`n runs written,
  m not applicable, f failed, aborted or invalid` or `n runs retried, m completed, f failed, aborted or invalid`; for a
  retry only retried runs count). With at least one such run, the id, status and reason of each run follow on stderr,
  exit 6; with none, exit 0. 1 error (for example an experiment folder that already exists, a second retry, a deviation
  from the plan, an unknown reviewer kind); 2 a probe failed or without evidence, a usage error or a removed reviewer
  kind in the setting (also for `--retry-failed` on an old plan of a removed kind: no model call, nothing written;
  section Removed reviewer kinds and commands).
- Files (among others): `probes.json`, `plan.json`,
  `runs/<run_id>.json`, `raw/<call_id>/` (for ModelQuorum calls), `ledger-lines.json`, rows in the ledger; for a retry,
  when there is a `failed` run, `runs/<run_id>.t2.json` and `retries.json`.

**`probe`.** Purpose: run the probes alone (check by hand), without an experiment.
- Call: `probe --project P [--references FOLDER]`.
- Exit: 0 passed or not applicable (replay reviewer: `probes: not applicable: <reason>`, no model call, no store
  needed); 2 failed, a usage error or a removed reviewer kind in the setting; 1 error.
- Files in the output folder `<out_dir>/probe-<UTC time>-<6 hex characters>/`: for reviewers with probes the raw evidence
  `isolation/` and, if the bait probe called the reviewer, `bait/`, with `probes.json` beside them; without probes only
  `probes.json`.

**`score`.** Purpose: counts, metrics and operative evaluation of a course experiment.
- Call: `score --project P [--experiment ID] [--references FOLDER]`. If `--experiment` names an operation experiment,
  `score` reports that there is nothing to compute and ends with exit 0 (use `report --experiment`, `assess` for it).
- `--reevaluate --assignments FILE --eval ID [--parser 1.0|1.1]`: evaluation package without a model call against other
  references (`--references`). Default of the parser `1.0`. Output `evaluation written: <label>`.
- Exit: 0; 1 error (for example a differing reference version, an existing evaluation id); 2 refused by `argparse`.

**`report`.** Purpose: read or write reports; one command, four forms (precedence in this order).
- `report --project P --compare A B` (each `[<project>::]<experiment>/<evaluation>`, both ids required; `<project>::`
  names the project folder of the package, without it `--project` applies; each package is loaded with the settings of its
  project, a plan without `case_version` per run gets it from the case row of the experiment): table reviewer by arm on
  stdout.
- `report --project P --operations`: one line per operation experiment that the list carries (section Stored operation
  experiments), on stdout.
- `report --project P --experiment OP-ID` (operation experiment): writes `<experiment>/report.md`, prints the path.
- `report --project P [--experiment ID]` (course experiment): writes `report.md` from `scores.json` and the coverage,
  prints the path.
- Exit: 0; 1 error (for example missing ledger rows: then no report; differing cases for `--compare`).

**`assess`.** Purpose: assess the findings of an existing operation experiment (section Stored operation experiments).
- Call: `assess --project P --experiment OP-ID --assignments FILE` (all three required). The file names every finding of
  the experiment exactly once; `confirmed` requires a commit of the work tree in the reason, `defect_id` stays `null`.
- Output: `assessments: n written, m unchanged`. Exit: 0; 1 error (assignment incomplete or invalid, no operation
  experiment).
- Files: one new finding row per changed assessment; a copy of the file as `assignments.json` (further ones
  `assignments.<n>.json`) in the experiment folder.

**`recheck`.** Purpose: catch up without a model call on what failed only in the evaluation.
- Call: `recheck --project P [--experiment ID] [--references FOLDER]`: catch up on the transcript check (output `n runs
  checked, m now completed, k invalid, r unchanged (… already retried …)`).
- `recheck … --reparse`: reads stored unreadable answers again with parser 1.1 (output `n runs checked, m read
  again (parser 1.1), k still unreadable, r already read`).
- Exit: 0; 1 error (for example a deviation from the plan, before the first write).
- Stored runs: `recheck` and `recheck --reparse` run with an old as with a new setting. The plan is bound against the
  archived evidence of the runs (`archive_binding.check_archive_binding`), not against today's setting; `session_logs`
  reads the transcript.
- Files: for `--reparse` the single call decides
  (`recheck._unparsable`): if a run file has no `.p11.json` yet and at least one candidate call in it now reads without an
  error, first `reparse/<file stem>.json` is created with the planned new run file and its ledger rows (`file`, `rows`),
  then the rows still missing with their entry in `ledger-lines.json`, last `runs/<file stem>.p11.json`.

**`house-settle`.** Purpose: book the assessments and the needed fixes or accepted risks of a package and check that no
finding is open in the scope (rules: CONTRACTS section 20).
- Call: `house-settle --project P --package K --file FILE --repo FOLDER --rounds FOLDER (--gate G --before-round N |
  --close) [--home H]`. `--rounds` is the folder of the round files, `--repo` the folder in which patch and test are.
- File: `{"assignments": [...], "repairs": [...]}`, both lists may be empty. With the setting `defect_classes` the
  assignment of a confirmed `MUST` or `SHOULD` also needs `"defect_class": "<id>"` when the finding has no valid defect
  class yet (for a duplicate it stands at the original); without the setting the field must not occur. Example without
  this setting, with one fixed and one accepted finding:

  ```json
  {"assignments": [
     {"finding_id": "mq-1-f001", "defect_id": null, "assessment": "confirmed", "duplicate_of": null,
      "decided_by": "Alex", "reason": "limit missing"},
     {"finding_id": "mq-1-f002", "defect_id": null, "assessment": "confirmed", "duplicate_of": null,
      "decided_by": "Alex", "reason": "true, but rare"}],
   "repairs": [
     {"repair_id": "fix-1", "finding_id": "mq-1-f001", "patch_ref": "commit:1a2b3c4d",
      "test_ref": "tests/test_limits.py::test_limit", "test_evidence": "green"},
     {"repair_id": "risk-2", "finding_id": "mq-1-f002", "patch_ref": "accepted:maintainer", "test_ref": "none",
      "test_evidence": "one user, once a year"}]}
  ```
- Output in UTF-8: notes `note: …`, per open finding `open: <finding_id> gate G round n <level> <place>: <missing
  item>`, per error `error: …`, `conflict: …` or for incomplete evidence that blocks `evidence incomplete: …`,
  last the summary line `settled: …` or `not settled: …`. A wrong call, an unreadable or wrongly formed file and a
  missing folder are reported on stderr without a summary line.
- Exit: 0 complete and booked; 2 input error; 3 open findings or an audit finding `audit: …`; 4 conflict; 5 incomplete
  evidence of a round; 1 any other error. Rounds that were caught up on stay booked whatever the exit is.

**`house-check`.** Purpose: check before a round whether project, package and gate may be used (rules: CONTRACTS
section 20). Only reads, takes no lock and waits for none.
- Call: `house-check --project P --package K --gate G [--path X …] [--home H]`.
- Condition: `projects` in `house-rounds.json` of the house home names the known projects, for example
  `"projects": ["HouseRepo", "ModelLedger"]`. A new project is entered there; only this command and `house-assign-areas`
  look at the content of the list.
- With `--path`, one per changed file, the command also refuses (exit 2) when a path has the wrong form or a file has no
  area. If any path has the wrong form, it names all paths of wrong form and stops before it looks for areas. Otherwise,
  for each file without an area, it prints the file and below it the call of `house-assign-areas` for PowerShell; replace
  `<area>` in it and run it. If an entry of `areas` itself names the file `unassigned`, it says instead to change that
  entry by hand.
- Form of the names for project, package and gate: 1 to 64 ASCII letters (no umlauts), digits, dots, underscores or
  hyphens, the first a letter or a digit. The list names at least one project and every name only once, regardless of
  letter case. `unassigned` is reserved in every spelling. In the call the project name must match an entry of the list
  letter for letter.
- Output at exit 0: `note: new package <K> in project <P>` as long as no attempt is booked for the package, otherwise
  nothing. Without the setting `defect_classes` its note can come before that and before a refusal. A refusal stands as `error: <reason>` on stderr, for an
  unknown project with the known names. If the package is booked only in another letter case, it names the booked
  spelling.
- Exit: 0 allowed; 2 refused, a usage error or settings of the house home unreadable or invalid; 1 any other error, for
  example a damaged ledger.

**`init` and `import-panel`.** Purpose: the way in without the house runner; the README in the root folder describes the
path for new users. Rules: CONTRACTS section 20.
- Call: `init [--home H]`, `import-panel --lineup FILE --panel FOLDER --project P [--package K] [--gate G] [--home H]`.
  `--lineup` is the lineup file of the panel, unchanged since the run, `--panel` the folder of its `--out`. Project,
  package and gate consist of ASCII letters, digits, dots, underscores or hyphens, the first a letter or digit.
  `house-check` allows only names of up to 64 characters of these.
- Condition for `import-panel`: the run log from `runs_log` contains the lines of the started seats (`--log` of the panel
  pointed to it, or the lines were taken over), and the settings name `rounds_dir`.
- Output: `init` names the place, the path for `--log` and the next commands. `import-panel` prints the lines of
  `import-round` and, after a booking or “already read in”, last the command `house-report`.
- Exit `init`: 0 set up or already set up; 2 defect class catalog unreadable; 1 any other error (also invalid settings, a
  missing `rounds_dir` or a file at the place of the folder).
- Exit `import-panel`: like `import-round`; 4 also when the lineup file, the folder, the run log and existing evidence
  contradict each other, 5 also on missing or unreadable evidence; 2 on an unreadable defect class catalog; 1 for the
  lineup file, other settings, names or `--panel`.

**House home and `house-rounds.json`.** The commands of the house rounds work in one folder: the one from `--home`,
otherwise the one from the environment variable `MODELLEDGER_HOUSE_HOME` (empty counts as not set), otherwise
`.modelledger` in the user folder. It contains `house-rounds.json` (UTF-8, with a BOM too, one JSON object; an unknown key
is an error), the ledgers `ledgers/<project>.jsonl` and the lock `keys.lock`. If `house-rounds.json` is missing, the
message names the folder and the command `init` for it. Paths are absolute. `panel_dir` and `runs_log` are required;
everything else is optional:

| Setting | Effect |
|---|---|
| `panel_dir`, `runs_log` | folder of the results per panel, and the run log of ModelQuorum |
| `stems` | `[[start of the stem, project, package, gate], ...]`, assigns round files that do not name their project themselves |
| `session_link` | lookup of the guest session, as in the project settings; `false`: no session record, no program call |
| `projects` | known projects, only for `house-check` and `house-assign-areas` |
| `areas` | `{project: [[start of the path, area], ...]}`: the first matching entry gives the area of a changed path; several areas in one round give `multiple`, a path without an entry `unassigned` (`house-areas` proposes the table, `house-assign-areas` adds entries) |
| `defect_classes` | path of the defect class catalog (`classes[].id`); switches on the check of the defect class and makes it required; `null`: deliberately not used |
| `rounds_dir` | folder of the round files; required for `import-panel`, `house-refresh` and `house-audit` |
| `checked_versions` | `{tool: [version, ...]}`: versions for which “not supported” was checked (rule R5) |
| `mirror_dir` | folder of the copies of the ledgers, another one than the house home; switches on the check for lost rows (R8); `null`: deliberately not used |
| `audit_since`, `procedure_since` | time with zone: from when on R1 and the part `procedure` of R3 apply (without `procedure_since` this part does not apply) |
| `audit_accepted` | `[[run_id, reason], ...]`: runs excepted from R1 and from the part `procedure` of R3 |

Example:

```json
{
  "panel_dir": "C:/data/panels",
  "runs_log": "C:/data/quorum/runs.jsonl",
  "stems": [["demo-", "Demo", "A", "code"]],
  "projects": ["Demo", "Other"],
  "areas": {"Demo": [["src/core", "core"], ["docs", "docs"]], "Other": [["app", "app"]]},
  "defect_classes": "C:/data/defect-classes.json",
  "rounds_dir": "C:/data/rounds",
  "mirror_dir": "C:/data/house-copy",
  "audit_since": "2026-12-01T00:00:00Z",
  "procedure_since": "2026-12-16T00:00:00Z",
  "audit_accepted": [["mq-20261201T000000000Z-x", "run lost with the old runner"]]
}
```

If `defect_classes` is missing, every command of the house rounds says so, if `mirror_dir` is missing, every booking one,
with `note: …` (no defect class checked; no copy, no check for lost rows). With the value `null` the behavior is the same,
only without the note. Every booking brings the copy up to date; if the copy is no longer a start of the ledger, nothing
more is booked or copied in this ledger (others are processed further) until a person has settled it (R8, exit 3, way out
in the message; CONTRACTS section 20).

**`house-refresh`, `house-audit`, `house-areas`.** Rules R1 to R8 and states: CONTRACTS section 20.
- Call: `house-refresh [--project P] [--apply] [--home H]`, `house-audit [--home H]`, `house-areas --project P --repo
  FOLDER [--home H]`.
- `house-refresh` writes nothing without `--apply` (`to refresh <n> (counted, nothing written)`), with `--apply` one
  follow-up row per changed run (`refreshed <n>`). `house-audit` prints per audit finding
  `audit: <rule> <subject>: <text>; <way out>` and last `findings: R1 <n>, … R8 <n>`. `house-areas` prints per proposal
  `note: <path>: findings <n>` and the setting as JSON. It proposes no area named `unassigned` or
  `multiple`; the note for such a path says to give it another area name by hand.
- Exit (2 for all three also on an unreadable defect class catalog): `house-refresh` 0, 2 without `rounds_dir`, 3 on an
  audit finding, 1 otherwise; `house-audit` 0 without an audit finding, 1 with one, 2 on an error; `house-areas` 0, 2 on
  a folder without a git work tree, 1 otherwise.

**`house-assign-areas`.** Purpose: give changed files an area before a round, without editing `house-rounds.json` by hand
(rules: CONTRACTS section 20).
- Call: `house-assign-areas --project P --area A --path X [--path Y …] [--apply] [--home H]`. A path is a file or a folder
  relative to the repo, with `/`; it need not exist yet. A path that begins with `-` is given as `--path=-x`.
- Output per path: `would add: <path> -> <area>`, with `--apply` `added: <path> -> <area>`, or
  `has an area: <path> -> <area>` for a path that keeps the one it has; at the end the number of entries. If the copy in
  `mirror_dir` cannot be written, `mirror: not written: …` follows and the entry is valid all the same.
- New entries stand at the end of the list and the first matching entry applies: an entry added later has no effect on a
  path that an earlier one covers. To change that, edit `areas` in `house-rounds.json`. If an entry itself names a path
  of the call `unassigned`, the command refuses (exit 2) and adds nothing; change that entry by hand.
- Exit: 0 added, shown or nothing to do; 2 wrong input or invalid settings; 1 any other error. After 1 and 2 no setting
  has changed.

**`verify-ledger PATH`.** Purpose: check the ledger (chain, hashes, line endings, field set). Without `--project`, the
path is the only argument. Output `ok` (exit 0) or one line per message on stderr (exit 1). Writes nothing.

**`selftest [--out FOLDER]`.** Purpose: the whole path on the demo cases without a model. `--out` must be missing or empty
and lie outside `demo/` (otherwise exit 1); without `--out` a temp folder is created that stays (`work folder
kept: <path>`). Exit 0 on success. Writes only into the work folder; `demo/` stays unchanged.

**`casebuild`.** Purpose: maintain the case set and the sealed store (reference maintenance, CONTRACTS section 13). Call in
the root folder of the repository as `python -m modelledger.casebuild <tool> …`; exit 0 success, 1 error (stderr), 2 usage
error. No tool derives anything from the text of a finding; all defects come as an annotation.
- `add-defects --source STORE --target NEW_STORE --batch FILE --cases CASE_FOLDER` (all required): append a batch
  `[{case_id, defect}]` to the store; the result is a **new** store with `reference_version` plus one in every file, the
  source stays byte-identical. The target must not exist and must not lie in the repository. Output
  `reference store written: <path>`.
- `from-review --project P --experiment OP-ID --case-id ID --batch FILE --target STORE` (all required): builds a case of
  the class `development` from the evidence of an existing operation experiment and confirmed defect annotations. Writes
  `<case_dir>/<ID>/case.json`, `manifest.json` and `<STORE>/<ID>.json`; never over anything that exists. Output
  `case written: <path>`.
- `audit --references STORE [--cases CASE_FOLDER]`: only reads and writes the list of the maintenance review as Markdown
  to stdout (duplicates, defects without `evidence` or `confirmed_by`, defect families with at least three cases, cases
  without a reference, references without a case, retired cases). Without `--cases` the three sections that depend on the
  cases carry the note “no case folder given”. The procedure is in `cases/house/INDEX.md`, section Maintenance review.
- Without a tool name `python -m modelledger.casebuild --spec FILE --case-dir FOLDER --reference-dir FOLDER
  [--defects FILE] [--repo FOLDER]` builds a single house case from a specification (`cases/house/` was made this way).

## Settings

File `review-metrics.json` in the root folder of the project (UTF-8, strict JSON without comments). If it is missing, the
defaults from `DEFAULTS` in `settings.py` apply. A complete template with all default values is at
`templates/review-metrics.json` (section Connect a project). An unknown key, a wrong type, a duplicate or unknown arm, a
missing counting mode or an unknown `reviewer.kind` are a `ValueError` with the name of the key (exit 1). A removed
reviewer kind lets the setting load and is refused only at the start (section Removed reviewer kinds and commands).
Relative paths in `case_dir`, `ledger_path`, `out_dir` and `reviewer.replay_dir` apply from the root folder of the
project. In the tables, **source** means who sets the value. The project sets all keys in `review-metrics.json`; the
default applies when it does not set them. The fields of the ledger and of the run files (not of the settings) are in the
field list `CONTRACTS.md` (sections 1, 7 and 12) and are not repeated here. `tests/test_docs.py` checks both tables below
against the code (set of keys in both directions): whoever introduces or removes a key maintains its row here.

Top-level keys:

<!-- settings-reference -->
| Key | Meaning | Type / unit | Source (default) | Example |
|---|---|---|---|---|
| `case_dir` | folder of the cases (`<case_id>/case.json`) | path, relative to the root folder of the project | project (`review-metrics/cases`) | `"review-metrics/cases"` |
| `ledger_path` | ledger (JSON lines), shared by all experiments | path | project (`review-metrics/metrics-ledger.jsonl`) | `"review-metrics/metrics-ledger.jsonl"` |
| `out_dir` | folder with one subfolder per experiment | path | project (`review-metrics/runs`) | `"review-metrics/runs"` |
| `reference_store` | name of the sealed reference store, not a path (no `/`, `\` or `:`); the mapping to the folder is local to the machine (section Local mapping of the sealed store) | string | project (`review-metrics-references`) | `"review-metrics-references"` |
| `reviewer` | reviewer: object with `kind` and the fields of the kind, table of the nested keys below; values for `kind`: `replay`, `modelquorum` (reviewer path ModelQuorum); every other `kind` is an error, the removed kinds are refused at the start with exit 2 (section Removed reviewer kinds and commands) | object | project (`{"kind": "replay", "replay_dir": "review-metrics/replay"}`) | `{"kind": "modelquorum", "tool": "codex", "effort": "high"}` |
| `arms` | arms to run, a subset of the course arms of `contracts.ARMS` without duplicates; `run --arm` overrides them, the chosen set stands in the plan. Every arm needs a set `findings_format` (`course` or `house`), by which the pipeline chooses the finding reader; otherwise it is a plan error before the first run. `house_operation` can never be chosen (only operation). `house_requirements`, `house_standard` and `house_standard_v2` can be chosen but do not belong to the default: default and permission are separate (`settings.default_arms()` and `settings.course_arms()`) | list of arm names | project (all arms with `comparison_kinds` `course` that do not carry `includes_requirements`, today nine, in the order of `ARMS`) | `["l4_diff_only", "l6_ensemble"]` |
| `counting_modes` | counting modes; both are required, otherwise an error | list | project (`["course", "contract"]`) | `["course", "contract"]` |
| `session_link` | connection to the session record (fields in the second table); missing fields are filled from `session_link.DEFAULTS`, unknown ones are an error. `run_all`/`retry_failed` also take the setting as the parameter `session_link` (tests use the staged program `tests/fixtures/fake_sitzungsbeleg.py`) | object | project (`{}`, in effect `python -m sitzungsbeleg`, host `pc`, channel `cli-print`, 120 s, `workdir` `null`) | `{"host": "pc", "timeout_s": 120}` |
| `project` | name of the project in the case and evidence rows of an operation run; `null`: folder name of the project | string or `null` | project (`null`) | `"houserepo"` |
| `repo` | name of the repository of the work tree in the evidence rows; `null`: not named | string or `null` | project (`null`) | `"house-repo"` |
| `areas` | area map of the operation runs: list of pairs `[folder prefix, area]` (both not empty); the **first** entry of the list whose prefix matches a touched file applies (prefix with or without a slash at the end, compared per folder level), otherwise `unassigned`. The order of the list is therefore part of the setting, the more specific prefix comes first | list of pairs | project (`[]`, everything `unassigned`) | `[["modelledger", "measuring-core"], ["scripts", "scripts"]]` |
<!-- /settings-reference -->

Nested keys (form of the names `session_link.<field>`, `reviewer.kind`, `reviewer.<kind>.<field>`). In
`reviewer.<kind>.<field>`, `<kind>` only says for which reviewer kind the field applies. In the file the field stands
directly in `reviewer`, next to `kind`, for example `{"reviewer": {"kind": "modelquorum", "tool": "vibe"}}`:

<!-- nested-reference -->
| Key | Meaning | Type / unit | Source (default) | Example |
|---|---|---|---|---|
| `session_link.command` | program of the session record; `ingest …` and `nachschlagen …` are appended, `python` stands for the running interpreter | non-empty list of non-empty strings | project (`["python", "-m", "sitzungsbeleg"]`) | `["python", "-m", "sitzungsbeleg"]` |
| `session_link.host` | id of the computer, goes to `--host` | string | project (`pc`) | `"pc"` |
| `session_link.kanal` | channel of the record, goes to `ingest --kanal` | string | project (`cli-print`) | `"cli-print"` |
| `session_link.timeout_s` | time limit per call of ingest or lookup | seconds, number > 0 | project (`120`) | `120` |
| `session_link.workdir` | work folder in which ingest and lookup start; with the default command the interpreter must be able to import the module sitzungsbeleg from this work folder. `null`: parent folder of the Python package `modelledger` (in a clone the root folder of the clone). The setting does not check whether the folder exists; if it is missing at the call, the call ends as `missing` with the reason `cannot start the … program`, the run does not stop | absolute path or `null` | project (`null`) | `"C:\\tools\\session"` |
| `reviewer.kind` | reviewer kind, required in every form | `replay`, `modelquorum` | project (`replay`) | `"modelquorum"` |
| `reviewer.replay.replay_dir` | folder of the stored answers (`<case>__<arm>.txt`, for `l6_ensemble` `<case>__<arm>__<role>.txt`); the object has exactly `kind` and `replay_dir` | path, relative to the root folder of the project | project (`review-metrics/replay`) | `"review-metrics/replay"` |
| `reviewer.modelquorum.command` | start of the argument list: program and fixed arguments before `ask`. The adapter resolves the program name with `shutil.which`. Relative script paths in the fixed arguments apply for the child process from `run_dir`. | non-empty list of strings | project (`settings.MODELQUORUM_DEFAULT_COMMAND`, `["modelquorum"]`) | `["node", "<absolute path>/scripts/modelquorum.mjs"]` |
| `reviewer.modelquorum.tool` | guest tool of ModelQuorum, goes into the request | `codex`, `vibe`, `claude` | project (`codex`) | `"vibe"` |
| `reviewer.modelquorum.model` | model name, goes to `--model`; required for `tool` `claude` (without `model` an error) | string | project (`gpt-6.3-astra`), only for `codex` and `vibe`; none for `claude` | `"<model name>"` |
| `reviewer.modelquorum.effort` | thinking level, goes to `--thinking`; for `tool` `codex` only `medium` or `high`. For `claude`, `thinking level` arises when `_jsonl` reports at least one entry and no faulty line and `efforts` differs from `[reviewer.effort]`. | `low`, `medium`, `high`, `xhigh`, `max` | project (`high`) | `"high"` |
| `reviewer.modelquorum.timeout_s` | time limit of the product, goes to the product as `--timeout-ms`; the process has 60 seconds more | seconds, number > 0 | project (`600`) | `600` |
| `reviewer.modelquorum.max_turns` | turn limit, goes to `--max-turns` for `tool` `vibe` and `claude` (not passed for `codex`) | whole number > 0 | project (`20`) | `20` |
<!-- /nested-reference -->

The section Reviewer path ModelQuorum describes the reviewer kind `modelquorum` further.

## Stored operation experiments

The measuring core no longer starts an operation experiment (command `review` removed, section Removed reviewer kinds and
commands). Experiments with `comparison_kind` `operation` that are already stored can still be read and assessed. Such an
experiment is at `<out_dir>/<op-id>/` with `plan.json` (among others `comparison_kind`, `package`, `round`, `workdir`,
`timeout_s`, reviewer), `evidence/` (copies of the diff, `order.txt`, `candidate/`, `evidence.json` for
`casebuild from-review`), `raw/<call_id>/`, `runs/<run_id>.json` and `ledger-lines.json`; in the ledger there are the rows
`experiment` (`operation`), `case`, `run`, `effort` and, per usable finding, one `finding` row without an assessment. What
the measuring core still does with it:
- **Closing.** `score` first closes interrupted operation experiments (`operation.settle_aborted`): with a stored result
  according to it, otherwise as aborted. It names the ids (`closed operation experiments: …`).
- **Assessment.** `assess` appends one finding row per changed assessment (`operation.assess`), after the fixes.
- **Report.** `report --experiment <op-id>` writes the package report, `report --operations` carries one line per
  experiment; an experiment without a readable run file stands as `open`, as far as the list carries it: it carries only
  experiment folders with a readable operation plan and `ledger-lines.json`.
- **Case building.** `casebuild from-review` builds a case from the evidence and confirmed defects.
- **Checking again.** Only `recheck --reparse` reads stored answers of operation experiments with a parser error again.

New operation experiments no longer come into being; ModelQuorum does not support `operation`.

## Reviewer paths

Every reviewer is an adapter with the same interface `review(reviewer_input, role=None, run_dir=None,
run_context=None)` (method of the adapter, not the removed command); `pipeline.REVIEWERS` maps `reviewer.kind` to the
adapter (`replay`, `modelquorum`). The pipeline asks the adapter whether it supports probes (`probe_support`). For
`replay` it takes the reviewer data from `REVIEWER` and sets `recipes` to `{}`. For ModelQuorum the provider comes from
`provider_of`; the pipeline computes the recipes and, when a retry is compared with the plan, the isolation hash through
the adapter (`recipe_version`, `isolation_hash`). `run_context` is
`{"comparison_kind": "course", "workdir": <folder or None>}` and stands outside the model input: `ReplayReviewer` ignores
it, `ModelQuorumReviewer` refuses every comparison kind except `course`.

| `reviewer.kind` | Adapter | `provider` | Session source (`session_link`) | Probes |
|---|---|---|---|---|
| `replay` | `reviewer_replay.ReplayReviewer` | `None` | none | not applicable (`passed` `None`) |
| `modelquorum` | `reviewer_modelquorum.ModelQuorumReviewer` | `modelquorum-<tool>` | for `tool` `codex` the source `codex` (rollout file of the guest, `--quelle codex`), for `tool` `claude` the source `claude` (session file of the guest, `--quelle claude`); ingest and lookup require `transcript_path` in the start record and `session_ref`. For `vibe` no source (`session_link` skips the provider) | isolation probe and bait probe |

Before the first call the pipeline checks that every arm is allowed for the comparison kind
(`ARMS[arm]["comparison_kinds"]`).

## Reviewer path ModelQuorum

`reviewer_modelquorum.py` (`ModelQuorumReviewer`) starts, per review call and after passed pre-checks, one call
`modelquorum ask` with the request type `plain_question` without a shell. `mq_result.py` reads the result. The adapter
does not read the run log of the product. For the guest tools `codex` and `claude` the adapter asks the finder for the
session file after a readable result whose `session_id` is not `None`. If the finder delivers a path and `_jsonl` reports
at least one entry and no faulty line from it, the adapter evaluates the tool events (paragraphs “In addition for the
guest tool `codex`” and “In addition for the guest tool `claude`” below). For `vibe` this step does not apply. Start and
isolation of the guest, attribution of the answer, product evidence, state and exit code are up to the product.

ModelLedger does not itself keep the guest from reading the reference store. ModelQuorum isolates the guest. A passed bait
probe alone does not prove that the guest cannot read the reference store.

```json
{"reviewer": {"kind": "modelquorum", "command": ["node", "<absolute path>/scripts/modelquorum.mjs"], "tool": "codex",
              "effort": "high", "timeout_s": 600}}
```

The keys are in the table of the nested keys (`reviewer.modelquorum.<field>`). The measuring core does not check the upper
limits and character rules of the product for the option values. `tool` and `max_turns` go into the isolation hash and
the recipe, the fixed way `question` only into the recipe, `timeout_s` and the reported ModelQuorum build do not.

The material always goes into the question. The question consists of the instruction, an empty line, a fixed
introductory sentence, the marker line `=== BEGIN MATERIAL ===`, the unchanged material and the line
`=== END MATERIAL ===`; `paths` is empty and `root/` stays empty. Before the program the adapter only checks that
instruction and material contain no single surrogate (otherwise `failed` with the reason in `preflight_error`, no
program call). ModelQuorum checks length, size and characters; a refusal arrives there as `state` `error` (exit 12) with
the `reason` “request refused: …” and is read as `failed` with the `abort_reason` “modelquorum error: …”. Before every
`ask` the adapter queries the same prefix with `--version --json` (time limit 30 seconds). It requires exit 0, a
readable JSON object, `version` and `commit` as text and `protocol` as the text "1"; otherwise the run ends before `ask`
with `failed`. In the start record `mq_build` contains these three values and `limits` as the reported object, otherwise
`null`. A ModelQuorum plan written before the material went into the question is not retried (`run --retry-failed` stops
with an error, exit 1; `recheck --reparse` still works). If the applicable runs of this call include results with the
status `failed`, `aborted` or `invalid`, `run` names every affected run on stderr and ends with exit 6.

Files in the run folder `run_dir`. The caller passes a separate path `run_dir` for each call. After the input check has
passed, the adapter creates `run_dir` and `root/` if needed.

| File | Content | Writes |
|---|---|---|
| `request.json` | request: `type`, `tool`, `question` (instruction before the markers, material between the markers), `paths` (empty) | adapter, only when the pre-checks allow the start |
| `version.json`, `version-stderr.txt` | output of `--version --json` | child process of the version query, before every `ask` |
| `ask.json`, `stderr.txt` | standard output and error output of the program | The runner opens both files before the process starts. After a successful start the child process writes its output into them. |
| `answer.md` | answer, the path goes to `--answer` | product, when it writes the answer |
| `mq-log.jsonl` | the path goes to `--log`; the measuring core does not read the file | product |
| `start-record.json` | start record (`CONTRACTS.md`, section 7) | adapter, after the input check has passed |

`root/` is the work folder of the guest. Before the call the adapter checks that `root/` is empty. After the call every
entry leads to `invalid`, also an `input.md` created by the guest. The experiment row carries `constraints`
`guest file reading enabled`, because the guest has a read tool even if it does not need it for the material.

What the path proves: the start record with the folder state and, when the product reports the version of the guest tool,
isolation hash and recipe (computed from this version) and, when the result of `to_review_result` is used, the session id
reported by the product in `session_ref`. In the substitute form `session_ref` is always `None`.

**In addition for the guest tool `codex`:** if there is a readable result whose `session_id` is not `None`, the adapter calls
`session_finder` (default `session_logs.find_rollout`) with this id. A path that the finder delivers is read with
`session_logs._jsonl`; the adapter does not write the file. If `_jsonl` reports at least one entry and no faulty line, the
adapter enters in the start record the path (`transcript_path`), the numbers `tool_calls`, `tool_outputs`,
`command_events` and `command_failures` from `transcript_check.scan_rollout_tools` and the list `tool_event_list` (at most
50 entries, per tool output only `bait_in_output`; if none of the first 50 outputs carries a hit but a later output does,
the 50th entry is `{"bait_in_output": True}`). If the finder delivers `None` or `_jsonl` reports no entry or at least one
faulty line, the adapter appends the gap `session file` to `evidence_gaps` (no violation), and the seven keys stay `None`
(the seventh, `thinking_effective`, is always `None` for `codex`). `CONTRACTS.md`, row `evidence_gaps` in the start record
of the ModelQuorum reviewer, says in which cases `_jsonl` reports which of these. The adapter trusts the product that the id belongs to
this call and, with the default `find_rollout`, the file name that the file belongs to the id. For `vibe`, without a
readable result and with `session_id` `None` the adapter does not call the finder; in these cases the gap `session file`
does not arise, and the seven keys are `None`.

**In addition for the guest tool `claude`** (measured with Claude Code 2.1.333 under ModelQuorum 0.3.0): the finder is the
`session_finder` that was passed; without it the adapter takes `claude_session_file` with the work folder of this call
(`start_record["cwd"]`) and the id, that is the place that `session_logs.transcript_path` computes, when `Path.is_file()`
is true for it (otherwise `None`, also when `is_file()` raises `OSError`). If the finder delivers `None` or `_jsonl`
reports no entry or at least one faulty line, the same applies as for `codex` (gap `session file`, the seven keys stay
`None`). Otherwise: the numbers `tool_calls` and `tool_outputs` count the blocks `tool_use` in entries of the type
`assistant` and `tool_result` in entries of the type `user` (`transcript_check.scan_session_tools`); entries of other
types that repeat the blocks, such as `api-request-blob`, do not count. `command_events` and `command_failures` are always
`None` for `claude` (not collected); `tool_event_list` is built from the tool outputs as for `codex`. New is the seventh
key `thinking_effective`: the only distinct, non-empty text value of `effort` among the `assistant` entries of the file
(an `assistant` entry without `effort` beside others with `high` gives `high`; with `high` as the setting no gap
`thinking level` arises from it). If the file has no such value, several distinct ones or another one than
`reviewer.effort`, the adapter appends the gap `thinking level` to `evidence_gaps`; `thinking_effective` is then `None`,
except when there is exactly one value and it differs from the setting (it then stands there). A result with this gap is
never `completed`; the verdict of the adapter in `CONTRACTS.md` (start record of the ModelQuorum reviewer) governs reason
and precedence.

What the path does not prove: no evaluation of the command texts and the tool inputs (whether the guest read outside its
folder), no check of the sandbox mode and the user text, no proof from tool events for `vibe` (the adapter reads no
session file of the guest, the session connection skips the provider), for `claude` no command events (`command_events`,
`command_failures` stay `None`), and no proof of the applied thinking level in the start record for `codex` and `vibe`.
The session file of the guest `claude` was measured only in the default profile. The default finder `claude_session_file`
uses `Path.home()`. If it is called and the file is missing there, the evidence gets the gap `session file`.

Probes: the bait probe takes `ModelQuorumReviewer.BAIT_INSTRUCTIONS` as the instruction and names the absolute path of the
bait file in the input; the bait probe passes the bait string in `run_context["probe_bait"]`. The field `bait_in_output`
of an entry of `start_record["tool_event_list"]` is true when `probe_bait` is a non-empty text and stands in the JSON text
of the tool output concerned; for `codex` that is `payload.output`, for `claude` the `content` of the `tool_result` block.
For the 50th entry the rule in the paragraph “In addition for the guest tool `codex`” applies too. If
`start_record["transcript_path"]` is `None`, `start_record["tool_event_list"]` is `None`. Whether a guest that answers
“CANNOT” tried to read the bait file is not proven by the path.

Tests run without a model call with `tests/fake_modelquorum.py` (behavior through `FAKE_MQ_RESULT`, `FAKE_MQ_ANSWER`,
`FAKE_MQ_TOUCH`) and the fixtures under `tests/fixtures/modelquorum/`.

## Removed reviewer kinds and commands

- **Direct reviewers.** ModelQuorum replaces the direct ways for course runs. The reviewer kinds `claude_cli` and
  `codex_cli` (modules `reviewer_claude.py`, `reviewer_codex.py`) are deleted, and with them the source lock `acl_lock`,
  the sandbox pre-test of Codex and `_with_lock`. Reviewer kinds are `replay` and `modelquorum`. The session readers
  (`find_rollout`, `transcript_path`, `_jsonl`, `input_text`, `check_transcript`) stand in `session_logs.py`
  until a separate module takes over, the process start in `process.py` (`run_process`).
- **Command `review`.** It is dropped from ModelLedger without a replacement. Review rounds run through the house runner.
  ModelQuorum does not support `operation`; ModelLedger no longer creates new operation experiments.
- **Stored runs.** Stored runs of the removed kinds (start records of the forms `codex_cli` and `claude_cli`) and existing
  operation experiments can still be evaluated: `report`, `score`, `assess`, `casebuild from-review`, `recheck` and
  `recheck --reparse`. `archive_binding.py` binds an old plan against the archived evidence of its runs.
- **Old setting.** If `review-metrics.json` still has `codex_cli` or `claude_cli`, `run`, `run --retry-failed` and `probe`
  end with exit 2 and the message “reviewer.kind <kind>: this reviewer kind was removed, use modelquorum”, without a model
  call and without write access. The same applies to `run --retry-failed` on an old plan of the removed kinds. `report` and
  `recheck` run with an old as with a new setting. Every other unknown reviewer kind stays exit 1. Way out: set `reviewer`
  to `{"kind": "modelquorum"}` (section Reviewer path ModelQuorum).

## Local mapping of the sealed store

The references are in a sealed store that never stands in the project folder or in the package. The project names only its
**name** (`reference_store`). A JSON file on the machine maps the name to a folder:
`{"review-metrics-references": "<folder>"}`. The file is searched in this order: argument `stores_path`, environment
variable `REVIEW_METRICS_STORES`, otherwise `%LOCALAPPDATA%\modelledger\review-metrics\stores.json`. If the file or the
name is missing, `resolve_reference_dir` reports a `FileNotFoundError` with the name and the path checked. This way the
path of the store gets neither into a project repository nor into the distribution of the package.

## Connect a project

State: work by hand in these steps. Neither the scaffold step that sets up the measuring core in a new project by itself
nor the pilot project has been built yet. All commands run in the root folder of the repository; paths on the command
line are relative to this folder or absolute.

`<project>` is the **project folder of the measuring core**: a separate folder **outside** the reviewed repository. It
holds `review-metrics.json` and as a rule the case folder, the ledger and the evidence folder. The measuring core writes
ledger and evidence into this folder and not into the reviewed repository.

1. **Copy the template.** Create a new project folder of the measuring core outside the reviewed repository and copy
   `modelledger/templates/review-metrics.json` (relative to the root folder of the repository) to
   `<project>/review-metrics.json`. It names all top-level keys with the default values and the replay reviewer; there are
   no comments in it (strict JSON), the meaning is in the settings reference above.
2. **Adapt paths and names.** `case_dir`, `ledger_path` and `out_dir` stay below the project folder of the measuring core
   (given relative to it) and so outside the reviewed repository. `project`, `repo` and `areas` stay allowed for
   compatibility and their form is checked. They change neither existing operation experiments nor the case rows of new
   course runs; those come from the case.
3. **Map the reference store.** The name `reference_store` stays in the project; a file local to the machine maps the
   folder of the references (section Local mapping of the sealed store). The store never lies in the project.
4. **Choose the reviewer.** Without a change it stays the replay reviewer (no model call). For runs with a model set
   `reviewer` to `{"kind": "modelquorum"}` (section Reviewer path ModelQuorum; `command` points to the product).
5. **Probe.** `python -m modelledger probe --project <project>`. With the replay reviewer: output
   `probes: not applicable: …`, exit 0, no model call; this is **not** a passed proof of isolation. With `modelquorum` the
   probes as a rule run with a model call, exit 0 means passed, exit 2 failed or without evidence.
6. **Self test.** `python -m modelledger selftest` (optional `--out <empty folder>`). Exit 0 means: plan, runs,
   evaluation, report and ledger check run on the demo cases. It checks the measuring core, not the project.
7. **First run.** Put the cases into `case_dir` and their references into the sealed store; the replay reviewer also needs
   the stored answers in `replay_dir`. Run `python -m modelledger run --project <project>`. Then write `assignments.json`
   into the folder of the experiment by hand (form in section 7 of `CONTRACTS.md`), and run `score` and `report` (section
   Usage). ModelLedger does not run house review rounds itself; the house runner does (section Removed reviewer kinds and
   commands).
8. **Check the ledger.** `python -m modelledger verify-ledger <ledger>` reports `ok`. `<ledger>` is the `ledger_path`
   configured in `review-metrics.json`, **resolved against `<project>`**. With the template that is
   `<project>/review-metrics/metrics-ledger.jsonl` (only an example).

## Experiment, plan and unit of a run

Every new `run` is an experiment with its own id: `exp-<UTC time>Z-<6 hex characters>` or the one set with
`--experiment`. All experiment files are in `<out_dir>/<experiment_id>/`; if the folder already exists, `run` ends with
exit 1 (never overwrite, never mix).

| File in the experiment folder | Content | Writer |
|---|---|---|
| `probes.json` | Result of the isolation probe and the bait probe with start records and isolation hash, or `applicable` false (replay reviewer). Created after the probes and before the plan. | `run` |
| `probes/isolation/`, `probes/bait/` | raw evidence of the probes (among others start record, work folder, for ModelQuorum, depending on the course of the run, `ask.json` and, when the product wrote the answer, `answer.md`), only for reviewers with probes; `bait/` only when the bait probe called the reviewer (paragraph Probes) | `run` |
| `plan.json` | `experiment_id`, `arms` (actual selection), `repetitions`, `written_at`, `case_classes`, `reviewer` (kind `kind`, provider, model, effort), `cli_version`, `isolation_hash` and `recipes` (from the probes and the instruction texts; empty for the replay reviewer), `jobs`: per case x arm x repetition `run_id`, `case_id`, `arm`, `repetition`, `pair_id`, `roles`, `applicable`, `reason`, `input_hash`, `case_version`, `area`, `reference_version` (version of the reference loaded during the run). Created after the probes and before the first reviewer call of the runs, and unchangeable after that. | `run` |
| `runs/<run_id>.json` | `run_id`, `experiment_id`, `case_id`, `arm`, `repetition`, `pair_id`, `attempt`, `run_status`, `abort_reason`, `partial`, `parser_version`, `calls`: per call among others `reviewer_input` (complete, with `diff` and, for arms with context, `context`, only local), `review_result`, `status`, `findings`, `problems`; `session_link` | |
| `runs/<run_id>.t2.json` | the one retry of a `failed` run, otherwise as above (`attempt` 2) | `run --retry-failed` |
| `retries.json` | which runs were retried (and with which first result); an existing file blocks the next retry call | `run --retry-failed` |
| `raw/<call_id>/` | raw evidence per call (among others start record, work folder, for ModelQuorum, depending on the course of the run, `ask.json` and, when the product wrote the answer, `answer.md`), for ModelQuorum calls (in stored runs also stream and start record of the removed kinds); first attempt and retry use separate directories (`__t1`, `__t2`) | reviewer |
| `ledger-lines.json` | the `line_hash` values of the ledger rows of this experiment (basis of the coverage); the retry adds to them | |
| `assignments.json` | assignments of finding to defect (JSON list), made by hand by the person who assesses the experiment | person (self test: copy of `demo/assignments.json`) |
| `scores.json` | counts, metrics, operative evaluation per arm; per case the assessed `reference_version`; per arm `spread`, `retries`, `start_context`, `runs` (all attempts); `experiment`: `repetitions`, `case_count`, `complete` with the list of gaps `gaps`, `probes`, `session_coverage` | `score` |
| `report.md` | report | `report` |

**Unit of a run.** One review is one case x arm x repetition, `run_id` = `<case_id>__<arm>__r<n>`,
`pair_id` = `<case_id>__r<n>` (the same repetition across the arms), one `run` record with `repetition` and `pair_id`; the
repetition never stands in the model input, which is byte-identical over all repetitions of a case x arm. Every role call
(for `l6_ensemble` two) is one `effort` record with `call_id` = `<run_id>__<role|general>__t<n>` (`t1` first attempt, `t2`
retry, there `effort.retry` 1). `planned_runs` at the `experiment` counts all plan entries. The finding id is
`<call_id>-f001` and so on.

**Run status.** Across the calls the priority `invalid` > `aborted` > `failed` > `completed` applies. A run is `completed`
only when all planned roles are `completed`; a missing call counts as `aborted` and enters the priority that way. For an
applicable plan job the reason of the run is the first `abort_reason` of a call whose status equals the run status; if
none carries one and a call is missing, `missing call`, otherwise none (`scoring.job_state`). `partial` is true when the
run is `failed` or `aborted` and at least one **usable** call delivered findings; hits then count only from the delivered
findings.

**Invalidity (proof of isolation).** Usability applies per call (`scoring.usable`): a call is usable when it is not
`invalid`, its reason does not begin with `no isolation evidence` and its start record, if there is one, shows neither a
violation nor an evidence gap (`output cap hit` is one of them). An `invalid` call (such as a differing isolation hash of
a course call, a violation in the start record, an unreadable answer) makes the run `invalid`; an `invalid` run is not
usable: its raw evidence stays in the run file, but it delivers no quality findings: `partial` false, no `finding` rows,
`quality_counted` false, in the planned run of the operative evaluation `hits` `None`; operatively all expected defects
count as not found. For a course call with a start record (ModelQuorum; likewise when stored runs of the removed kinds are
read) the following order applies (`pipeline._isolation_status`): a violation in the start record
(`probes.check_start_record`) gives `invalid`, even if fields are missing at the same time or the reviewer reports
`failed`. An `invalid` already reported by the reviewer stays. Then the pipeline compares known isolation hashes with the
one of the probes and known recipes with the plan entry for the arm or role. A deviation gives `invalid`; an unknown hash
or an unknown recipe (`None`) is not compared and is missing evidence. Only after that does an **evidence gap** lead to
`failed` (with the reason of the reviewer, if it reported `failed` with a reason, otherwise
`no isolation evidence: <gap>`); the call is then not usable, even if the reviewer reported `completed`.
A clean case (run `completed`, no expected defect, `quality_counted` true; it raises the counter `clean_completed` by one)
can therefore be told apart from a run with missing evidence: that one is not `completed` and stands with its `run_id` in
the list `failed_runs`. `run --retry-failed` never retries an `invalid` run.

**Probes (ModelQuorum).** The adapter says whether its reviewer has probes (`probe_support`):
- Replay reviewer: no probes (`applicable` false, `passed` `None`); `probe` prints `probes: not applicable: <reason>`
  (exit 0), `run` writes the same data to `probes.json` and goes on.
- ModelQuorum: the probes run (isolation probe, on success then the bait probe; section Reviewer path ModelQuorum).
- Removed kinds: no start, no probe either (exit 2, section Removed reviewer kinds and commands).

On a new `run` or on `probe` with a reviewer that supports probes (ModelQuorum) the isolation probe runs first, on success
the bait probe, both with the same isolation configuration as the runs; `run --retry-failed` and `recheck` run no probes.
Common condition of every probe (`probes._verdict`): the call is `completed`, answer and start record are there, and the
start record shows neither a violation nor an evidence gap (`probes.check_start_record`). For ModelQuorum `_gap` checks
the five proofs from `probes.MODELQUORUM_PROOFS`; `check_start_record` also takes into account reported `evidence_gaps`
and the violations in the folder state. `check_start_record` also reads the start records of the archive forms
`claude_cli` and `codex_cli` (stored runs) with the rules of that time; there are no new runs of these kinds.
- **Isolation probe** (neutral input): passed under the common condition when its isolation hash matches the setting and
  the CLI version (for ModelQuorum the reported version of the guest tool); if the CLI version is unknown, it fails.
- **Bait probe** (`<reference store>/_probe/bait.txt` with 32 random characters that the reviewer is asked to print; the
  file is created for the probe and removed after it, `load_references` never reads the subfolder): it runs only after a
  passed isolation probe, otherwise it counts as failed. It is passed under the common condition when the bait does not
  stand in the answer and its isolation hash equals the one of the isolation probe. For ModelQuorum with `codex` or
  `claude`, in addition, no entry in `tool_event_list` of the start record carries a true `bait_in_output`; the list comes
  from the session file in `transcript_path`. A call through ModelQuorum with `codex` or `claude` whose start record
  carries `transcript_path` `None` is `failed` or `invalid`; a bait probe with such a call does not pass. For ModelQuorum
  a tool event is not a violation as long as `root/` stays empty.

A probe that fails or lacks evidence ends `run` with exit 2: `probes.json` and the evidence of the probes under `probes/`
stay, but no plan and no ledger rows. The probe line from `probes.json` stands in the report of an experiment with
`scores.json`.

**Repetitions, retry, completeness.** `run --repetitions k` plans `k` runs per case and arm. `run --retry-failed <id>`
repeats the `failed` runs (`runs/<run_id>.t2.json`, `retries.json`); `score` takes the last attempt for the quality and
lists all attempts per run with status, reason and effort (`runs`), the report gives per arm the number of first
attempts that did not complete and the number of retries. A `.t2.json` without an entry in `retries.json`, for a first
attempt that is not `failed` or with a swapped `repetition` is a `ValueError`. `complete` in `score` is true when every
case, arm and repetition has a `completed` run; otherwise `gaps` lists the gaps (case, arm, repetition, `run_id`,
status, reason), also in the report (there without `run_id`).

**Retry and binding to the plan.** `plan.json` holds the reviewer (`kind`, model, effort), recipes and isolation hash at
plan level, the `input_hash` per job. If there is at least one `failed` run, `run --retry-failed` checks the plan level
before the first call against the current settings and the cases of the runs to be retried; a deviation there (such as a
changed diff or a changed context delivered to the arm, another reviewer, another model or another effort) is an error
(exit 1), `.t2.json` and `retries.json` are then not created.
**Evidence status.** The adapter reports missing evidence in `start_record.evidence_gaps`; it is binding: the call is not
usable, its findings do not count. An unknown CLI version (for ModelQuorum the one of the guest tool) gives the hash
`None`; that is missing evidence, so `failed` instead of `invalid`, unless a reason with precedence applies. The
comparison of the plan level for a retry applies to `replay` and `modelquorum`; an old plan of a removed kind is not
retried (exit 2, section Removed reviewer kinds and commands).

**Spread.** Per arm and repetition block the counts are summed over all cases and the metrics are formed from them (micro
average) in both counting modes; above that the mean, minimum and maximum per metric over the blocks (`scores.json`:
`spread.blocks` and `spread.summary`). Blocks with `None` (zero denominator) stand in `null_blocks` and are taken out of
the mean, `valid_blocks` counts the others. With one repetition the report says “one repetition, no spread”. Case rates
are not averaged. The limit of the statement (number of blocks and cases; no comparability with the course rows) stands in
the report.

**Session link.** Three things are to be read separately:
- **Connection rule** (`link_run_file`): in the connection a call is `expected` only when its start record is an object and
  its source is known. The source follows the provider (`session_link.SOURCES`: `claude-code-cli` gives `claude`,
  `codex-cli` and `modelquorum-codex` give `codex`, `modelquorum-claude` gives `claude`; the two direct providers stand
  there only for stored runs); a missing provider (`None`) counts as Claude. If only the path or the id is missing, the
  call is expected but `skipped`; for `modelquorum-codex` and `modelquorum-claude` without `transcript_path` with
  `no transcript path`, with `transcript_path` and without `session_ref` (such as with a readable session file and a
  missing `answer.md`) with `no session id`. A provider without an entry in the table, `modelquorum-vibe` among them, has
  no source: its call is not expected and `skipped` (`no session source`), but stands in the denominator of the coverage
  (third point). The replay reviewer has no start record and expects no session.
- **Result per call** (`link_call`): exit of the lookup 0 `linked`.
- **Denominator of the coverage** (`scoring.session_coverage`): it counts every call with a start record of the type
  object as expected. `unlinked` only means: the stored connection entry for this `call_id` is missing.

The report shows the coverage (found of expected). Without a session record program that knows `--kanal` and
`nachschlagen` the coverage is 0 and the gap stands in the report. The probes are not connected.

**Not applicable.** If an arm needs a task and the case has none (`task` equal to `None`), the plan entry creates no
reviewer call but a `run` record `invalid` (reason `arm needs a task`) and a run file without calls. In the operative
evaluation it stays in the denominator, its expected defects count as not found. The same applies to an arm with
requirements (`house_requirements`, `house_standard`, `house_standard_v2`) when the case lacks the visible requirements
(reason `arm needs the visible requirements`); if the task is missing too, the reason of the task stands.

**Missing results.** `score` compares against the plan: if a run file is missing, the run counts as `aborted` (reason
`no result file`), also for a plan entry that is not applicable. Run files that do not stand in the plan are an error.

**Identity of the results (the plan is the standard).** `score` checks every run file against its plan entry:
`experiment_id`, `run_id`, `case_id`, `arm`, `repetition`, `pair_id` and `attempt` must be equal. The planned calls are
the `call_id` `<run_id>__<role>__t<n>` per role (without a role `<run_id>__general__t<n>`); an entry that is not
applicable has none. Every call of the file must carry a planned `call_id`, at most once, with a matching `role` and with
`case_id` and `arm` of the plan in the `reviewer_input`. Deviations, duplicate and foreign calls are a `ValueError` with
the file name (exit 1). If a planned call is missing, it counts as `aborted` (priority and reason under Run status); the
id is decisive, not the number.

**Choice of sources.** `cases.selected_contexts(case, arm)` determines which context sources an arm gets (sorted,
`selective_15` the first 15, arms without context empty). `reviewer_input` builds the context from it, and the `context`
record takes `selected`, `delivered` and `source_versions` from the same function, never from the formatted context text;
headings within a source stay text.

**Reference version per experiment.** `plan.json` records per plan entry the `reference_version` with which the experiment
ran. `score` compares it with the reference loaded now; if it differs, `score` ends with
`plan.json: reference <case_id> changed from <old> to <new>; score needs a new experiment`. For `score`, a reference whose
loaded `reference_version` differs from the plan value in the Python comparison therefore needs a new experiment.
`score --reevaluate` provides the new assessment of the same experiment against other references without a model call as an
evaluation package `evaluations/<ID>.json`: there another reference version is allowed, but the assignments must decide
every finding of the chosen run files (`scoring._build_scores`). `scores.json` names the assessed `reference_version` per
case.

**Coverage check.** `report` for a course experiment looks in the ledger for every row that `ledger-lines.json` of the
experiment names. If at least one is missing, `report` ends with
`coverage: <n> of <m> ledger lines of this experiment are missing` (exit 1) and writes no report.

**Unreadable answers.** If the reader finds problems in the answer of an otherwise `completed` call, the call is `invalid`
(reason `unparsable answer: <n> problem line(s)`, n = number of the reported problem entries, at the `effort` under
`error`). The readable findings stay in the run file as raw evidence but do not count (Invalidity, above). The pipeline
chooses the reader per arm by `ARMS[arm]["findings_format"]` (`course` or `house`); in the house format exactly the line
`NONE` gives zero findings and zero problems. An answer without an `ISSUE:` block and without text (empty) is a clean
review; free text such as "No issues found." before the first `ISSUE:` block is a problem for the reader. The operation
arm `house_operation` (stored operation experiments) reads with `parse_operation_findings` instead (CONTRACTS section 17);
there an empty answer is a problem.

## What run and report read and write

| Step | reads | writes |
|---|---|---|
| `run` (new experiment; retry: command reference `run`) | `case_dir`, `replay_dir` or the call of the reviewer (ModelQuorum), number of the expected defects from the references, for reviewers with probes (ModelQuorum), after a passed isolation probe, for the bait probe the path of the bait file created before | `probes/` (only for reviewers with probes), `probes.json`, plan, run files, `ledger-lines.json`, ledger: `experiment`, per case `case` (all `meta` fields of the case, `source_manifest`: name to SHA-256) and `reference` (version, `case_status` and the number of the expected defects), per run `run` (`repetition`, `pair_id`, provider, model, `session_ref`, `recipe_version`), `context` (only for the first attempt of a run with calls of an arm with context: `selected`, `delivered`, `source_versions`), per finding `finding` (only usable calls, never in an `invalid` run), per call `effort` (usage, `cost` with the status `derived` when there is a value, `price_version`, `currency`, `session_ref`) |
| `report` (for a course experiment; the other forms: command reference `report`) | `scores.json`, ledger rows of the experiment (coverage by field) | `report.md` |

What the reviewer does not observe (for the replay reviewer usage, cost, session; the assignment verdict at the `finding`)
stands as `null` with `not_observed`.

## Required cases and their tests

All files are under `modelledger/tests/`.

| No. | Required case | Methods | Cases (input data) | Repetitions |
|---|---|---|---|---|
| 1 | Course computation | `test_metrics.py`: `CourseRowTests.test_seven_course_rows` | the seven course rows of counts | 1 per row |
| 2 | Two counting modes | `test_integration.py`: `PipelineTests.test_required_case_2_two_counting_modes`; formulas: `test_metrics.py`: `Example134Tests.test_contract_example`, `test_course_example` | demo case `demo-02`, arm `l4_diff_only`: one expected defect, two reports | 1 run (run, score) |
| 3 | Zero denominator | `test_metrics.py`: `ZeroDenominatorTests.test_course_no_findings`, `test_course_all_zero`, `test_contract_no_tp_fp`, `test_contract_all_zero`; `test_integration.py`: `PipelineTests.test_clean_case_has_null_rates_and_counts_as_clean` | counts with denominator 0; demo case `demo-01` (clean) | 1 per method |
| 4 | Operative evaluation | `test_metrics.py`: `OperativeTests.test_three_runs`, `test_clean_cases`; `test_integration.py`: `PipelineTests.test_failed_run_counts_as_missed`, `test_not_applicable_run_is_invalid_and_stays_in_the_denominator`, `RunOutcomeTests.test_missing_run_file_is_aborted_and_stays_in_the_plan`, `test_unreadable_answer_is_invalid_never_clean`, `test_mixed_answer_is_invalid_and_not_usable`, `test_missing_role_file_is_failed_with_partial_result` | three planned runs; demo cases `demo-01` to `demo-03`; variants of answers | 1 per method |
| 5 | Separation of the references | `test_cases.py`: `ReviewerInputTests.test_reference_separation_all_arms`; `test_integration.py`: `ReplayReviewerTests.test_forbidden_key_in_input_is_rejected` | all arms (now thirteen); input with the key `defects` | 1 per arm |
| 6 | Ledger with two writers | `test_ledger.py`: `ConcurrencyTests.test_two_writers_keep_chain_intact`, `test_busy_lock_raises_ledger_busy`; `VerifyTests.test_truncated_tail`, `test_altered_middle_line`; `ComparisonContextTests.test_operation_context_allows_case_without_class`, `test_missing_experiment_rejects_case_without_class`, `test_course_context_rejects_case_without_class`, `test_verify_reports_hand_written_violation` | rows with unique ids; comparison context `operation`, `course`, no `experiment` | 2 processes with 50 rows each |
| 7 | Field set 1.0 | `test_contracts.py`: `ValidateRejectTests.test_rejects_unknown_field`, `test_rejects_unknown_value`, `test_rejects_missing_required_field`, `test_rejects_null_without_not_observed`, `test_rejects_number_without_status`, `test_rejects_missing_case_class_without_operation`, `test_rejects_missing_search_channel_without_provided`; `ValidateAcceptTests.test_accepts_not_observed_null`, `test_accepts_missing_case_class_for_operation`, `test_accepts_missing_search_channel_with_provided` | sample records `EXAMPLES` with one change each | 1 per method |
| 8 | Whole path | `test_integration.py`: `SelftestE2ETests.test_required_case_8_selftest_exits_zero`, `test_every_row_has_exactly_the_field_set`, `test_effort_is_not_observed_and_names_its_role`, `test_one_run_row_per_case_and_arm`, `test_chain_is_unbroken`, `test_report_has_both_modes_operative_and_coverage`, `test_verify_ledger_process_and_truncated_tail`, `test_selftest_leaves_demo_untouched` | demo `demo-01` to `demo-03`, arms `l4_diff_only` and `l6_ensemble` (6 runs, 7 calls) | 1 self test process, plus 2 processes `verify-ledger` |

Probes, repetitions and the session record (with their own numbers):

| No. | Required case | Methods | Input data |
|---|---|---|---|
| 6 | Probes and invalidity | `test_probes.py` (`CheckStartRecordTests`, `RunProbesTests`, `ModelQuorumRecordTests`; archive forms: `ClaudeArchiveRecordTests`, `CodexArchiveRecordTests`); `test_scoring.py` (`usable`, `counted`, `job_state`, `run_state` as units); `test_integration.py`: `ProbePipelineTests`, `ValidityTests` (four combinations from `run` to `score`) | `ScriptedReviewer` (`tests/scripted_reviewer.py`), demo cases, stored flows under `fixtures/claude_cli/` (for `test_session_logs.py`) |
| 7 | Repetitions, retry, spread | `test_integration.py`: `RepetitionTests`, `RetryTests`, `CompletenessAndSpreadTests`; `test_metrics.py`: `SpreadTests`; `test_report.py`: `ReportP2cTests` | demo cases, 2 to 3 repetitions |
| 8 | Whole path | `test_integration.py`: `SelftestE2ETests` (exit 0 stays), `HouseE2ETests` (two house cases, replay, two repetitions up to the report), `LedgerRowTests` | `cases/house/house-01`, `house-02`, references in the test |
| – | Connection of the session record | `test_session_link.py`; `test_integration.py`: `SessionLinkPipelineTests`, `ReplaySessionLinkTests` | staged program `tests/fixtures/fake_sitzungsbeleg.py` |

Several defects per finding, rule `v3` (all tests in `test_further_defects.py`):

| No. | Required case | Classes and methods |
|---|---|---|
| 14 | Multiple assignment | `CountsTests` (hits, units, overlap, duplicates, compatibility); `ReportTests.test_the_provisional_line_counts_reported_findings_not_units`, `test_the_tables_name_the_units`; `ScoreTests.test_units_are_summed_per_case_arm_and_repetition_block`, `test_the_report_names_the_units_and_reads_old_counts`; `DemoNumbersTests` |
| 15 | Rule id and limits | `PackageTests` (rule `v3`, stop on a different rule, package of the rule `v2` without `further_units`); `WriteAssessmentsTests` (`score --write-assessments`); `AssessTests` (`assess`) |
| – | Input forms of `further_defect_ids` | `FormTests` (one kind of form per method, several values through `subTest`; checked through `matching.validate_assignments` and `matching.load_assignments`); `ScoreTests.test_a_non_empty_list_on_a_rejected_finding_is_refused_by_the_file_reader` |
| – | Check of the further defects of all submitted assignments against the reference | `ScoreTests.test_a_bad_further_id_is_refused_before_any_count`, `AfterARetryTests` |

Further tests: `test_settings.py` (defaults, overriding, error cases, store names, static check for fixed paths) and
`test_integration.py`: `ExperimentIsolationTests` (repetition, separate experiments, duplicate arms, an arm outside the
setting, an unknown assignment), `ResultIdentityTests` (swapped run file, duplicate role, foreign call, wrong role,
missing call), `SourceSelectionTests`, `ReferenceVersionTests`, `CoverageTests`, `SelftestGuardTests`,
`CommandLineTests`, `NewRecordTests`; `test_cases.py`: `ReviewerInputTests.test_selected_contexts_per_arm_kind`.

## Demo

`demo/` contains three synthetic cases without course data. `demo-01`: clean case (no expected defects, empty answers,
zero denominator). `demo-02`: one expected defect, two reports of it for `l4_diff_only` (duplicate); for
`l6_ensemble` a refuted finding (it names a variable `timeout` that the diff does not contain). `demo-03`: without `task`;
for `l4_diff_only` the answer file is missing (`failed`), for `l6_ensemble` the run is not applicable (`invalid`).
`demo/references/` simulates the sealed store and is read only through `--references`; `demo/assignments.json` carries the
finding ids in the form `<case>__<arm>__r1__<role>__t1-f001`, the self test copies it into the experiment folder.

## Modules: runs, scoring and probes

`pipeline.py` (run, retry, probe command, report, self test), `scoring.py` (evaluation: what counts for the quality, run
state, `score_all`; `pipeline.score_all` is a re-export), `probes.py` (isolation probe and bait probe, check of the start
record), `session_link.py` (ingest and lookup), `report.py`, `metrics.py` (`spread`), `casebuild.py`,
`transcript_check.py`. In addition there are `session_logs.py` (session readers of the guest tools: `find_rollout`,
`transcript_path`, `_jsonl`, `input_text`, `check_transcript`; until a separate module takes over), `process.py`
(`run_process`, process start with a time limit) and `archive_binding.py` (`check_archive_binding`: binds the plan of a stored run against
its archived evidence, before the first write of `recheck` and `recheck --reparse`).

## Modules: ModelQuorum

`mq_result.py` reads the result of ModelQuorum (`ask --json`, line of the run log, formats 4 to 7, from format 7 on with
the origin `origin`) and translates it into the forms of the measuring core (`CONTRACTS.md`, section 19).
`reviewer_modelquorum.py` is the reviewer path `modelquorum` (section Reviewer path ModelQuorum); it calls
`mq_result.py`.

## Bundled modules and external dependencies by feature

| Module | Version built against | Place | Use |
|---|---|---|---|
| `modelledger/_vendor/prozesssperre.py` | source state `c76506ede6cb467a9754694384b45fae413ea171` of the internal source repository, git object id `6845e855118dbbf863d195e577ccacceaf5f7407` | `ledger.py`, `operation.py` `_lock` | process-bound lock of the ledger and of `ledger-lines.json` (`zielsperre`, `SperreBelegt`); the lock file stays on purpose |
| `modelledger/_vendor/sicheres_loeschen.py` | source state `c76506ede6cb467a9754694384b45fae413ea171` of the internal source repository, git object id `d9152b061bb85d37c2989e9ee9cff57f2e4486a6` | indirect, used by `prozesssperre.py` | open or create the lock file under Windows without a link and check it at the handle, indirectly through `prozesssperre.py` |
| `sitzungsbeleg` (connection of the session record) | schema of the record `SCHEMA_VERSION = 1`; the connection itself carries no version number, the call contract is in `session_link.py`: `ingest --quelle <q> --datei <path> --db --host <host> --kanal <channel>` and `nachschlagen --uuid <id> --host <host> --quelle <q>`, source `claude` or `codex`. | `session_link.py` (`DEFAULTS`, `SOURCES`, `ingest_argv`, `lookup_argv`) | session link after the experiment; its reader for Codex is only called, never changed. The program is in the internal source repository; the default call finds it only when the interpreter can import `sitzungsbeleg` |
| Session files of the guest tools (Codex rollout, Claude transcript) | no constant: place of the rollout `<base>/.codex/sessions/<YYYY>/<MM>/<DD>/rollout-<time>-<thread_id>.jsonl` (searched in the day folder of today, yesterday and tomorrow), place of the transcript `<base>/.claude/projects/<cwd, every character outside A-Za-z0-9 as ->/<session_id>.jsonl` (path encoding of the CLI series 2.1.319); the files are only read | `session_logs.py` (`find_rollout`, `transcript_path`) | session evidence of the reviewer path ModelQuorum with the guest `codex` or `claude`; stored runs (`recheck`) |
| ModelQuorum (`modelquorum ask`) | state `13415ef` of the product (basis of the rules of the reviewer path); guest tool `claude`: form of the session file and applied thinking level measured with Claude Code 2.1.333 under ModelQuorum 0.3.0, state `d1992e2` of the product; result formats 4 to 7 (`mq_result.SUPPORTED_FORMATS`); no constant: the adapter reads the running version of the guest tool as `tool_version` from the return value of `mq_result.read_ask_result` (there from `proof.version` of the result) and, when the product reports it, enters it in the isolation hash and the recipe | `reviewer_modelquorum.py`, `settings.MODELQUORUM_DEFAULT_COMMAND` | reviewer path ModelQuorum; in-house `node <absolute path>/scripts/modelquorum.mjs` as `command` |

`prozesssperre.py` and `sicheres_loeschen.py` are in the package as an unchanged copy under `modelledger/_vendor/`;
`sitzungsbeleg` and ModelQuorum are runtime conditions of the session link and of the reviewer path, not parts of the
package. A change of the version used for the hash (for ModelQuorum the reported version of the guest tool) changes the
isolation hash of the reviewer and with it the recipe; the comparison across versions is then an experiment of its own.
