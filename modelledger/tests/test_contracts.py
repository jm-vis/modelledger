"""Tests for modelledger.contracts (field set 1.0, RFC 0029 measurement contract 13.5)."""

import copy
import unittest

from modelledger import contracts as c
from modelledger.tests.fixtures import example

# Field lists copied literally from measurement contract 13.5 (independent of contracts.FIELDS).
EXPECTED_FIELDS = {
    "experiment": "experiment_id comparison_kind metric hypothesis primary_metric metric_basis "
    "effect_threshold constraints variants planned_runs budget owner approval_status",
    "case": "case_id case_version case_class project repo base_revision candidate_revision "
    "source_manifest diff_hash task visible_requirements language size risk_group area "
    "split defect_family",
    "reference": "reference_version case_id defect_id cause location impact severity critical "
    "confirmed_by evidence required_sources case_status",
    "run": "run_id experiment_id metric case_id case_version area reference_version variant "
    "repetition pair_id reviewer_provider reviewer_model reviewer_effort recipe_version "
    "knowledge_release index_generation session_ref started_at first_output_at "
    "finished_at run_status abort_reason",
    "context": "context_id run_id query available_scope candidates selected delivered "
    "source_versions search_channel rank selection_reason context_tokens "
    "context_chars token_count_method gaps index_build_ms retrieval_ms",
    "finding": "finding_id run_id raw_ref cause location impact severity defect_class "
    "duplicate_of defect_id assessment assessed_by assessment_reason assessed_at "
    "found_after_run control_test_level",
    "effort": "call_id parent_call_id run_id session_ref role provider started_at first_output_at "
    "finished_at input_tokens output_tokens cache_write_tokens cache_read_tokens "
    "reasoning_tokens error retry price_version currency cost coverage",
    "repair": "repair_id source_run_id patch_ref test_ref test_evidence regressions acceptance "
    "human_minutes defect_class observation_days recurrence_evidence",
}


class FieldSetTests(unittest.TestCase):
    def test_fields_match_contract_13_5_exactly(self):
        """Static (consistency check): FIELDS holds exactly the fields of 13.5."""
        self.assertEqual(set(c.FIELDS), set(EXPECTED_FIELDS))
        for record_type, text in EXPECTED_FIELDS.items():
            self.assertEqual(set(c.FIELDS[record_type]), set(text.split()), record_type)
            self.assertEqual(len(c.FIELDS[record_type]), len(text.split()), record_type)

    def test_additions_are_named(self):
        """Static (consistency check): run.metric, run.area, effort.session_ref/first_output_at."""
        self.assertIn("metric", c.FIELDS["run"])
        self.assertIn("area", c.FIELDS["run"])
        self.assertIn("session_ref", c.FIELDS["effort"])
        self.assertIn("first_output_at", c.FIELDS["effort"])

    def test_record_types_and_common_fields(self):
        """Static (consistency check): eight record types, six common fields."""
        self.assertEqual(set(c.RECORD_TYPES), set(EXPECTED_FIELDS))
        self.assertEqual(
            c.COMMON_FIELDS,
            ("schema_version", "record_type", "written_at", "prev_hash", "line_hash", "status"),
        )
        self.assertEqual(c.SCHEMA_VERSION, "1.0")

    def test_value_ranges(self):
        """Static (consistency check): value ranges are the fixed sets of 13.1, 13.4, 13.5."""
        self.assertEqual(set(c.METRIC), {"review_quality", "review_time", "cost", "latency"})
        self.assertEqual(set(c.CASE_CLASS), {"demo", "development", "assessment"})
        self.assertEqual(set(c.RUN_STATUS), {"completed", "failed", "aborted", "invalid"})
        self.assertEqual(set(c.ASSESSMENT), {"confirmed", "rejected", "unclear"})
        self.assertEqual(set(c.CONTROL_TEST_LEVEL), {"unit", "functional", "integration", "e2e"})
        self.assertEqual(set(c.SEARCH_CHANNEL), {"mandatory", "exact", "graph", "semantic"})
        self.assertEqual(set(c.COMPARISON_KIND), {"course", "house_abc", "operation", "house_round"})
        self.assertEqual(set(c.COUNTING_MODE), {"course", "contract"})
        self.assertEqual(
            set(c.STATUS_VALUES),
            {"measured", "derived", "estimated", "partial", "not_observed", "not_supported", "not_connected"},
        )
        self.assertEqual(set(c.SEVERITY), {"high", "medium", "low"})


class ExamplesTests(unittest.TestCase):
    def test_every_example_is_valid(self):
        """Functional: each EXAMPLES entry passes validate_record."""
        for record_type in c.RECORD_TYPES:
            with self.subTest(record_type=record_type):
                self.assertEqual(c.validate_record(c.EXAMPLES[record_type]), [])

    def test_examples_cover_all_record_types(self):
        """Static (consistency check): one EXAMPLES entry per record type."""
        self.assertEqual(set(c.EXAMPLES), set(c.RECORD_TYPES))
        for record_type, record in c.EXAMPLES.items():
            self.assertEqual(record["record_type"], record_type)

    def test_form_examples_use_declared_keys(self):
        """Static (consistency check): data-form examples carry exactly their form keys."""
        pairs = [
            (c.EXAMPLE_CASE, c.CASE_FORM),
            (c.EXAMPLE_REFERENCE, c.REFERENCE_FORM),
            (c.EXAMPLE_FINDING, c.FINDING_FORM),
            (c.EXAMPLE_ASSIGNMENT, c.ASSIGNMENT_FORM),
            (c.EXAMPLE_REVIEW_RESULT, c.REVIEW_RESULT_FORM),
            (c.EXAMPLE_PLANNED_RUN, c.PLANNED_RUN_FORM),
        ]
        for data, form in pairs:
            self.assertEqual(set(data), set(form))
        for defect in c.EXAMPLE_REFERENCE["defects"]:
            self.assertEqual(set(defect), set(c.DEFECT_FORM))

    def test_forms_declared(self):
        """Static (consistency check): counting and report forms are declared."""
        self.assertEqual(set(c.COUNTS_COURSE), {"hits", "findings_total", "expected"})
        self.assertEqual(set(c.COUNTS_CONTRACT), {"tp", "fp", "fn", "duplicates", "unclear"})
        self.assertEqual(c.METRICS_EXTRA, ("precision", "recall", "f1"))
        self.assertEqual(set(c.REPORT_INPUT_FORM), {"experiment", "arms", "coverage"})


class ValidateRejectTests(unittest.TestCase):
    def assertErrors(self, record, expected, comparison_kind=None):
        """The full error list must equal the expected texts (no other error may hide)."""
        self.assertEqual(c.validate_record(record, comparison_kind), expected)

    def test_rejects_unknown_field(self):
        """Functional: an unknown key is an error naming the field."""
        record = example("run")
        record["surprise"] = "x"
        self.assertErrors(record, ["surprise: unknown field for run"])

    def test_rejects_unknown_value(self):
        """Functional: a value outside its range is an error naming the field."""
        record = example("run")
        record["run_status"] = "weird"
        self.assertErrors(record, ["run_status: unknown value 'weird'"])

    def test_rejects_unknown_value_each_enum_field(self):
        """Functional: every enumerated field rejects an unknown value."""
        cases = [
            ("experiment", "metric"),
            ("experiment", "comparison_kind"),
            ("case", "case_class"),
            ("run", "metric"),
            ("run", "run_status"),
            ("context", "search_channel"),
            ("finding", "assessment"),
            ("finding", "control_test_level"),
            ("finding", "severity"),
            ("reference", "severity"),
        ]
        for record_type, field in cases:
            with self.subTest(record_type=record_type, field=field):
                record = example(record_type)
                record[field] = "nope"
                self.assertErrors(record, [f"{field}: unknown value 'nope'"])

    def test_rejects_missing_required_field(self):
        """Functional: a missing field is an error naming the field."""
        record = example("run")
        del record["repetition"]
        del record["status"]["repetition"]
        self.assertErrors(record, ["repetition: required field missing"])

    def test_rejects_missing_common_field(self):
        """Functional: a missing common field is an error."""
        record = example("run")
        del record["written_at"]
        self.assertErrors(record, ["written_at: required field missing"])

    def test_rejects_null_without_not_observed(self):
        """Functional: null is an error unless status says not_observed."""
        record = example("run")
        record["abort_reason"] = None
        record["status"].pop("abort_reason", None)
        self.assertErrors(record, ["abort_reason: null only allowed with status not_observed"])

    def test_rejects_number_without_status(self):
        """Functional: a numeric value without status entry is an error."""
        record = example("run")
        record["status"].pop("repetition")
        self.assertErrors(record, ["repetition: number needs an entry in status"])
        record = example("reference")
        record["evidence"] = 3
        self.assertErrors(record, ["evidence: number needs an entry in status"])

    def test_rejects_not_observed_with_a_value(self):
        """Functional: status not_observed requires null (0 and positive numbers are rejected)."""
        for value in (0, 5):
            with self.subTest(value=value):
                record = example("effort")
                record["input_tokens"] = value
                record["status"]["input_tokens"] = "not_observed"
                self.assertErrors(record, ["input_tokens: status not_observed requires null"])
        record = example("run")
        record["session_ref"] = "s-1"
        record["status"]["session_ref"] = "not_observed"
        self.assertErrors(record, ["session_ref: status not_observed requires null"])

    def test_rejects_bad_measured_numbers(self):
        """Functional: fixed measurement fields accept only null or a finite number (no bool)."""
        message = "input_tokens: must be null or a finite number"
        for bad in (True, "", {"value": 12}, float("nan"), float("inf"), float("-inf")):
            with self.subTest(bad=repr(bad)):
                record = example("effort")
                record["input_tokens"] = bad
                record["status"]["input_tokens"] = "measured"
                self.assertErrors(record, [message])
        for record_type, fields in c.NUMERIC_FIELDS.items():
            for field in fields:
                with self.subTest(record_type=record_type, field=field):
                    record = example(record_type)
                    record[field] = "12"
                    record["status"][field] = "measured"
                    self.assertErrors(record, [f"{field}: must be null or a finite number"])

    def test_accepts_zero_measured(self):
        """Functional: 0 with status measured is a valid measurement."""
        record = example("effort")
        record["input_tokens"] = 0
        record["status"]["input_tokens"] = "measured"
        self.assertErrors(record, [])

    def test_accepts_huge_int_measured(self):
        """Functional: a huge int (10**400) in a measurement field is accepted, no exception."""
        record = example("effort")
        record["input_tokens"] = 10**400
        record["status"]["input_tokens"] = "measured"
        self.assertErrors(record, [])

    def test_numeric_fields_are_record_fields(self):
        """Static (consistency check): NUMERIC_FIELDS names only fields of the record type."""
        self.assertEqual(
            set(c.NUMERIC_FIELDS),
            {"experiment", "case", "run", "context", "effort", "repair"},
        )
        for record_type, fields in c.NUMERIC_FIELDS.items():
            self.assertTrue(set(fields) <= set(c.FIELDS[record_type]), record_type)

    def test_bool_is_not_a_number(self):
        """Functional: booleans need no status entry."""
        record = example("reference")
        self.assertIsInstance(record["critical"], bool)
        self.assertNotIn("critical", record["status"])
        self.assertEqual(c.validate_record(record), [])

    def test_rejects_bad_status_object(self):
        """Functional: status must be a dict with known fields and known values."""
        record = example("run")
        record["status"] = "measured"
        self.assertIn("status: must be a dict", c.validate_record(record))
        record = example("run")
        record["status"]["repetition"] = "guessed"
        self.assertErrors(record, ["status.repetition: unknown status value 'guessed'"])
        record = example("run")
        record["status"]["no_such_field"] = "measured"
        self.assertErrors(record, ["status.no_such_field: not a field of this record"])

    def test_rejects_bad_schema_version_and_type(self):
        """Functional: wrong schema_version, unknown or non-string record_type, non-dict."""
        record = example("run")
        record["schema_version"] = "0.9"
        self.assertErrors(record, ["schema_version: expected '1.0', '1.1' or '1.2' (1.1 and 1.2: house rounds only)"])
        for bad in ("banana", [], {}):
            with self.subTest(record_type=repr(bad)):
                record = example("run")
                record["record_type"] = bad
                self.assertErrors(record, [f"record_type: unknown value {bad!r}"])
        self.assertErrors([1, 2], ["record: must be a dict"])

    def test_rejects_bad_hashes(self):
        """Functional: prev_hash and line_hash must be 64 lowercase hex characters."""
        for field, bad in (
            ("prev_hash", "abc"),
            ("line_hash", "G" * 64),
            ("line_hash", "A" * 64),
            ("prev_hash", "0" * 64 + "\n"),
        ):
            with self.subTest(field=field, bad=bad):
                record = example("run")
                record[field] = bad
                self.assertErrors(record, [f"{field}: must be 64 lowercase hex characters"])

    def test_case_needs_one_of_revision_or_manifest(self):
        """Functional: a case needs candidate_revision or source_manifest, one suffices."""
        alt = "candidate_revision/source_manifest: one of them must be present and set"
        record = example("case")
        record["candidate_revision"] = None
        record["source_manifest"] = None
        record["status"]["candidate_revision"] = "not_observed"
        record["status"]["source_manifest"] = "not_observed"
        self.assertErrors(record, [alt])
        record = example("case")
        record.pop("source_manifest", None)
        record["candidate_revision"] = "abc123"
        self.assertErrors(record, [])
        record = example("case")
        record.pop("candidate_revision", None)
        record["source_manifest"] = "manifest.json"
        self.assertErrors(record, [])
        record = example("case")
        record.pop("candidate_revision", None)
        record.pop("source_manifest", None)
        self.assertErrors(record, [alt])

    def test_rejects_missing_case_class_without_operation(self):
        """Functional: missing case_class is an error without comparison_kind operation."""
        record = example("case")
        del record["case_class"]
        for kind in (None, "course", "house_abc"):
            with self.subTest(kind=kind):
                self.assertErrors(record, ["case_class: required field missing"], kind)

    def test_rejects_missing_search_channel_without_provided(self):
        """Functional: missing search_channel needs selection_reason starting with provided:."""
        expected = ["search_channel: required field missing"]
        record = example("context")
        del record["search_channel"]
        record["selection_reason"] = "ranked"
        self.assertErrors(record, expected)
        record["selection_reason"] = None
        record["status"]["selection_reason"] = "not_observed"
        self.assertErrors(record, expected)


class ValidateAcceptTests(unittest.TestCase):
    def test_accepts_not_observed_null(self):
        """Functional: null with status not_observed is accepted."""
        record = example("run")
        record["first_output_at"] = None
        record["status"]["first_output_at"] = "not_observed"
        self.assertEqual(c.validate_record(record), [])

    def test_accepts_not_observed_null_number(self):
        """Functional: a measurement field null with not_observed is accepted."""
        record = example("effort")
        record["input_tokens"] = None
        record["status"]["input_tokens"] = "not_observed"
        self.assertEqual(c.validate_record(record), [])

    def test_accepts_missing_case_class_for_operation(self):
        """Functional: missing case_class is accepted when comparison_kind is operation."""
        record = example("case")
        del record["case_class"]
        self.assertEqual(c.validate_record(record, comparison_kind="operation"), [])

    def test_accepts_missing_search_channel_with_provided(self):
        """Functional: missing search_channel is accepted for provided:course_handpicked."""
        record = example("context")
        del record["search_channel"]
        record["selection_reason"] = "provided:course_handpicked"
        self.assertEqual(c.validate_record(record), [])


class HashTests(unittest.TestCase):
    def test_genesis_hash(self):
        """Unit: genesis hash is 64 zeros."""
        self.assertEqual(c.GENESIS_HASH, "0" * 64)

    def test_hash_is_deterministic(self):
        """Unit: same record gives same lowercase 64-hex hash; line_hash is ignored."""
        record = example("run")
        first = c.compute_line_hash(record)
        self.assertEqual(first, c.compute_line_hash(copy.deepcopy(record)))
        self.assertRegex(first, r"^[0-9a-f]{64}$")
        record["line_hash"] = "f" * 64
        self.assertEqual(first, c.compute_line_hash(record))

    def test_hash_changes_with_every_field(self):
        """Unit: changing any single field changes the hash."""
        for record_type in c.RECORD_TYPES:
            base = example(record_type)
            base_hash = c.compute_line_hash(base)
            for key in base:
                if key == "line_hash":
                    continue
                with self.subTest(record_type=record_type, key=key):
                    changed = copy.deepcopy(base)
                    changed[key] = {"changed": True}
                    self.assertNotEqual(base_hash, c.compute_line_hash(changed))

    def test_canonical_line_form(self):
        """Unit: canonical line is sorted, compact, UTF-8 without ASCII escaping, no line_hash."""
        record = {"b": 1, "a": "ä", "line_hash": "x", "prev_hash": c.GENESIS_HASH}
        line = c.canonical_line(record)
        self.assertIsInstance(line, bytes)
        self.assertEqual(line.decode("utf-8"), '{"a":"ä","b":1,"prev_hash":"' + "0" * 64 + '"}')


class ReviewerInputTests(unittest.TestCase):
    def test_accepts_allowed_keys(self):
        """Functional: a reviewer input with allowed keys passes."""
        data = {"case_id": "x", "arm": "l4_diff_only", "title": "t", "diff": "d", "instructions": "i"}
        self.assertEqual(c.check_reviewer_input(data), [])

    def test_rejects_every_forbidden_key(self):
        """Functional: each reference-solution key is rejected."""
        self.assertEqual(
            set(c.FORBIDDEN_IN_REVIEWER_INPUT),
            {
                "defect_id",
                "cause",
                "location",
                "impact",
                "severity",
                "critical",
                "reference_version",
                "defects",
                "case_status",
            },
        )
        for key in c.FORBIDDEN_IN_REVIEWER_INPUT:
            with self.subTest(key=key):
                data = {"case_id": "x", "arm": "l4_diff_only", "title": "t", "diff": "d", key: 1}
                self.assertEqual(
                    c.check_reviewer_input(data),
                    [f"{key}: reference-solution field must never reach the reviewer"],
                )

    def test_rejects_unknown_key(self):
        """Functional: a key outside REVIEWER_INPUT_FIELDS is rejected."""
        self.assertEqual(
            c.check_reviewer_input({"case_id": "x", "weird": 1}),
            ["weird: not allowed in a reviewer input"],
        )

    def test_allowed_and_forbidden_are_disjoint(self):
        """Static (consistency check): no key is both allowed and forbidden."""
        self.assertFalse(set(c.REVIEWER_INPUT_FIELDS) & set(c.FORBIDDEN_IN_REVIEWER_INPUT))


class FormTests(unittest.TestCase):
    def test_case_meta_form(self):
        """Static (consistency check): CASE_FORM carries meta; CASE_META_FORM names the 13.5 case fields."""
        self.assertIn("meta", c.CASE_FORM)
        self.assertEqual(
            set(c.CASE_META_FORM),
            {
                "case_class",
                "project",
                "repo",
                "base_revision",
                "candidate_revision",
                "source_manifest",
                "diff_hash",
                "visible_requirements",
                "language",
                "size",
                "risk_group",
                "split",
                "defect_family",
            },
        )
        self.assertEqual(len(c.CASE_META_FORM), 13)
        self.assertTrue(set(c.CASE_META_FORM) <= set(c.FIELDS["case"]))

    def test_defect_form_has_evidence_and_confirmed_by(self):
        """Static (consistency check): DEFECT_FORM names evidence and confirmed_by."""
        self.assertIn("evidence", c.DEFECT_FORM)
        self.assertIn("confirmed_by", c.DEFECT_FORM)
        self.assertEqual(len(c.DEFECT_FORM), 8)

    def test_example_case_meta_is_complete(self):
        """Static (consistency check): EXAMPLE_CASE meta has exactly the CASE_META_FORM keys."""
        self.assertEqual(set(c.EXAMPLE_CASE["meta"]), set(c.CASE_META_FORM))

    def test_case_record_example_has_a_source_manifest(self):
        """Functional: EXAMPLES case carries a source_manifest and stays valid."""
        self.assertIsInstance(c.EXAMPLES["case"]["source_manifest"], dict)
        self.assertEqual(c.validate_record(c.EXAMPLES["case"]), [])


class ArmsTests(unittest.TestCase):
    def test_twelve_arms(self):
        """Static (consistency check): ARMS has the seven arms of 13.2, the two house arms, the two requirements arms of
        addendum 1.4 and house_operation (P3c)."""
        self.assertEqual(
            set(c.ARMS),
            {
                "l4_diff_only",
                "l4_context",
                "l5_no_context",
                "l5_full",
                "l5_selective_15",
                "l6_general",
                "l6_ensemble",
                "house_diff_only",
                "house_context",
                "house_requirements",
                "house_standard",
                "house_standard_v2",
                "house_operation",
            },
        )
        self.assertEqual(len(c.ARMS), 13)
        self.assertEqual(
            c.ARMS["house_operation"],
            {
                "includes_task": False,
                "includes_context": False,
                "includes_requirements": False,
                "context_source": "workdir",
                "model_calls": 1,
                "roles": (),
                "findings_format": "house",
                "comparison_kinds": ["operation"],
            },
        )

    def test_findings_format_per_arm(self):
        """Static (consistency check): course arms read the course format, house arms the house format."""
        for name, arm in c.ARMS.items():
            self.assertEqual(arm["findings_format"], "house" if name.startswith("house_") else "course", name)
            self.assertIn(arm["findings_format"], ("course", "house"))

    def test_house_arms(self):
        """Static (consistency check): house_diff_only mirrors l4_diff_only, house_context mirrors l4_context."""
        self.assertEqual(
            c.ARMS["house_diff_only"],
            {
                "includes_task": False,
                "includes_context": False,
                "includes_requirements": False,
                "context_source": None,
                "model_calls": 1,
                "roles": (),
                "findings_format": "house",
                "comparison_kinds": ["course"],
            },
        )
        self.assertEqual(
            c.ARMS["house_context"],
            {
                "includes_task": True,
                "includes_context": True,
                "includes_requirements": False,
                "context_source": "house_touched_files",
                "model_calls": 1,
                "roles": (),
                "findings_format": "house",
                "comparison_kinds": ["course"],
            },
        )

    def test_arm_properties(self):
        """Static (consistency check): task, context source, calls, roles per course arm (13.2)."""
        expected = {
            "l4_diff_only": (False, False, None),
            "l4_context": (True, True, "course_handpicked"),
            "l5_no_context": (False, False, None),
            "l5_full": (True, True, "full"),
            "l5_selective_15": (True, True, "selective_15"),
            "l6_general": (True, True, "selective_15"),
            "l6_ensemble": (True, True, "selective_15"),
        }
        for name, (task, context, source) in expected.items():
            arm = c.ARMS[name]
            self.assertEqual(arm["includes_task"], task, name)
            self.assertEqual(arm["includes_context"], context, name)
            self.assertEqual(arm["context_source"], source, name)
            if name == "l6_ensemble":
                self.assertEqual(arm["model_calls"], 2)
                self.assertEqual(arm["roles"], ("security", "pattern"))
            else:
                self.assertEqual(arm["model_calls"], 1, name)
                self.assertEqual(arm["roles"], (), name)

    def test_arm_keys(self):
        """Static (consistency check): every arm carries exactly the eight keys (P3a: comparison_kinds; addendum 1.4:
        includes_requirements)."""
        for name, arm in c.ARMS.items():
            self.assertEqual(
                set(arm),
                {
                    "includes_task",
                    "includes_context",
                    "includes_requirements",
                    "context_source",
                    "model_calls",
                    "roles",
                    "findings_format",
                    "comparison_kinds",
                },
                name,
            )
            self.assertTrue(set(arm["comparison_kinds"]) <= set(c.COMPARISON_KIND), name)


if __name__ == "__main__":
    unittest.main()
