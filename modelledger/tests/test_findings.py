"""Tests for modelledger.findings (course and house finding parsers)."""

import unittest

from modelledger import contracts as c
from modelledger import findings as f


class CourseFormatTests(unittest.TestCase):
    def test_two_findings(self):
        """Unit: one finding with LOCATION, one multi-line, ids in order."""
        text = (
            "ISSUE: Off by one\nSEVERITY: HIGH\nLOCATION: a.py:3\n"
            "  ISSUE: Missing check\nit also leaks\n\nSEVERITY: low\n"
        )
        found, problems = f.parse_course_findings(text, "run-1")
        self.assertEqual(problems, [])
        self.assertEqual([x["finding_id"] for x in found], ["run-1-f001", "run-1-f002"])
        self.assertEqual(found[0]["severity"], "high")
        self.assertEqual(found[0]["location"], "a.py:3")
        self.assertEqual(found[0]["text"], "Off by one")
        self.assertEqual(found[1]["text"], "Missing check it also leaks")
        self.assertIsNone(found[1]["location"])
        for x in found:
            self.assertEqual(set(x), set(c.FINDING_FORM))
            self.assertIsNone(x["defect_class"])
            self.assertEqual(x["run_id"], "run-1")

    def test_block_without_severity_and_preamble(self):
        """Unit: block without SEVERITY and text before first ISSUE go to problems."""
        text = "Intro line\nISSUE: no severity\nmore\nISSUE: fine\nSEVERITY: medium\n"
        found, problems = f.parse_course_findings(text, "r")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["finding_id"], "r-f001")
        self.assertEqual(problems, ["Intro line", "ISSUE: no severity", "more"])

    def test_empty(self):
        """Unit: empty text gives nothing."""
        self.assertEqual(f.parse_course_findings("", "r"), ([], []))

    def test_example_review_result(self):
        """Unit: EXAMPLE_REVIEW_RESULT text yields one high finding."""
        found, problems = f.parse_course_findings(c.EXAMPLE_REVIEW_RESULT["text"], "run-001")
        self.assertEqual(problems, [])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["severity"], "high")


class HouseFormatTests(unittest.TestCase):
    def test_lines(self):
        """Unit: three valid lines, one with three fields, one with unknown severity."""
        text = (
            "MUSS | a.py:10 | boundary | Off by one\n"
            "SOLL | b.py:2 | - | Naming\n"
            "HINWEIS | c.py:7 | style | Spacing\n"
            "MUSS | a.py:10 | Missing field\n"
            "KANN | a.py:1 | - | Unknown severity\n"
            "\n"
        )
        found, problems = f.parse_house_findings(text, "r")
        self.assertEqual([x["severity"] for x in found], ["high", "medium", "low"])
        self.assertEqual(found[0]["defect_class"], "boundary")
        self.assertIsNone(found[1]["defect_class"])
        self.assertEqual(found[0]["location"], "a.py:10")
        self.assertEqual(found[2]["finding_id"], "r-f003")
        self.assertEqual(problems, ["MUSS | a.py:10 | Missing field", "KANN | a.py:1 | - | Unknown severity"])
        for x in found:
            self.assertEqual(set(x), set(c.FINDING_FORM))

    def test_separator_inside_free_text(self):
        """Unit: further separators belong to the free text; three fields stay a problem."""
        found, problems = f.parse_house_findings(
            "MUSS | a.py:1 | - | Check expression x | y\nMUSS | a.py:1 | text", "r"
        )
        self.assertEqual(found[0]["text"], "Check expression x | y")
        self.assertEqual(problems, ["MUSS | a.py:1 | text"])

    def test_none_alone_means_no_findings(self):
        """Unit: the single line NONE (also with surrounding whitespace) gives no findings and no problems."""
        for text in ("NONE", "NONE\n", "  NONE  \n\n"):
            with self.subTest(text=text):
                self.assertEqual(f.parse_house_findings(text, "r"), ([], []))

    def test_none_beside_a_finding_is_a_problem(self):
        """Unit: NONE next to a valid finding line is a problem line; the finding is still read."""
        for text in ("NONE\nMUSS | a.py:1 | - | t", "MUSS | a.py:1 | - | t\nNONE"):
            with self.subTest(text=text):
                found, problems = f.parse_house_findings(text, "r")
                self.assertEqual(len(found), 1)
                self.assertEqual(problems, ["NONE"])

    def test_none_is_exact(self):
        """Unit: only the exact word NONE counts; other spellings stay problem lines."""
        for text in ("none", "None", "NONE.", "NONE | x"):
            with self.subTest(text=text):
                self.assertEqual(f.parse_house_findings(text, "r"), ([], [text]))

    def test_line_not_a_number(self):
        """Unit: a location whose line is not a number is a problem."""
        found, problems = f.parse_house_findings("MUSS | a.py:x | - | t", "r")
        self.assertEqual((found, problems), ([], ["MUSS | a.py:x | - | t"]))


def parse_house_findings_v10(text, run_id):
    """Parser 1.0 of the house format, copied unchanged from the phase 2 state (the yardstick of 1.1)."""
    if text.strip() == "NONE":
        return [], []
    found, problems = [], []
    for line in text.splitlines():
        if not line.strip():
            continue
        fields = [x.strip() for x in line.split(" | ", 3)]
        ok = len(fields) == 4 and fields[0] in {"MUSS": 1, "SOLL": 1, "HINWEIS": 1}
        if ok:
            path, _, number = fields[1].rpartition(":")
            ok = bool(path) and number.isdigit()
        if not ok:
            problems.append(line)
            continue
        found.append(
            f._finding(
                run_id,
                len(found) + 1,
                fields[3],
                f._HOUSE_SEVERITY[fields[0]],
                fields[1],
                None if fields[2] == "-" else fields[2],
            )
        )
    return found, problems


class ParserOneOneTests(unittest.TestCase):
    """Required case 8a: parser 1.1."""

    def test_a_dash_location_is_a_finding_without_location(self):
        """Unit (8a): `MUSS | - | - | text` gives one finding with location None and defect_class None."""
        found, problems = f.parse_house_findings("MUSS | - | - | no place\nSOLL | - | boundary | other", "r")
        self.assertEqual(problems, [])
        self.assertEqual(
            [(x["location"], x["defect_class"], x["severity"]) for x in found],
            [(None, None, "high"), (None, "boundary", "medium")],
        )
        self.assertEqual(f.PARSER_VERSION, "1.1")

    def test_none_rules_are_unchanged(self):
        """Unit (8a): NONE alone, NONE beside other lines and other spellings behave as under 1.0."""
        for text in ("NONE", "  NONE \n", "none", "NONE.", "MUSS | a.py:1 | - | t\nNONE"):
            with self.subTest(text=text):
                self.assertEqual(f.parse_house_findings(text, "r"), parse_house_findings_v10(text, "r"))
        found, problems = f.parse_house_findings("NONE\nMUSS | - | - | t", "r")
        self.assertEqual((len(found), problems), (1, ["NONE"]))

    def test_every_line_parser_1_0_accepted_gives_the_same_finding(self):
        """Unit (8a): every line accepted by 1.0 gives the same finding under 1.1; a line that 1.0 rejected is accepted
        only with the place -."""
        lines = [
            "MUSS | a.py:10 | boundary | Off by one",
            "SOLL | b.py:2 | - | Naming | with bar",
            "HINWEIS | c/d.py:7 | style | Spacing",
            "MUSS | a.py:x | - | t",
            "KANN | a.py:1 | - | t",
            "MUSS | a.py:1 | text",
            "MUSS | : | - | t",
            "MUSS | a.py:1 | - |",
            "plain words",
            "NONE",
        ]
        for line in lines + ["\n".join(lines)]:
            with self.subTest(line=line):
                old, new = parse_house_findings_v10(line, "r"), f.parse_house_findings(line, "r")
                self.assertEqual(new, old)
        self.assertEqual(parse_house_findings_v10("MUSS | - | - | t", "r")[0], [])
        self.assertEqual(len(f.parse_house_findings("MUSS | - | - | t", "r")[0]), 1)

    def test_operation_answer_splits_block_reasoning_and_verdict(self):
        """Unit (8a): parse_operation_findings separates the block of findings, the reasoning and VERDICT; lines of the
        reasoning are no findings."""
        text = (
            "MUSS | a.py:3 | boundary | Off by one\nHINWEIS | - | - | Wording\n\n"
            "Reasoning: MUSS | b.py:1 | - | not a finding in the reasoning.\n\nVERDICT: REVISE\n"
        )
        found, problems = f.parse_operation_findings(text, "r")
        self.assertEqual((problems, [x["text"] for x in found]), ([], ["Off by one", "Wording"]))
        self.assertEqual(f.operation_verdict(text), "REVISE")
        none = "NONE\n\nNo defect found.\nVERDICT: APPROVED"
        self.assertEqual((f.parse_operation_findings(none, "r"), f.operation_verdict(none)), (([], []), "APPROVED"))

    def test_a_missing_or_wrong_verdict_is_a_problem(self):
        """Unit (8a): a missing or wrong VERDICT closing line is a problem; an unreadable block stays a problem; no
        verdict is guessed."""
        for text in (
            "NONE\n\nreasoning only",
            "NONE\n\nVERDICT: MAYBE",
            "NONE\n\nVERDICT: APPROVED\nmore text",
            "MUSS | x\n\nVERDICT: REVISE",
            "",
        ):
            with self.subTest(text=text):
                found, problems = f.parse_operation_findings(text, "r")
                self.assertTrue(problems)
        self.assertIsNone(f.operation_verdict("NONE\n\nVERDICT: MAYBE"))
        self.assertEqual(f.parse_operation_findings("NONE\n\nreasoning only", "r")[0], [])


if __name__ == "__main__":
    unittest.main()
