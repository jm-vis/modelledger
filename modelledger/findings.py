"""Parse review output into findings: course format (ISSUE/SEVERITY), house format and the operation answer.

Parser versions: 1.0 (phase 2) and 1.1 (phase 3, addendum 1.2 no. 7). 1.1 reads every house line 1.0 read, to the same
finding, and additionally the line whose place is ``-`` (``location`` is then ``None``).
"""

import re

PARSER_VERSION = "1.1"
_HOUSE_SEVERITY = {"MUSS": "high", "SOLL": "medium", "HINWEIS": "low"}
_VERDICT = re.compile(r"VERDICT: (APPROVED|REVISE)")


def _finding(run_id, n, text, severity, location, defect_class=None):
    return {
        "finding_id": f"{run_id}-f{n:03d}",
        "run_id": run_id,
        "text": text,
        "severity": severity,
        "location": location,
        "defect_class": defect_class,
    }


def parse_course_findings(text, run_id) -> tuple[list[dict], list[str]]:
    """Parse ISSUE:/SEVERITY:/LOCATION: blocks; unusable lines are returned verbatim as problems."""
    blocks, problems = [], []
    for line in text.splitlines():
        if line.lstrip().startswith("ISSUE:"):
            blocks.append([line])
        elif blocks:
            blocks[-1].append(line)
        elif line.strip():
            problems.append(line)
    found = []
    for block in blocks:
        severities, location, parts = [], None, [block[0].lstrip()[len("ISSUE:") :].strip()]
        for line in block[1:]:
            s = line.strip()
            if s.startswith("SEVERITY:"):
                severities.append(s[len("SEVERITY:") :].strip().lower())
            elif s.startswith("LOCATION:") and location is None:
                location = s[len("LOCATION:") :].strip()
            elif s:
                parts.append(s)
        if len(severities) == 1 and severities[0] in ("high", "medium", "low"):
            found.append(_finding(run_id, len(found) + 1, " ".join(p for p in parts if p), severities[0], location))
        else:
            problems.extend(line for line in block if line.strip())
    return found, problems


def parse_house_findings(text, run_id) -> tuple[list[dict], list[str]]:
    """Parse ``<MUSS|SOLL|HINWEIS> | <file>:<line or -> | <class or -> | <text>`` lines (parser 1.1).

    The place ``-`` gives ``location`` ``None`` (the finding counts, the assignment by hand decides whether the
    place is sufficient). The single line ``NONE`` (nothing else) means no findings and no problems; ``NONE`` beside
    other lines is an unreadable line like any other.
    """
    if text.strip() == "NONE":
        return [], []
    found, problems = [], []
    for line in text.splitlines():
        if not line.strip():
            continue
        fields = [f.strip() for f in line.split(" | ", 3)]
        ok = len(fields) == 4 and fields[0] in _HOUSE_SEVERITY
        if ok and fields[1] != "-":
            path, _, number = fields[1].rpartition(":")
            ok = bool(path) and number.isdigit()
        if not ok:
            problems.append(line)
            continue
        defect_class = None if fields[2] == "-" else fields[2]
        found.append(
            _finding(
                run_id,
                len(found) + 1,
                fields[3],
                _HOUSE_SEVERITY[fields[0]],
                None if fields[1] == "-" else fields[1],
                defect_class,
            )
        )
    return found, problems


def operation_verdict(text):
    """``APPROVED`` or ``REVISE`` if the last non-empty line of the answer is the verdict line, else ``None``."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    match = _VERDICT.fullmatch(lines[-1]) if lines else None
    return match.group(1) if match else None


def parse_operation_findings(text, run_id) -> tuple[list[dict], list[str]]:
    """Read the answer of a real review: finding block (house lines or ``NONE``) up to the first empty line, free
    reasoning, last line ``VERDICT: APPROVED`` or ``VERDICT: REVISE``.

    Problems: an unreadable block line, a missing or malformed final verdict line, an empty answer.
    """
    lines = (text or "").strip("\r\n").splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return [], ["(empty answer)"]
    block = []
    for line in lines:
        if not line.strip():
            break
        block.append(line)
    found, problems = parse_house_findings("\n".join(block), run_id)
    if operation_verdict(text) is None:
        problems.append("(missing last line `VERDICT: APPROVED` or `VERDICT: REVISE`)")
    return found, problems
