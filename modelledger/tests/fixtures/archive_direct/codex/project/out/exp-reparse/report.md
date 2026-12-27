# Report exp-reparse

Comparison kind: course · Metric: review_quality

Limit of the statement: 1 repetition over 3 cases (cases of class demo, not comparable with the course rows); spread from 1 block per arm.

Probes: isolation probe passed, bait probe passed (isolation hash af33ad52)

Completeness: NO, 1 gap

Session coverage: 0 of 3 calls found (gap: missing 3, ambiguous 0, skipped 0, unlinked 0)

Gaps (case, arm and repetition without a completed run):

| Case | Arm | Repetition | run_status | Reason |
|---|---|---|---|---|
| demo-02 | house_diff_only | 1 | invalid | unparsable answer: 1 problem line(s) |

## Arm house_diff_only plus measured start context (110081 characters)

Reviewer: codex-cli / gpt-6-astra / high

Start context: measured for 3 calls

| counting_mode | Hits | Assessed units or false alarms | Expected defects or missed | Duplicates | Unclear | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|---|
| course | 0 | 0 | 3 | – | – | n/a | 0.00 % | 0.00 % |
| contract | 0 | 0 | 3 | 0 | 0 | n/a | 0.00 % | 0.00 % |

Further units (further defects per finding): 0

Spread: one repetition, no spread

| Case | Rep. | run_status | course hits/assessed units/expected | contract tp/fp/fn/dup/unclear |
|---|---|---|---|---|
| demo-01 | 1 | completed | 0/0/0 | 0/0/0/0/0 |
| demo-02 | 1 | invalid | 0/0/1 | 0/0/1/0/0 |
| demo-03 | 1 | completed | 0/0/2 | 0/0/2/0/0 |

Operative (all planned runs): planned 3, completed 2, non-completed 1 (failed 0, aborted 0, invalid 1), expected defects 3, hits 0, missed 3, recall 0.00 %, clean completed runs 1; non-completed runs: demo-02__house_diff_only__r1; partial results: none

Non-completed first attempts: 1, retries: 0 (of these completed: 0)

## Coverage by field

| Field | Observed | Total | Share |
|---|---|---|---|
| abort_reason | 1 | 3 | 33.33 % |
| approval_status | 0 | 1 | 0.00 % |
| area | 6 | 6 | 100.00 % |
| base_revision | 3 | 3 | 100.00 % |
| budget | 0 | 1 | 0.00 % |
| cache_read_tokens | 3 | 3 | 100.00 % |
| cache_write_tokens | 3 | 3 | 100.00 % |
| call_id | 3 | 3 | 100.00 % |
| candidate_revision | 3 | 3 | 100.00 % |
| case_class | 3 | 3 | 100.00 % |
| case_id | 9 | 9 | 100.00 % |
| case_status | 3 | 3 | 100.00 % |
| case_version | 6 | 6 | 100.00 % |
| cause | 0 | 3 | 0.00 % |
| comparison_kind | 1 | 1 | 100.00 % |
| confirmed_by | 0 | 3 | 0.00 % |
| constraints | 1 | 1 | 100.00 % |
| cost | 0 | 3 | 0.00 % |
| coverage | 0 | 3 | 0.00 % |
| critical | 0 | 3 | 0.00 % |
| currency | 0 | 3 | 0.00 % |
| defect_family | 0 | 3 | 0.00 % |
| defect_id | 0 | 3 | 0.00 % |
| diff_hash | 3 | 3 | 100.00 % |
| effect_threshold | 0 | 1 | 0.00 % |
| error | 1 | 3 | 33.33 % |
| evidence | 3 | 3 | 100.00 % |
| experiment_id | 4 | 4 | 100.00 % |
| finished_at | 6 | 6 | 100.00 % |
| first_output_at | 6 | 6 | 100.00 % |
| hypothesis | 0 | 1 | 0.00 % |
| impact | 0 | 3 | 0.00 % |
| index_generation | 0 | 3 | 0.00 % |
| input_tokens | 3 | 3 | 100.00 % |
| knowledge_release | 0 | 3 | 0.00 % |
| language | 3 | 3 | 100.00 % |
| location | 0 | 3 | 0.00 % |
| metric | 4 | 4 | 100.00 % |
| metric_basis | 1 | 1 | 100.00 % |
| output_tokens | 3 | 3 | 100.00 % |
| owner | 0 | 1 | 0.00 % |
| pair_id | 3 | 3 | 100.00 % |
| parent_call_id | 0 | 3 | 0.00 % |
| planned_runs | 1 | 1 | 100.00 % |
| price_version | 3 | 3 | 100.00 % |
| primary_metric | 1 | 1 | 100.00 % |
| project | 3 | 3 | 100.00 % |
| provider | 3 | 3 | 100.00 % |
| reasoning_tokens | 3 | 3 | 100.00 % |
| recipe_version | 3 | 3 | 100.00 % |
| reference_version | 6 | 6 | 100.00 % |
| repetition | 3 | 3 | 100.00 % |
| repo | 3 | 3 | 100.00 % |
| required_sources | 0 | 3 | 0.00 % |
| retry | 0 | 3 | 0.00 % |
| reviewer_effort | 3 | 3 | 100.00 % |
| reviewer_model | 3 | 3 | 100.00 % |
| reviewer_provider | 3 | 3 | 100.00 % |
| risk_group | 3 | 3 | 100.00 % |
| role | 3 | 3 | 100.00 % |
| run_id | 6 | 6 | 100.00 % |
| run_status | 3 | 3 | 100.00 % |
| session_ref | 6 | 6 | 100.00 % |
| severity | 0 | 3 | 0.00 % |
| size | 3 | 3 | 100.00 % |
| source_manifest | 3 | 3 | 100.00 % |
| split | 3 | 3 | 100.00 % |
| started_at | 6 | 6 | 100.00 % |
| task | 2 | 3 | 66.67 % |
| variant | 3 | 3 | 100.00 % |
| variants | 1 | 1 | 100.00 % |
| visible_requirements | 2 | 3 | 66.67 % |
