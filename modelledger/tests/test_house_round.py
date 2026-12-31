"""Tests for modelledger.house_round: house rounds of ModelQuorum into project ledgers (package M3, A1 to A12; package
M1c, A13 and A14).

The evidence under ``fixtures/house_rounds`` are copies of real rounds (round files, the original run-log lines of
every seat, the results ``<seat>.ask.json`` of the panel folder), private paths replaced and the texts of the findings
exchanged for neutral examples: L4 code rounds 14 and 15 (pair A), L4 plan rounds 2 and 3 (pair B) and code round 8,
attempts w1 (void) and w3 (pair C). Every test works on a copy in a temporary folder; the session record is the
stand-in ``fake_sitzungsbeleg.py``.
"""

import json
import math
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from modelledger import contracts, ledger, mq_result
from modelledger import house_round as hr
from modelledger.__main__ import main

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE / "fixtures" / "house_rounds"
FAKE = HERE / "fixtures" / "fake_sitzungsbeleg.py"
STEMS = [["ml-l4-code-", "House", "L4", "code"], ["ml-l4-plan-", "House", "L4", "plan"]]
R14, R15 = "ml-l4-code-r14-w1", "ml-l4-code-r15-w1"
R14_CODEX, R14_VIBE = "mq-20261207T174653062Z-d7a4e36e", "mq-20261207T174653097Z-e7d37178"
R14_01 = R14_CODEX + "-f001"
PANEL_R14 = "mqp-20261207T174653057Z-d44e6dd8"
PLAN_R2, PLAN_R3 = "ml-l4-plan-r2", "ml-l4-plan-r3"
GUEST_R2, GUEST_R3 = "01a24c00-734f-74b2-adfa-57cc95022100", "01a24c04-6924-78c3-8bf9-5c2d166c770d"


def log_line(path: Path, run_id: str) -> dict:
    for line in path.read_text(encoding="utf-8").splitlines():
        if json.loads(line)["run_id"] == run_id:
            return json.loads(line)
    raise KeyError(run_id)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ev = self.root / "evidence"
        shutil.copytree(EVIDENCE, self.ev)
        self.rounds = self.ev / "rounds"
        self.home = self.root / "home"
        self.home.mkdir()
        self.calls = []
        self.lookup = {}
        self.settings()

    def settings(self, **link):
        table = self.root / "table.json"
        table.write_text(json.dumps({"lookup": self.lookup}), encoding="utf-8")
        link = link or {
            "command": [sys.executable, str(FAKE), "--table", str(table), "--log", str(self.root / "lookups.jsonl")]
        }
        (self.home / hr.SETTINGS_FILE).write_text(
            json.dumps(
                {
                    "panel_dir": str(self.ev / "panel"),
                    "runs_log": str(self.ev / "runs.jsonl"),
                    "stems": STEMS,
                    "session_link": link,
                }
            ),
            encoding="utf-8",
        )

    def configure(self, **settings):
        self.edit_json(self.home / hr.SETTINGS_FILE, lambda d: d.update(settings))

    def catalog(self, *ids):
        path = self.root / "classes.json"
        path.write_text(json.dumps({"classes": [{"id": i} for i in ids]}), encoding="utf-8")
        self.configure(defect_classes=str(path))

    def link(self, **ids):
        self.lookup = ids
        self.settings()

    def runner(self, code=1):
        def run(argv, timeout, *extra):
            self.calls.append(argv)
            return code, "", ""

        return run

    def imp(self, stem, runner=None, **kw):
        return hr.import_round(self.home, self.rounds / f"{stem}-runde.json", runner or self.runner(), **kw)

    def ledger_file(self, project="House"):
        return self.home / hr.LEDGER_DIR / f"{project}.jsonl"

    def rows(self, project="House", kind=None):
        rows = ledger.read_records(self.ledger_file(project))
        return [r for r in rows if kind is None or r["record_type"] == kind]

    def one(self, kind, **match):
        hits = [r for r in self.rows(kind=kind) if all(r.get(k) == v for k, v in match.items())]
        self.assertEqual(len(hits), 1, (kind, match))
        return hits[0]

    def edit_json(self, path: Path, change):
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def clone(self, src: str, dst: str, tag: str, round_file_only=False, later=False) -> dict:
        """A copy of attempt ``src`` as ``dst``: new panel id, run ids and finding ids, own log lines and results;
        ``later``: its runs started two days after those of ``src`` (times of the log lines)."""
        data = json.loads((self.rounds / f"{src}-runde.json").read_text(encoding="utf-8"))
        swap = {data["panel_id"]: data["panel_id"][:-8] + tag * 8}
        for rev in data["reviewers"]:
            swap[rev["run_id"]] = rev["run_id"][:-8] + tag * 8
        swap[src] = dst

        def apply(text):
            for a, b in swap.items():
                text = text.replace(a, b)
            return text

        (self.rounds / f"{dst}-runde.json").write_text(
            apply(json.dumps(data, ensure_ascii=False, indent=2)), encoding="utf-8"
        )
        if not round_file_only:
            (self.ev / "panel" / dst).mkdir()
            for rev in data["reviewers"]:
                ask = (self.ev / "panel" / src / f"{rev['id']}.ask.json").read_text(encoding="utf-8")
                (self.ev / "panel" / dst / f"{rev['id']}.ask.json").write_text(apply(ask), encoding="utf-8")
                line = apply(json.dumps(log_line(self.ev / "runs.jsonl", rev["run_id"]), ensure_ascii=False))
                if later:
                    line = line.replace('"2026-12-07T', '"2026-12-09T')
                with open(self.ev / "runs.jsonl", "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
        return swap


def observed(log: dict, key: str):
    value = log["run"][key]
    return value["value"] if value["state"] == "observed" else None


class A1Fields(Base):
    def test_seats_and_attempts_match_the_source(self):
        self.assertEqual(self.imp(R14)["state"], "new")
        self.assertEqual(self.imp(R15)["state"], "new")
        self.assertEqual(ledger.verify(self.ledger_file()), [])
        expected = {R14: (14, "escalate", 14, "REVISE"), R15: (15, "approved", 0, "APPROVED")}
        seats = 0
        for stem, (round_, panel_state, panel_exit, verdict) in expected.items():
            source = json.loads((self.rounds / f"{stem}-runde.json").read_text(encoding="utf-8"))
            exp = self.one("experiment", experiment_id=source["panel_id"])
            self.assertEqual(
                (exp["project"], exp["package"], exp["gate"], exp["round"], exp["attempt"], exp["stem"]),
                ("House", "L4", "code", round_, 1, stem),
            )
            self.assertEqual(
                (exp["panel_state"], exp["panel_exit_code"], exp["round_verdict"]), (panel_state, panel_exit, verdict)
            )
            self.assertEqual((source["panel_state"], source["panel_exit_code"]), (panel_state, panel_exit))
            self.assertEqual(exp["input"]["base"], source["review_state"]["base"])
            self.assertEqual(
                exp["input"]["changes"],
                [
                    {"path": c["path"], "kind": c["kind"], "sha256": c["sha256"]}
                    for c in source["review_state"]["changes"]
                ],
            )
            self.assertEqual(
                exp["input"]["context"],
                [{"path": c["target"], "sha256": c["sha256"]} for c in source["review_state"]["context"]],
            )
            self.assertEqual(
                (exp["schema_version"], exp["origin"]), (contracts.HOUSE_SCHEMA_VERSION, {"state": "unknown"})
            )
            for rev in source["reviewers"]:
                seats += 1
                run, log = self.one("run", run_id=rev["run_id"]), log_line(self.ev / "runs.jsonl", rev["run_id"])
                self.assertEqual(log["format_version"], 6)
                usage = {
                    k: observed(log, k)
                    for k in ("input_tokens", "output_tokens", "cached_input_tokens", "cache_creation_input_tokens")
                }  # not the import's constant
                abort = log["abort_reason"]["value"] if log["abort_reason"]["state"] == "observed" else None
                guest = "missing" if not log["session_id"] else "not_supported" if rev["tool"] == "vibe" else "pending"
                self.assertEqual(
                    {
                        k: run[k]
                        for k in (
                            "panel_id",
                            "seat",
                            "reviewer_provider",
                            "reviewer_model",
                            "role",
                            "quorum_state",
                            "verdict",
                            "exit_code",
                            "duration_ms",
                            "usage",
                            "abort_reason",
                            "session_ref",
                            "guest_state",
                            "origin",
                            "started_at",
                            "finished_at",
                        )
                    },
                    {
                        "panel_id": source["panel_id"],
                        "seat": rev["id"],
                        "reviewer_provider": f"modelquorum-{rev['tool']}",
                        "reviewer_model": rev["model"],
                        "role": rev["role"],
                        "quorum_state": log["state"],
                        "verdict": rev["verdict"],
                        "exit_code": rev["exit_code"],
                        "duration_ms": observed(log, "guest_duration_ms"),
                        "usage": usage if any(v is not None for v in usage.values()) else None,
                        "abort_reason": abort,
                        "session_ref": log["session_id"],
                        "guest_state": guest,
                        "origin": {"state": "unknown"},
                        "started_at": observed(log, "started_at"),
                        "finished_at": observed(log, "ended_at"),
                    },
                    rev["run_id"],
                )
        self.assertEqual(seats, 4)
        self.assertEqual(
            self.one("run", run_id=R14_CODEX)["usage"]["output_tokens"],
            log_line(self.ev / "runs.jsonl", R14_CODEX)["run"]["output_tokens"]["value"],
        )
        self.assertEqual(len(self.rows(kind="finding")), 3)

    def test_quorum_state_comes_from_the_log_line(self):
        self.edit_json(self.rounds / f"{R14}-runde.json", lambda d: d["reviewers"][0].update(state="other"))
        self.imp(R14)
        self.assertEqual(
            self.one("run", run_id=R14_CODEX)["quorum_state"], log_line(self.ev / "runs.jsonl", R14_CODEX)["state"]
        )

    def test_format_4_takes_session_and_abort_reason_from_the_result(self):
        """In format 4 the log line carries neither the guest session nor the abort reason, so both come from the
        result. The round is the real one of format 6, its log lines and results rewritten to format 4."""
        source = json.loads((self.rounds / f"{R15}-runde.json").read_text(encoding="utf-8"))
        runs = {rev["tool"]: rev["run_id"] for rev in source["reviewers"]}
        self.assertEqual(set(runs), {"codex", "vibe"})

        def older(data, keys):
            data["format_version"] = 4
            for key in keys:
                del data[key]

        log, lines = self.ev / "runs.jsonl", []
        for line in log.read_text(encoding="utf-8").splitlines():
            data = json.loads(line)
            if data["run_id"] in runs.values():
                older(data, mq_result.LOG_KEYS_FROM_5)
            lines.append(json.dumps(data, ensure_ascii=False))
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        panel = self.ev / "panel" / R15
        session = json.loads((panel / "codex.ask.json").read_text(encoding="utf-8"))["session_id"]
        self.assertTrue(session)
        for rev in source["reviewers"]:
            self.edit_json(panel / f"{rev['id']}.ask.json", lambda d: older(d, mq_result.ASK_KEYS_FROM_5))
        self.imp(R15)
        self.assertEqual(self.one("run", run_id=runs["codex"])["session_ref"], session)
        self.assertEqual(self.one("run", run_id=runs["vibe"])["abort_reason"], "turn_limit")

    def test_cache_creation_alone_is_usage(self):
        log = self.ev / "runs.jsonl"
        lines = []
        for line in log.read_text(encoding="utf-8").splitlines():
            data = json.loads(line)
            if data["run_id"] == R14_CODEX:
                for key in hr.USAGE_KEYS:
                    data["run"][key] = {"state": "not_supported", "value": None}
                data["run"]["cache_creation_input_tokens"] = {"state": "observed", "value": 2790}
            lines.append(json.dumps(data, ensure_ascii=False))
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.imp(R14)
        run = self.one("run", run_id=R14_CODEX)
        self.assertEqual(
            run["usage"],
            {
                "input_tokens": None,
                "output_tokens": None,
                "cached_input_tokens": None,
                "cache_creation_input_tokens": 2790,
            },
        )
        self.assertNotIn("usage", run["status"])


class A2Durchstich(Base):
    def test_report_leads_from_round_and_seat_to_the_session_record(self):
        # the two recorded Codex session rows (neutralized copies of the session record), not a table made here
        sessions = [json.loads(x) for x in (self.ev / "sitzung.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(sessions), 2)
        table = self.root / "sessions-table.json"
        table.write_text(json.dumps({"sessions": str(self.ev / "sitzung.jsonl")}), encoding="utf-8")
        self.settings(
            command=[sys.executable, str(FAKE), "--table", str(table), "--log", str(self.root / "lookups.jsonl")]
        )
        for stem in (PLAN_R2, PLAN_R3):
            self.assertEqual(hr.import_round(self.home, self.rounds / f"{stem}-runde.json")["state"], "new")
        text = hr.report(self.home, "House")
        r2, r3 = text.index("ml-l4-plan-r2,"), text.index("ml-l4-plan-r3,")
        for stem, verdict, part in ((PLAN_R2, "REVISE", text[r2:r3]), (PLAN_R3, "APPROVED", text[r3:])):
            exp = self.one("experiment", stem=stem)
            codex = self.one("run", experiment_id=exp["experiment_id"], seat="codex")
            row = [s for s in sessions if s["sitzung_id"] == codex["session_ref"]]
            self.assertEqual(len(row), 1, stem)
            self.assertEqual((codex["guest_state"], row[0]["quelle"]), ("linked", "codex"))
            self.assertTrue(
                codex["started_at"].replace("Z", "+00:00")
                <= row[0]["start"]
                <= row[0]["ende"]
                <= codex["finished_at"].replace("Z", "+00:00"),
                (stem, codex["started_at"], row[0]),
            )
            self.assertIn(f"seat codex (voting): {verdict}, guest linked {row[0]['sitzung_id']}", part)
            self.assertEqual(
                self.one("run", experiment_id=exp["experiment_id"], seat="vibe")["guest_state"], "not_supported"
            )
        self.assertNotEqual(*[s["sitzung_id"] for s in sessions])
        lookups = [json.loads(x) for x in (self.root / "lookups.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(lookups and all(c["command"] == "nachschlagen" for c in lookups))

    def test_vibe_with_a_record_already_there_is_linked(self):
        vibe_guest = log_line(self.ev / "runs.jsonl", R14_VIBE)["session_id"]
        self.link(**{vibe_guest: 0})
        hr.import_round(self.home, self.rounds / f"{R14}-runde.json")
        self.assertEqual(self.one("run", run_id=R14_VIBE)["guest_state"], "linked")
        self.assertEqual(self.one("run", run_id=R14_CODEX)["guest_state"], "pending")


class A3Attempts(Base):
    def test_void_and_two_attempts_of_round_8(self):
        swap = self.clone("ml-l4-code-r8-w3", "ml-l4-code-r8-w4", "4")
        self.assertEqual(self.imp("ml-l4-code-r8-w1")["state"], "void")
        self.assertEqual(self.imp("ml-l4-code-r8-w3")["state"], "new")
        self.assertEqual(self.imp("ml-l4-code-r8-w4")["state"], "new")
        void = self.one("experiment", stem="ml-l4-code-r8-w1")
        self.assertEqual(
            (void["attempt_kind"], void["panel_id"], void["void_reasons"]),
            ("void_attempt", None, ["panel_usage_error"]),
        )
        self.assertEqual([r for r in self.rows() if r.get("experiment_id") == void["experiment_id"]], [void])
        w3, w4 = self.one("experiment", stem="ml-l4-code-r8-w3"), self.one("experiment", stem="ml-l4-code-r8-w4")
        self.assertEqual((w3["round"], w3["attempt"], w4["round"], w4["attempt"]), (8, 3, 8, 4))
        self.assertNotEqual(w3["panel_id"], w4["panel_id"])
        runs3 = {r["run_id"] for r in self.rows(kind="run") if r["experiment_id"] == w3["experiment_id"]}
        runs4 = {r["run_id"] for r in self.rows(kind="run") if r["experiment_id"] == w4["experiment_id"]}
        self.assertEqual(len(runs3), 2)
        self.assertEqual(runs4, {swap[r] for r in runs3})
        total = 0
        for stem, exp in (("ml-l4-code-r8-w3", w3), ("ml-l4-code-r8-w4", w4)):
            source = json.loads((self.rounds / f"{stem}-runde.json").read_text(encoding="utf-8"))
            for rev in source["reviewers"]:
                ask = json.loads((self.ev / "panel" / stem / f"{rev['id']}.ask.json").read_text(encoding="utf-8"))
                want = [item["finding_id"] for item in (ask["findings"] or {}).get("items") or []]
                booked = [f["finding_id"] for f in self.rows(kind="finding") if f["run_id"] == rev["run_id"]]
                self.assertEqual(booked, want, (stem, rev["id"]))
                self.assertIn(rev["run_id"], runs3 if exp is w3 else runs4)
                total += len(want)
        self.assertGreater(total, 0)
        self.assertEqual(len(self.rows(kind="finding")), total)
        before = self.ledger_file().read_bytes()
        for stem in ("ml-l4-code-r8-w1", "ml-l4-code-r8-w3", "ml-l4-code-r8-w4"):
            self.assertEqual(self.imp(stem)["state"], "known")
        self.assertEqual(self.ledger_file().read_bytes(), before)


class A4Twice(Base):
    def test_second_import_is_already_read_in(self):
        self.assertEqual(self.imp(R14)["state"], "new")
        before = self.ledger_file().read_bytes()
        done = self.imp(R14)
        self.assertEqual((done["state"], done["written"]), ("known", 0))
        self.assertEqual(self.ledger_file().read_bytes(), before)

    def test_cli_says_already_read_in_with_exit_0(self):
        self.settings(command=[sys.executable, str(FAKE)])
        args = ["import-round", "--file", str(self.rounds / f"{R14}-runde.json"), "--home", str(self.home)]
        with redirect_stdout(first := StringIO()):
            self.assertEqual(main(args), 0)
        self.assertIn(f"{R14}: booked, project House, 6 rows written", first.getvalue())
        with redirect_stdout(second := StringIO()):
            self.assertEqual(main(args), 0)
        self.assertIn(f"{R14}: already read in, project House, 0 rows written", second.getvalue())
        self.assertNotIn("booked", second.getvalue())


class A5Verdicts(Base):
    def test_round_15_vibe_without_verdict_and_round_14_guests(self):
        self.imp(R15)
        vibe = self.one("run", seat="vibe")
        self.assertEqual(
            (vibe["verdict"], vibe["guest_state"], vibe["session_ref"], vibe["run_status"]),
            (None, "missing", None, "failed"),
        )
        self.assertEqual((vibe["usage"], vibe["status"]["usage"]), (None, "not_observed"))
        self.assertEqual(vibe["abort_reason"], "turn_limit")
        self.assertEqual(self.one("experiment")["round_verdict"], "APPROVED")
        self.imp(R14)
        vibe14 = self.one("run", run_id=R14_VIBE)
        self.assertEqual(
            (vibe14["guest_state"], vibe14["session_ref"]),
            ("not_supported", log_line(self.ev / "runs.jsonl", R14_VIBE)["session_id"]),
        )
        self.assertEqual(self.one("run", run_id=R14_CODEX)["guest_state"], "pending")

    def test_advisory_revise_does_not_count_and_missing_voting_verdict_is_null(self):
        def advisory_revise(d):
            d["reviewers"][1]["verdict"] = "REVISE"

        self.clone(R15, "ml-l4-code-r15-w2", "2")
        self.edit_json(self.rounds / "ml-l4-code-r15-w2-runde.json", advisory_revise)
        self.imp("ml-l4-code-r15-w2")
        self.assertEqual(self.one("experiment", stem="ml-l4-code-r15-w2")["round_verdict"], "APPROVED")

        def voting_without(d):
            d["reviewers"][0]["verdict"] = None

        self.clone(R15, "ml-l4-code-r15-w3", "3")
        self.edit_json(self.rounds / "ml-l4-code-r15-w3-runde.json", voting_without)
        self.imp("ml-l4-code-r15-w3")
        self.assertIsNone(self.one("experiment", stem="ml-l4-code-r15-w3")["round_verdict"])


class A6Conflicts(Base):
    def assert_conflict(self, stem, reason_part=""):
        before = self.ledger_file().read_bytes() if self.ledger_file().exists() else None
        done = self.imp(stem)
        self.assertEqual(done["state"], "conflict", done)
        self.assertIn(reason_part, done["reason"])
        self.assertEqual(self.ledger_file().read_bytes() if self.ledger_file().exists() else None, before)
        if before is not None:
            self.assertEqual(ledger.verify(self.ledger_file()), [])

    def test_changed_round_file(self):
        self.imp(R14)
        self.edit_json(self.rounds / f"{R14}-runde.json", lambda d: d.update(panel_state="approved"))
        self.assert_conflict(R14, "changed evidence")

    def test_changed_finding_text(self):
        self.imp(R14)
        self.edit_json(
            self.ev / "panel" / R14 / "codex.ask.json", lambda d: d["findings"]["items"][0].update(text="other")
        )
        self.assert_conflict(R14)

    def test_changed_guest_id_in_the_log_line(self):
        self.imp(R14)
        log = self.ev / "runs.jsonl"
        log.write_text(
            log.read_text(encoding="utf-8").replace(
                log_line(log, R14_CODEX)["session_id"], "00000000-0000-0000-0000-000000000000"
            ),
            encoding="utf-8",
        )
        self.assert_conflict(R14)

    def test_changed_reasons_of_a_void_attempt(self):
        self.imp("ml-l4-code-r8-w1")
        self.edit_json(self.rounds / "ml-l4-code-r8-w1-runde.json", lambda d: d.update(reasons=["other"]))
        self.assert_conflict("ml-l4-code-r8-w1")

    def test_same_panel_under_another_project(self):
        self.imp(R14)
        self.edit_json(
            self.rounds / f"{R14}-runde.json", lambda d: d.update(project="Other", package="L4", gate="code")
        )
        self.assert_conflict(R14, "assignment conflict")
        self.assertFalse(self.ledger_file("Other").exists())

    def test_void_stem_later_with_a_panel(self):
        self.imp("ml-l4-code-r8-w1")
        self.clone("ml-l4-code-r8-w3", "ml-l4-code-r8-w1x", "9")
        src = self.rounds / "ml-l4-code-r8-w1x-runde.json"
        data = json.loads(src.read_text(encoding="utf-8"))
        data["stem"] = "ml-l4-code-r8-w1"
        shutil.move(self.ev / "panel" / "ml-l4-code-r8-w1x", self.ev / "panel" / "ml-l4-code-r8-w1")
        (self.rounds / "ml-l4-code-r8-w1-runde.json").write_text(json.dumps(data), encoding="utf-8")
        src.unlink()
        self.assert_conflict("ml-l4-code-r8-w1", "booked as another attempt")

    def test_swapped_result_on_first_import(self):
        shutil.copyfile(self.ev / "panel" / R15 / "codex.ask.json", self.ev / "panel" / R14 / "codex.ask.json")
        self.assert_conflict(R14, "result run_id")
        self.assertFalse(self.ledger_file().exists())


class A7CatchUp(Base):
    def test_trigger_then_catch_up(self):
        for stem in list(p.name for p in self.rounds.iterdir()):
            if not stem.startswith("ml-l4-plan-"):
                (self.rounds / stem).unlink()
        self.settings(command=[sys.executable, str(FAKE)])
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "modelledger",
                "import-round",
                "--file",
                str(self.rounds / f"{PLAN_R2}-runde.json"),
                "--home",
                str(self.home),
            ],
            capture_output=True,
            text=True,
            cwd=HERE.parents[1],
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        exp = self.one("experiment", stem=PLAN_R2)
        self.assertEqual((exp["attempt"], exp["status"]["attempt"]), (None, "not_observed"))
        before = self.ledger_file().read_bytes()
        counted = hr.import_rounds(self.home, self.rounds)
        self.assertEqual((counted["counts"]["known"], counted["counts"]["new"]), (1, 1))
        self.assertEqual(self.ledger_file().read_bytes(), before)
        applied = hr.import_rounds(self.home, self.rounds, apply=True, runner=self.runner())
        self.assertEqual((applied["counts"]["known"], applied["counts"]["new"]), (1, 1))
        self.assertTrue(self.ledger_file().read_bytes().startswith(before))
        after = self.ledger_file().read_bytes()
        hr.import_rounds(self.home, self.rounds, apply=True, runner=self.runner())
        self.assertEqual(self.ledger_file().read_bytes(), after)

    def test_counts_tell_missing_evidence_from_a_stopped_booking(self):
        (self.ev / "panel" / R15 / "vibe.ask.json").unlink()

        def stop(row):
            if row["record_type"] == "run":
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.imp(R14, _after_append=stop)
        counts = hr.import_rounds(self.home, self.rounds)["counts"]
        self.assertEqual((counts["incomplete"], counts["partial"]), (1, 1))

    def test_apply_with_missing_evidence_ends_with_exit_5(self):
        (self.ev / "panel" / R15 / "vibe.ask.json").unlink()
        self.settings(command=[sys.executable, str(FAKE)])
        with redirect_stdout(out := StringIO()):
            self.assertEqual(main(["import-rounds", "--dir", str(self.rounds), "--home", str(self.home), "--apply"]), 5)
        self.assertIn(f"{R15}-runde.json: incomplete", out.getvalue())
        with redirect_stdout(StringIO()):
            self.assertEqual(main(["import-rounds", "--dir", str(self.rounds), "--home", str(self.home)]), 0)

    def test_preview_counts_as_apply_books(self):
        for name in [p.name for p in self.rounds.iterdir()]:
            if not name.startswith(R14):
                (self.rounds / name).unlink()
        twin = "ml-l4-code-r21-w1"  # another stem with the panel of R14
        data = json.loads((self.rounds / f"{R14}-runde.json").read_text(encoding="utf-8"))
        data["stem"] = twin
        (self.rounds / f"{twin}-runde.json").write_text(json.dumps(data), encoding="utf-8")
        shutil.copytree(self.ev / "panel" / R14, self.ev / "panel" / twin)
        preview = hr.import_rounds(self.home, self.rounds)
        self.assertFalse(self.ledger_file().exists())
        applied = hr.import_rounds(self.home, self.rounds, apply=True, runner=self.runner())
        self.assertEqual(preview["counts"], applied["counts"])
        self.assertEqual((preview["counts"]["new"], preview["counts"]["conflict"]), (1, 1))
        self.assertEqual([d[:2] for d in preview["details"]], [d[:2] for d in applied["details"]])


class A8Atomic(Base):
    def test_two_imports_at_the_same_time(self):
        self.settings(command=[sys.executable, str(FAKE)])
        argv = [
            sys.executable,
            "-m",
            "modelledger",
            "import-round",
            "--file",
            str(self.rounds / f"{R14}-runde.json"),
            "--home",
            str(self.home),
        ]
        procs = [
            subprocess.Popen(argv, cwd=HERE.parents[1], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            for _ in range(2)
        ]
        done = [p.communicate(timeout=120) for p in procs]
        self.assertEqual([p.returncode for p in procs], [0, 0], done)
        self.assertEqual(len(self.rows(kind="experiment")), 1)
        self.assertEqual(len(self.rows()), 1 + 2 + 3)
        self.assertEqual(ledger.verify(self.ledger_file()), [])

    def test_stop_after_the_attempt_row(self):
        self.imp(PLAN_R2)
        chain = self.ledger_file().read_bytes()

        def stop(row):
            if row["record_type"] == "experiment":
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.imp(R14, _after_append=stop)
        self.assertEqual(self.imp(R14)["state"], "partial")
        self.assertEqual(len([r for r in self.rows() if PANEL_R14 in (r.get("experiment_id"), r.get("panel_id"))]), 3)
        self.assertEqual(len([r for r in self.rows() if str(r.get("run_id")).startswith("mq-20261207T1746")]), 5)
        self.assertTrue(self.ledger_file().read_bytes().startswith(chain))
        self.assertEqual(ledger.verify(self.ledger_file()), [])
        self.assertEqual(self.imp(R14)["state"], "known")

    def test_stop_inside_a_line_of_the_same_attempt(self):
        self.imp(PLAN_R2)
        expected = {
            hr.key_of(r) for r in hr.rows(hr.gather(hr.load_home(self.home), self.rounds / f"{R14}-runde.json"))
        }
        self.assertEqual(len(expected), 6)
        prefix = []

        def stop(row):  # after the attempt row and the first seat: the next line of R14 is cut in its middle
            if row["record_type"] == "run":
                prefix.append(self.ledger_file().read_bytes())
                with open(self.ledger_file(), "ab") as handle:
                    handle.write(b'{"record_type":"finding","finding_id":"' + R14_01.encode() + b'","hal')
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.imp(R14, _after_append=stop)
        self.assertFalse(self.ledger_file().read_bytes().endswith(b"\n"))
        self.assertEqual(self.imp(R14)["state"], "partial")
        self.assertTrue(self.ledger_file().read_bytes().startswith(prefix[0]))
        booked = [
            hr.key_of(r)
            for r in self.rows()
            if r.get("experiment_id") == PANEL_R14
            or str(r.get("run_id")).startswith(("mq-20261207T174653062Z", "mq-20261207T174653097Z"))
        ]
        self.assertEqual(sorted(booked), sorted(expected))
        self.assertEqual(ledger.verify(self.ledger_file()), [])
        self.assertEqual(self.imp(R14)["state"], "known")


class A9Assessment(Base):
    def assign(self, fid, assessment, reason, duplicate_of=None):
        return {
            "finding_id": fid,
            "defect_id": None,
            "assessment": assessment,
            "duplicate_of": duplicate_of,
            "decided_by": "main session",
            "reason": reason,
        }

    CLAIM = "The code resolves the path relative to the process folder."
    COUNTER = '$list = Join-Path $Root "scripts\\repo-liste.json"'

    def test_pending_confirmed_repair_rejected_and_duplicate(self):
        vibe_refuted = R14_VIBE + "-f002"

        def claim(d):  # the test copy carries the concrete claim the counter-evidence refutes
            for item in d["findings"]["items"]:
                if item["finding_id"] == vibe_refuted:
                    item["text"] = self.CLAIM

        self.edit_json(self.ev / "panel" / R14 / "vibe.ask.json", claim)
        # the follow-up round (a copy of R14, run two days later) is read in first: older is the evidence, not the
        # import
        swap = self.clone(R14, "ml-l4-code-r16-w1", "6", later=True)
        self.imp("ml-l4-code-r16-w1")
        self.imp(R14)
        imported = self.ledger_file().read_bytes()
        finding = self.one("finding", finding_id=R14_01)
        self.assertEqual((finding["assessment"], finding["status"]["assessment"]), (None, "not_observed"))
        self.assertEqual(
            (finding["level"], finding["file"], finding["line_from"], finding["seat"], finding["role"]),
            ("MUST", "scripts/tests/test-check-defect-classes.ps1", 852, "codex", "voting"),
        )
        self.assertEqual((finding["severity"], finding["status"]["severity"]), (None, "not_observed"))
        self.assertIn(
            f"{R14_01} MUST scripts/tests/test-check-defect-classes.ps1 line:852: assessment pending",
            hr.report(self.home, "House"),
        )
        vibe_fixed = R14_VIBE + "-f001"
        self.assertEqual(self.one("finding", finding_id=vibe_refuted)["text"], self.CLAIM)
        reason = (
            f"counter-evidence: line 200 builds the path under Root ({self.COUNTER}); this contradicts the "
            f"claim '{self.CLAIM}'"
        )
        hr.assess(
            self.home,
            "House",
            [
                self.assign(R14_01, "confirmed", "comment contradicts the mutant measurement R13"),
                self.assign(vibe_fixed, "confirmed", "exit-2 list lacks root missing"),
                self.assign(vibe_refuted, "rejected", reason),
            ],
            "2026-12-07T20:00:00+01:00",
        )
        repo = self.root / "repo"
        (repo / "scripts" / "tests").mkdir(parents=True)
        for name in ("scripts/check-defect-classes.ps1", "scripts/tests/test-check-defect-classes.ps1"):
            (repo / name).write_text("P6", encoding="utf-8")
        refs = {
            "patch_ref": "file:scripts/check-defect-classes.ps1",
            "test_ref": "scripts/tests/test-check-defect-classes.ps1",
        }
        hr.repair(
            self.home,
            "House",
            {"repair_id": "rep-r14-01", "finding_id": R14_01, **refs, "test_evidence": "P6 green"},
            repo,
        )
        hr.repair(
            self.home,
            "House",
            {"repair_id": "rep-vibe-1", "finding_id": vibe_fixed, **refs, "test_evidence": "reviewed"},
            repo,
        )
        with self.assertRaises(hr.HouseRoundError):
            hr.repair(
                self.home,
                "House",
                {"repair_id": "rep-x", "finding_id": vibe_refuted, **refs, "test_evidence": "-"},
                repo,
            )
        with self.assertRaises(hr.HouseRoundError):
            hr.repair(
                self.home,
                "House",
                {"repair_id": "rep-y", "finding_id": R14_01, "source_run_id": R14_VIBE, **refs, "test_evidence": "-"},
                repo,
            )
        repairs = self.rows(kind="repair")
        self.assertEqual(
            {(r["finding_id"], r["source_run_id"]) for r in repairs}, {(R14_01, R14_CODEX), (vibe_fixed, R14_VIBE)}
        )
        self.assertEqual(
            {r["finding_id"]: (r["patch_ref"], r["test_ref"], r["test_evidence"]) for r in repairs},
            {
                R14_01: (refs["patch_ref"], refs["test_ref"], "P6 green"),
                vibe_fixed: (refs["patch_ref"], refs["test_ref"], "reviewed"),
            },
        )
        latest = hr._latest(self.rows())
        self.assertEqual(
            (latest[vibe_refuted]["assessment"], latest[vibe_refuted]["assessment_reason"]), ("rejected", reason)
        )
        self.assertIn(self.COUNTER, latest[vibe_refuted]["assessment_reason"])
        self.assertIn(self.CLAIM, latest[vibe_refuted]["assessment_reason"])
        self.assertTrue(self.ledger_file().read_bytes().startswith(imported))
        # an older repair row without finding_id (schema 1.0) stays valid
        old = contracts.new_record(
            "repair",
            repair_id="rep-old",
            source_run_id=R14_CODEX,
            patch_ref="p",
            test_ref="t",
            test_evidence="e",
            regressions=0,
            acceptance="accepted",
            human_minutes=None,
            defect_class=None,
            observation_days=None,
            recurrence_evidence=None,
        )
        ledger.append(self.ledger_file(), old)
        self.assertEqual(ledger.verify(self.ledger_file()), [])
        # the same finding again in the follow-up round: two occurrences, one counted case
        again = swap[R14_CODEX] + "-f001"
        before = len(hr.cases(self.rows()))
        with self.assertRaises(hr.HouseRoundError):  # the original is not younger than its repetition
            hr.assess(self.home, "House", [self.assign(R14_01, "confirmed", "x", duplicate_of=again)], "t")
        hr.assess(
            self.home,
            "House",
            [self.assign(again, "confirmed", "same as R14-01", duplicate_of=R14_01)],
            "2026-12-07T21:00:00+01:00",
        )
        self.assertEqual(hr._latest(self.rows())[again]["duplicate_of"], R14_01)
        found = hr.cases(self.rows())
        self.assertEqual(found[R14_01], [R14_01, again])
        self.assertNotIn(again, found)
        self.assertEqual(len(found), before - 1)
        self.assertEqual(sum(len(v) for v in found.values()), len(hr._latest(self.rows())))
        with self.assertRaises(hr.HouseRoundError):
            hr.assess(self.home, "House", [self.assign(vibe_refuted, "unclear", " ")], "t")
        with self.assertRaises(hr.HouseRoundError):  # the same run gives no order between its findings
            hr.assess(self.home, "House", [self.assign(vibe_refuted, "rejected", "x", duplicate_of=vibe_fixed)], "t")
        unknown = swap[R14_CODEX]  # an unknown start of the repetition gives no order either (every time is < inf)
        with (
            self.assertRaises(hr.HouseRoundError),
            mock.patch.object(
                hr, "_run_start", side_effect=lambda run: math.inf if run.get("run_id") == unknown else 1.0
            ),
        ):
            hr.assess(self.home, "House", [self.assign(again, "confirmed", "x", duplicate_of=R14_01)], "t")
        for field in ("patch_ref", "test_ref", "test_evidence"):  # a fix needs its patch and test evidence as text
            with self.subTest(field=field), self.assertRaises(hr.HouseRoundError):
                hr.repair(
                    self.home,
                    "House",
                    {"repair_id": "rep-z", "finding_id": R14_01, **refs, "test_evidence": "green", field: " "},
                    repo,
                )
        self.assertEqual(ledger.verify(self.ledger_file()), [])
        text = hr.report(self.home, "House")
        self.assertIn(
            f"{R14_01} MUST scripts/tests/test-check-defect-classes.ps1 line:852: confirmed, repair rep-r14-01", text
        )
        self.assertIn(f"{again} MUST", text)
        self.assertIn(f"duplicate of {R14_01}", text)
        self.assertIn("findings 6, cases 5", text)


class A10Unassigned(Base):
    def test_unknown_stem_goes_to_unassigned(self):
        swap = self.clone(R14, "xx-other-r1-w1", "7")
        self.assertEqual(self.imp("xx-other-r1-w1")["project"], "unassigned")
        panel = swap[PANEL_R14]
        unassigned = ledger.read_records(self.ledger_file("unassigned"))
        self.assertEqual([r["experiment_id"] for r in unassigned if r["record_type"] == "experiment"], [panel])
        exp = [r for r in unassigned if r["record_type"] == "experiment"][0]
        self.assertEqual((exp["project"], exp["package"], exp["gate"]), ("unassigned", None, None))
        others = [p for p in (self.home / hr.LEDGER_DIR).iterdir() if p.suffix == ".jsonl" and p.stem != "unassigned"]
        self.assertEqual(others, [])


class A11Offline(Base):
    def test_cli_import_without_network_model_or_guest(self):
        """The normal command line import of R14 with the network shut and the session record not reachable: every
        process start is recorded; one that is not the lookup of the session record fails the test."""
        self.settings(command=[str(self.root / "no-such-session-record")])
        starts, unexpected, real_popen = [], [], subprocess.Popen

        def watched(argv, *args, **kwargs):
            starts.append(list(argv))
            if list(argv[:2]) != [str(self.root / "no-such-session-record"), "nachschlagen"]:
                unexpected.append(list(argv))
                raise AssertionError(f"unexpected process start: {argv}")
            return real_popen(argv, *args, **kwargs)

        def no_network(*args, **kwargs):
            unexpected.append(("network", args))
            raise OSError("network shut by the test")

        with (
            mock.patch.object(subprocess, "Popen", watched),
            mock.patch.object(socket.socket, "connect", no_network),
            mock.patch.object(socket, "create_connection", no_network),
            redirect_stdout(out := StringIO()),
        ):
            code = main(["import-round", "--file", str(self.rounds / f"{R14}-runde.json"), "--home", str(self.home)])
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(unexpected, [])
        self.assertEqual(len(starts), 2)  # one lookup per seat with a guest id (Codex and Vibe of R14)
        self.assertIn(f"{R14}: booked, project House, 6 rows written", out.getvalue())
        self.assertEqual(len(self.rows()), 6)
        self.assertEqual(ledger.verify(self.ledger_file()), [])
        codex = self.one("run", run_id=R14_CODEX)
        self.assertEqual(
            (codex["guest_state"], codex["session_ref"]),
            ("pending", log_line(self.ev / "runs.jsonl", R14_CODEX)["session_id"]),
        )
        self.assertEqual(self.one("run", run_id=R14_VIBE)["guest_state"], "not_supported")

    def test_default_program_missing(self):
        self.settings(command=[str(self.root / "no-such-program")])
        self.assertEqual(hr.import_round(self.home, self.rounds / f"{R14}-runde.json")["state"], "new")
        self.assertEqual(self.one("run", run_id=R14_CODEX)["guest_state"], "pending")


class A12Places(Base):
    def test_line_range_section_and_no_place(self):
        self.imp(R14)
        self.imp(PLAN_R2)
        rng = self.one("finding", finding_id=R14_VIBE + "-f001")
        self.assertEqual(
            (rng["line_from"], rng["line_to"], rng["section"], rng["location"]),
            (203, 204, None, "scripts/check-defect-classes.ps1 line:203-204"),
        )
        sec = self.one("finding", finding_id="mq-20261206T153707114Z-fe204e13-f002")
        self.assertEqual((sec["line_from"], sec["section"]), (None, "Prüfschritte"))
        self.assertTrue(sec["location"].endswith("section:Prüfschritte"))
        swap = self.clone(R14, "ml-l4-code-r17-w1", "5")

        def no_place(d):
            for item in d["findings"]["items"]:
                item.update(file=None, line=None, section=None)

        self.edit_json(self.ev / "panel" / "ml-l4-code-r17-w1" / "codex.ask.json", no_place)
        self.imp("ml-l4-code-r17-w1")
        bare = self.one("finding", finding_id=swap[R14_CODEX] + "-f001")
        self.assertEqual(
            (bare["file"], bare["line_from"], bare["line_to"], bare["section"], bare["location"]),
            (None, None, None, None, None),
        )
        self.assertEqual(bare["status"]["line_from"], "not_observed")


class Contract(unittest.TestCase):
    def test_house_rows_only_in_a_house_round(self):
        run = contracts.new_record(
            "run",
            house=True,
            run_id="r",
            seat="codex",
            role="voting",
            verdict="REVISE",
            guest_state="pending",
            origin={"state": "unknown"},
        )
        body = dict(run, written_at="t", prev_hash="0" * 64, line_hash="a" * 64)
        self.assertEqual([e for e in contracts.validate_record(body, "house_round") if "null only" not in e], [])
        self.assertTrue(any("house_round" in e for e in contracts.validate_record(body, "operation")))
        old = dict(body, schema_version=contracts.SCHEMA_VERSION)
        self.assertTrue(any("unknown field" in e for e in contracts.validate_record(old, "house_round")))
        bad = dict(body, verdict="MAYBE")
        self.assertTrue(any("verdict: unknown value" in e for e in contracts.validate_record(bad, "house_round")))

    def test_old_rows_stay_valid(self):
        for name, example in contracts.EXAMPLES.items():
            self.assertEqual(contracts.validate_record(example, "course"), [], name)

    def test_house_repair_needs_finding_id(self):
        rep = contracts.new_record(
            "repair", house=True, repair_id="x", source_run_id="r", patch_ref="p", test_ref="t", test_evidence="e"
        )
        body = dict(rep, written_at="t", prev_hash="0" * 64, line_hash="a" * 64)
        self.assertEqual(body["status"]["finding_id"], "not_observed")
        self.assertIn("finding_id: house repair requires a finding id", contracts.validate_record(body, "house_round"))
        self.assertIn(
            "finding_id: house repair requires a finding id",
            contracts.validate_record(dict(body, finding_id=" ", status={}), "house_round"),
        )
        good = dict(body, finding_id="f", status={k: v for k, v in body["status"].items() if k != "finding_id"})
        self.assertEqual([e for e in contracts.validate_record(good, "house_round") if "null only" not in e], [])
        del body["finding_id"]
        self.assertTrue(any("finding_id: required" in e for e in contracts.validate_record(body, "house_round")))

    def test_house_round_experiment_needs_schema_1_1_or_1_2(self):
        exp = contracts.new_record("experiment", house=True, experiment_id="e", comparison_kind="house_round")
        body = dict(exp, written_at="t", prev_hash="0" * 64, line_hash="a" * 64)
        old = {k: v for k, v in body.items() if k not in contracts.HOUSE_FIELDS["experiment"]}
        old["schema_version"] = contracts.SCHEMA_VERSION
        old["status"] = {k: v for k, v in body["status"].items() if k in old}
        self.assertIn(
            "comparison_kind: house_round requires schema_version 1.1 or 1.2",
            contracts.validate_record(old, "house_round"),
        )
        self.assertIn(
            "schema_version: expected '1.0', '1.1' or '1.2' (1.1 and 1.2: house rounds only)",
            contracts.validate_record(dict(body, schema_version="2.0"), "house_round"),
        )


class Booking(Base):
    def test_duplicate_key_within_an_attempt_is_a_conflict(self):
        def twice(d):
            d["findings"]["items"].append(dict(d["findings"]["items"][0]))

        self.edit_json(self.ev / "panel" / R14 / "codex.ask.json", twice)
        done = self.imp(R14)
        self.assertEqual((done["state"], done["written"]), ("conflict", 0))
        self.assertIn("duplicate key within the attempt", done["reason"])
        self.assertFalse(self.ledger_file().exists())

    def test_every_row_is_checked_before_the_ledger_changes(self):
        self.imp(PLAN_R2)
        before = self.ledger_file().read_bytes()
        self.edit_json(self.rounds / f"{R14}-runde.json", lambda d: d["reviewers"][1].update(role="boss"))
        with self.assertRaises(ledger.LedgerError):
            self.imp(R14)
        self.assertEqual(self.ledger_file().read_bytes(), before)
        self.edit_json(self.rounds / f"{R14}-runde.json", lambda d: d["reviewers"][1].update(role="advisory"))
        self.assertEqual(self.imp(R14)["state"], "new")
        self.assertEqual(ledger.verify(self.ledger_file()), [])

    def test_a_tail_cut_inside_a_utf8_character_is_cut_and_booked_on(self):
        self.imp(PLAN_R2)
        chain = self.ledger_file().read_bytes()
        with open(self.ledger_file(), "ab") as handle:
            handle.write(b'{"record_type":"finding","section":"Pr' + "ü".encode()[:1])
        self.assertEqual(self.imp(R14)["state"], "new")
        self.assertTrue(self.ledger_file().read_bytes().startswith(chain))
        self.assertEqual(ledger.verify(self.ledger_file()), [])

    def test_project_names_of_one_ledger_file_are_a_conflict(self):
        self.imp(R14)
        self.edit_json(
            self.rounds / f"{R15}-runde.json", lambda d: d.update(project="house", package="L4", gate="code")
        )
        done = self.imp(R15)
        self.assertEqual((done["state"], done["written"]), ("conflict", 0))
        self.assertIn("same ledger", done["reason"])

    def test_two_seats_with_one_run_id_are_a_conflict(self):
        def same(d):
            d["reviewers"][1]["run_id"] = d["reviewers"][0]["run_id"]

        self.edit_json(self.rounds / f"{R14}-runde.json", same)
        done = self.imp(R14)
        self.assertEqual(done["state"], "conflict")
        self.assertIn("duplicate run_id", done["reason"])
        with redirect_stdout(StringIO()):
            self.assertEqual(
                main(["import-round", "--file", str(self.rounds / f"{R14}-runde.json"), "--home", str(self.home)]), 4
            )

    def test_two_different_log_lines_of_one_run_are_a_conflict(self):
        self.imp(R14)
        before = self.ledger_file().read_bytes()
        other = log_line(self.ev / "runs.jsonl", R14_CODEX)
        other["session_id"] = "00000000-0000-0000-0000-000000000000"
        with open(self.ev / "runs.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(other, ensure_ascii=False) + "\n")
        done = self.imp(R14)
        self.assertEqual(done["state"], "conflict")
        self.assertIn("conflicting log lines", done["reason"])
        self.assertEqual(self.ledger_file().read_bytes(), before)

    def test_preview_runs_the_row_check_of_the_booking(self):
        for name in [p.name for p in self.rounds.iterdir()]:
            if name != f"{R14}-runde.json":
                (self.rounds / name).unlink()
        self.edit_json(self.rounds / f"{R14}-runde.json", lambda d: d["reviewers"][1].update(role="boss"))
        preview = hr.import_rounds(self.home, self.rounds)
        applied = hr.import_rounds(self.home, self.rounds, apply=True, runner=self.runner())
        self.assertEqual((preview["counts"]["invalid"], preview["counts"]["new"]), (1, 0))
        self.assertEqual(preview["counts"], applied["counts"])
        self.assertFalse(self.ledger_file().exists() and self.ledger_file().read_bytes())
        with redirect_stdout(StringIO()):
            self.assertEqual(main(["import-rounds", "--dir", str(self.rounds), "--home", str(self.home), "--apply"]), 1)

    def test_a_stem_that_leads_out_of_the_panel_folder_is_incomplete(self):
        data = json.loads((self.rounds / f"{R14}-runde.json").read_text(encoding="utf-8"))
        data["stem"] = ".."
        (self.rounds / "..-runde.json").write_text(json.dumps(data), encoding="utf-8")
        for name in ("codex.ask.json", "vibe.ask.json"):  # the results lie in the parent of the panel folder
            shutil.copyfile(self.ev / "panel" / R14 / name, self.ev / name)
        done = hr.import_round(self.home, self.rounds / "..-runde.json", self.runner())
        self.assertEqual((done["state"], done["written"]), ("incomplete", 0), done)
        self.assertIn("stem", done["reason"])
        self.assertFalse((self.home / hr.LEDGER_DIR).exists() and any((self.home / hr.LEDGER_DIR).iterdir()))

    def test_a_log_line_with_an_escaped_run_id_is_the_same_run(self):
        other = log_line(self.ev / "runs.jsonl", R14_CODEX)
        other["session_id"] = "00000000-0000-0000-0000-000000000000"
        other["run_id"] = "@run_id@"
        text = json.dumps(other, ensure_ascii=False).replace('"@run_id@"', '"\\u006d' + R14_CODEX[1:] + '"')
        self.assertEqual(json.loads(text)["run_id"], R14_CODEX)
        self.assertNotIn(R14_CODEX, text)
        with open(self.ev / "runs.jsonl", "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
        done = self.imp(R14)
        self.assertEqual((done["state"], done["written"]), ("conflict", 0), done)
        self.assertIn("conflicting log lines", done["reason"])
        self.assertFalse(self.ledger_file().exists())

    def test_a_foreign_log_line_cut_inside_a_utf8_character_is_skipped(self):
        log = self.ev / "runs.jsonl"
        evidence = log.read_bytes()
        cut = b'{"run_id":"mq-20261208T090000000Z-00000000","note":"Pr' + "ü".encode()[:1] + b"\n"
        log.write_bytes(cut + evidence)  # a foreign run, its line cut inside a character, before the lines of R14
        done = self.imp(R14)
        self.assertEqual((done["state"], done["written"]), ("new", 6), done)
        self.assertEqual(ledger.verify(self.ledger_file()), [])

    def test_package_and_gate_of_the_round_file_win_over_the_table(self):
        self.edit_json(self.rounds / f"{R14}-runde.json", lambda d: d.update(gate="plan"))
        self.assertEqual(self.imp(R14)["state"], "new")
        exp = self.one("experiment", stem=R14)
        self.assertEqual((exp["project"], exp["package"], exp["gate"]), ("House", "L4", "plan"))
        self.clone(R15, "xx-other-r1-w1", "7")
        self.edit_json(self.rounds / "xx-other-r1-w1-runde.json", lambda d: d.update(package="P9", gate="code"))
        self.assertEqual(self.imp("xx-other-r1-w1")["project"], "unassigned")
        exp = [r for r in ledger.read_records(self.ledger_file("unassigned")) if r["record_type"] == "experiment"][0]
        self.assertEqual((exp["project"], exp["package"], exp["gate"]), ("unassigned", "P9", "code"))

    def test_a_seat_without_tool_is_incomplete(self):
        self.edit_json(self.rounds / f"{R14}-runde.json", lambda d: d["reviewers"][0].pop("tool"))
        done = self.imp(R14)
        self.assertEqual((done["state"], done["written"]), ("incomplete", 0), done)
        self.assertIn("codex: missing tool", done["reason"])
        self.assertFalse(self.ledger_file().exists())
        self.assertEqual(self.calls, [])

    def test_preview_keeps_the_name_of_an_invalid_round_free(self):
        for name in [p.name for p in self.rounds.iterdir()]:
            if name not in (f"{R14}-runde.json", f"{R15}-runde.json"):
                (self.rounds / name).unlink()
        self.edit_json(self.rounds / f"{R14}-runde.json", lambda d: d["reviewers"][1].update(role="boss"))
        self.edit_json(self.rounds / f"{R15}-runde.json", lambda d: d.update(project="house"))
        preview = hr.import_rounds(self.home, self.rounds)
        applied = hr.import_rounds(self.home, self.rounds, apply=True, runner=self.runner())
        self.assertEqual([d[:2] for d in preview["details"]], [d[:2] for d in applied["details"]])
        self.assertEqual(preview["counts"], applied["counts"])
        self.assertEqual((preview["counts"]["invalid"], preview["counts"]["new"]), (1, 1))

    def test_a_torn_tail_is_cut_only_after_the_check(self):
        self.imp(PLAN_R2)
        with open(self.ledger_file(), "ab") as handle:
            handle.write(b'{"record_type":"experiment","half')
        torn = self.ledger_file().read_bytes()
        self.edit_json(self.rounds / f"{R14}-runde.json", lambda d: d["reviewers"][1].update(role="boss"))
        with self.assertRaises(ledger.LedgerError):
            self.imp(R14)
        self.assertEqual(self.ledger_file().read_bytes(), torn)


HOST = "h1-" + "ab12cd34" * 4
OBSERVED = {
    "state": "observed",
    "tool": "claude",
    "session_id": "0f1e2d3c-aaaa-4bbb-8ccc-123456789abc",
    "source": "CLAUDE_CODE_SESSION_ID",
    "host": HOST,
    "host_label": "build-a",
}
GIVEN = {
    "state": "given",
    "tool": "codex",
    "session_id": "01a2b3c4-d5e6-7f80-9a1b-2c3d4e5f6a7b",
    "source": "option",
    "host": None,
    "host_label": None,
}
UNKNOWN_FULL = {
    "state": "unknown",
    "tool": None,
    "session_id": None,
    "source": None,
    "host": HOST,
    "host_label": "build-a",
}
SHORT_UNKNOWN = {"state": "unknown"}
# The origin the helper writes into the result file of a seat: plausible, and unlike every origin a test gives to a log
# line, so that a run row taking its origin from the result instead of the log line fails.
ASK_SIDE = {
    "state": "given",
    "tool": "vibe",
    "session_id": "ask-side-only",
    "source": "option",
    "host": None,
    "host_label": None,
}
NEW_STEM = "ml-l4-code-r15-w2"


class A13Origin(Base):
    """Format 7 and the origin (package M1c): the run row takes the origin of its log line, the attempt row the origin
    of the round file; ``unknown`` is always the short form; an implausible origin in the round file is incomplete."""

    def seats_of(self, stem):
        data = json.loads((self.rounds / f"{stem}-runde.json").read_text(encoding="utf-8"))
        return {rev["id"]: rev["run_id"] for rev in data["reviewers"]}

    def format_7(self, stem, origins):
        """Result and log line of the seats named in ``origins`` (seat -> origin) become format 7: the log line gets
        that origin, the result file gets ``ASK_SIDE`` (another plausible one)."""
        for seat, run_id in self.seats_of(stem).items():
            if seat not in origins:
                continue
            self.edit_json(
                self.ev / "panel" / stem / f"{seat}.ask.json", lambda d: d.update(format_version=7, origin=ASK_SIDE)
            )
            log = self.ev / "runs.jsonl"
            lines = []
            for line in log.read_text(encoding="utf-8").splitlines():
                data = json.loads(line)
                if data["run_id"] == run_id:
                    data.update(format_version=7, origin=origins[seat])
                lines.append(json.dumps(data, ensure_ascii=False))
            log.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def round_origin(self, stem, origin):
        self.edit_json(self.rounds / f"{stem}-runde.json", lambda d: d.update(origin=origin))

    def attempt(self, origins, round_origin="absent"):
        self.clone(R15, NEW_STEM, "2")
        self.format_7(NEW_STEM, origins)
        if round_origin != "absent":
            self.round_origin(NEW_STEM, round_origin)
        return self.seats_of(NEW_STEM)

    def test_p3_two_seats_in_format_7_book_their_origin(self):
        seats = self.attempt({"codex": OBSERVED, "vibe": GIVEN})
        for seat in ("codex", "vibe"):
            self.assertEqual(log_line(self.ev / "runs.jsonl", seats[seat])["format_version"], 7)
        done = self.imp(NEW_STEM)
        self.assertEqual((done["state"], done["written"]), ("new", 3), done)
        self.assertEqual(self.one("run", run_id=seats["codex"])["origin"], OBSERVED)
        self.assertEqual(self.one("run", run_id=seats["vibe"])["origin"], GIVEN)
        self.assertEqual(self.one("experiment", stem=NEW_STEM)["origin"], SHORT_UNKNOWN)
        self.assertEqual(ledger.verify(self.ledger_file()), [])
        before = self.ledger_file().read_bytes()
        self.assertEqual(self.imp(NEW_STEM)["state"], "known")
        self.assertEqual(self.ledger_file().read_bytes(), before)

    def test_p3_mixed_formats_book_the_round_origin_and_each_seat_its_own(self):
        seats = self.attempt({"codex": OBSERVED}, round_origin=GIVEN)
        self.assertEqual(log_line(self.ev / "runs.jsonl", seats["vibe"])["format_version"], 6)
        self.assertEqual(self.imp(NEW_STEM)["state"], "new")
        self.assertEqual(self.one("experiment", stem=NEW_STEM)["origin"], GIVEN)  # the round file, not a seat
        self.assertEqual(self.one("run", run_id=seats["codex"])["origin"], OBSERVED)
        self.assertEqual(self.one("run", run_id=seats["vibe"])["origin"], SHORT_UNKNOWN)  # format 6: exactly this
        self.assertEqual(ledger.verify(self.ledger_file()), [])
        self.assertEqual(self.imp(NEW_STEM)["state"], "known")

    def test_p3_format_6_log_line_with_a_foreign_origin_stays_unknown(self):
        seats = self.attempt({})
        log = self.ev / "runs.jsonl"
        lines = []
        for line in log.read_text(encoding="utf-8").splitlines():
            data = json.loads(line)
            if data["run_id"] == seats["vibe"]:
                data["origin"] = OBSERVED
            lines.append(json.dumps(data, ensure_ascii=False))
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertEqual(self.imp(NEW_STEM)["state"], "new")
        self.assertEqual(self.one("run", run_id=seats["vibe"])["origin"], SHORT_UNKNOWN)

    def test_p3_unknown_with_a_host_is_the_short_form_in_both_rows(self):
        seats = self.attempt({"codex": UNKNOWN_FULL, "vibe": UNKNOWN_FULL}, round_origin=UNKNOWN_FULL)
        self.assertEqual(self.imp(NEW_STEM)["state"], "new")
        self.assertEqual(self.one("experiment", stem=NEW_STEM)["origin"], SHORT_UNKNOWN)
        for run_id in seats.values():
            self.assertEqual(self.one("run", run_id=run_id)["origin"], SHORT_UNKNOWN)
        self.assertEqual(ledger.verify(self.ledger_file()), [])

    def test_p3_a_missing_origin_field_is_unknown(self):
        self.attempt({})
        self.assertNotIn("origin", json.loads((self.rounds / f"{NEW_STEM}-runde.json").read_text(encoding="utf-8")))
        self.assertEqual(self.imp(NEW_STEM)["state"], "new")
        self.assertEqual(self.one("experiment", stem=NEW_STEM)["origin"], SHORT_UNKNOWN)

    def test_p3_an_implausible_round_origin_is_incomplete_and_books_nothing(self):
        bad = (
            None,
            [],
            "observed",
            5,
            {"state": "observed"},
            {**OBSERVED, "tool": "gemini"},
            {**UNKNOWN_FULL, "tool": "claude"},
            {**OBSERVED, "session_id": ""},
            {**OBSERVED, "extra": 1},
        )
        for origin in bad:
            self.attempt({}, round_origin=origin)
            done = self.imp(NEW_STEM)
            self.assertEqual((done["state"], done["written"]), ("incomplete", 0), (origin, done))
            self.assertIn("origin", done["reason"])
            self.assertFalse(self.ledger_file().exists(), origin)
            (self.rounds / f"{NEW_STEM}-runde.json").unlink()
            shutil.rmtree(self.ev / "panel" / NEW_STEM)

    def test_p3_an_implausible_round_origin_of_a_void_attempt_is_incomplete(self):
        void = "ml-l4-code-r8-w1"
        self.round_origin(void, {**OBSERVED, "tool": "gemini"})
        done = self.imp(void)
        self.assertEqual((done["state"], done["written"]), ("incomplete", 0), done)
        self.assertIn("origin.tool", done["reason"])
        self.assertFalse(self.ledger_file().exists())

    def test_p3_a_void_attempt_books_a_plausible_round_origin(self):
        void = "ml-l4-code-r8-w1"
        self.round_origin(void, OBSERVED)
        self.assertEqual(self.imp(void)["state"], "void")
        self.assertEqual(self.one("experiment", stem=void)["origin"], OBSERVED)
        self.assertEqual(ledger.verify(self.ledger_file()), [])

    def test_p3_an_implausible_log_origin_of_a_seat_is_incomplete(self):
        self.attempt({"codex": {**OBSERVED, "source": None}})
        done = self.imp(NEW_STEM)
        self.assertEqual((done["state"], done["written"]), ("incomplete", 0), done)
        self.assertIn("origin.source", done["reason"])
        self.assertFalse(self.ledger_file().exists())

    def test_p3_counts_of_the_catch_up_name_the_implausible_round(self):
        self.attempt({}, round_origin={**OBSERVED, "state": "seen"})
        counts = hr.import_rounds(self.home, self.rounds)
        details = {name: (state, reason) for name, state, reason in counts["details"]}
        self.assertEqual(details[f"{NEW_STEM}-runde.json"][0], "incomplete")
        self.assertIn("origin.state", details[f"{NEW_STEM}-runde.json"][1])
        self.assertEqual(counts["counts"]["incomplete"], 1)

    def test_ledger_origin_forms(self):
        self.assertEqual(hr.ledger_origin(None), SHORT_UNKNOWN)
        self.assertEqual(hr.ledger_origin(UNKNOWN_FULL), SHORT_UNKNOWN)
        self.assertEqual(hr.ledger_origin(OBSERVED), OBSERVED)
        self.assertIsNot(hr.ledger_origin(OBSERVED), OBSERVED)
        self.assertEqual(hr.ledger_origin(GIVEN), GIVEN)


class A14ContractOrigin(unittest.TestCase):
    """P5: ``verify`` of house rows and their ``origin``."""

    def written(self, origin, parent_origin=SHORT_UNKNOWN):
        """A ledger of a valid parent experiment, a run of that parent and a second experiment; the run and the second
        experiment carry ``origin``, so each row type is checked against a valid reference."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        rows = [
            contracts.new_record(
                "experiment", house=True, experiment_id="parent", comparison_kind="house_round", origin=parent_origin
            ),
            contracts.new_record("run", house=True, run_id="r", experiment_id="parent", origin=origin),
            contracts.new_record(
                "experiment", house=True, experiment_id="e", comparison_kind="house_round", origin=origin
            ),
        ]
        path, prev, lines = Path(tmp.name) / "ledger.jsonl", contracts.GENESIS_HASH, []
        for row in rows:
            entry = dict(row, written_at="2026-12-08T10:00:00+00:00", prev_hash=prev)
            entry["line_hash"] = prev = contracts.compute_line_hash(entry)
            lines.append(json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n")
        path.write_text("".join(lines), encoding="utf-8", newline="\n")
        return ledger.verify(path)

    def test_accepted_forms(self):
        for origin in (SHORT_UNKNOWN, OBSERVED, GIVEN, {**OBSERVED, "host": None, "host_label": None}):
            self.assertEqual(self.written(origin), [], origin)

    def test_refused_forms_in_both_row_types(self):
        refused = (
            UNKNOWN_FULL,
            None,
            [],
            "unknown",
            {"state": "observed"},
            {"state": "seen"},
            {**OBSERVED, "tool": "gemini"},
            {**OBSERVED, "session_id": None},
            {**OBSERVED, "source": ""},
            {**OBSERVED, "host": 3},
            {**OBSERVED, "extra": 1},
            {"state": "unknown", "host": HOST},
        )
        for origin in refused:
            errors = self.written(origin)
            for line in ("line 2", "line 3"):  # the run row (valid parent) and the experiment row
                self.assertTrue(
                    any(
                        e.startswith(line) and "origin: " in e and bool(e.partition("origin: ")[2].strip())
                        for e in errors
                    ),
                    (origin, line, errors),
                )
            self.assertEqual([e for e in errors if "origin: " not in e], [], origin)


if __name__ == "__main__":
    unittest.main()
