"""Stand-in for ``modelquorum`` in tests: checks the argument list of ``ask`` and replays a staged result.

The program reads ``tool`` from the file of ``--request`` and accepts exactly the option sequence that the reviewer
builds for that tool (``ask``, the options with one value each, ``--json`` without a value, ``--max-turns`` for ``vibe``
and ``claude`` only); the values themselves are not checked. Any other sequence, a request file without a readable
``tool`` and a ``tool`` other than ``codex``, ``vibe`` and ``claude`` end with exit 2 and the line
``invalid modelquorum arguments`` on the standard error, before an environment variable is read.
Environment (read only after the arguments passed): FAKE_MQ_RESULT (path of a file whose content goes to the standard
output; the exit code is its ``exit_code`` if the content is a JSON object whose ``exit_code`` is an ``int``, else 2;
without the variable the program ends with exit 2 and writes nothing), FAKE_MQ_ANSWER (text written as UTF-8 bytes to
the file of ``--answer``; the mark ``<input>`` in it is replaced by the UTF-8 bytes of the question of the request,
which carries the material since package M2d), FAKE_MQ_TOUCH (name of a file created in the folder of ``--root``).
The argument list ``--version --json`` (package M2d) writes FAKE_MQ_VERSION (default
``{"version": "0.4.2", "commit": "fake", "protocol": "1"}``) to the standard output and ends with
FAKE_MQ_VERSION_EXIT (default 0).
The program never starts a model, a network call or the real ModelQuorum.
"""

import json
import os
import sys
from pathlib import Path

INVALID = b"invalid modelquorum arguments\n"
MARK = b"<input>"
VERSION = '{"version": "0.4.2", "commit": "fake", "protocol": "1"}'


def layout(tool: str) -> list:
    """``(option, takes a value)`` in the order the reviewer passes them for ``tool``."""
    pairs = [("--request", True), ("--root", True), ("--model", True), ("--thinking", True)]
    if tool in ("vibe", "claude"):
        pairs.append(("--max-turns", True))
    return pairs + [("--timeout-ms", True), ("--json", False), ("--log", True), ("--answer", True)]


def read_options(args: list):
    """``{option: value}`` of a valid ``ask`` argument list (``None`` for ``--json``), else ``None``."""
    if args[:2] != ["ask", "--request"] or len(args) < 3:
        return None
    try:
        tool = json.loads(Path(args[2]).read_text(encoding="utf-8"))["tool"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if tool not in ("codex", "vibe", "claude"):
        return None
    options, pos = {}, 1
    for name, takes_value in layout(tool):
        if pos >= len(args) or args[pos] != name:
            return None
        pos += 1
        options[name] = None
        if takes_value:
            if pos >= len(args):
                return None
            options[name] = args[pos]
            pos += 1
    return options if pos == len(args) else None


def main(args: list) -> int:
    if args == ["--version", "--json"]:
        sys.stdout.buffer.write(os.environ.get("FAKE_MQ_VERSION", VERSION).encode("utf-8"))
        sys.stdout.buffer.flush()
        return int(os.environ.get("FAKE_MQ_VERSION_EXIT", "0"))
    options = read_options(args)
    if options is None:
        sys.stderr.buffer.write(INVALID)
        sys.stderr.buffer.flush()
        return 2
    result = os.environ.get("FAKE_MQ_RESULT")
    if result is None:
        return 2
    touch = os.environ.get("FAKE_MQ_TOUCH")
    if touch:
        (Path(options["--root"]) / touch).write_bytes(b"stray")
    answer = os.environ.get("FAKE_MQ_ANSWER")
    if answer is not None:
        data = answer.encode("utf-8")
        if MARK in data:
            question = json.loads(Path(options["--request"]).read_text(encoding="utf-8"))["question"]
            data = data.replace(MARK, question.encode("utf-8"))
        Path(options["--answer"]).write_bytes(data)
    content = Path(result).read_bytes()
    sys.stdout.buffer.write(content)
    sys.stdout.buffer.flush()
    try:
        code = json.loads(content).get("exit_code")
    except (ValueError, AttributeError):
        return 2
    return code if type(code) is int else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
