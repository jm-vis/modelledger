# ModelLedger security policy

This policy covers the Python distribution `vis-modelledger` and the separate npm package `modelledger`. The Python package processes review data. The npm entry point provides package metadata and installation instructions. Check the [availability of private reporting](#reporting-a-vulnerability) before sharing details.

## Supported Versions

| Release | Security support | End of support |
| --- | --- | --- |
| Latest published release of each package | Security fixes on a best-effort basis | When the next release of that package is published |
| Earlier releases and development builds | No security fixes for these builds | Not applicable |

Check the installed Python version with `python -m pip show vis-modelledger`. For npm, run `npm list modelledger` in the project or `npm list -g modelledger` for a global installation. Compare the installed version with the latest release of `vis-modelledger` on PyPI or `modelledger` on npm, respectively. A source checkout may contain changes that have yet to ship. See the [changelog](CHANGELOG.md) for fixes.

## Reporting a Vulnerability

Keep vulnerability details out of public issues, discussions, and pull requests.

- **Primary channel** — Sign in to GitHub, open the repository’s **Security and quality** tab, and choose **Report a vulnerability**. See [GitHub’s instructions for private reports](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately).
- **Fallback** — If you cannot use the private GitHub form, email
  <security@vis-consult.de>. Use “ModelLedger security report” as the subject.

If neither channel is available, keep the details private and check this policy again later.

## Required Information

- Name the distribution, installed version, operating system, and affected command.
- Describe the preconditions, expected result, observed behavior, and impact. For a data integrity issue, say whether the command wrote anything.
- Provide the smallest steps you can reproduce with synthetic records and a safe way to follow up.

Start with plain text. Omit real prompts, reviewer answers, transcripts, project names, local paths, session identifiers, credentials, and attachments.

## Response Process

Maintainers review reports about any version, assess the impact on the latest release, and follow up privately. They coordinate a fix or workaround, verification, and disclosure with the reporter. Response and resolution times are not guaranteed.

## Security Scope and Limitations

### What ModelLedger protects and where protection ends

ModelLedger has no separate user sign-in or project access controls. The operating system controls access to files through the account running the command. A round import reads all project ledgers in the same [ledger home](README.md#where-your-data-is). For projects that must remain separate, use different homes and restrict access to each home, its input files, and its backups. Apply the same restrictions to mirrors.

Anyone who can read the project ledger can inspect a recorded assessment and its reason. ModelLedger requires a nonempty `decided_by` value. That name alone cannot verify the person’s identity or authority. Keep evidence of approval in the system that authenticated the decision.

| Operation | Boundary |
| --- | --- |
| Read or append records | The unkeyed record chain helps detect accidental damage. Check it with `python -m modelledger verify-ledger <ledger file>`. Imports and reports do not check the whole chain. A writer can recompute the chain. It cannot authenticate the writer or prove that the history is complete. Restrict write access and keep independent backups. |
| Import an existing review | `import-panel` checks saved ModelQuorum evidence without asking a model to review it again. Verify the source, project, and lineup before import. Some audit findings occur after records are saved. An R8 audit finding means the ledger is missing or differs from its mirror in previously copied data. It blocks writes to the affected ledger. |
| Compare reviewers | Replaying stored answers requires no model call. A live review can send code and context to a provider through an external tool. Review the inputs, permissions, and provider settings first. Treat embedded instructions and reviewer output as untrusted. |
| Protect reference answers | Keep the reference store outside the reviewed project and restrict access. [ModelQuorum isolates the live reviewer](modelledger/README.md#reviewer-path-modelquorum). ModelLedger does not block the reviewer’s access to the store. A passing bait probe alone cannot establish isolation. |
| Configure commands | Treat settings files as trusted code. `reviewer.modelquorum.command` selects the live review command. Imports, `house-refresh`, and live comparisons can run a session program selected by `session_link.command`. If the `session_link` entry is missing, a default command applies. Newly initialized homes set `session_link` to `false`, which disables the program for imports and `house-refresh`. Check existing settings before importing. Restrict who can change the commands and the programs they start. |
| Keep a mirror | A new home has no mirror until you set `mirror_dir`. Without a mirror, ModelLedger cannot report lost records (R8). The mirror copies ledger records and `house-rounds.json`, including local paths. A failed copy can leave the mirror behind even when the command succeeds. Check for `mirror: not written:` and verify the copy separately. Preserve both versions before investigating a discrepancy. |

## Data Handling

Review artifacts can contain source text and reviewer answers. Ledger records can include finding text, assessment reasons, the names entered in `decided_by`, file paths, token counts, session IDs, and host identifiers (`origin.host`). Restrict access to reports, logs, and working files as well as the ledger.

After an interruption, check which evidence and records were saved before retrying. No command deletes or redacts a single ledger record, and editing a ledger by hand can break its chain or trigger R8. Removing the ledger home leaves the mirror, comparison projects, reference stores, lineup files, panel output, and other external copies in place. Apply retention and deletion rules to each location. Check the reviewer tool’s and provider’s retention settings separately.

On GitHub, the reporter, advisory collaborators, and people with administrative or security access may be able to read a private report. Agree on the recipients, secure transfer method, and deletion arrangements before sending additional material. For email reports, anyone with access to the receiving mailbox may read your message. Do not assume email is end-to-end encrypted.

## Credential Handling

Local reporting requires access to the files. A live review also requires the reviewer tool’s own authentication. Use its supported credential store and grant only the permissions needed for the review. Keep credentials out of settings files, examples, reports, and review inputs. If a credential is exposed, revoke or rotate it with the issuer, update the affected tool, and report the incident privately without including the credential.
