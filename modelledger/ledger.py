"""Append-only, hash-chained ledger (JSON lines) for the review-metrics measurement.

Writers serialize on ``<ledger>.lock`` (never on the ledger itself); the lock file stays in place.
"""

import json
import math
import os
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path

from modelledger._vendor import prozesssperre
from modelledger.contracts import GENESIS_HASH, SCHEMA_VERSION, compute_line_hash, validate_record


class LedgerError(ValueError):
    """The ledger or a record is invalid; nothing was written."""


class LedgerBusy(RuntimeError):
    """Another live process holds the ledger lock."""


def _decode(raw: bytes):
    """Decoded line, or None if it is not valid UTF-8 (no replacement characters)."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _read_lines(path) -> list:
    """Lines of the ledger, each with its trailing newline (a last line may lack it).

    An entry is None if that line is not valid UTF-8.
    """
    parts = Path(path).read_bytes().split(b"\n")
    lines = [_decode(p + b"\n") for p in parts[:-1]]
    return lines + ([_decode(parts[-1])] if parts[-1] else [])


def _parse(line: str):
    """The record of a line, or None if it is not a JSON object."""
    try:
        record = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return record if isinstance(record, dict) else None


class _NotFinite(ValueError):
    """A number of a ledger line that ``append`` never writes (fix round 5, F1R5-1)."""


def _no_constant(name: str):
    raise _NotFinite(f"the constant {name} is not a finite number")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise _NotFinite(f"the number {text[:40]} is not finite")
    return value


def _finite_int(text: str) -> int:
    try:
        value = int(text)
        float(value)
    except (ValueError, OverflowError) as exc:  # beyond the digit limit of the text conversion, or of a float
        raise _NotFinite(f"an integer of {len(text)} digits does not convert to a finite float") from exc
    return value


def _parse_finite(line: str) -> tuple:
    """``(record or None, reason or None)``: the record of a line read as ``append`` writes it. ``reason`` names a
    number ``append`` never writes (``Infinity``, ``-Infinity``, ``NaN``, a number that is no finite float); a line
    that is no JSON object gives ``(None, None)``."""
    try:
        record = json.loads(line, parse_constant=_no_constant, parse_float=_finite_float, parse_int=_finite_int)
    except _NotFinite as exc:
        return None, str(exc)
    except (ValueError, RecursionError):
        return None, None
    return (record if isinstance(record, dict) else None), None


def read_records(path) -> list[dict]:
    """The records of a ledger, one per line (the one reader of ledger text for the whole package).

    Lines end at the line feed only, exactly as ``append`` and ``verify`` see them: U+0085, U+2028 and U+2029 are
    ordinary characters of a record, never a line end (``str.splitlines`` would cut a record there). A line that is not
    UTF-8, not JSON, not an object or has no line end is a ``LedgerError`` naming the file and the line number. So is a
    line with a number ``append`` never writes (fix round 5, F1R5-1): the constants ``Infinity``, ``-Infinity``,
    ``NaN``, or a number that does not convert to a finite float.
    """
    path = Path(path)
    records = []
    for number, line in enumerate(_read_lines(path), 1):
        if line is None:
            raise LedgerError(f"{path}: line {number}: not UTF-8")
        if not line.endswith("\n"):
            raise LedgerError(f"{path}: line {number}: incomplete (no line end)")
        record, reason = _parse_finite(line)
        if reason:
            raise LedgerError(f"{path}: line {number}: {reason}")
        if record is None:
            raise LedgerError(f"{path}: line {number}: not a JSON object")
        records.append(record)
    return records


def _shown(value, limit: int = 60) -> str:
    """A value from outside, safe to put into a message: the repr of a plain text (cut at ``limit`` characters), of a
    bool, null, float or an int of at most about ``limit`` digits; any other value (a container, an object, an int too
    long for the text conversion) as its type name. It never fails: no foreign ``__repr__`` runs, no container is walked
    and no int beyond the digit limit is converted."""
    kind = type(value)
    if kind is str:
        return repr(value[:limit]) + ("..." if len(value) > limit else "")
    if kind is int and value.bit_length() > 3 * limit:
        return f"<int of {value.bit_length()} bits>"
    if value is None or kind in (bool, int, float):
        return repr(value)
    return f"<{kind.__name__}>"


def _unserializable(value, where: str):
    """The first reason a value cannot go into a ledger line losslessly (JSON types only, text that UTF-8 can
    encode, text keys, numbers that are finite and convert to a float), or None. Fix round 5 (F1R5-1): a number at any
    depth that is not finite or does not convert to a float (``10**400``) is refused here, so ``append`` writes only
    numbers ``read_records`` reads back. There is no depth limit of its own: what cannot be serialized at all (a cycle,
    nesting beyond the interpreter) is a ``RecursionError`` that ``_check_input`` and ``append`` turn into a
    ``LedgerError``."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            finite = math.isfinite(float(value))
        except OverflowError:
            finite = False
        return None if finite else f"{where}: number {_shown(value)} is not finite or does not convert to a float"
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return f"{where}: text that UTF-8 cannot encode (a lone surrogate)"
        return None
    if isinstance(value, (list, tuple)):
        for n, item in enumerate(value):
            found = _unserializable(item, f"{where}[{n}]")
            if found:
                return found
        return None
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                return f"{where}: key {_shown(key)} is not text"
            found = _unserializable(key, f"{where} key") or _unserializable(item, f"{where}.{key}")
            if found:
                return found
        return None
    return f"{where}: {type(value).__name__} cannot be written as JSON"


def _check_input(path: Path, record) -> None:
    """The caller's record, checked before anything is hashed or serialized (``LedgerError`` naming the ledger file,
    nothing written)."""
    if not isinstance(record, dict):
        raise LedgerError(f"{path}: record: must be a dict, not {type(record).__name__}")
    try:
        found = _unserializable(record, "record")
    except RecursionError:  # a cycle, or nesting deeper than the interpreter can walk
        found = "record: cyclic or nested too deeply to be written"
    if found:
        raise LedgerError(f"{path}: {found}")


def append(ledger_path, record: dict, wait_seconds: float = 10.0) -> str:
    """Validate and append one record under the lock; returns its line_hash. Every refusal of the input check names
    the ledger file (fix round 5, F1R5-2)."""
    path = Path(ledger_path)
    _check_input(path, record)
    with writer_lock(path, wait_seconds):
        ((line_hash, data),) = prepare(path, [record])
        write_line(path, data)
        return line_hash


@contextmanager
def writer_lock(ledger_path, wait_seconds: float = 10.0):
    """The writer lock of a ledger (``<ledger>.lock``), as ``append`` takes it; for a caller that checks and appends
    several rows under one lock (``prepare``, ``write_line``). A held lock is ``LedgerBusy``."""
    path = Path(ledger_path)
    stack = ExitStack()
    try:
        stack.enter_context(prozesssperre.zielsperre(Path(str(path) + ".lock"), wait_seconds))
    except prozesssperre.SperreBelegt as exc:
        raise LedgerBusy(f"ledger busy: {path}") from exc
    with stack:
        yield path


def _tail(path: Path, lines: list) -> tuple:
    """``(prev_hash, comparison_kind)`` after the last line; an incomplete line is a ``LedgerError``."""
    prev_hash, kind = GENESIS_HASH, None
    for number, line in enumerate(lines, 1):
        last = _parse(line) if line and line.endswith("\n") else None
        if last is None:
            raise LedgerError(f"{path}: ledger tail incomplete (line {number})")
        prev_hash = last.get("line_hash", GENESIS_HASH)
        if last.get("record_type") == "experiment":
            kind = last.get("comparison_kind")
    return prev_hash, kind


def prepare(ledger_path, records: list, past_torn_tail: bool = False) -> list:
    """The finished lines of ``records`` as a chain after the current ledger: ``[(line_hash, bytes), ...]``. Every
    record is checked before the first one is returned; nothing is written. ``past_torn_tail``: the chain is built as
    after cutting a last line without line end (the caller cuts it before writing). The caller holds ``writer_lock``."""
    path = Path(ledger_path)
    for record in records:
        _check_input(path, record)
    lines = _read_lines(path) if path.exists() else []
    if past_torn_tail and lines and not path.read_bytes().endswith(b"\n"):  # judged on the bytes (a cut character)
        lines = lines[:-1]
    prev_hash, kind = _tail(path, lines)
    out = []
    for record in records:
        entry = dict(record)
        entry.setdefault("schema_version", SCHEMA_VERSION)
        entry.setdefault("written_at", datetime.now().astimezone().isoformat(timespec="seconds"))
        entry["prev_hash"] = prev_hash
        # The finished entry, chain fields taken from the file included: what cannot be serialized or encoded
        # (a digit limit, a lone surrogate, a cycle) is a ledger error.
        try:
            entry["line_hash"] = compute_line_hash(entry)
            data = (json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
        except (ValueError, TypeError, RecursionError) as exc:  # UnicodeEncodeError is a ValueError
            raise LedgerError(f"{path}: record cannot be written ({type(exc).__name__}: {str(exc)[:80]})") from exc
        if entry.get("record_type") == "experiment":
            kind = entry.get("comparison_kind")
        errors = validate_record(entry, kind)
        if errors:
            raise LedgerError(f"{path}: " + "; ".join(errors))
        out.append((entry["line_hash"], data))
        prev_hash = entry["line_hash"]
    return out


def write_line(ledger_path, data: bytes) -> None:
    """Append one prepared line and sync it. The caller holds ``writer_lock``."""
    with open(ledger_path, "ab") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def verify(ledger_path) -> list[str]:
    """Check line ends, JSON, numbers (as ``read_records``), hashes, chain and record validity; empty list = in
    order."""
    path = Path(ledger_path)
    if not path.exists():
        return [f"{path}: missing"]
    errors, prev_hash, kind = [], GENESIS_HASH, None
    for number, line in enumerate(_read_lines(path), 1):
        if line is None:
            errors.append(f"line {number}: not UTF-8")
            prev_hash = None
            continue
        if not line.endswith("\n"):
            errors.append(f"line {number}: incomplete")
        record = _parse(line)
        if record is None:
            errors.append(f"line {number}: not JSON")
            prev_hash = None
            continue
        reason = _parse_finite(line)[1]  # fix round 5: a number append never writes is a problem of this line
        if reason:
            errors.append(f"line {number}: {reason}")
        try:
            hash_ok = record.get("line_hash") == compute_line_hash(record)
        except UnicodeEncodeError:  # a lone surrogate parses from JSON but no UTF-8 text can hold it
            errors.append(f"line {number}: not encodable")
            prev_hash = None
            continue
        except RecursionError:
            errors.append(f"line {number}: nested too deeply")
            prev_hash = None
            continue
        if not hash_ok:
            errors.append(f"line {number}: hash mismatch")
        if record.get("prev_hash") != prev_hash:
            errors.append(f"line {number}: chain broken")
        problems = validate_record(record, kind)
        errors += [f"line {number}: {msg}" for msg in problems]
        prev_hash = record.get("line_hash")
        if not problems and record.get("record_type") == "experiment":
            kind = record.get("comparison_kind")
    return errors
