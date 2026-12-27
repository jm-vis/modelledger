"""Shared fixture of the operation tests (P3c): a git work tree with two commits, a diff file, an order and a project.

The repository has the commits ``c1`` (pkg/a.py ``A = 1``, other/b.py) and ``c2`` (pkg/a.py ``A = 2``, new pkg/c.py);
the work tree is at ``c2``. ``diff`` is ``git diff c1 c2``; the order names its SHA-256. No model, no network.
"""

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from modelledger import casebuild, operation, pipeline
from modelledger import session_link as sl
from modelledger import settings as cfg
from modelledger.cases import INSTRUCTIONS
from modelledger.contracts import new_record
from modelledger.findings import operation_verdict, parse_operation_findings
from modelledger.scoring import experiment_dir, job_state, usable
from modelledger.tests.fixtures import modelquorum_settings
from modelledger.tests.scripted_reviewer import ScriptedReviewer
from modelledger.tests.test_integration import link_spec_for

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "core.autocrlf",
    "GIT_CONFIG_VALUE_0": "false",
}
ANSWER = (
    "MUSS | pkg/a.py:1 | boundary | The constant is wrong\nSOLL | - | - | Naming\n\n"
    "Reasoning: see the diff.\nVERDICT: REVISE\n"
)


def git(repo, *args) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, **GIT_ENV},
        check=True,
    )
    return done.stdout.strip()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


class OperationBase(unittest.TestCase):
    """Work tree, project folder (settings with the fake Codex program), diff and order."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo, self.project = self.tmp / "repo", self.tmp / "project"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        put(self.repo / "pkg" / "a.py", "A = 1\n")
        put(self.repo / "other" / "b.py", "B = 1\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "one")
        self.c1 = git(self.repo, "rev-parse", "HEAD")
        put(self.repo / "pkg" / "a.py", "A = 2\n")
        put(self.repo / "pkg" / "c.py", "C = 3\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "two")
        self.c2 = git(self.repo, "rev-parse", "HEAD")
        self.diff = self.tmp / "change.diff"
        self.diff.write_bytes(git(self.repo, "diff", self.c1, self.c2).encode("utf-8") + b"\n")
        self.write_order()
        self.project.mkdir()
        self.link = link_spec_for(self.project)
        self.write_settings()
        real = sl.run_command

        def only_staged(argv, timeout_s):
            if not any("fake_sitzungsbeleg" in str(a) for a in argv):
                raise AssertionError(f"a test started the real session record program: {argv[:4]}")
            return real(argv, timeout_s)

        patcher = mock.patch.object(sl, "run_command", only_staged)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_order(self, stamp=None, name="order.md"):
        digest = sha(self.diff.read_bytes()) if stamp is None else stamp
        self.brief = self.tmp / name
        put(self.brief, f"# Review order\n\nRole: Reviewer. Scope: pkg.\nDiff: {self.diff.name} SHA-256 {digest}\n")

    def write_settings(self, **extra):
        settings = modelquorum_settings(model="gpt-6-astra", timeout_s=60)
        put(
            self.project / "review-metrics.json",
            json.dumps(
                {
                    "case_dir": "cases",
                    "ledger_path": "out/metrics-ledger.jsonl",
                    "out_dir": "out",
                    "reviewer": settings,
                    "areas": [["pkg", "pkg-area"]],
                    "project": "demo",
                    "repo": "mini",
                    "session_link": self.link,
                }
                | extra
            ),
        )

    @property
    def ledger_path(self) -> Path:
        return self.project / "out" / "metrics-ledger.jsonl"

    def args(self, **changes) -> dict:
        given = {
            "project": self.project,
            "workdir": self.repo,
            "base": self.c1,
            "brief_path": self.brief,
            "diffs": [self.diff],
            "package": "P3c",
            "round_": 1,
            "session_link": self.link,
        }
        return given | changes

    def tree_hash(self) -> dict:
        return {
            str(p.relative_to(self.repo)): sha(p.read_bytes())
            for p in sorted(self.repo.glob("**/*"))
            if p.is_file() and ".git" not in p.parts
        }

    def stage(self, text=ANSWER, upto="result", **changes) -> dict:
        """An operation experiment on disk, see ``stage_operation`` (``changes`` are the keyword arguments of it)."""
        return stage_operation(self, text, upto, **changes)


TITLE = "Review order P3c"
_HEADER = re.compile(r"^diff --git a/(\S.*) b/(\S.*)$", re.M)


def _facts(case: OperationBase, diffs: list) -> dict:
    """What the evidence needs of the diff files: the diff bytes, the paths they touch and the work tree files
    (the tests stage a work tree that is the base plus the diff, so the candidate is the file of the work tree)."""
    blob, names = b"", []
    for path in diffs:
        data = Path(path).read_bytes()
        blob += data
        names += [m.group(2) for m in _HEADER.finditer(data.decode("utf-8"))]
    candidate = {name: (case.repo / name).read_bytes() for name in sorted(set(names))}
    return {
        "blob": blob,
        "touched": sorted(candidate),
        "candidate": candidate,
        "manifest": {name: casebuild._sha(data) for name, data in candidate.items()},
    }


def _seal(exp_dir: Path, facts: dict, base: str, brief: str, diffs: list, extra: dict) -> None:
    """The evidence folder as the earlier review wrote it: diff copies, candidate files, the order, evidence.json."""
    folder = exp_dir / "evidence"
    for path in diffs:
        (folder / "diff").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, folder / "diff" / Path(path).name)
    for name, data in facts["candidate"].items():
        (folder / "candidate" / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / "candidate" / name).write_bytes(data)
    (folder / "order.txt").write_bytes(brief.encode("utf-8"))
    operation.write_json(
        folder / "evidence.json",
        {
            "base_revision": base,
            "source_manifest": facts["manifest"],
            "diff_files": [Path(d).name for d in diffs],
            "order_file": "order.txt",
        }
        | extra,
    )


def _call_of(result: dict, rin: dict, call_id: str, run_id: str) -> dict:
    """The call entry of a run file from a review result: isolation status, parsed findings, unparsable answer."""
    status, reason = result["run_status"], result["abort_reason"]
    record = result["start_record"]
    if record is not None:  # no probe binds an operation: the hashes are the call's own, violations and gaps decide
        ctx = {"isolation_hash": record.get("isolation_hash"), "recipes": {operation.ARM: record.get("recipe_version")}}
        status, reason = pipeline._isolation_status(ctx, result, operation.ARM)
    found, problems = parse_operation_findings(result["text"], call_id) if result["text"] is not None else ([], [])
    for f in found:
        f["run_id"] = run_id
    if status == "completed" and problems:
        status, reason = "invalid", f"unparsable answer: {len(problems)} problem line(s)"
    return {
        "role": None,
        "call_id": call_id,
        "reviewer_input": rin,
        "review_result": result,
        "status": status,
        "abort_reason": reason,
        "findings": found,
        "problems": problems,
    }


def stage_operation(
    case: OperationBase, text=ANSWER, upto="result", package="P3c", round_=1, title=TITLE, **result_changes
) -> dict:
    """Write an operation experiment to disk as the removed ``operation.review`` did, without a review: the same files,
    fields and sums, in the same order (plan first, then evidence, the experiment and case rows, the staged call, the
    result rows under the experiment lock, the run file last). Calls go through the module ``operation``
    (``write_json``, ``record``, ``_book``, ``ledger.append``), so a test can end the process at any of those writes
    by patching them.

    ``upto="start"`` ends after the experiment and case rows (a review that never returned); ``"result"`` books the
    answer ``text`` of a scripted reviewer (``result_changes`` change its review result, see ``make_result``).
    Returns ``experiment_id``, ``run_id``, ``status``, ``reason``, ``findings``, ``verdict``."""
    s = cfg.load_settings(case.project)
    brief, diffs = case.brief.read_text(encoding="utf-8"), [Path(case.diff)]
    base, workdir = case.c1, Path(case.repo).resolve()
    facts = _facts(case, diffs)
    op_id = datetime.now(UTC).strftime("op-%Y%m%dT%H%M%SZ-") + secrets.token_hex(3)
    area = cfg.area_of(s["areas"], facts["touched"])
    rin = {
        "case_id": op_id,
        "arm": operation.ARM,
        "title": title,
        "task": brief,
        "diff": "(the diff files are named in the order above)",
        "instructions": INSTRUCTIONS[operation.ARM],
    }
    exp_dir = experiment_dir(s, op_id)
    job = operation._job(
        op_id, area, casebuild._sha(json.dumps(rin, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    )
    plan = {
        "experiment_id": op_id,
        "comparison_kind": "operation",
        "package": package,
        "round": round_,
        "title": title,
        "base_revision": base,
        "workdir": str(workdir),
        "timeout_s": s["reviewer"].get("timeout_s", 0),
        "arms": [operation.ARM],
        "repetitions": 1,
        "written_at": pipeline._now(),
        "case_classes": [],
        "reviewer": pipeline._reviewer_info(s["reviewer"]),
        "cli_version": None,
        "isolation_hash": None,
        "recipes": {},
        "jobs": [job],
    }
    operation.write_json(exp_dir / "plan.json", plan)
    s["ledger_path"].parent.mkdir(parents=True, exist_ok=True)
    _seal(
        exp_dir,
        facts,
        base,
        brief,
        diffs,
        {
            "project": s["project"] or case.project.resolve().name,
            "repo": s["repo"],
            "area": area,
            "title": title,
            "task": title,
        },
    )
    operation.record(
        s,
        exp_dir,
        new_record(
            "experiment",
            experiment_id=op_id,
            comparison_kind="operation",
            metric="review_quality",
            primary_metric="acceptance_rate",
            metric_basis="operation",
            constraints={"package": package, "round": round_},
            variants=[operation.ARM],
            planned_runs=1,
        ),
    )
    operation.record(
        s,
        exp_dir,
        new_record(
            "case",
            case_id=op_id,
            case_version="1",
            project=s["project"] or case.project.resolve().name,
            repo=s["repo"],
            base_revision=base,
            source_manifest=facts["manifest"],
            diff_hash=casebuild._sha(facts["blob"]),
            task=title,
            size=casebuild._changed_lines(facts["blob"].decode("utf-8")),
            area=area,
        ),
    )
    if upto == "start":
        return {"experiment_id": op_id, "run_id": job["run_id"]}
    call_id = f"{job['run_id']}__general__t1"
    reviewer = ScriptedReviewer(lambda *a: {"text": text} | result_changes)
    result = reviewer.review(
        rin, None, exp_dir / "raw" / call_id, {"comparison_kind": "operation", "workdir": str(workdir)}
    )
    call = _call_of(result, rin, call_id, job["run_id"])
    state = job_state(job, [call], 1)
    path = exp_dir / "runs" / f"{job['run_id']}.json"
    operation.write_json(exp_dir / "raw" / call_id / "call.json", call)  # what a resumed booking needs
    with operation._lock(exp_dir):
        operation._repair_index(s, exp_dir, [])
        operation._book(s, exp_dir, plan, [call], state, path)
        operation.write_json(path, operation._run_file(plan, [call], state))
    return {
        "experiment_id": op_id,
        "run_id": job["run_id"],
        "status": state[0],
        "reason": state[1],
        "findings": len(call["findings"]) if state[0] != "invalid" and usable(call) else 0,
        "verdict": operation_verdict(result["text"]),
    }


def python_program() -> str:
    return sys.executable


def settle_child(project: str, folder: str, n: str) -> None:
    """A closer process of the concurrency test (R2-8). It waits at a start barrier (the ready files of both closers),
    then runs ``settle_aborted``; every step of the experiment lock is stamped in ``<folder>/stamps-<n>.jsonl``
    (``want`` before asking, ``enter`` once held, ``leave`` before letting go). It holds the lock 1 s before closing,
    so a second closer that asks meanwhile must wait."""
    import contextlib
    import time

    from modelledger import operation, settings

    folder, real = Path(folder), operation._lock

    def stamp(event):
        with open(folder / f"stamps-{n}.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": event, "t": time.time()}) + "\n")

    @contextlib.contextmanager
    def lock(exp_dir):
        stamp("want")
        with real(exp_dir):
            stamp("enter")
            time.sleep(1.0)
            yield
            stamp("leave")

    operation._lock = lock
    (folder / f"ready-{n}").write_text("ready", encoding="utf-8")
    deadline = time.monotonic() + 60
    while not all((folder / f"ready-{m}").exists() for m in ("1", "2")):
        if time.monotonic() > deadline:
            raise SystemExit("start barrier: the other closer never came")
        time.sleep(0.005)
    print(operation.settle_aborted(settings.load_settings(project), 0))
