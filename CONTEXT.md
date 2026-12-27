# ModelLedger glossary

Use this glossary to read [project reports and fixed-case comparisons](README.md#two-ways-to-use-it). For exact field definitions and counting rules, see the [package contracts](modelledger/CONTRACTS.md).

## Assessment

A decision about a finding. For example, a project maintainer can confirm one finding, reject another, and mark a third as `unclear`. A changed assessment adds a record and preserves the earlier decision.

**Source** — [Assess the findings](README.md#3-assess-the-findings) and [house rounds](modelledger/CONTRACTS.md#20-house-rounds).

## Attempt

In a project report, an attempt is one execution of a review round. A recorded attempt is a *void attempt* if no voting seat started, even if an advisory seat ran. Importing the same evidence again does not create another attempt.

In a fixed-case comparison, an attempt is one execution of a run. A run with status `failed` can be retried once. The retry is its second attempt.

**Source** — [Attempt identity and import rules](modelledger/CONTRACTS.md#20-house-rounds) and [experiment runs and retries](modelledger/README.md#experiment-plan-and-unit-of-a-run).

## Case

In a project report, a case groups a finding with its duplicates. Two findings linked as duplicates count as one case.

In a reviewer comparison, a *test case* is the material given to a reviewer. The list of known defects is kept separate.

**Source** — [Project counts](modelledger/CONTRACTS.md#20-house-rounds) and [case and reviewer inputs](modelledger/CONTRACTS.md#7-data-forms).

## Defect class

A category for similar problems across reviews. Two findings can share a class and describe different defects. A duplicate link identifies a specific earlier finding.

**Source** — [Classification and duplicate rules](modelledger/CONTRACTS.md#20-house-rounds).

## Evaluation

A calculation that applies counting rules to recorded review results. Re-evaluating the same results with a revised reference list can change the scores without running another review.

**Source** — [Evaluation package](modelledger/CONTRACTS.md#14-evaluation-package).

## Finding

A potential problem reported by a reviewer. Each finding can be assessed separately from the reviewer's verdict on the whole change. A pending finding has not yet been assessed.

**Source** — [Finding records](modelledger/CONTRACTS.md#1-field-set-10-by-record_type) and [assessment workflow](README.md#3-assess-the-findings).

## Ledger

A sequence of linked records stored as one JSON object per line. The first record uses a fixed starting value. Each subsequent record includes the hash of its predecessor.

**Source** — [Ledger row and chain](modelledger/CONTRACTS.md#5-ledger-row-and-chain).

## Mirror

An optional copy of project ledgers and their settings. If a copy fails, the original entry remains valid and the mirror can fall behind.

**Source** — [Copy and loss checks](modelledger/CONTRACTS.md#20-house-rounds).

## Panel

A group of one to three reviewer seats assigned to a single review in ModelQuorum. At least one seat must have the voting role. To import a finished panel, ModelLedger checks the lineup file, the panel output folder, and the run log against each other.

**Source** — [Panel import](modelledger/CONTRACTS.md#20-house-rounds).

## Precision

In a fixed-case comparison, precision is the proportion of counted results that correctly identify known defects. For example, reporting the same known defect twice and nothing else gives 50% precision in `course` mode and 100% in `contract` mode. Both count the defect only once for recall.

A project report shows an *acceptance rate* instead. It divides confirmed findings by all confirmed or rejected findings, including duplicates. If there are no confirmed or rejected findings, the rate is `not observed`.

**Source** — [Counting modes](modelledger/CONTRACTS.md#9-counting-modes) and [package reports](modelledger/CONTRACTS.md#20-house-rounds).

## Recall

The share of known defects a reviewer finds in a fixed-case comparison. A project report based on imported panels cannot show recall because the total number of defects is unknown.

**Source** — [Two ways to use ModelLedger](README.md#two-ways-to-use-it) and [counting modes](modelledger/CONTRACTS.md#9-counting-modes).

## Reference store

The separate location of the known defects used to score fixed cases. ModelLedger limits the fields passed to the reviewer. ModelQuorum isolates the live reviewer. ModelLedger does not block access to the store itself, and a passing bait probe alone cannot establish isolation.

**Source** — [Reviewer input](modelledger/CONTRACTS.md#7-data-forms) and [ModelQuorum reviewer path](modelledger/README.md#reviewer-path-modelquorum).

## Reviewer seat

One reviewer's place in a panel, with its own ID, tool, and role. A voting seat contributes to the round verdict. An advisory seat can report findings without a vote.

**Source** — [Reviewers and voting roles](modelledger/CONTRACTS.md#20-house-rounds).

## Round

One numbered review pass on the same subject. In a project report, the *package* identifies the work under review and the *gate* identifies the review stage, such as plan or code. Rounds are counted separately for each package and gate. Retrying an interrupted review can produce a second attempt in the same round.

**Source** — [Round numbering](README.md#good-to-know) and [round identity and repeated imports](modelledger/CONTRACTS.md#20-house-rounds).

## Run

For an imported panel, a run is the recorded work of one reviewer seat in one attempt. If two seats start, the attempt can have two runs. A seat that never starts has no run record.

In a fixed-case comparison, a run is one review of one test case under one review instruction (an *arm*) in one repetition.

**Source** — [Run records](modelledger/CONTRACTS.md#20-house-rounds) and [unit of an experiment run](modelledger/README.md#experiment-plan-and-unit-of-a-run).

## Settlement

The process of checking and recording assessments and repairs before the next round or when closing a review package. An open finding can prevent settlement even after a successful import.

A finding remains open if it is pending or `unclear`. A rejection needs a reason. A confirmed finding needs a recorded repair or an accepted risk and any required defect class. For a confirmed duplicate, every finding in the chain must be confirmed. The original supplies the repair or accepted risk and any required class.

**Source** — [Settlement rules](modelledger/CONTRACTS.md#20-house-rounds).

## Verdict

A reviewer's decision on the work. Only voting seats determine the round verdict. Any voting seat requesting changes yields `REVISE`. If every voting seat approves, the result is `APPROVED`. Otherwise the round has no verdict (`null`). A void attempt has no verdict.

**Source** — [Review results](modelledger/CONTRACTS.md#19-result-of-modelquorum-mq_result) and [round verdicts](modelledger/CONTRACTS.md#20-house-rounds).
