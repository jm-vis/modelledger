# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.1] - 2026-12-31

### Fixed

- The help and the module documentation no longer name a document that is not public. `modelledger/README.md` and
  `modelledger/CONTRACTS.md` now also state the default `workdir` of `session_link`, the commit rule for `confirmed_by`
  in `from-review`, the minimum age for closing an old run without a result, and what happens to damaged files.
- The source distribution on PyPI now includes `CHANGELOG.md`.
- The npm page now shows the banner, explains what ModelLedger does and how to start, and links to the issues on
  GitHub.

### Changed

- New versions are published to PyPI and npm by one GitHub workflow. It runs the tests, builds each package once, compares
  the content with the release commit, tries the installed packages and uploads them after approval, without a stored token.

## [0.1.0] - 2026-12-28

The first release with the measuring tool itself. Version 0.0.1 was the package scaffold.

### Added

Track the reviews of your project:

- `init` sets up the data folder, by default `.modelledger` in your user folder. It never changes settings that are
  there, and prints the path for `--log` of `modelquorum panel` and the next commands.
- `import-panel` books a finished panel of ModelQuorum from the lineup file, the folder of its `--out` and the run log.
  It checks them against each other and keeps copies of the results. The same call again books nothing twice and
  completes an import that was stopped.
- `house-report` shows the rounds of a project with their findings, your assessments, review time and tokens per
  provider, and the findings by area and defect class. `--package` shows one package.
- `house-assess` books your assessment of a finding: `confirmed`, `rejected` or `unclear`, with who decided and why.
- `house-repair` books the fix and the test for a confirmed finding, or an accepted risk with its reason. The fix and the
  test must exist in the repository you name.
- `house-settle` books the assessments and fixes of a package in one step. It refuses while a finding in the chosen scope
  is open: the rounds of one gate before a given round, or with `--close` the whole package.
- `house-check` says before a review whether it may run under a project, package and gate, and with `--path` whether every
  changed file has an area. `house-areas` and `house-assign-areas` propose and add these areas.
- `house-refresh` reads area, reasoning effort and recipe of booked runs again and looks up session records that were
  still pending. `house-audit` checks every ledger against the run log, the round files and the copies.
- `import-round` books one round file written by your own tools, `import-rounds` those of a folder.
- `import-rounds`, `house-refresh` and `house-assign-areas` write only with `--apply`. Without it they show what they would
  do.
- Optional settings in `house-rounds.json`, among them `mirror_dir` for a copy of every ledger and `defect_classes` for a
  required defect class.

Compare reviewers on fixed cases:

- `run` reviews the cases of a project with the reviewer kinds `modelquorum` (live) and `replay` (stored answers, no model
  call), with repetitions, retry and, for live reviews, probes before the first one. `probe` runs these probes alone.
- `score` counts the findings against the known defects and computes precision and recall. `report` writes the result, and
  `report --compare` sets two evaluations side by side.
- `recheck` repeats the transcript check of calls that failed only because their transcript was missing.
  `recheck --reparse` reads stored answers again that the parser could not read. Neither calls a model.
- `selftest` runs the included demo cases without a model.

Ledger and documentation:

- An append-only ledger: the first record starts with a fixed value, and each one after it carries the hash of the record
  before it. `verify-ledger` checks the chain.
- The data formats, counting rules, settings and exit codes in `modelledger/README.md` and `modelledger/CONTRACTS.md`,
  with `ARCHITECTURE.md`, `CONTEXT.md` (glossary), `CONTRACTS.md` (index of interfaces), `SECURITY.md` and
  `CONTRIBUTING.md`.

### Known limitations

- A few messages about a lock file are in German. All other program output is in US English.

## [0.0.1] - 2026-12-04

### Added

- Package scaffold: Python package `vis-modelledger`, import name `modelledger`, and the npm package `modelledger`.
- Banner and social preview images.
