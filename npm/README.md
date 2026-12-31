<img src="https://raw.githubusercontent.com/jm-vis/modelledger/main/docs/assets/banner.png" width="100%" alt="ModelLedger banner">

# ModelLedger

Records and measures AI review runs.

What does a review by a second model add? ModelLedger answers that with numbers from your own reviews: what each
reviewer found, how much of it you confirmed, how long it took and how many tokens it used. On cases with known defects
it also measures precision and recall.

## Why ModelLedger

- **Numbers from your own project.** See what the reviews found, what you confirmed and how much time and how many tokens
  they used.
- **You decide what counts.** You can confirm a finding, reject it or mark it as unclear. ModelLedger does the counting.
- **Honest gaps.** A missing measurement is counted as `not observed`, never as 0.
- **A record you can check.** Every entry goes into a ledger with a record chain, and `verify-ledger` checks that the
  chain is intact.
- **Local data.** ModelLedger sends no telemetry. By default, imported project reviews are stored in `.modelledger` in
  your user folder.
- **Open source.** MIT licensed.

## Install

ModelLedger is a Python tool. You need Python 3.12 or later:

```bash
pip install vis-modelledger
python -m modelledger selftest
```

The self-test runs the included demo cases with stored answers, so it calls no model. It keeps its work folder and prints
where that is.

## Two ways to use it

| | A. Compare reviewers on fixed cases | B. Track the reviews of your project |
|---|---|---|
| Question | How many of the known defects does a reviewer find, and how much of what it reports is right? | What do the reviews find in my project, how much of it was confirmed, and how much review time and how many tokens do they use? |
| Input | Fixed test cases with a reference list of the known defects. Demo cases are included. | Finished panels of [ModelQuorum](https://github.com/jm-vis/modelquorum). |
| Result | Precision and recall per review instruction. | Findings, your assessments, review time and tokens. |

## From a review to a report

[ModelQuorum](https://github.com/jm-vis/modelquorum) lets another AI coding tool review your files. ModelLedger books the
result and reports on it.

You need Node.js 20 or later, ModelQuorum (`npm install -g modelquorum`) and a reviewer that is installed and signed in:
Claude Code, Codex or Mistral Vibe. Codex works as a reviewer on Windows only. For Vibe, use a review folder without
`.vibe` or `.agents/skills`.

First create `lineup.json` next to your project folder as shown in the
[guide on GitHub](https://github.com/jm-vis/modelledger#from-a-review-to-a-report). Then run these commands in the project
folder. `init` prints the path for `--log`; if it differs from the one below, use the printed one.

```bash
python -m modelledger init
modelquorum panel --request ../lineup.json --root . --out ../review-1 --log "$HOME/.modelledger/runs.jsonl" --round 1
python -m modelledger import-panel --lineup ../lineup.json --panel ../review-1 --project my-app
python -m modelledger house-report --project my-app
```

The guide also explains the exit codes and how to book your assessments.

## What this npm package contains

The tool itself is the Python package `vis-modelledger`. This npm package carries the name and the version for Node.js
users and points to it:

```js
import { install, version } from "modelledger";

console.log(version, install);
```

## Status

Version 0.1.1, an alpha release. The version matches that of the Python package. Commands and settings may still change
before 1.0; see the [changelog](https://github.com/jm-vis/modelledger/blob/main/CHANGELOG.md) before you update.

## Documentation

- [Overview and first steps](https://github.com/jm-vis/modelledger#readme)
- [Usage](https://github.com/jm-vis/modelledger/blob/main/modelledger/README.md): commands, settings, reviewer paths
- [Fields and counting rules](https://github.com/jm-vis/modelledger/blob/main/modelledger/CONTRACTS.md)
- [Security policy](https://github.com/jm-vis/modelledger/blob/main/SECURITY.md)

## Related

ModelLedger belongs to a family of small tools by VISCONSULT:

- [ModelRoom](https://github.com/jm-vis/modelroom): which local model packages fit your machine.
- [ModelQuorum](https://github.com/jm-vis/modelquorum): let your AI coding tools consult each other.

## License

MIT, see [LICENSE](LICENSE).
