"""The copy of the house ledgers and the check that a ledger lost no row (package K, rule R8).

The copy stands in the folder of the setting ``mirror_dir``, under the same relative paths as in the house home. A
ledger only ever grows, so its copy is always a beginning of it. If it is not, rows of the ledger were lost or rows were
booked into the copy: nothing is booked into it or copied until a person has settled it.
"""

import contextlib
import os
from pathlib import Path

NOT_WRITTEN = "mirror: not written: "


def read(path: Path):
    """The bytes of a file, ``None`` when there is none."""
    try:
        return path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return None


def loss(name: str, copy, original):
    """The finding of rule R8 for the ledger ``name``, ``None`` when its copy (``None``: there is none) is a beginning
    of the original."""
    if not copy or (original is not None and original.startswith(copy)):
        return None
    head = f"audit: R8 {name}: "
    if original is None or copy.startswith(original):
        line = (original or b"").count(b"\n") + 1
        have = "is missing" if original is None else f"lacks the rows of the copy from line {line} on"
        return f"{head}the ledger {have}; save both states, then copy the ledger back from the copy"
    pairs = zip(copy.split(b"\n"), original.split(b"\n"), strict=False)
    line = next(n for n, (a, b) in enumerate(pairs, 1) if a != b)
    return (
        f"{head}the ledger and its copy differ from line {line} on; save both states, rename the old copy (no "
        "longer ending in .jsonl), book the rows that only it has again and check with verify-ledger and house-audit"
    )


def update(home: Path, mirror: Path, files: list) -> list:
    """Bring the copy of ``files`` (paths in ``home``) up to date, each file in one step; an equal file is left alone. A
    failure keeps the old copy and is the line to print: the booking is valid, the next one copies again."""
    for path in files:
        target = mirror / path.relative_to(home)
        temp = target.with_name(target.name + ".tmp")
        try:
            data = path.read_bytes()
            if read(target) != data:
                target.parent.mkdir(parents=True, exist_ok=True)
                with open(temp, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, target)
        except OSError as exc:
            return [f"{NOT_WRITTEN}{target}: {type(exc).__name__}: {exc.strerror or exc}"]
        finally:
            with contextlib.suppress(OSError):  # also one that a killed program left behind
                temp.unlink(missing_ok=True)
    return []
