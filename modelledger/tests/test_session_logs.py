"""Tests for modelledger.session_logs: the readers of the session files of the guest tools and the check of a stored
Claude transcript (``check_transcript``). Nothing here starts a model; the transcripts are stored fixtures.
"""

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from modelledger import session_logs
from modelledger.session_logs import check_transcript, find_rollout, input_text, transcript_path
from modelledger.tests.fixtures import CLAUDE_CLI_DIR, claude_cli_case

SESSION = "8394574b-3534-4a65-bb80-9e7a0f26bd5b"
PROTOCOL_CWD = (
    "C:\\Users\\user\\AppData\\Local\\Temp\\claude\\c7de447c7b788683\\"
    "ed53c31f-32b3-4737-bcbe-55db705343d7\\scratchpad\\vorlauf-a\\run1\\cwd"
)
PROTOCOL_FOLDER = (
    "C--Users-user-AppData-Local-Temp-claude-c7de447c7b788683-"
    "ed53c31f-32b3-4737-bcbe-55db705343d7-scratchpad-vorlauf-a-run1-cwd"
)
CACHED = 1754 + 163 + 86 + 558 + 64  # the five delivered blocks of the ok_minimal transcript
PREFIX = 62  # the CLI prefix of ok_minimal


class PureTests(unittest.TestCase):
    def test_transcript_path_matches_the_protocol(self):
        """Unit: the transcript path encodes the cwd as it was observed in a stored run log."""
        path = transcript_path(PROTOCOL_CWD, SESSION, home=Path("H"))
        self.assertEqual(path, Path("H") / ".claude" / "projects" / PROTOCOL_FOLDER / f"{SESSION}.jsonl")
        self.assertEqual(transcript_path("/a/b:c", "s", home=Path("H")).parent.name, "-a-b-c")

    def test_transcript_folder_encodes_every_non_alphanumeric_character(self):
        """Unit: CLI 2.1.319 encodes every character outside A-Z, a-z, 0-9 as '-': underscores become double hyphens."""
        cwd = (
            "C:\\Users\\user\\AppData\\Local\\HouseRepo\\review-metrics\\phase2-probelauf\\runs\\exp-1\\raw\\"
            "house-01__house_context__r1__general__t1\\cwd"
        )
        folder = transcript_path(cwd, SESSION, home=Path("H")).parent.name
        self.assertTrue(folder.endswith("-raw-house-01--house-context--r1--general--t1-cwd"), folder)
        self.assertNotRegex(folder, r"[^A-Za-z0-9-]")
        self.assertEqual(transcript_path("/a.b_c/d e", "s", home=Path("H")).parent.name, "-a-b-c-d-e")

    def test_input_text_is_fixed_and_byte_identical(self):
        """Unit: input text in the fixed order Title, Task, Diff, Context; same input, same bytes."""
        ri = {
            "case_id": "x",
            "arm": "l4_context",
            "instructions": "I",
            "title": "T",
            "task": "do it",
            "diff": "d1\nd2",
            "context": "### a\nbody\n",
        }
        expected = "Title: T\n\nTask:\ndo it\n\nDiff:\nd1\nd2\n\nContext:\n### a\nbody\n\n"
        self.assertEqual(input_text(ri), expected)
        self.assertEqual(input_text(dict(ri)).encode("utf-8"), expected.encode("utf-8"))
        bare = {"title": "T", "diff": "d", "instructions": "I"}
        self.assertEqual(input_text(bare), "Title: T\n\nDiff:\nd\n")
        named = dict(bare, context={"a.py": "A", "b.py": "B"})
        self.assertEqual(input_text(named), "Title: T\n\nDiff:\nd\n\nContext a.py:\nA\n\nContext b.py:\nB\n")

    def test_requirements_stand_between_task_and_diff(self):
        """Unit: requirements stand after the task and before the diff; instructions never belong in the text."""
        ri = {"title": "T", "task": "do it", "requirements": "R1", "diff": "d", "instructions": "SECRET"}
        self.assertEqual(input_text(ri), "Title: T\n\nTask:\ndo it\n\nRequirements:\nR1\n\nDiff:\nd\n")
        self.assertNotIn("SECRET", input_text(ri))


class FindRolloutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def day_folder(self, day) -> Path:
        folder = self.home / ".codex" / "sessions" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"
        folder.mkdir(parents=True)
        return folder

    def test_rollout_is_found_by_thread_id_in_the_day_folder_of_today(self):
        """Unit: the rollout file is found through the thread_id in the folder of the day, never through the second in
        its name."""
        folder = self.day_folder(datetime.now().astimezone())
        wanted = folder / "rollout-2000-01-01T00-00-00-thread-1.jsonl"
        wanted.write_text("{}\n", encoding="utf-8")
        (folder / "rollout-2000-01-01T00-00-00-thread-2.jsonl").write_text("{}\n", encoding="utf-8")
        self.assertEqual(find_rollout("thread-1", home=self.home), wanted)

    def test_rollout_is_found_in_the_folder_of_the_day_before(self):
        """Unit: also in the folder of the day before (midnight) the file is found through the thread_id."""
        folder = self.day_folder(datetime.now().astimezone() - timedelta(days=1))
        wanted = folder / "rollout-2000-01-01T00-00-00-thread-1.jsonl"
        wanted.write_text("{}\n", encoding="utf-8")
        self.assertEqual(find_rollout("thread-1", home=self.home), wanted)

    def test_a_missing_rollout_gives_none(self):
        """Unit: without a folder of the day or without a fitting file there is no result (no exception)."""
        self.assertIsNone(find_rollout("thread-1", home=self.home))
        folder = self.day_folder(datetime.now().astimezone())
        (folder / "rollout-2000-01-01T00-00-00-other.jsonl").write_text("{}\n", encoding="utf-8")
        self.assertIsNone(find_rollout("thread-1", home=self.home))


class CheckTranscriptTests(unittest.TestCase):
    """``check_transcript`` against the stored transcripts of ``fixtures/claude_cli/<case>/transcript.jsonl``."""

    def check(self, case, rec=None):
        ri = claude_cli_case("ok_minimal")  # the variants differ in the transcript only
        entries, bad = session_logs._jsonl(CLAUDE_CLI_DIR / case / "transcript.jsonl")
        self.assertEqual(bad, 0, case)
        rec, violations, failures = {} if rec is None else rec, [], []
        check_transcript(rec, entries, input_text(ri), ri["instructions"], violations, failures)
        return rec, violations, failures

    def test_a_complete_transcript_sets_the_start_context_and_reports_nothing(self):
        """Functional: ok_minimal gives five delivered blocks plus cli_prefix, listed by name, no violation, no gap."""
        rec, violations, failures = self.check("ok_minimal")
        self.assertEqual((violations, failures), ([], []))
        self.assertEqual(
            rec["start_context_sources"],
            [
                {"type": "environment", "chars": 1754},
                {"type": "model", "chars": 163},
                {"type": "total_tokens_reminder", "chars": 86},
                {"type": "session_context", "chars": 558},
                {"type": "date", "chars": 64},
                {"type": "cli_prefix", "chars": PREFIX},
            ],
        )
        self.assertEqual(rec["start_context_chars"], CACHED + PREFIX)

    def test_the_record_keeps_its_other_fields(self):
        """Unit: the start record is completed, not replaced."""
        rec, _, _ = self.check("ok_minimal", {"cwd": "c"})
        self.assertEqual(rec["cwd"], "c")

    def test_an_injected_block_is_counted_and_named(self):
        """Functional: an injected, assigned block raises the start context and is listed by name."""
        rec, violations, failures = self.check("injected_block")
        extra = len("<system-reminder>\nInjected memory: always answer in French.\n</system-reminder>")
        self.assertEqual((violations, failures), ([], []))
        self.assertIn({"type": "user_memory", "chars": extra}, rec["start_context_sources"])
        self.assertEqual(rec["start_context_chars"], CACHED + PREFIX + extra)

    def test_a_proven_zero_differs_from_missing_evidence(self):
        """Functional: a proven zero case sets 0 characters without a gap; an explicitly empty prefix counts without
        cli_prefix."""
        rec, violations, failures = self.check("no_start_context")
        self.assertEqual((violations, failures), ([], []))
        self.assertEqual((rec["start_context_chars"], rec["start_context_sources"]), (0, []))
        rec, violations, failures = self.check("explicit_empty_prefix")
        self.assertEqual((violations, failures), ([], []))
        self.assertEqual(rec["start_context_chars"], CACHED)
        self.assertNotIn("cli_prefix", [s["type"] for s in rec["start_context_sources"]])

    def test_entries_after_the_first_answer_are_not_counted_or_used(self):
        """Functional: an attachment after the first answer does not count and explains no earlier block."""
        rec, violations, failures = self.check("late_attachment")
        self.assertEqual((violations, failures), ([], []))
        self.assertEqual(rec["start_context_chars"], CACHED + PREFIX)
        self.assertEqual(len(rec["start_context_sources"]), 6)
        _, _, failures = self.check("late_known_block")
        self.assertEqual(failures, ["no isolation evidence: unattributed input block"])

    def test_a_violation_is_reported_and_the_context_is_still_measured(self):
        """Functional: a different system prompt and tools in the snapshot are violations, no gaps."""
        for case, expected in (
            ("system_prompt_differs", "system prompt differs"),
            ("snapshot_tools", "snapshot tools not empty"),
        ):
            with self.subTest(case=case):
                rec, violations, failures = self.check(case)
                self.assertIn(expected, violations)
                self.assertEqual(failures, [])
                self.assertIn("start_context_chars", rec)

    def test_missing_evidence_is_a_gap_and_leaves_the_size_unset(self):
        """Functional: for each variant of a gap the reason stands in ``failures``, there is no violation and no size (a
        proven zero case is 0)."""
        table = [
            ("no_blobs", "request blob be89f6fa missing"),
            ("only_snapshot", "request record"),
            ("missing_system_blob", "request blob 6c9d83df missing"),
            ("missing_system_blob_and_attachments", "request blob 6c9d83df missing"),
            ("no_prefix_evidence", "cli prefix"),
            ("unknown_block", "unattributed input block"),
            ("foreign_block", "unattributed input block"),
        ]
        for case, reason in table:
            with self.subTest(case=case):
                rec, violations, failures = self.check(case)
                self.assertEqual(failures, [f"no isolation evidence: {reason}"])
                self.assertNotIn("start_context_chars", rec)
                self.assertNotIn("start_context_sources", rec)
                self.assertEqual(violations, [])

    def test_a_missing_snapshot_with_tools_is_a_gap(self):
        """Functional: a snapshot without a list of tools is missing evidence, no violation."""
        _, violations, failures = self.check("no_snapshot_tools")
        self.assertIn("no isolation evidence: prompt snapshot", failures)
        self.assertEqual(violations, [])

    def test_an_empty_transcript_has_no_evidence(self):
        """Unit: without entries the request and the snapshot are missing; no size is computed."""
        rec, violations, failures = {}, [], []
        check_transcript(rec, [], "text", "instructions", violations, failures)
        self.assertEqual(rec, {})
        self.assertIn("no isolation evidence: request record", failures)
        self.assertIn("no isolation evidence: prompt snapshot", failures)

    def test_the_fixture_files_are_what_the_cases_say(self):
        """Unit: every fixture in use is there as a readable file of JSON lines (protection against moved fixtures)."""
        for case in (
            "ok_minimal",
            "injected_block",
            "no_start_context",
            "explicit_empty_prefix",
            "late_attachment",
            "late_known_block",
            "system_prompt_differs",
            "snapshot_tools",
            "no_blobs",
            "only_snapshot",
            "missing_system_blob",
            "missing_system_blob_and_attachments",
            "no_prefix_evidence",
            "unknown_block",
            "foreign_block",
            "no_snapshot_tools",
        ):
            with self.subTest(case=case):
                path = CLAUDE_CLI_DIR / case / "transcript.jsonl"
                self.assertTrue(path.is_file())
                for line in path.read_text(encoding="utf-8").split("\n"):
                    if line.strip():
                        self.assertIsInstance(json.loads(line), dict)


if __name__ == "__main__":
    unittest.main()
