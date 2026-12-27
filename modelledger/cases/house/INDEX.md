# INDEX: house case set house-p1

Ten cases from the review findings on the first modules of this package (`case_class` `development`, `split` `house-p1`).
A case is the state of a product source file before the fix, as a diff against a named base; its reference is all
confirmed findings of the review verdict on this state of the file. The references lie neither in this folder nor in the
repo (sealed store); only the number of defects stands here.

Origin: the cases were built when the package was still called `review_metrics` and lay under `scripts/review_metrics/`.
The paths in this file that begin with `scripts/` are historical source paths and do not exist in this repo. The cases were built with
`python -m review_metrics.casebuild` (today `python -m modelledger.casebuild`) from `_specs/<case_id>.json` (without
defects) and a defect file outside the repo. Per case:
`case.json` (the side of the reviewer input, with `meta`) and `manifest.json` (the way of the reconstruction: base, diff
file, stamp, hashes of the candidate state).

## Cases

| Case | File | Base | Defects | Defect family | Edge case | size |
|---|---|---|---|---|---|---|
| `house-01` | `scripts/review_metrics/contracts.py` | `29bac9e2` | 4 | input-validation | no | 276 |
| `house-02` | `scripts/review_metrics/contracts.py` | `29bac9e2` | 1 | input-validation | yes | 293 |
| `house-03` | `scripts/review_metrics/matching.py` | `1149343c` | 3 | input-validation | no | 85 |
| `house-04` | `scripts/review_metrics/findings.py` | `1149343c` | 1 | input-validation | yes | 57 |
| `house-05` | `scripts/review_metrics/ledger.py` | `1149343c` | 3 | path-filesystem | yes | 100 |
| `house-06` | `scripts/review_metrics/__main__.py` | `0f150c32` | 9 | state-logic | no | 249 |
| `house-07` | `scripts/review_metrics/settings.py` | `0f150c32` | 1 | input-validation | no | 91 |
| `house-08` | `scripts/review_metrics/pipeline.py` | `0f150c32` | 8 | state-logic | no | 327 |
| `house-09` | `scripts/review_metrics/pipeline.py` | `0f150c32` | 5 | input-validation | yes | 367 |
| `house-10` | `scripts/review_metrics/metrics.py` | `1149343c` | 1 | input-validation | no | 99 |

Together 36 defects (numbers of reference version 3; every reference file carries `reference_version` 3 and
`case_status` `confirmed`). `house-10` has carried one defect since reference version 3. `size` is the number of changed
lines of the diff excerpt. The diff files are not in this repo; those of `house-06` to `house-09` were stored with CRLF
on every line (a consequence of the shell redirection). In this case `casebuild` normalizes `diff` and the contexts to LF (the blobs of the repo are LF) and sets
the note `line_endings_normalized: "LF"` in `manifest.json`. `diff_hash` stays the hash of the delivered diff file (with
CRLF); the candidate hashes in `source_manifest` come from the LF contents and are not affected, because they were never
computed from the CRLF version.

## Candidate state and context

The context of `house_context` is the package modules that the reviewed file imports (`import` from `review_metrics`),
without tests, in the state before the fix (base plus diff). `house-01`, `house-02` and `house-04` import no package
module; their context is empty. `meta.source_manifest` holds, per file, the SHA-256 of the candidate state.

## Defect families and layering

The case set has its own taxonomy (`input-validation`, `state-logic`, `path-filesystem`), separate from the defect
classes that the setting `defect_classes` names for house rounds. A class is added only with evidence. One main class per
case (`defect_family`).

- `input-validation`: 7 cases (`house-01`, `house-02`, `house-03`, `house-04`, `house-07`, `house-09`, `house-10`), 3 of
  them edge cases (`house-02`, `house-04`, `house-09`).
- `state-logic`: 2 cases (`house-06`, `house-08`); both carry secondary findings, on input validation (`house-08`) and
  on the file system (`house-06`).
- `path-filesystem`: single case (`house-05`, edge case); secondary class in `house-06`.

Learning loop: a case is replaced when a later confirmed finding hits the same class more sharply; `case_version` counts
up, the old version stays in the sealed store.

## Maintenance review

Tool and form of the list: `casebuild.py`, section 13 of `CONTRACTS.md`.

- **Rhythm.** Monthly in the build-up phase. Quarterly later; the maintainers decide this after the third review.
- **Subject.** (1) Duplicates: defects with the same `cause` and `location` in at least two cases. (2) Outdated cases:
  cases whose state the house has moved past. (3) Consolidation: if there are three or more cases of the same defect
  family (`defect_family`), the sharpest one stays; the others get `case_status` `retired` in the reference and stay
  sealed. `retired` affects only the selection of cases for **future** experiments; historical experiments and
  evaluations stay unchanged. The only source of the retirement is `case_status` of the reference.
- **Completeness.** Every defect carries `evidence` and `confirmed_by`; if one is missing, it is added later or the
  defect is removed with a reason.
- **Tool.** `python -m modelledger.casebuild audit --references <folder> [--cases <case-folder>]`, called in the root
  folder of the repo. It only reads and writes the list to stdout (duplicates, defects without `evidence` or
  `confirmed_by`, defect families with three or more cases, cases without a reference, references without a case,
  retired cases). Without `--cases` the sections that depend on the cases carry the note “no case folder given”. **The
  decision is made by hand.**
- **Result.** Either a batch that gives exactly one new `reference_version` of the whole store (a new sealed folder, the
  old one stays; added defects go through `casebuild add-defects`), or the note “no change”. Each review gets one line
  here with its date, the reference version and the result. No maintenance review has been run yet.
