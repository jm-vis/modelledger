"""Tests for the reader of session files (P3f F2a, T-7): ``session_logs._jsonl``.

One reader for the session files of both guest tools. A line ends at the line feed only (a carriage return directly
before it belongs to the line end); U+0085, U+2028, U+2029 and the other characters at which ``str.splitlines`` cuts are
ordinary characters of a line. Nothing here starts a model.
"""

import json
import tempfile
import unittest
from pathlib import Path

from modelledger.session_logs import _jsonl
from modelledger.tests.fixtures import LINE_BREAK_TEXT

# every character at which str.splitlines ends a line besides \n, \r and \r\n
SPLITTERS = (chr(0x0B), chr(0x0C), chr(0x1C), chr(0x1D), chr(0x1E), chr(0x85), chr(0x2028), chr(0x2029))
JSON_SAFE = tuple(c for c in SPLITTERS if ord(c) > 0x1F)  # a control character is no valid character of a JSON string


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


class JsonlUnitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def write(self, data: bytes) -> Path:
        path = self.dir / "in.jsonl"
        path.write_bytes(data)
        return path

    def test_a_json_character_that_splitlines_cuts_at_stays_in_its_line(self):
        """Unit: U+0085, U+2028 and U+2029 in a JSON text stay part of the line: the record is read unchanged, no
        unreadable line."""
        for char in JSON_SAFE:
            with self.subTest(char=hex(ord(char))):
                entry = {"a": "before" + char + "after", "n": 1}
                path = self.write((dumps(entry) + "\n" + dumps({"b": 2}) + "\n").encode("utf-8"))
                self.assertEqual(_jsonl(path), ([entry, {"b": 2}], 0))

    def test_a_control_character_splitlines_cuts_at_is_part_of_one_line(self):
        """Unit: vertical tab, form feed and the file, group and record separators (U+001C to U+001E) do not split a
        line: the line stays a single one (invalid as JSON here), counts once as unreadable, and the neighboring lines
        are read."""
        for char in (c for c in SPLITTERS if ord(c) <= 0x1F):
            with self.subTest(char=hex(ord(char))):
                bad_line = '{"a": "before' + char + 'after"}'
                path = self.write(('{"x": 1}\n' + bad_line + '\n{"y": 2}\n').encode("utf-8"))
                self.assertEqual(_jsonl(path), ([{"x": 1}, {"y": 2}], 1))

    def test_all_splitlines_characters_in_one_line(self):
        """Unit: all separators of str.splitlines at once in one string: one line, one record."""
        entry = {"a": LINE_BREAK_TEXT + "".join(JSON_SAFE)}
        self.assertEqual(_jsonl(self.write((dumps(entry) + "\n").encode("utf-8"))), ([entry], 0))

    def test_carriage_return_before_the_line_feed_belongs_to_the_line_end(self):
        """Unit: line endings of carriage return and line feed are read as before; also without a last line ending, with
        empty lines and with lines of whitespace."""
        data = b'{"a": 1}\r\n{"b": 2}\r\n\r\n   \r\n{"c": 3}'
        self.assertEqual(_jsonl(self.write(data)), ([{"a": 1}, {"b": 2}, {"c": 3}], 0))
        self.assertEqual(_jsonl(self.write(b'{"a": 1}\n\n{"b": 2}\n')), ([{"a": 1}, {"b": 2}], 0))
        self.assertEqual(_jsonl(self.write(b"")), ([], 0))
        self.assertEqual(_jsonl(self.write(b"\n\r\n")), ([], 0))

    def test_a_lone_carriage_return_is_no_line_end(self):
        """Unit: a carriage return without a following line feed does not split a line (the bytes are not read in text
        mode): two records in one line are one unreadable line."""
        self.assertEqual(_jsonl(self.write(b'{"a": 1}\r{"b": 2}\n')), ([], 1))

    def test_a_line_that_is_no_json_object_is_one_bad_line(self):
        """Unit: a line that is no JSON, is no object or is cut off counts as unreadable; the other lines are read."""
        data = b'{"a": 1}\nnot json\n[1, 2]\n"text"\n{"cut": \n{"b": 2}\n'
        self.assertEqual(_jsonl(self.write(data)), ([{"a": 1}, {"b": 2}], 4))

    def test_missing_and_undecodable_files_keep_their_answers(self):
        """Unit: missing file ([], 0), file not readable as UTF-8 ([], 1)."""
        self.assertEqual(_jsonl(self.dir / "nope.jsonl"), ([], 0))
        self.assertEqual(_jsonl(self.write(b'{"a": "\xff"}\n')), ([], 1))
        self.assertEqual(_jsonl(self.write(b'{"a": 1}\n\xe2\x80')), ([], 1))

    def test_the_reader_does_not_use_splitlines(self):
        """Unit: the source text of _jsonl contains no splitlines (guard against a return to the old version)."""
        import inspect

        self.assertNotIn(".splitlines(", inspect.getsource(_jsonl))
        self.assertNotIn(".read_text(", inspect.getsource(_jsonl))
