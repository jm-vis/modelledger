"""Start of a reviewer program: no shell, input on stdin, output into files, the whole process tree ended at the
limit."""

import os
import signal
import subprocess


def _kill_tree(proc) -> str:
    """End the process and its children; returns ``tree`` or ``process_only`` (tree kill failed)."""
    tree = False
    try:
        if os.name == "nt":  # the .cmd shim starts the real program as a child
            tree = subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True).returncode == 0
        else:
            os.killpg(proc.pid, signal.SIGKILL)
            tree = True
    except OSError:
        tree = False
    proc.kill()
    proc.wait()
    return "tree" if tree else "process_only"


def run_process(argv, cwd, text, stdout_path, stderr_path, timeout_s, env=None) -> int:
    """Start ``argv`` without a shell (environment ``env``, default: ours), input on stdin, output into
    files; TimeoutError after the limit.

    The error carries ``cleanup`` (``tree`` or ``process_only``).
    """
    group = {"start_new_session": True} if os.name != "nt" else {}
    with open(stdout_path, "wb") as out, open(stderr_path, "wb") as err:
        proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE, stdout=out, stderr=err, env=env, **group)
        try:
            proc.communicate(text.encode("utf-8"), timeout=timeout_s)
        except subprocess.TimeoutExpired:
            error = TimeoutError(f"timeout after {timeout_s}s")
            error.cleanup = _kill_tree(proc)
            raise error from None
        return proc.returncode
