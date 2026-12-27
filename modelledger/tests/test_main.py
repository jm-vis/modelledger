"""Tests for the command line of modelledger: the exit code of ``probe`` (P3b)."""

import contextlib
import io
import unittest
from pathlib import Path
from unittest import mock

from modelledger import __main__ as cli
from modelledger import pipeline, probes


def run_cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(list(args))
        except SystemExit as exc:  # argparse usage error
            code = exc.code
    return code, out.getvalue(), err.getvalue()


def probe_with(data):
    done = {"dir": Path("probe-dir"), "probes": data}
    with mock.patch.object(pipeline, "probe_only", return_value=done):
        return run_cli("probe", "--project", "p")


class ProbeExitTests(unittest.TestCase):
    def test_not_applicable_is_exit_0(self):
        """Functional, required case 5: passed None (not applicable, for example replay) reports 'not applicable' and
        ends with 0."""
        code, out, err = probe_with(probes.not_applicable("replay reviewer has no isolation"))
        self.assertEqual(code, 0, err)
        self.assertIn("not applicable", out)
        self.assertNotIn("FAILED", out)

    def test_failed_stays_exit_2(self):
        """Functional: passed False stays exit 2 with FAILED."""
        code, out, _ = probe_with({"applicable": True, "passed": False})
        self.assertEqual(code, 2)
        self.assertIn("FAILED", out)

    def test_passed_is_exit_0(self):
        """Functional: passed True ends with 0."""
        code, out, _ = probe_with({"applicable": True, "passed": True})
        self.assertEqual(code, 0)
        self.assertIn("passed", out)


if __name__ == "__main__":
    unittest.main()
