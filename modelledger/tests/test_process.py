"""Tests for modelledger.process (start of a reviewer program, end of the process tree at the limit).

Nothing here starts a model: the programs are small Python scripts written into a temporary folder.
"""

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from modelledger import process

# In a virtual environment on Windows, sys.executable is a starter that ends by itself once the interpreter it started
# is gone. taskkill then sometimes no longer finds it and reports an error although the whole tree has ended.
INTERPRETER = getattr(sys, "_base_executable", None) or sys.executable
CHILD_SCRIPT = (
    "import os, subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    "open(sys.argv[1], 'w').write(str(child.pid))\n"
    "time.sleep(60)\n"
)
ECHO_SCRIPT = (
    "import os, sys\n"
    "data = sys.stdin.buffer.read().decode('utf-8')\n"  # bytes, so the console code page cannot change the result
    "sys.stdout.buffer.write(data.upper().encode('utf-8'))\n"
    "sys.stderr.write(os.environ.get('PROCESS_TEST_MARK', 'none'))\n"
    "sys.exit(3)\n"
)


def pid_running(pid, run=subprocess.run):
    """True while a process with this PID exists (tasklist on Windows, signal 0 elsewhere).

    An unusable tasklist answer (exit not 0, empty output) raises: no proof either way.
    """
    if os.name == "nt":
        out = run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True)
        # bytes, decoded tolerantly: the message is in the console's OEM code page (cp850 has ue = 0x81);
        # "no task matches" is a text without the quoted PID, so not running, not an error
        text = out.stdout.decode("utf-8", errors="replace") if isinstance(out.stdout, bytes) else out.stdout
        if out.returncode != 0 or not (text or "").strip():
            raise RuntimeError(f"tasklist unusable: exit {out.returncode}, output {text!r}")
        return f'"{pid}"' in text
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    if sys.platform != "linux":
        return True
    # An ended process stays listed as a zombie until its parent collects it. In a container whose process 1 collects
    # no orphans it stays listed for good; it has ended all the same.
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except (FileNotFoundError, ProcessLookupError):
        return False
    return stat.rpartition(")")[2].split()[0] not in ("Z", "X")


class PidProbeTests(unittest.TestCase):
    def test_unusable_tasklist_answer_raises_instead_of_reporting_a_dead_process(self):
        """Unit: tasklist with exit 1 or empty output gives an exception, never False (Windows only)."""
        if os.name != "nt":
            self.skipTest("tasklist exists on Windows only")
        for code, out in ((1, ""), (1, "ERROR"), (0, "")):
            with self.subTest(code=code, out=out):
                done = subprocess.CompletedProcess([], code, stdout=out, stderr="")
                stub = mock.Mock(return_value=done)
                with self.assertRaises(RuntimeError):
                    pid_running(os.getpid(), run=stub)

    def test_oem_encoded_no_task_message_means_not_running(self):
        """Unit: the German tasklist message in cp850 (ü = 0x81) is no decoding error and gives False (Windows only)."""
        if os.name != "nt":
            self.skipTest("tasklist exists on Windows only")
        message = "INFORMATION: Es werden keine Aufgaben mit den angegebenen Kriterien ausgeführt.\r\n"
        raw = message.encode("cp850")
        self.assertIn(b"\x81", raw)
        stub = mock.Mock(return_value=subprocess.CompletedProcess([], 0, stdout=raw, stderr=b""))
        self.assertFalse(pid_running(4242, run=stub))
        listed = b'"python.exe","4242","Console"\r\n'
        stub = mock.Mock(return_value=subprocess.CompletedProcess([], 0, stdout=listed, stderr=b""))
        self.assertTrue(pid_running(4242, run=stub))

    def test_own_process_is_seen(self):
        """Unit: the running own process is recognized as running."""
        self.assertTrue(pid_running(os.getpid()))

    @unittest.skipUnless(sys.platform == "linux", "zombies are read from /proc")
    def test_an_ended_process_that_nobody_collected_is_not_running(self):
        """Unit: a running process counts as running; ended and not yet collected (a zombie), it does not."""
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            self.assertTrue(pid_running(proc.pid))
            proc.kill()
            os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT)  # it has ended and stays a zombie
            os.kill(proc.pid, 0)  # still listed, so the signal alone cannot tell
            self.assertFalse(pid_running(proc.pid))
        finally:
            proc.kill()
            proc.wait()


def remove(tmp):
    """Remove the folder; on Windows a program that was just ended may hold its files open for a moment longer."""
    for _ in range(100):
        try:
            return tmp.cleanup()
        except PermissionError:
            time.sleep(0.1)
    return tmp.cleanup()


class RunProcessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(remove, tmp)
        self.root = Path(tmp.name)
        self.out, self.err = self.root / "out.txt", self.root / "err.txt"

    def script(self, name, text) -> Path:
        path = self.root / name
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def test_input_goes_to_stdin_and_the_output_into_the_files(self):
        """Functional: input through stdin, output and error channel in files, the return value is the exit code,
        environment as handed in."""
        script = self.script("echo.py", ECHO_SCRIPT)
        code = process.run_process(
            [sys.executable, str(script)],
            self.root,
            "äb c",
            self.out,
            self.err,
            30,
            env=dict(os.environ, PROCESS_TEST_MARK="mark-1"),
        )
        self.assertEqual(code, 3)
        self.assertEqual(self.out.read_bytes().decode("utf-8"), "ÄB C")
        self.assertEqual(self.err.read_text(encoding="utf-8"), "mark-1")

    def test_default_environment_is_ours(self):
        """Functional: without env the program inherits the environment of the caller."""
        script = self.script("echo.py", ECHO_SCRIPT)
        with mock.patch.dict(os.environ, {"PROCESS_TEST_MARK": "inherited"}):
            process.run_process([sys.executable, str(script)], self.root, "x", self.out, self.err, 30)
        self.assertEqual(self.err.read_text(encoding="utf-8"), "inherited")

    def test_unknown_program_raises_os_error(self):
        """Functional: a program that does not exist gives OSError, no exit code."""
        with self.assertRaises(OSError):
            process.run_process([str(self.root / "no-such-program")], self.root, "x", self.out, self.err, 5)

    def test_timeout_removes_the_child_process_and_records_the_cleanup(self):
        """Functional: after the timeout the child process of the program no longer runs; the kind of cleanup stands at
        the error."""
        pidfile = self.root / "child.pid"
        script = self.script("child.py", CHILD_SCRIPT)
        with self.assertRaises(TimeoutError) as caught:
            process.run_process([INTERPRETER, str(script), str(pidfile)], self.root, "x", self.out, self.err, 6)
        self.assertEqual(str(caught.exception), "timeout after 6s")
        self.assertEqual(caught.exception.cleanup, "tree")
        self.assertTrue(pidfile.is_file(), "child did not start before the timeout")
        pid = int(pidfile.read_text(encoding="utf-8"))
        self.assertTrue(pid_running(os.getpid()), "observation probe: own process must be visible")
        try:
            for _ in range(50):
                if not pid_running(pid):
                    break
                time.sleep(0.1)
            self.assertFalse(pid_running(pid), "child process survived the timeout")
        finally:
            if pid_running(pid):
                os.kill(pid, signal.SIGTERM)

    def test_a_failed_tree_kill_is_recorded_as_process_only(self):
        """Unit: if ending the process tree fails, ``process_only`` stands at the error and the process has ended all
        the same."""
        script = self.script("sleep.py", "import time\ntime.sleep(60)\n")
        killer = "taskkill" if os.name == "nt" else "killpg"
        target = "modelledger.process.subprocess.run" if os.name == "nt" else "modelledger.process.os.killpg"
        with mock.patch(target, side_effect=OSError(killer)), self.assertRaises(TimeoutError) as caught:
            process.run_process([sys.executable, str(script)], self.root, "x", self.out, self.err, 1)
        self.assertEqual(caught.exception.cleanup, "process_only")


if __name__ == "__main__":
    unittest.main()
