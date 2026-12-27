"""Build one house case (case.json, manifest.json) and its reference solution from base, diff and defects.

    python -m modelledger.casebuild --spec <spec.json> --case-dir <cases/house>
        --reference-dir <folder> [--defects <defects.json>] [--repo <repo root>]

The spec describes one case; its defects come from the spec or from ``--defects``. The reference
solution is written to ``--reference-dir`` only, never into the case folder.

Maintenance of the case set (RFC 0029, addendum 1.2, no. 2, 5 and 6):

    casebuild add-defects --source <references> --target <new references> --batch <annotations.json>
        --cases <case folder>
    casebuild from-review --project <folder> --experiment <op-id> --case-id <id> --batch <annotations.json>
        --target <references>
    casebuild audit --references <folder> [--cases <case folder>]
"""

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from modelledger import cases, ledger
from modelledger.contracts import DEFECT_FORM, FORBIDDEN_IN_REVIEWER_INPUT, SEVERITY
from modelledger.scoring import experiment_dir, read_ledger_lines
from modelledger.settings import load_settings

SPEC_KEYS = (
    "case_id",
    "case_version",
    "title",
    "task",
    "visible_requirements",
    "area",
    "risk_group",
    "defect_family",
    "split",
    "language",
    "project",
    "repo",
    "base_revision",
    "diff_file",
    "target_file",
    "context_files",
)
_HEADER = re.compile(r"diff --git a/(.+) b/(.+)")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


def _blocks(diff: str) -> dict[str, str]:
    """Path -> its ``diff --git`` block; the text of a block is cut from the file unchanged."""
    starts = [m.start() for m in re.finditer(r"^diff --git ", diff, re.M)] + [len(diff)]
    blocks = {}
    for begin, end in zip(starts, starts[1:], strict=False):
        header = _HEADER.fullmatch(diff[begin:end].split("\n", 1)[0].rstrip("\r"))
        if header:
            blocks[header.group(2)] = diff[begin:end]
    return blocks


def _candidate(repo: Path, revision: str, path: str, block, work: Path, n: int, crlf: bool) -> str:
    """Content of ``path`` at the base revision with its diff block applied (the candidate state).

    ``crlf``: every line of the diff file ends in CRLF (a redirect artifact, not content); the block
    is then applied with LF so that the candidate keeps the line endings of the repository.
    """
    shown = subprocess.run(["git", "-C", str(repo), "show", f"{revision}:{path}"], capture_output=True)
    base = shown.stdout if shown.returncode == 0 else None
    if block is None:
        if base is None:
            raise ValueError(f"{path}: found neither in {revision} nor in the diff")
        return base.decode("utf-8")
    tree = work / str(n)
    (tree / path).parent.mkdir(parents=True)
    if base is not None:
        (tree / path).write_bytes(base)
    patch = work / f"{n}.patch"
    patch.write_bytes((block.replace("\r\n", "\n") if crlf else block).encode("utf-8"))
    env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(work)}
    done = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "apply", "--unsafe-paths", "--whitespace=nowarn", str(patch)],
        cwd=tree,
        env=env,
        capture_output=True,
    )
    if done.returncode != 0:
        raise ValueError(f"{path}: the diff does not apply to {revision}: {done.stderr.decode().strip()}")
    return (tree / path).read_bytes().decode("utf-8")


def _defects(items) -> list[dict]:
    """Defects after ``DEFECT_FORM``; ``evidence`` and ``confirmed_by`` may be missing (then ``None``)."""
    required = DEFECT_FORM[:6]
    if not isinstance(items, list):
        raise ValueError("defects: must be a list")
    for item in items:
        if not isinstance(item, dict) or not set(required) <= set(item) <= set(DEFECT_FORM):
            raise ValueError(f"defect {_shown(item)}: keys must be {list(required)} plus evidence, confirmed_by")
        texts = [item[k] for k in ("defect_id", "cause", "location", "impact")]
        optional = [item.get(k) for k in ("evidence", "confirmed_by")]
        if not all(isinstance(t, str) and t.strip() for t in texts) or not all(
            t is None or isinstance(t, str) for t in optional
        ):
            raise ValueError(f"defect {_shown(item['defect_id'])}: defect_id, cause, location and impact need text")
        if item["severity"] not in SEVERITY or not isinstance(item["critical"], bool):
            raise ValueError(
                f"defect {_shown(item['defect_id'])}: severity must be one of {list(SEVERITY)}, critical a bool"
            )
    ids = [item["defect_id"] for item in items]
    twice = sorted({i for i in ids if ids.count(i) > 1})
    if twice:
        raise ValueError(f"defects: defect_id {twice} used twice")
    return [{key: item.get(key) for key in DEFECT_FORM} for item in items]


def _changed_lines(diff: str) -> int:
    return sum(1 for line in diff.split("\n") if line.startswith(("+", "-")) and not line.startswith(("+++", "---")))


def _states(spec: dict, repo_root) -> tuple[bytes, dict, bool, dict]:
    """Check the spec; return diff bytes, diff blocks, the CRLF flag and the candidate state per file."""
    allowed = set(SPEC_KEYS) | {"defects"}
    if not isinstance(spec, dict) or not set(SPEC_KEYS) <= set(spec) <= allowed:
        raise ValueError(f"spec: keys must be {list(SPEC_KEYS)} plus optional defects")
    target, files = spec["target_file"], list(spec["context_files"])
    if len(set(files + [target])) != len(files) + 1:
        raise ValueError(f"spec: {target} or a context file is listed twice")
    try:
        diff_bytes = Path(spec["diff_file"]).read_bytes()
        diff_text = diff_bytes.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{spec['diff_file']}: cannot read the diff ({exc})") from exc
    blocks = _blocks(diff_text)
    if target not in blocks:
        raise ValueError(f"{spec['diff_file']}: no diff block for {target}")
    crlf = diff_bytes.count(b"\r\n") == diff_bytes.count(b"\n") > 0
    known = subprocess.run(
        ["git", "-C", str(repo_root), "cat-file", "-e", f"{spec['base_revision']}^{{commit}}"], capture_output=True
    )
    if known.returncode != 0:
        raise ValueError(f"base_revision {_shown(spec['base_revision'])} is no commit in {repo_root}")
    with tempfile.TemporaryDirectory() as tmp:
        states = {
            name: _candidate(Path(repo_root), spec["base_revision"], name, blocks.get(name), Path(tmp), n, crlf)
            for n, name in enumerate(files + [target])
        }
    return diff_bytes, blocks, crlf, states


def build_case(spec: dict, repo_root) -> tuple[dict, dict, dict]:
    """Return ``(case, reference, manifest)`` for a spec; the case never carries the reference."""
    diff_bytes, blocks, crlf, states = _states(spec, repo_root)
    target, files = spec["target_file"], list(spec["context_files"])
    block = blocks[target].replace("\r\n", "\n") if crlf else blocks[target]
    meta = {
        "case_class": "development",
        "project": spec["project"],
        "repo": spec["repo"],
        "base_revision": spec["base_revision"],
        "candidate_revision": None,
        "source_manifest": {n: _sha(t.encode("utf-8")) for n, t in sorted(states.items())},
        "diff_hash": _sha(diff_bytes),
        "visible_requirements": spec["visible_requirements"],
        "language": spec["language"],
        "size": _changed_lines(block),
        "risk_group": spec["risk_group"],
        "split": spec["split"],
        "defect_family": spec["defect_family"],
    }
    case = {
        "case_id": spec["case_id"],
        "case_version": spec["case_version"],
        "title": spec["title"],
        "diff": block,
        "task": spec["task"],
        "contexts": {n: states[n] for n in files},
        "area": spec["area"],
        "meta": meta,
    }
    reference = {"reference_version": "1", "case_status": "confirmed", "defects": _defects(spec.get("defects", []))}
    manifest = {k: v for k, v in spec.items() if k != "defects"} | {
        "diff_hash": meta["diff_hash"],
        "source_manifest": meta["source_manifest"],
        "built_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tool": "casebuild",
        "diff_file_name": Path(spec["diff_file"]).name,
    }
    if crlf:
        manifest["line_endings_normalized"] = "LF"
    return case, reference, manifest


def _forbidden(node) -> list[str]:
    if isinstance(node, dict):
        return [k for k in node if k in FORBIDDEN_IN_REVIEWER_INPUT] + [x for v in node.values() for x in _forbidden(v)]
    return [x for v in node for x in _forbidden(v)] if isinstance(node, list) else []


def _encoded(path: Path, data) -> bytes:
    """The bytes ``write_case`` writes to ``path``: JSON text (indent 2, a final line feed) as UTF-8; a text that cannot
    be encoded (a lone surrogate) is a ``ValueError`` naming the file (F1R4-1)."""
    try:
        return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{path}: not written, a text cannot be encoded as UTF-8 ({exc.reason})") from exc


def _git_root(path: Path):
    """Nearest folder at or above ``path`` holding ``.git`` (folder or worktree file), else None."""
    return next((p for p in (path, *path.parents) if (p / ".git").exists()), None)


def write_case(case: dict, reference: dict, manifest: dict, case_dir, reference_dir) -> None:
    """Write case.json and manifest.json under ``case_dir`` and the reference under ``reference_dir``."""
    case_dir, reference_dir = Path(case_dir).resolve(), Path(reference_dir).resolve()
    if case_dir == reference_dir or case_dir in reference_dir.parents or reference_dir in case_dir.parents:
        raise ValueError(f"{reference_dir}: reference folder and case folder must be separate trees")
    own = _git_root(Path(__file__).resolve())
    if own is None:
        raise ValueError("repository root unknown, refusing to write references")
    ref_file = reference_dir / f"{case['case_id']}.json"
    if ref_file.is_symlink():
        raise ValueError(f"{ref_file}: is a symlink, refusing to write through it")
    for root in {own, _git_root(case_dir)} - {None}:
        for path in (reference_dir, ref_file.resolve()):
            if path == root or root in path.parents:
                raise ValueError(f"{path}: reference lies inside the repository {root}")
    if ref_file.resolve().parent != reference_dir:
        raise ValueError(f"{ref_file}: resolves outside the reference folder")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", case["case_id"]):
        raise ValueError(f"case_id {_shown(case['case_id'])}: not usable as a folder name")
    errors = cases.validate_meta(case["meta"])
    if errors:
        raise ValueError("; ".join(errors))
    leaked = _forbidden(case) + _forbidden(manifest)
    if leaked:
        raise ValueError(f"case or manifest carries reference-solution keys: {leaked}")
    folder = case_dir / case["case_id"]
    taken = [p for p in (folder / "case.json", folder / "manifest.json", ref_file) if p.exists()]
    if taken:
        raise ValueError(f"{taken[0]}: exists already, write_case never overwrites")
    # all three texts and their UTF-8 bytes are made before a folder is made or a file opened (F1R4-1): a text that
    # cannot be encoded is a ValueError naming its file, and nothing is written
    blobs = [
        (path, _encoded(path, data))
        for path, data in (
            (folder / "case.json", case),
            (folder / "manifest.json", manifest),
            (reference_dir / f"{case['case_id']}.json", reference),
        )
    ]
    folder.mkdir(parents=True, exist_ok=True)
    reference_dir.mkdir(parents=True, exist_ok=True)
    for path, data in blobs:
        path.write_bytes(data)


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:  # RecursionError: JSON nested beyond the decoder
        raise ValueError(f"{path}: cannot read JSON ({type(exc).__name__}: {str(exc)[:80]})") from exc


def _outside_repos(path) -> Path:
    path = Path(path).resolve()
    for root in {_git_root(Path(__file__).resolve()), _git_root(path)} - {None}:
        if path == root or root in path.parents:
            raise ValueError(f"{path}: reference lies inside the repository {root}")
    return path


def _one_version(folder) -> tuple[dict, str]:
    """References of a folder and their common ``reference_version`` (``"0"`` for an empty folder)."""
    refs = cases.load_references(folder)
    versions = {ref["reference_version"] for ref in refs.values()}
    if len(versions) > 1:
        raise ValueError(f"{folder}: the files carry several reference_version values {sorted(versions)}")
    return refs, versions.pop() if versions else "0"


def add_defects(source, target, batch_path, case_dir) -> Path:
    """Copy the reference store to ``target`` as the next ``reference_version`` with a batch of defects added.

    The batch is a list of ``{case_id, defect}``; the source stays unchanged. A case without defects that gets
    one becomes ``defective``. ``case_dir`` is the case folder; the resolved target must neither lie in it,
    be it, nor contain it.
    """
    source, target = Path(source).resolve(), _outside_repos(target)
    case_dir = Path(case_dir).resolve()
    if target == case_dir or case_dir in target.parents or target in case_dir.parents:
        raise ValueError(f"{target}: reference store and case folder {case_dir} must be separate trees")
    if target.exists():
        raise ValueError(f"{target}: exists already, a new reference version needs a new folder")
    if target == source or source in target.parents or target in source.parents:
        raise ValueError(f"{target}: target and source must be separate trees")
    refs, version = _one_version(source)
    if not version.isdigit():
        raise ValueError(f"{source}: reference_version {_shown(version)} is no whole number")
    batch = _load(batch_path)
    if not isinstance(batch, list) or not batch:
        raise ValueError("batch: must be a non-empty list of {case_id, defect}")
    new = copy.deepcopy(refs)
    for entry in batch:
        if not isinstance(entry, dict) or set(entry) != {"case_id", "defect"}:
            raise ValueError(f"batch entry {_shown(entry)}: keys must be exactly case_id and defect")
        if entry["case_id"] not in new:
            raise ValueError(f"batch: no reference for case {_shown(entry['case_id'])}")
        ref = new[entry["case_id"]]
        if ref["case_status"] == "retired":
            raise ValueError(f"batch: case {_shown(entry['case_id'])} is retired")
        if not ref["defects"]:
            ref["case_status"] = "defective"
        ref["defects"] += _defects([entry["defect"]])
    for case_id, ref in new.items():
        ids = [d["defect_id"] for d in ref["defects"]]
        if len(set(ids)) != len(ids):
            raise ValueError(f"{case_id}: defect_id used twice after the batch")
        ref["reference_version"] = str(int(version) + 1)
    blobs = [(target / f"{case_id}.json", _encoded(target / f"{case_id}.json", ref)) for case_id, ref in new.items()]
    shutil.copytree(source, target)  # after every text is encoded (F1R4-1): a refusal leaves no new folder
    for path, data in blobs:
        path.write_bytes(data)
    return target


_COMMIT = re.compile(r"\b[0-9a-f]{7,40}\b")
_UNCHANGEABLE = ("run_id", "raw_ref", "cause", "location", "severity", "defect_class")


def _check_finding_row(ledger_path, row: dict) -> None:
    """The fields of a finding row that ``from_review`` reads, before any set, lookup or pattern uses them:
    ``finding_id`` text; ``assessment``, ``assessment_reason`` and ``defect_class`` text or null. A field that must stay
    the same may be absent in an older row (it reads as null; F1R3-3: the reader takes what a writer of any schema
    wrote). ``ValueError`` names the ledger (the form ``validate_record`` gives a finding row)."""
    fid = row.get("finding_id")
    if not isinstance(fid, str):
        raise ValueError(f"{ledger_path}: a finding row of the experiment has no text finding_id ({_shown(fid)})")
    for key in ("assessment", "assessment_reason", "defect_class"):
        if row.get(key) is not None and not isinstance(row[key], str):
            raise ValueError(f"{ledger_path}: finding {_shown(fid)}: {key} must be text or null")


def _latest_findings(settings: dict, exp_dir: Path) -> dict:
    """Finding id -> latest ledger row of this operation experiment (addendum 1.2, no. 4: later row replaces). The index
    ``ledger-lines.json`` is read by the checked reader of the evaluation (``scoring.read_ledger_lines``)."""
    wanted = set(read_ledger_lines(exp_dir))
    latest, kinds = {}, set()
    for row in ledger.read_records(settings["ledger_path"]):
        line_hash = row.get("line_hash")
        if not isinstance(line_hash, str) or line_hash not in wanted:
            continue
        if row.get("record_type") == "experiment":
            kind = row.get("comparison_kind")
            kinds.add(kind if isinstance(kind, str) else _shown(kind))
        if row.get("record_type") == "finding":
            _check_finding_row(settings["ledger_path"], row)
            old = latest.get(row["finding_id"])
            if old and any(old.get(k) != row.get(k) for k in _UNCHANGEABLE):  # an absent field reads as null
                raise ValueError(
                    f"{settings['ledger_path']}: {_shown(row['finding_id'])}: a later row changes a field "
                    f"that must stay the same"
                )
            latest[row["finding_id"]] = row
    if kinds != {"operation"}:  # fix round 5 (F1R5-2): the statement stems from the rows the index names
        raise ValueError(
            f"{exp_dir / 'ledger-lines.json'} in {settings['ledger_path']}: {exp_dir.name}: not an "
            f"operation experiment (comparison kind {sorted(kinds)})"
        )
    return latest


_SHA256 = re.compile(r"[0-9a-f]{64}")
# keys evidence.json may carry beyond the required ones: what the removed command ``review`` sealed as extra
_EVIDENCE_OPTIONAL = ("title", "task", "visible_requirements", "language", "risk_group")


def _check_evidence_form(file: Path, ev: dict, need: tuple) -> None:
    """Types and keys of ``evidence.json`` (the reader is the place of the check; the writer stays as it is): no key
    beyond the required and the optional ones, text where text is meant, a non-empty list of file names, and a SHA-256
    (``fullmatch``: a line feed at the end is no hash) per manifest entry. ``ValueError`` names the file."""
    unknown = sorted(set(ev) - set(need) - set(_EVIDENCE_OPTIONAL))
    if unknown:
        raise ValueError(f"{file}: unknown key(s) {unknown}")
    for key in ("base_revision", "order_file", "project"):
        if not isinstance(ev[key], str):
            raise ValueError(f"{file}: {key} must be text, not {type(ev[key]).__name__}")
    for key in ("repo", "area"):
        if ev[key] is not None and not isinstance(ev[key], str):
            raise ValueError(f"{file}: {key} must be text or null, not {type(ev[key]).__name__}")
    for key in _EVIDENCE_OPTIONAL:
        if ev.get(key) is not None and not isinstance(ev[key], str):
            raise ValueError(f"{file}: {key} must be text or null, not {type(ev[key]).__name__}")
    files = ev["diff_files"]
    if not isinstance(files, list) or not files or not all(isinstance(x, str) for x in files):
        raise ValueError(f"{file}: diff_files must be a non-empty list of text")
    for name, digest in ev["source_manifest"].items():
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise ValueError(f"{file}: source_manifest[{_shown(name)}] must be 64 hex characters")


def _evidence(folder: Path) -> dict:
    """The sealed evidence of an operation run (CONTRACTS, Reference maintenance), checked by its source_manifest."""
    if not (folder / "evidence.json").is_file():
        raise ValueError(f"{folder}: no evidence (evidence.json missing)")
    ev = _load(folder / "evidence.json")
    need = ("base_revision", "source_manifest", "diff_files", "order_file", "project", "repo", "area")
    if not isinstance(ev, dict) or any(k not in ev for k in need) or not isinstance(ev["source_manifest"], dict):
        raise ValueError(f"{folder}: evidence.json needs {list(need)}")
    _check_evidence_form(folder / "evidence.json", ev, need)

    def read(base: str, name: str) -> bytes:
        try:  # a name the file system cannot look up (Windows: "path too long" is a ValueError) names evidence.json
            path = (folder / base / name).resolve()
            inside = (folder / base).resolve() in path.parents and path.is_file()
        except (OSError, ValueError) as exc:
            raise ValueError(
                f"{folder / 'evidence.json'}: {_shown(name)} cannot be looked up as a file of the "
                f"evidence ({type(exc).__name__})"
            ) from exc
        if not inside:  # fix round 6: the name stems from evidence.json
            raise ValueError(f"{folder / 'evidence.json'}: {folder / base / name}: not a file of the evidence")
        return path.read_bytes()

    kept = folder / "candidate"
    stored = {p.relative_to(kept).as_posix() for p in kept.glob("**/*") if p.is_file()}
    if stored != set(ev["source_manifest"]):  # fix round 6 (F1R6-1): the manifest is part of evidence.json
        raise ValueError(f"{folder / 'evidence.json'}: candidate files and source_manifest differ")
    contexts = {}
    for name, want in sorted(ev["source_manifest"].items()):
        data = read("candidate", name)
        if _sha(data) != want:
            raise ValueError(
                f"{folder / 'evidence.json'}: {name}: evidence content differs from its source_manifest hash"
            )
        try:
            contexts[name] = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"{folder / 'candidate' / name}: not UTF-8 ({exc.reason})") from exc
    diffs = {name: read("diff", name) for name in ev["diff_files"]}
    for name, data in diffs.items():
        try:
            data.decode("utf-8")  # _case_parts decodes the joined diff later: a file that is not UTF-8 is named here
        except UnicodeDecodeError as exc:
            raise ValueError(f"{folder / 'diff' / name}: not UTF-8 ({exc.reason})") from exc
    diff_bytes = b"".join(diffs[name] for name in ev["diff_files"])
    return ev | {"contexts": contexts, "diff_bytes": diff_bytes, "order_sha256": _sha(read(".", ev["order_file"]))}


_WHOLE_COMMIT = re.compile(r"[0-9a-f]{7,40}")


def _same_commit(left, right) -> bool:
    """Both are whole commit hashes (7 to 40 hex characters, case ignored); one starts with the other."""
    left, right = (x.lower() if isinstance(x, str) else None for x in (left, right))
    return bool(
        left
        and right
        and _WHOLE_COMMIT.fullmatch(left)
        and _WHOLE_COMMIT.fullmatch(right)
        and (left.startswith(right) or right.startswith(left))
    )


def _check_annotations(batch, experiment: str, confirmed: dict, where: str = "batch") -> None:
    """Every annotation points at a confirmed finding of this experiment, once, with the commit of its
    assessment; every confirmed finding has one. ``where`` starts every message (fix round 5, F1R5-2: the batch file
    and the ledger the confirmed findings stem from)."""
    if not isinstance(batch, list):
        raise ValueError(f"{where}: batch: must be a list of {{experiment_id, finding_id, defect}}")
    seen = set()
    for entry in batch:
        if not isinstance(entry, dict) or set(entry) != {"experiment_id", "finding_id", "defect"}:
            raise ValueError(
                f"{where}: batch entry {_shown(entry)}: keys must be exactly experiment_id, finding_id, defect"
            )
        fid = entry["finding_id"]
        if not isinstance(fid, str):  # before the set and the lookup: a list would be unhashable there
            raise ValueError(f"{where}: batch entry: finding_id must be text, not {type(fid).__name__}")
        if entry["experiment_id"] != experiment:
            raise ValueError(
                f"{where}: {_shown(fid)}: experiment_id {_shown(entry['experiment_id'])} is not {_shown(experiment)}"
            )
        if fid in seen:
            raise ValueError(f"{where}: {fid}: annotated twice")
        seen.add(fid)
        if fid not in confirmed:
            raise ValueError(f"{where}: {fid}: no finding of {experiment} whose latest assessment is confirmed")
        commit = _COMMIT.search(confirmed[fid].get("assessment_reason") or "")
        given = entry["defect"].get("confirmed_by") if isinstance(entry["defect"], dict) else None
        if not commit or not _same_commit(given, commit.group()):
            raise ValueError(
                f"{where}: {_shown(fid)}: confirmed_by {_shown(given)} is no whole commit hash (7 to 40 "
                f"hex characters) or differs from the commit in assessment_reason"
            )
    if set(confirmed) - seen:
        raise ValueError(f"{where}: confirmed finding(s) without annotation: {sorted(set(confirmed) - seen)}")


def _case_parts(case_id: str, experiment: str, ev: dict, confirmed: dict, defects: list, target) -> tuple:
    """``(case, reference, manifest)`` of a case built from the evidence only."""
    diff, classes = ev["diff_bytes"].decode("utf-8"), {row.get("defect_class") for row in confirmed.values()}
    meta = {
        "case_class": "development",
        "project": ev["project"],
        "repo": ev["repo"],
        "base_revision": ev["base_revision"],
        "candidate_revision": None,
        "source_manifest": ev["source_manifest"],
        "diff_hash": _sha(ev["diff_bytes"]),
        "visible_requirements": ev.get("visible_requirements"),
        "language": ev.get("language"),
        "size": _changed_lines(diff),
        "risk_group": ev.get("risk_group"),
        "split": "house-p3",
        "defect_family": classes.pop() if len(classes) == 1 else None,
    }
    case = {
        "case_id": case_id,
        "case_version": "1",
        "title": ev.get("title") or case_id,
        "diff": diff,
        "task": ev.get("task"),
        "contexts": ev["contexts"],
        "area": ev["area"],
        "meta": meta,
    }
    version = _one_version(target)[1] if Path(target).is_dir() else "0"
    reference = {
        "reference_version": version if version != "0" else "1",
        "case_status": "confirmed",
        "defects": defects,
    }
    manifest = {
        "case_id": case_id,
        "case_version": "1",
        "experiment_id": experiment,
        "tool": "casebuild",
        "base_revision": ev["base_revision"],
        "diff_hash": meta["diff_hash"],
        "source_manifest": ev["source_manifest"],
        "diff_files": ev["diff_files"],
        "order_sha256": ev["order_sha256"],
        "built_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return case, reference, manifest


def from_review(project, experiment, case_id, batch_path, target) -> Path:
    """Build a ``development`` case and its reference from the sealed evidence of an operation run."""
    settings = load_settings(project)
    exp_dir = experiment_dir(settings, experiment)
    confirmed = {
        fid: row for fid, row in _latest_findings(settings, exp_dir).items() if row.get("assessment") == "confirmed"
    }
    if not confirmed:  # fix round 5 (F1R5-2): the ledger is the file the statement stems from
        raise ValueError(f"{settings['ledger_path']}: {experiment}: no finding is confirmed, no case to build")
    batch = _load(batch_path)
    _check_annotations(batch, experiment, confirmed, f"{batch_path} against {settings['ledger_path']}")
    defects = _defects([entry["defect"] for entry in batch])
    parts = _case_parts(case_id, experiment, _evidence(exp_dir / "evidence"), confirmed, defects, target)
    write_case(*parts, settings["case_dir"], target)
    cases.load_cases(settings["case_dir"])
    cases.load_references(target)
    return Path(settings["case_dir"]) / case_id


AUDIT_SECTIONS = (
    "Duplicates (same cause and location)",
    "Defects without evidence or confirmed_by",
    "Defect families with three or more cases",
    "Cases without a reference",
    "References without a case",
    "Retired cases",
)


def audit(references, case_dir=None) -> str:
    """Markdown list for the maintenance review; reads only. Without a case folder the case sections say so."""
    refs, version = _one_version(references)
    have = cases.load_cases(case_dir) if case_dir else None
    retired = sorted(k for k, ref in refs.items() if ref["case_status"] == "retired")
    keyed = {}
    for case_id, ref in refs.items():
        for item in ref["defects"]:
            key = (item["cause"].strip().casefold(), item["location"].strip().casefold())
            keyed.setdefault(key, []).append((case_id, item["defect_id"]))
    families = {}
    for case_id, case in (have or {}).items():
        if case_id not in retired and case["meta"]["defect_family"]:
            families.setdefault(case["meta"]["defect_family"], []).append(case_id)
    note = ["(no case folder given)"]
    body = [
        [
            f"- {', '.join(f'{c}:{d}' for c, d in ids)}: {key[0]} / {key[1]}"
            for key, ids in keyed.items()
            if len({c for c, _ in ids}) > 1
        ],
        [
            f"- {c}:{item['defect_id']}: {', '.join(k for k in ('evidence', 'confirmed_by') if not item[k])} missing"
            for c, ref in refs.items()
            for item in ref["defects"]
            if not (item["evidence"] and item["confirmed_by"])
        ],
        [f"- {fam}: {', '.join(ids)}" for fam, ids in sorted(families.items()) if len(ids) >= 3]
        if have is not None
        else note,
        [f"- {c}" for c in sorted(set(have) - set(refs))] if have is not None else note,
        [f"- {c}" for c in sorted(set(refs) - set(have))] if have is not None else note,
        [f"- {c}" for c in retired],
    ]
    out = ["# Maintenance review of the case set", "", f"Reference {version}, {len(refs)} cases with a reference."]
    for title, lines in zip(AUDIT_SECTIONS, body, strict=True):
        out += ["", f"## {title}", ""] + (lines or ["none"])
    return "\n".join(out) + "\n"


TOOLS = ("add-defects", "from-review", "audit")


def _tools_main(argv) -> int:
    parser = argparse.ArgumentParser(prog="modelledger.casebuild")
    sub = parser.add_subparsers(dest="tool", required=True)
    adding = sub.add_parser("add-defects")
    for flag in ("source", "target", "batch", "cases"):
        adding.add_argument(f"--{flag}", required=True)
    review = sub.add_parser("from-review")
    for flag in ("project", "experiment", "case-id", "batch", "target"):
        review.add_argument(f"--{flag}", required=True)
    listing = sub.add_parser("audit")
    listing.add_argument("--references", required=True)
    listing.add_argument("--cases", help="case folder: adds the sections that compare cases with references")
    args = parser.parse_args(argv)
    try:
        if args.tool == "add-defects":
            print(f"reference store written: {add_defects(args.source, args.target, args.batch, args.cases)}")
        elif args.tool == "from-review":
            print(f"case written: {from_review(args.project, args.experiment, args.case_id, args.batch, args.target)}")
        else:
            print(audit(args.references, args.cases), end="")
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def main(argv=None) -> int:
    """Exit 0 on success, 1 on a domain error (message on stderr), 2 on a usage error (argparse)."""
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in TOOLS:
        return _tools_main(argv)
    parser = argparse.ArgumentParser(prog="modelledger.casebuild", description=__doc__.splitlines()[0])
    for name in ("spec", "case-dir", "reference-dir"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--defects", help="JSON list of defects, instead of defects in the spec")
    parser.add_argument("--repo", default=".", help="repository root holding the base revision")
    args = parser.parse_args(argv)
    try:
        spec = _load(args.spec)
        if args.defects:
            if not isinstance(spec, dict) or "defects" in spec:
                raise ValueError("defects: give them in the spec or with --defects, not both")
            spec["defects"] = _load(args.defects)
        write_case(*build_case(spec, args.repo), args.case_dir, args.reference_dir)
        cases.load_cases(args.case_dir)
        cases.load_references(args.reference_dir)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
