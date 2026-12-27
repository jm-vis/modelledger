"""Tests for modelledger.ledger (append-only hash-chained ledger, RFC 0029 phase 1, P1d)."""

import copy
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from modelledger import contracts as c
from modelledger import ledger
from modelledger.tests.fixtures import unchained

SCRIPTS_DIR = Path(__file__).resolve().parents[2]

WRITER_CODE = """
import copy, sys, time
from pathlib import Path
from modelledger import contracts as c, ledger
path, start, prefix = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
(start.parent / f"ready-{prefix}").write_text("1")
while not start.exists():
    time.sleep(0.01)
for i in range(1, 51):
    rec = copy.deepcopy(c.EXAMPLES["experiment"])
    rec.pop("prev_hash"); rec.pop("line_hash")
    rec["experiment_id"] = f"{prefix}-{i:03d}"
    ledger.append(path, rec, wait_seconds=30)
"""

HOLDER_CODE = """
import sys, time
from pathlib import Path
from modelledger._vendor import prozesssperre
lock, held = Path(sys.argv[1]), Path(sys.argv[2])
with prozesssperre.zielsperre(lock, 5.0):
    held.write_text("x")
    time.sleep(3.0)
"""


def read_records(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]


def wait_for(path, seconds=20.0):
    end = time.monotonic() + seconds
    while not path.exists():
        if time.monotonic() > end:
            raise AssertionError(f"timeout waiting for {path}")
        time.sleep(0.01)


class TempLedgerCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.path = self.dir / "ledger.jsonl"


class ConcurrencyTests(TempLedgerCase):
    def test_two_writers_keep_chain_intact(self):
        """Integration (required case 6): two writer processes, 100 rows, chain without a gap."""
        start = self.dir / "start"
        procs = [
            subprocess.Popen([sys.executable, "-c", WRITER_CODE, str(self.path), str(start), p], cwd=SCRIPTS_DIR)
            for p in ("A", "B")
        ]
        try:
            for prefix in ("A", "B"):
                wait_for(self.dir / f"ready-{prefix}", 30.0)
            start.write_text("go")
            codes = [p.wait(timeout=120) for p in procs]
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
        self.assertEqual(codes, [0, 0])
        records = read_records(self.path)
        self.assertEqual(len(records), 100)
        ids = [r["experiment_id"] for r in records]
        expected = {f"{p}-{i:03d}" for p in "AB" for i in range(1, 51)}
        self.assertEqual(set(ids), expected)
        self.assertEqual(len(set(ids)), 100)
        self.assertEqual(ledger.verify(self.path), [])
        previous = c.GENESIS_HASH
        for record in records:
            self.assertEqual(record["prev_hash"], previous)
            self.assertEqual(record["line_hash"], c.compute_line_hash(record))
            previous = record["line_hash"]

    def test_busy_lock_raises_ledger_busy(self):
        """Integration: another process holds the lock, append raises LedgerBusy, after that it succeeds."""
        held = self.dir / "held"
        lock = Path(str(self.path) + ".lock")
        proc = subprocess.Popen([sys.executable, "-c", HOLDER_CODE, str(lock), str(held)], cwd=SCRIPTS_DIR)
        try:
            wait_for(held)
            with self.assertRaises(ledger.LedgerBusy):
                ledger.append(self.path, unchained("experiment"), wait_seconds=0.3)
            self.assertFalse(self.path.exists())
            proc.wait(timeout=60)
        finally:
            if proc.poll() is None:
                proc.kill()
        ledger.append(self.path, unchained("experiment"), wait_seconds=5)
        self.assertEqual(len(read_records(self.path)), 1)


class VerifyTests(TempLedgerCase):
    def build(self, count=4):
        for i in range(count):
            ledger.append(self.path, unchained("experiment", experiment_id=f"e-{i}"))
        return self.path.read_text(encoding="utf-8").splitlines(keepends=True)

    def test_truncated_tail(self):
        """Functional: last row without a line ending or half a JSON text: verify reports it, append refuses."""
        lines = self.build(3)
        self.path.write_text("".join(lines[:2]) + lines[2][:40], encoding="utf-8")
        self.assertIn("line 3: incomplete", ledger.verify(self.path))
        before = self.path.read_bytes()
        with self.assertRaises(ledger.LedgerError):
            ledger.append(self.path, unchained("experiment"))
        self.assertEqual(self.path.read_bytes(), before)
        self.path.write_text("".join(lines[:2]) + lines[2].rstrip("\n"), encoding="utf-8")
        self.assertIn("line 3: incomplete", ledger.verify(self.path))

    def test_truncated_inside_multibyte_character(self):
        """Functional: last row cut off in the middle of an umlaut: verify reports it, append raises LedgerError."""
        ledger.append(self.path, unchained("experiment", hypothesis="Prüfung"))
        ledger.append(self.path, unchained("experiment", hypothesis="Größe"))
        data = self.path.read_bytes()
        self.assertIn("ö".encode(), data)
        cut = data.rindex("ö".encode()) + 1
        self.path.write_bytes(data[:cut])
        self.assertEqual(ledger.verify(self.path), ["line 2: not UTF-8"])
        with self.assertRaises(ledger.LedgerError):
            ledger.append(self.path, unchained("experiment"))
        self.assertEqual(self.path.read_bytes(), data[:cut])

    def test_altered_middle_line(self):
        """Functional: rewritten field, the hash stays the old one: only hash mismatch of this row."""
        lines = self.build(4)
        record = json.loads(lines[1])
        record["experiment_id"] = "tampered"
        lines[1] = json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n"
        self.path.write_text("".join(lines), encoding="utf-8")
        errors = ledger.verify(self.path)
        self.assertEqual(errors, ["line 2: hash mismatch"])
        self.assertFalse([e for e in errors if "chain broken" in e])

    def test_removed_middle_line(self):
        """Functional: a removed middle row breaks the chain at the row after it."""
        lines = self.build(4)
        self.path.write_text("".join(lines[:1] + lines[2:]), encoding="utf-8")
        self.assertEqual(ledger.verify(self.path), ["line 2: chain broken"])

    def test_empty_and_missing(self):
        """Functional: an empty ledger is in order, a missing file is reported."""
        self.assertEqual(len(ledger.verify(self.path)), 1)
        self.assertIn("missing", ledger.verify(self.path)[0])
        self.path.write_text("", encoding="utf-8")
        self.assertEqual(ledger.verify(self.path), [])


class ComparisonContextTests(TempLedgerCase):
    def test_operation_context_allows_case_without_class(self):
        """Functional: after experiment/operation, case without case_class succeeds."""
        ledger.append(self.path, unchained("experiment", comparison_kind="operation"))
        case = unchained("case")
        case.pop("case_class")
        case["status"].pop("case_class", None)
        ledger.append(self.path, case)
        self.assertEqual(ledger.verify(self.path), [])

    def test_missing_experiment_rejects_case_without_class(self):
        """Functional: without a preceding experiment, case without case_class is invalid."""
        case = unchained("case")
        case.pop("case_class")
        with self.assertRaises(ledger.LedgerError):
            ledger.append(self.path, case)
        self.assertFalse(self.path.exists())

    def test_course_context_rejects_case_without_class(self):
        """Functional: after experiment/course, case without case_class is invalid."""
        ledger.append(self.path, unchained("experiment", comparison_kind="course"))
        case = unchained("case")
        case.pop("case_class")
        with self.assertRaises(ledger.LedgerError):
            ledger.append(self.path, case)

    def test_verify_reports_hand_written_violation(self):
        """Functional: verify reports the row of a violation written by hand."""
        ledger.append(self.path, unchained("experiment", comparison_kind="course"))
        case = unchained("case")
        case.pop("case_class")
        case["prev_hash"] = json.loads(self.path.read_text(encoding="utf-8"))["line_hash"]
        case["line_hash"] = c.compute_line_hash(case)
        line = json.dumps(case, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        with open(self.path, "a", encoding="utf-8", newline="") as handle:
            handle.write(line + "\n")
        errors = ledger.verify(self.path)
        self.assertTrue(errors and all(e.startswith("line 2: ") for e in errors), errors)


class AppendUnitTests(TempLedgerCase):
    def test_input_not_modified(self):
        """Unit: the dict handed in stays unchanged."""
        record = unchained("experiment")
        snapshot = copy.deepcopy(record)
        ledger.append(self.path, record)
        self.assertEqual(record, snapshot)

    def test_written_at_set_or_kept(self):
        """Unit: written_at is set when it is missing and stays when it is there."""
        record = unchained("experiment")
        record.pop("written_at")
        ledger.append(self.path, record)
        ledger.append(self.path, unchained("experiment", written_at="2026-01-01T00:00:00+01:00"))
        first, second = read_records(self.path)
        self.assertRegex(first["written_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertEqual(second["written_at"], "2026-01-01T00:00:00+01:00")

    def test_invalid_record_rejected(self):
        """Unit: an unknown field raises LedgerError, the file is unchanged."""
        ledger.append(self.path, unchained("experiment"))
        before = self.path.read_bytes()
        with self.assertRaises(ledger.LedgerError) as ctx:
            ledger.append(self.path, unchained("experiment", bogus=1))
        self.assertIn("bogus", str(ctx.exception))
        self.assertEqual(self.path.read_bytes(), before)

    def test_return_value_and_lock_file(self):
        """Unit: the return value is the line_hash of the last row, the lock file lies beside the ledger."""
        returned = ledger.append(self.path, unchained("experiment"))
        self.assertEqual(returned, read_records(self.path)[-1]["line_hash"])
        self.assertTrue(Path(str(self.path) + ".lock").exists())
        self.assertEqual(ledger.verify(self.path), [])
        self.assertEqual(read_records(self.path)[0]["prev_hash"], c.GENESIS_HASH)


def splitlines_sites(source: str) -> list:
    """``(qualified function name, line, expression)`` of every access to ``splitlines`` in ``source``: an attribute
    access (a call, an alias, the unbound form ``str.splitlines(text)``) or the name as a string constant (``getattr``).
    ``expression`` is the normalized source of the access (``ast.unparse``): of the whole call when the access is the
    called function or an argument of a call (``getattr(text, 'splitlines')``), else of the access itself (an alias).
    Found with the syntax tree, so line breaks inside the expression and intermediate statements do not matter."""
    import ast

    found = []

    def walk(node, stack):
        for child in ast.iter_child_nodes(node):
            inner = (
                stack + [child.name]
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                else stack
            )
            if (isinstance(child, ast.Attribute) and child.attr == "splitlines") or (
                isinstance(child, ast.Constant) and child.value == "splitlines"
            ):
                shown = node if isinstance(node, ast.Call) else child
                found.append((".".join(stack) or "<module>", child.lineno, ast.unparse(shown)))
            walk(child, inner)

    walk(ast.parse(source), [])
    return found


def splitlines_uses(package: Path):
    """``Counter`` of ``(module, qualified function name, expression)`` over every production module of ``package``:
    each distinct access with the number of times it occurs (a second identical access in the same function counts)."""
    from collections import Counter

    uses = Counter()
    for module in sorted(package.glob("*.py")):
        uses.update(
            (module.name, qualname, expr) for qualname, _, expr in splitlines_sites(module.read_text(encoding="utf-8"))
        )
    return uses


# Every access to ``splitlines`` in the package: (module, function, normalized expression) -> (how often, why it is not
# ledger text). A new access, also a second one in a function already listed, has to be listed here after someone has
# looked at what text it splits (F1R2-6: the function alone is too coarse).
SPLITLINES_ALLOWED = {
    ("__main__.py", "_parser", "__doc__.splitlines()"): (1, "module docstring (first line of the command help)"),
    ("casebuild.py", "main", "__doc__.splitlines()"): (1, "module docstring (first line of the command help)"),
    ("findings.py", "parse_course_findings", "text.splitlines()"): (1, "reviewer answer"),
    ("findings.py", "parse_house_findings", "text.splitlines()"): (1, "reviewer answer"),
    ("findings.py", "operation_verdict", "(text or '').splitlines()"): (1, "reviewer answer"),
    ("findings.py", "parse_operation_findings", "(text or '').strip('\\r\\n').splitlines()"): (1, "reviewer answer"),
    ("house_round.py", "report", "fixes.splitlines()"): (1, "evidence text shown in the report"),
    ("pipeline.py", "_case_row", "case['diff'].splitlines()"): (1, "case diff (size in lines)"),
}


def splitlines_violations(uses) -> list:
    """One text per difference between the accesses found (``splitlines_uses``) and ``SPLITLINES_ALLOWED``: an access
    that is not listed, an access found more often than listed, a listed access that no longer exists."""
    out = []
    for key, count in sorted(uses.items()):
        allowed = SPLITLINES_ALLOWED.get(key, (0, None))[0]
        if count != allowed:
            out.append(f"{key}: {count} access(es), allowed {allowed}")
    out += [f"{key}: listed, but not found" for key in sorted(set(SPLITLINES_ALLOWED) - set(uses))]
    return out


LINE_BREAKS = (
    chr(0x85),
    chr(0x2028),
    chr(0x2029),
)  # str.splitlines ends a line at each of them; JSON text may carry them


class ReaderTests(TempLedgerCase):
    """Required case 1: one reader for ledger text, lines end at the line feed only."""

    def test_a_record_with_unicode_line_breaks_is_written_verified_and_read_unchanged(self):
        """Unit (required case 1): free text with U+0085, U+2028, U+2029: append writes, verify is empty, read_records
        delivers the record unchanged."""
        for mark in LINE_BREAKS:
            with self.subTest(mark=hex(ord(mark))):
                path = self.dir / f"{ord(mark)}.jsonl"
                text = f"before{mark}after"
                ledger.append(path, unchained("experiment", hypothesis=text))
                ledger.append(path, unchained("experiment", hypothesis="next"))
                self.assertEqual(ledger.verify(path), [])
                records = ledger.read_records(path)
                self.assertEqual([r["hypothesis"] for r in records], [text, "next"])

    def test_a_damaged_ledger_is_a_ledger_error_with_the_line_number_and_verify_still_lists(self):
        """Unit (required case 1): row not UTF-8, not JSON, root list, without a line ending: read_records raises
        LedgerError with the row number; verify still delivers a list; append refuses and leaves the file unchanged."""
        ledger.append(self.path, unchained("experiment", experiment_id="e-0"))
        good = self.path.read_bytes()
        damaged = {
            "not UTF-8": b"\xff\xfe broken\n",
            "not JSON": b"{not json}\n",
            "root list": b"[1, 2]\n",
            "no line end": b'{"a": 1}',
        }
        for name, tail in damaged.items():
            with self.subTest(name):
                self.path.write_bytes(good + tail)
                with self.assertRaises(ledger.LedgerError) as caught:
                    ledger.read_records(self.path)
                self.assertIn("line 2", str(caught.exception))
                self.assertTrue(ledger.verify(self.path))  # a list of problems, no exception
                with self.assertRaises(ledger.LedgerError):
                    ledger.append(self.path, unchained("experiment"))
                self.assertEqual(self.path.read_bytes(), good + tail)

    def test_splitlines_appears_only_at_the_listed_places(self):
        """Unit (required case 1): every access to `splitlines` in every production module of the package (syntax tree:
        call, alias, `str.splitlines(text)`, `getattr(text, "splitlines")`) stands with module, function, normalized
        expression and count on the list of allowed ones (reason: no ledger text); an access outside the list, a further
        access in a function already allowed and a list entry without an access make the test fail."""
        package = Path(__file__).resolve().parents[1]
        self.assertEqual(
            splitlines_violations(splitlines_uses(package)),
            [],
            "splitlines on text that may be ledger text, or a listed access that is gone",
        )
        self.assertTrue(
            {"scoring.py", "operation.py", "recheck.py", "casebuild.py", "ledger.py"}
            <= {m.name for m in package.glob("*.py")}
        )

    def test_a_further_access_in_an_allowed_function_is_refused(self):
        """Unit: self-check on a snippet: in the allowed function `pipeline._case_row`, a second, equal access and a
        ledger access `ledger_path.read_text().splitlines()` are added to the allowed `case['diff'].splitlines()`: both
        are violations (count 2 instead of 1, expression not listed); the unchanged code has none."""
        package = Path(__file__).resolve().parents[1]
        uses = splitlines_uses(package)
        snippet = (
            "def _case_row(case, ledger_path):\n    title = case['diff'].splitlines()\n"
            "    rows = ledger_path.read_text().splitlines()\n    return title, rows\n"
        )
        uses.update(("pipeline.py", qualname, expr) for qualname, _, expr in splitlines_sites(snippet))
        found = splitlines_violations(uses)
        self.assertEqual(len(found), 2, found)
        self.assertIn("('pipeline.py', '_case_row', \"case['diff'].splitlines()\"): 2 access(es), allowed 1", found)
        self.assertIn(
            "('pipeline.py', '_case_row', 'ledger_path.read_text().splitlines()'): 1 access(es), allowed 0", found
        )

    def test_the_site_finder_sees_aliases_multiline_calls_and_the_unbound_form(self):
        """Unit: self-check of the checker on source snippets: alias, call over several lines, `str.splitlines(text)`,
        `getattr`, nested function and class."""
        snippets = {
            "alias": ("def read(path):\n    f = path.read_text().splitlines\n    return f()\n", "read"),
            "multi-line call": (
                "def read(path):\n    text = path.read_text()\n    return (text\n            .splitlines(\n            keepends=True))\n",
                "read",
            ),
            "unbound": ("def read(text):\n    return str.splitlines(text)\n", "read"),
            "getattr": ("def read(text):\n    return getattr(text, 'splitlines')()\n", "read"),
            "nested": (
                "class C:\n    def m(self):\n        def inner(t):\n            return t.splitlines()\n        return inner\n",
                "C.m.inner",
            ),
            "module level": ("LINES = 'a'.splitlines()\n", "<module>"),
        }
        for name, (source, where) in snippets.items():
            with self.subTest(name):
                self.assertEqual([qualname for qualname, _, _ in splitlines_sites(source)], [where])
        exprs = {name: [expr for _, _, expr in splitlines_sites(source)] for name, (source, _) in snippets.items()}
        self.assertEqual(
            (exprs["alias"], exprs["multi-line call"], exprs["unbound"], exprs["getattr"]),
            (
                ["path.read_text().splitlines"],
                ["text.splitlines(keepends=True)"],
                ["str.splitlines(text)"],
                ["getattr(text, 'splitlines')"],
            ),
        )
        self.assertEqual(splitlines_sites("def f(t):\n    return t.split('\\n')\n"), [])


class SurrogateAndInputTests(TempLedgerCase):
    """Required case 3: values that cannot be encoded."""

    def test_verify_reports_a_lone_surrogate_and_goes_on(self):
        """Unit (required case 3): row with a single surrogate (parsable): verify delivers `line N: not encodable`, does
        not abort, goes on checking (next row: chain broken)."""
        ledger.append(self.path, unchained("experiment", experiment_id="e-0"))
        record = unchained("experiment", experiment_id="e-1")
        record["hypothesis"] = "SURROGATE-TOKEN"
        record["prev_hash"] = json.loads(self.path.read_text(encoding="utf-8"))["line_hash"]
        line = json.dumps(record, sort_keys=True, separators=(",", ":")).replace("SURROGATE-TOKEN", "\\ud800")
        with open(self.path, "ab") as handle:
            handle.write(line.encode("ascii") + b"\n")
        with open(self.path, "ab") as handle:
            handle.write(b"{bad\n")
        errors = ledger.verify(self.path)
        self.assertIn("line 2: not encodable", errors)
        self.assertIn("line 3: not JSON", errors)

    def test_append_refuses_what_cannot_be_written_and_leaves_file_and_lock_alone(self):
        """Unit (required case 3): set, datetime, bytes, single surrogate, root list, key number: LedgerError each, file
        byte-identical (hash), lock free (a following append succeeds)."""
        import datetime
        import hashlib

        ledger.append(self.path, unchained("experiment", experiment_id="e-0"))
        digest = lambda: hashlib.sha256(self.path.read_bytes()).hexdigest()  # noqa: E731
        before = digest()
        bad = {
            "set": unchained("experiment", hypothesis={1, 2}),
            "datetime": unchained("experiment", hypothesis=datetime.datetime(2026, 1, 1)),
            "bytes": unchained("experiment", hypothesis=b"raw"),
            "surrogate": unchained("experiment", hypothesis="a\ud800b"),
            "surrogate key": unchained("experiment", constraints={"k\ud800": 1}),
            "root list": [unchained("experiment")],
            "number key": unchained("experiment", constraints={1: "x"}),
        }
        for name, record in bad.items():
            with self.subTest(name):
                with self.assertRaises(ledger.LedgerError):
                    ledger.append(self.path, record, wait_seconds=1.0)
                self.assertEqual(digest(), before)
        ledger.append(self.path, unchained("experiment", experiment_id="e-1"), wait_seconds=1.0)  # the lock is free
        self.assertEqual(ledger.verify(self.path), [])


if __name__ == "__main__":
    unittest.main()
