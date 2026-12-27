"""Stand-in for ``python -m sitzungsbeleg`` in tests; it never touches a database or a transcript.

Call: ``fake_sitzungsbeleg.py --table <table.json> --log <log.jsonl> <ingest|nachschlagen> <args>``.
Table keys (all optional): ``ingest`` maps a transcript file name to an exit code (default 0),
``lookup`` maps a session id to an exit code (default 1), ``p2d_missing`` true makes ``--kanal`` and
``nachschlagen`` unknown (argparse-like usage error, exit 2), ``sleep`` waits that many seconds first,
``sessions`` names a JSON-lines file of session rows (``sitzung_id``, ``quelle``, ...): ``nachschlagen`` finds a row
with that id and source, prints it and exits 0 (else 1); an id in ``lookup`` wins.
Every call is appended to the log as one JSON line.
"""

import json
import sys
import time
from pathlib import Path


def main(argv) -> int:
    table = log = None
    while argv and argv[0] in ("--table", "--log"):
        name, value, argv = argv[0], argv[1], argv[2:]
        if name == "--table":
            table = json.loads(Path(value).read_text(encoding="utf-8"))
        else:
            log = Path(value)
    command, args = argv[0], argv[1:]
    table = table or {}
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"command": command, "args": args}) + "\n")
    if table.get("sleep"):
        time.sleep(table["sleep"])
    if table.get("p2d_missing") and (command == "nachschlagen" or "--kanal" in args):
        print("usage: sitzungsbeleg [-h] {ingest} ...\nerror: unrecognized arguments", file=sys.stderr)
        return 2
    if command == "ingest":
        return int(table.get("ingest", {}).get(Path(args[args.index("--datei") + 1]).name, 0))
    uuid = args[args.index("--uuid") + 1]
    if uuid not in table.get("lookup", {}) and table.get("sessions"):
        source = args[args.index("--quelle") + 1] if "--quelle" in args else None
        for line in Path(table["sessions"]).read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row["sitzung_id"] == uuid and row["quelle"] == source:
                print(json.dumps(row))
                return 0
        return 1
    return int(table.get("lookup", {}).get(uuid, 1))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
