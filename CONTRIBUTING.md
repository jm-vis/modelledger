# Contributing to ModelLedger

The Python package measures review runs. The npm package points users to the Python distribution. Start with [development setup](#development-environment) or [issue reporting](#reporting-issues). For suspected vulnerabilities, follow the [security policy](SECURITY.md#reporting-a-vulnerability).

## Getting Started

Bug reports, documentation corrections, and proposals for changes are welcome. Agree on the scope with a maintainer before changing a record format, a counting rule, or a feature. Ask how to submit the change before sending a patch.

## Development Environment

Use Git and uv in a clone of the repository. An unpacked archive is not enough, because some tests need the Git repository around them. [pyproject.toml](pyproject.toml) defines the Python requirements and development dependencies. [uv.lock](uv.lock) pins their versions. Set up the environment and run the first check from the repository root.

```sh
uv sync --locked
uv run --locked python -B -m pytest modelledger/tests/test_docs.py -q -p no:cacheprovider
```

The documentation tests should pass. They compare the settings reference and settings template with the implementation, and the table “Scope of the promise” in the [package contracts](modelledger/CONTRACTS.md) with the test definitions. The installed package contains no tests; run them in the clone.

For changes to the npm package, check the Node.js requirement in [npm/package.json](npm/package.json). From the repository root, inspect the [exported metadata](npm/index.js).

```sh
node --input-type=module -e "import { name, version, pythonPackage, install } from './npm/index.js'; console.log({ name, version, pythonPackage, install })"
```

Compare `name` and `version` with the npm manifest. Check that `pythonPackage` matches `project.name` in the Python manifest and that `install` contains `pip install` followed by that name. A mismatch fails the check. The command displays the installation hint without running it.

## Reporting Issues

For a non-sensitive report, search the [issues](https://github.com/jm-vis/modelledger/issues) for the command or error, then open a new one if nothing fits. Report a suspected vulnerability only as the [security policy](SECURITY.md#reporting-a-vulnerability) describes.

Include the package and version, operating system, minimal steps, and expected and actual results. Use synthetic data. Omit real transcripts, prompts, reviewer answers, personal paths, and private configuration.

## Development Workflow

Use a short-lived branch from the revision agreed with the maintainer. Write Conventional Commits in US English, for example `test(ledger): cover a truncated record`. For a behavior change, add a failing regression test first. Update the implementation, tests, and affected documentation together. For format changes, update the [package contracts](modelledger/CONTRACTS.md) and explain which existing records remain readable. Maintainers record each notable change once under `[Unreleased]` in the [changelog](CHANGELOG.md).

## Coding Standards

Use US English for new code, comments, and documentation. Preserve the original language of house cases and stored reviewer answers. Do not edit vendored copies or stored review rounds. Follow the [shared Ruff rules](ruff-base.toml) and [project exclusions](pyproject.toml). The shared rules come from a template. Propose changes to a maintainer instead of editing that file. Run both checks from the repository root.

```sh
uv run --locked ruff format --check .
uv run --locked ruff check --no-fix .
```

Use `uv run --locked ruff format .` to apply formatting, inspect the diff, correct lint issues, and rerun both checks. For background, see the [OpenSSF Baseline](https://baseline.openssf.org/).

## Testing Requirements

| Check | When | Procedure from the source root | Expected result |
| --- | --- | --- | --- |
| Focused | Record or persistence changes | `uv run --locked python -B -m pytest modelledger/tests/test_contracts.py modelledger/tests/test_ledger.py -q -p no:cacheprovider` | Valid records pass and invalid inputs are rejected as specified |
| Full suite | Before submitting a change | `uv run --locked python -B -m pytest modelledger/tests -q -p no:cacheprovider` | All tests pass or have an explained skip |

Use disposable directories and synthetic fixtures. Cover both successful and failed operations.

No checks run automatically on pull requests here, so run the format, lint, and test commands yourself. Before integration, maintainers run the same checks and scan the change for secrets with the Gitleaks version named in `.gitleaks-version`.

## Pull Requests and Reviews

Follow the submission route agreed with the maintainer. If the maintainer asks for a pull request, link any related issue. Describe the change, compatibility, and impact on stored data. Include the commands you ran, results, and reasons for skipped or unavailable checks. A maintainer reviews the proposal before integration.

## AI-Assisted Development

You are responsible for generated changes. Review the diff, verify sources and licenses, and run the affected tests yourself. Keep credentials and private review data out of prompts and submissions.

## License and Contributions

See the [MIT License](LICENSE). By contributing, you agree that your contribution is licensed under the same terms. Submit only work you have the right to contribute and preserve required notices.
