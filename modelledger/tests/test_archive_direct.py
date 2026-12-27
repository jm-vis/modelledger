"""Archived runs of the removed direct reviewers (package D): start paths refuse them, the archive stays usable.

The last version with the direct reviewers wrote the runs, plans, probes, ledger rows and start record verdicts. The
English reports were regenerated from that archived evidence. The fixtures stand under ``fixtures/archive_direct``;
every test works on a copy.
"""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modelledger import __main__ as cli
from modelledger import archive_binding, contracts, ledger, pipeline, probes, recheck
from modelledger.tests.fixtures import modelquorum_settings

ARCHIVE = Path(__file__).resolve().parent / "fixtures" / "archive_direct"
MESSAGE = "this reviewer kind was removed, use modelquorum"
KINDS = ("claude", "codex")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, data):
    Path(path).write_text(json.dumps(data), encoding="utf-8", newline="\n")


def tree(root):
    """Every file with its bytes and every folder (``None``)."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None for p in sorted(Path(root).rglob("*"))
    }


def command(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class ArchiveCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp, self.copies = Path(tmp.name), 0
        # the archive needs no reviewer: every way to one fails the test
        patcher = mock.patch.object(pipeline, "make_reviewer", side_effect=AssertionError("a reviewer was started"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def copy(self, kind, switched=False):
        """A fresh copy of an archive; ``switched``: the project already uses modelquorum."""
        self.copies += 1
        root = self.tmp / f"{kind}{self.copies}"
        shutil.copytree(ARCHIVE / kind, root)
        if switched:
            self.use(root / "project", modelquorum_settings())
        return root

    def use(self, project, reviewer):
        settings = read(project / "review-metrics.json")
        settings["reviewer"] = reviewer
        write(project / "review-metrics.json", settings)

    def experiment(self, root, name):
        return root / "project" / "out" / name

    def rows(self, root):
        return ledger.read_records(root / "project" / "out" / "metrics-ledger.jsonl")

    def lay_transcript(self, root, name="exp"):
        """Put the transcript of the failed run where the guest tool would have written it; returns the home."""
        record = read(self.experiment(root, name) / "runs" / "demo-02__l4_diff_only__r1.json")["calls"][0][
            "review_result"
        ]
        path = recheck.transcript_path(record["start_record"]["cwd"], record["session_ref"], root / "home")
        path.parent.mkdir(parents=True)
        shutil.copyfile(root / "transcript.jsonl", path)
        return root / "home"

    def recheck(self, root):
        return recheck.recheck_experiment(root / "project", "exp", references=root / "references", home=root / "home")


class StartPathTests(ArchiveCase):
    """D2: the command line refuses the removed kinds with exit code 2 and writes nothing."""

    def refused(self, project, *args):
        before = tree(project)
        code, _, err = command(*args, "--project", project)
        self.assertEqual(code, 2, err)
        self.assertIn(MESSAGE, err)
        self.assertEqual(tree(project), before)

    def test_start_paths_refuse_a_removed_kind_in_the_settings(self):
        """Functional (D2): run, probe and run --retry-failed with codex_cli or claude_cli in the setting: exit 2 with
        the message, no run folder."""
        for kind in KINDS:
            root = self.copy(kind)
            references = ("--references", root / "references")
            for args in (
                ("run", "--experiment", "new", *references),
                ("probe", *references),
                ("run", "--retry-failed", "exp", *references),
            ):
                with self.subTest(kind=kind, args=args[:2]):
                    self.refused(root / "project", *args)

    def test_an_old_plan_is_never_retried_with_or_without_a_failed_run(self):
        """Functional (D2): old plan of both kinds with the active setting modelquorum: run --retry-failed is always
        exit 2, also without a failed run."""
        for kind in KINDS:
            for experiment, failed in (("exp", True), ("exp-reparse", False)):
                with self.subTest(kind=kind, failed=failed):
                    root = self.copy(kind, switched=True)
                    states = [
                        read(p)["run_status"] for p in (self.experiment(root, experiment) / "runs").glob("*.json")
                    ]
                    self.assertEqual("failed" in states, failed)
                    self.refused(
                        root / "project", "run", "--retry-failed", experiment, "--references", root / "references"
                    )

    def test_another_unknown_kind_stays_an_ordinary_error(self):
        """Functional (D2): any other unknown reviewer kind ends with exit 1 without the message on the removed
        kinds."""
        for args in (("run",), ("probe",), ("run", "--retry-failed", "exp")):
            with self.subTest(args=args):
                root = self.copy("codex")
                self.use(root / "project", {"kind": "gemini_cli"})
                code, _, err = command(*args, "--project", root / "project", "--references", root / "references")
                self.assertEqual(code, 1)
                self.assertNotIn(MESSAGE, err)


class ReportTests(ArchiveCase):
    def test_the_report_of_an_archive_is_the_frozen_one(self):
        """Integration (D3): report creates, with the old and with the changed setting, the frozen report including the
        line on the probes."""
        for kind in KINDS:
            for experiment in ("exp", "exp-reparse"):
                for switched in (False, True):
                    with self.subTest(kind=kind, experiment=experiment, switched=switched):
                        root = self.copy(kind, switched)
                        report = self.experiment(root, experiment) / "report.md"
                        wanted = report.read_bytes()
                        report.unlink()
                        code, _, err = command("report", "--project", root / "project", "--experiment", experiment)
                        self.assertEqual(code, 0, err)
                        self.assertEqual(report.read_bytes(), wanted)
                        self.assertIn("robe", wanted.decode("utf-8"))

    def test_the_start_record_check_gives_the_frozen_verdicts(self):
        """Unit (D3): check_start_record judges valid records, violations and evidence gaps of both old forms as
        frozen."""
        for kind in KINDS:
            verdicts = read(ARCHIVE / kind / "verdicts.json")
            for item in verdicts:
                with self.subTest(kind=kind, name=item["name"]):
                    self.assertEqual(list(probes.check_start_record(item["result"])), item["verdict"])
            seen = {tuple(bool(part) for part in item["verdict"]) for item in verdicts}
            self.assertTrue({(False, False), (True, False), (False, True)} <= seen, seen)
        records = [item["result"].get("start_record") or {} for item in read(ARCHIVE / "codex" / "verdicts.json")]
        self.assertTrue(any(record.get("lock_bound") is False for record in records))


class RereadTests(ArchiveCase):
    """D3: recheck and reparse of an archive, without a reviewer and with the historic reviewer data in the rows."""

    def check_booking(self, root, kind, experiment, before_lines, before_rows):
        """The old index stays, followed by exactly the new rows; the run rows carry the frozen reviewer data."""
        new = self.rows(root)[before_rows:]
        self.assertTrue(new)
        # the recheck books the run, its two findings and the one changed call; the reparse the run and its findings
        wanted = {"exp": ["run", "finding", "finding", "effort"], "exp-reparse": ["run", "finding"]}
        self.assertEqual([row["record_type"] for row in new], wanted.get(experiment, ["run", "finding", "finding"]))
        self.assertEqual(
            read(self.experiment(root, experiment) / "ledger-lines.json"),
            before_lines + [row["line_hash"] for row in new],
        )
        run_rows, wanted = [r for r in new if r["record_type"] == "run"], read(root / "expected.json")[experiment]
        self.assertTrue(run_rows)
        for row in run_rows:
            self.assertEqual({key: row[key] for key in wanted}, wanted)

    def state(self, root, experiment):
        folder = self.experiment(root, experiment)
        return read(folder / "ledger-lines.json"), len(self.rows(root)), (folder / "plan.json").read_bytes()

    def test_recheck_with_the_transcript_supplied_later(self):
        """Integration (D3): a stored Claude run whose transcript was supplied later becomes completed; run file, ledger
        and row index are right, plan.json stays byte-identical."""
        for switched in (False, True):
            with self.subTest(switched=switched):
                root = self.copy("claude", switched)
                self.lay_transcript(root)
                lines, count, plan = self.state(root, "exp")
                result = self.recheck(root)
                self.assertEqual((result["checked"], result["completed"]), (1, 1))
                run = read(self.experiment(root, "exp") / "runs" / "demo-02__l4_diff_only__r1.json")
                self.assertEqual((run["run_status"], run["abort_reason"]), ("completed", None))
                self.assertEqual(self.state(root, "exp")[2], plan)
                self.check_booking(root, "claude", "exp", lines, count)

    def test_reparse_of_an_archive(self):
        """Integration (D3): recheck --reparse reads stored runs of both kinds and a Codex operation run with empty plan
        values again; original and plan stay."""
        operation = next((ARCHIVE / "codex-operation" / "project" / "out").glob("op-*")).name
        for kind, experiment in (("claude", "exp-reparse"), ("codex", "exp-reparse"), ("codex-operation", operation)):
            for switched in (False, True):
                with self.subTest(kind=kind, switched=switched):
                    root = self.copy(kind, switched)
                    runs = self.experiment(root, experiment) / "runs"
                    lines, count, plan = self.state(root, experiment)
                    originals = tree(runs)
                    code, out, err = command(
                        "recheck", "--project", root / "project", "--experiment", experiment, "--reparse"
                    )
                    self.assertEqual(code, 0, err)
                    self.assertIn("1 runs checked", out)
                    added = {k: v for k, v in tree(runs).items() if k not in originals}
                    self.assertEqual({k: v for k, v in tree(runs).items() if k in originals}, originals)
                    self.assertEqual(len(added), 1)
                    self.assertTrue(next(iter(added)).endswith(".p11.json"))
                    self.assertEqual(json.loads(next(iter(added.values())))["run_status"], "completed")
                    self.assertEqual(self.state(root, experiment)[2], plan)
                    self.check_booking(root, kind, experiment, lines, count)


class BindingTests(ArchiveCase):
    """D3: every binding of the plan is checked against the archive before the first write, for recheck and reparse."""

    REVIEWER = {
        "reviewer kind": "kind",
        "reviewer provider": "provider",
        "reviewer model": "model",
        "reviewer effort": "effort",
    }
    JOB = {"area": "other", "case_version": "9", "input_hash": "0" * 64, "reference_version": "9"}

    def targets(self):
        operation = next((ARCHIVE / "codex-operation" / "project" / "out").glob("op-*")).name
        return (
            ("claude", "exp", "recheck"),
            ("claude", "exp-reparse", "reparse"),
            ("codex", "exp-reparse", "reparse"),
            ("codex-operation", operation, "reparse"),
        )

    def act(self, root, experiment, action):
        if action == "recheck":
            return self.recheck(root)
        return recheck.reparse_experiment(root / "project", experiment)

    def refused(self, kind, experiment, action, change, message=""):
        """Refused with the old and with the switched project setting, each on a copy of its own."""
        for switched in (False, True):
            with self.subTest(switched=switched):
                root = self.copy(kind, switched)
                if action == "recheck":
                    self.lay_transcript(root)
                change(self.experiment(root, experiment))
                before, touched = tree(root), AssertionError("a lock or a write before the refusal")
                with (
                    mock.patch.object(recheck, "_lock", side_effect=touched),
                    mock.patch.object(recheck, "write_json", side_effect=touched),
                    mock.patch.object(ledger, "append", side_effect=touched),
                    self.assertRaisesRegex(ValueError, message),
                ):
                    self.act(root, experiment, action)
                self.assertEqual(tree(root), before)

    @staticmethod
    def plan_change(change):
        def apply(folder):
            plan = read(folder / "plan.json")
            change(plan)
            write(folder / "plan.json", plan)

        return apply

    def test_a_changed_reviewer_hash_or_recipe_is_refused(self):
        """Integration (D3): every reviewer value, cli_version, isolation hash and recipe changed one at a time: recheck
        and reparse stop before the first write."""
        for kind, experiment, action in self.targets():
            for name, key in self.REVIEWER.items():
                with self.subTest(kind=kind, action=action, binding=name):
                    self.refused(
                        kind,
                        experiment,
                        action,
                        self.plan_change(lambda plan, key=key: plan["reviewer"].update({key: "other"})),
                        name,
                    )
            for key in ("cli_version", "isolation_hash"):
                with self.subTest(kind=kind, action=action, binding=key):
                    self.refused(
                        kind, experiment, action, self.plan_change(lambda plan, key=key: plan.update({key: "0"})), key
                    )
            with self.subTest(kind=kind, action=action, binding="recipe"):
                self.refused(
                    kind,
                    experiment,
                    action,
                    self.plan_change(lambda plan: plan.update(recipes={arm: "00000000" for arm in plan["arms"]})),
                    "recipe",
                )

    @staticmethod
    def two_arms(folder, unparsable=False):
        """The completed run of demo-01 becomes one of the arm house_context, which has a recipe of its own;
        ``unparsable``: its call was completed by the guest, only the parser could not read the answer."""
        old, new = "demo-01__house_diff_only__r1", "demo-01__house_context__r1"
        plan = json.loads((folder / "plan.json").read_text(encoding="utf-8").replace(old, new))
        job = next(job for job in plan["jobs"] if job["run_id"] == new)
        job["arm"] = "house_context"
        plan["arms"].append("house_context")
        plan["recipes"]["house_context"] = "12345678"
        data = json.loads((folder / "runs" / f"{old}.json").read_text(encoding="utf-8").replace(old, new))
        data["arm"] = "house_context"
        for call in data["calls"]:
            call["review_result"]["start_record"]["recipe_version"] = "12345678"
            call["reviewer_input"]["arm"] = "house_context"
            if unparsable:
                call.update(status="invalid", abort_reason="unparsable answer: 1 problem line(s)")
        job["input_hash"] = archive_binding._archived_input_hash(data, job, False)
        write(folder / "plan.json", plan)
        (folder / "runs" / f"{old}.json").unlink()
        write(folder / "runs" / f"{new}.json", data)

    def test_a_changed_recipe_of_another_arm_is_refused(self):
        """Integration (D3): plan with two arms, only the recipe of the arm not concerned changed: rejected; unchanged
        it is read again."""
        for kind in KINDS:
            with self.subTest(kind=kind, changed=False):
                root = self.copy(kind)
                self.two_arms(self.experiment(root, "exp-reparse"))
                self.assertEqual(self.act(root, "exp-reparse", "reparse")["reparsed"], 1)

            def change(folder):
                self.two_arms(folder)
                self.plan_change(lambda plan: plan["recipes"].update(house_context="00000000"))(folder)

            with self.subTest(kind=kind, changed=True):
                self.refused(kind, "exp-reparse", "reparse", change, "recipe house_context")

    def test_the_recipe_of_another_unparsable_call_is_bound(self):
        """Integration (D3): if the other arm has only a call with a parser error, its recipe stays bound too."""
        for recipe, error in (("12345678", False), ("00000000", True)):
            with self.subTest(recipe=recipe):
                root = self.copy("claude")
                folder = self.experiment(root, "exp-reparse")
                self.two_arms(folder, unparsable=True)
                self.plan_change(lambda plan, recipe=recipe: plan["recipes"].update(house_context=recipe))(folder)
                plan = read(folder / "plan.json")
                job = next(job for job in plan["jobs"] if job["run_id"].startswith("demo-02"))
                data = read(folder / "runs" / f"{job['run_id']}.json")
                with self.assertRaisesRegex(ValueError, "recipe house_context") if error else contextlib.nullcontext():
                    archive_binding.check_archive_binding(
                        recheck.load_settings(root / "project"), plan, folder, [(job, data, data["calls"])]
                    )

    def test_equal_numbers_inside_lists_and_objects_are_the_same(self):
        """Unit (D3): 1 and 1.0 count as equal in lists and objects too, true nowhere as 1."""
        for a, b, equal in (
            ([1], [1.0], True),
            ({"v": [1]}, {"v": [1.0]}, True),
            ([True], [1], False),
            ({"v": True}, {"v": 1}, False),
            ([1], [1, 2], False),
            ({"v": 1}, {"w": 1}, False),
            ([1], "[1]", False),
            (None, None, True),
        ):
            with self.subTest(a=a, b=b):
                self.assertIs(contracts.same(a, b), equal)

    def test_the_recipe_of_every_role_is_bound(self):
        """Unit (D3): in the ensemble each role is compared with its own recipe; a single changed value is rejected."""
        recipes = {"l6_ensemble:security": "a" * 8, "l6_ensemble:pattern": "b" * 8}
        calls = [
            {"role": key.split(":")[1], "review_result": {"start_record": {"recipe_version": value}}}
            for key, value in recipes.items()
        ]
        archive_binding._check_recipes("plan", {"recipes": recipes}, "l6_ensemble", calls, False)
        for key in recipes:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                archive_binding._check_recipes(
                    "plan", {"recipes": recipes | {key: "0" * 8}}, "l6_ensemble", calls, False
                )

    def test_a_changed_job_is_refused(self):
        """Integration (D3): area, case version, input hash and reference version changed in exactly one plan job, also
        in one not concerned: rejected before the first write."""
        for kind, experiment, action in self.targets():
            jobs = read(ARCHIVE / kind / "project" / "out" / experiment / "plan.json")["jobs"]
            for index, job in enumerate(jobs):
                for key, value in self.JOB.items():
                    with self.subTest(kind=kind, action=action, run=job["run_id"], binding=key):
                        self.refused(
                            kind,
                            experiment,
                            action,
                            self.plan_change(
                                lambda plan, index=index, key=key, value=value: plan["jobs"][index].update({key: value})
                            ),
                            key.removesuffix("_version"),
                        )

    def test_another_run_without_calls_does_not_block_the_reparse(self):
        """Integration (D3): another run that ended before its first call has no input; the new reading runs all the
        same, its other job values stay bound."""

        def no_calls(folder):
            path = folder / "runs" / "demo-01__house_diff_only__r1.json"
            data = read(path)
            data.update(calls=[], run_status="aborted", abort_reason="budget", partial=False)
            write(path, data)

        for kind in KINDS:
            with self.subTest(kind=kind):
                root = self.copy(kind)
                no_calls(self.experiment(root, "exp-reparse"))
                self.assertEqual(self.act(root, "exp-reparse", "reparse")["reparsed"], 1)

            def area_too(folder):
                no_calls(folder)
                self.plan_change(lambda plan: plan["jobs"][0].update(area="other"))(folder)

            with self.subTest(kind=kind, area="other"):
                self.refused(kind, "exp-reparse", "reparse", area_too, "area")

    def test_an_emptied_planned_value_is_refused_in_a_course_plan(self):
        """Integration (D3): empty plan values are valid only for operation runs; in the course plan they are a
        deviation."""
        for kind, experiment, action in self.targets()[:3]:
            for key, empty in (("cli_version", None), ("isolation_hash", None), ("recipes", {})):
                with self.subTest(kind=kind, action=action, binding=key):
                    self.refused(
                        kind,
                        experiment,
                        action,
                        self.plan_change(lambda plan, key=key, empty=empty: plan.update({key: empty})),
                    )

    def test_an_old_job_without_area_and_case_version_uses_the_case_row(self):
        """Integration (D3): if area and case_version are missing in the old job, the indexed case row applies; without
        its evidence rejected before the first write."""

        def strip(plan):
            for job in plan["jobs"]:
                del job["area"], job["case_version"]

        for kind, experiment, action in self.targets()[:3]:
            with self.subTest(kind=kind, action=action, evidence=True):
                root = self.copy(kind)
                if action == "recheck":
                    self.lay_transcript(root)
                self.plan_change(strip)(self.experiment(root, experiment))
                done = self.act(root, experiment, action)
                self.assertEqual(done["completed" if action == "recheck" else "reparsed"], 1)

            def without_case_rows(folder):
                self.plan_change(strip)(folder)
                cases = {
                    row["line_hash"]
                    for row in ledger.read_records(folder.parent / "metrics-ledger.jsonl")
                    if row["record_type"] == "case"
                }
                lines = read(folder / "ledger-lines.json")
                write(folder / "ledger-lines.json", [line for line in lines if line not in cases])

            with self.subTest(kind=kind, action=action, evidence=False):
                self.refused(kind, experiment, action, without_case_rows, "no evidence")

    @staticmethod
    def run_change(change):
        """Change every run file of the experiment, the plan stays."""

        def apply(folder):
            for path in (folder / "runs").glob("*.json"):
                data = read(path)
                change(data)
                write(path, data)

        return apply

    def test_a_run_file_that_differs_from_its_ledger_row_is_refused(self):
        """Integration (D3): reported model or recipe changed only in the run file: rejected, otherwise the new row
        would carry the foreign value."""

        def model(data):
            for call in data["calls"]:
                call["review_result"]["model"] = "other"

        def recipe(data):
            for call in data["calls"]:
                call["review_result"]["start_record"]["recipe_version"] = "00000000"

        def session(data):  # the run row takes the first session, so the effort row is the only one to tell
            data["calls"][-1]["review_result"]["usage"] = {"input_tokens": 987654}

        for kind, experiment, action in self.targets():
            for name, change in (("model", model), ("recipe", recipe), ("input_tokens", session)):
                with self.subTest(kind=kind, action=action, binding=name):
                    self.refused(kind, experiment, action, self.run_change(change), name)

    def test_a_changed_head_of_the_run_file_is_refused(self):
        """Integration (D3): a value in the head of the run file changed: rejected, otherwise a .p11.json that
        contradicts itself would be created."""
        for kind, experiment, action in self.targets():
            for key, value in (
                ("case_id", "demo-03"),
                ("run_id", "other"),
                ("arm", "other"),
                ("pair_id", "other"),
                ("repetition", 7),
                ("attempt", 2),
                ("experiment_id", "other"),
            ):
                with self.subTest(kind=kind, action=action, key=key):
                    self.refused(
                        kind,
                        experiment,
                        action,
                        self.run_change(lambda data, key=key, value=value: data.update({key: value})),
                    )

    def test_true_is_not_one(self):
        """Integration (D3): the boolean value true does not count as repetition 1."""
        for kind, experiment, action in self.targets():
            with self.subTest(kind=kind, action=action):
                self.refused(
                    kind,
                    experiment,
                    action,
                    self.plan_change(lambda plan: [job.update(repetition=True) for job in plan["jobs"]]),
                )

    def test_true_is_not_one_in_the_head_of_the_run_file(self):
        """Integration (D3): repetition or attempt in the run file changed from 1 to true: rejected."""
        for kind, experiment, action in self.targets():
            for key in ("repetition", "attempt"):
                with self.subTest(kind=kind, action=action, key=key):
                    self.refused(
                        kind, experiment, action, self.run_change(lambda data, key=key: data.update({key: True})), key
                    )

    def test_true_is_not_one_in_the_present_case_and_reference(self):
        """Unit (D3): if the case or reference version was the number 1, true in the case or reference counts as a
        change, 1.0 does not."""
        job = {
            "run_id": "r",
            "case_id": "a",
            "arm": "x",
            "input_hash": "h",
            "case_version": 1,
            "area": "core",
            "reference_version": 1,
        }
        for version, error in ((1, False), (1.0, False), (True, True)):
            with self.subTest(version=version), mock.patch.object(pipeline, "_input_hash", return_value="h"):
                for check in (
                    lambda v=version: pipeline._check_case_binding(
                        {}, {"a": {"case_version": v, "area": "core"}}, [job], Path("exp")
                    ),
                    lambda v=version: pipeline.check_reference_versions(
                        {"jobs": [job]}, {"a": {"reference_version": v}}
                    ),
                ):
                    with self.assertRaises(ValueError) if error else contextlib.nullcontext():
                        check()

    def test_a_case_id_with_the_retry_suffix_stays_readable(self):
        """Integration (D3): an unchanged archive with the case id demo.t2 is read again; a run file with a foreign name
        suffix is not."""
        for kind in KINDS:
            with self.subTest(kind=kind):
                folder = self.experiment(self.copy(kind), "exp-reparse")
                text = (folder / "plan.json").read_text(encoding="utf-8").replace("demo-02", "demo.t2")
                plan = json.loads(text)
                jobs = {job["run_id"]: job for job in plan["jobs"]}
                old = folder / "runs" / "demo-02__house_diff_only__r1.json"
                new = old.with_name("demo.t2__house_diff_only__r1.json")
                new.write_text(old.read_text(encoding="utf-8").replace("demo-02", "demo.t2"), encoding="utf-8")
                self.assertEqual(recheck._read_run(new, plan, jobs)["case_id"], "demo.t2")
                odd = new.with_name("demo.t2__house_diff_only__r1.t2extra.json")
                shutil.copyfile(new, odd)
                with self.assertRaisesRegex(ValueError, "no job"):
                    recheck._read_run(odd, plan, jobs)

    def test_the_effort_setting_of_an_archived_command(self):
        """Unit: the effort is read from a value in double quotes, in single quotes and without quotes, as an argument
        of its own and after --config=."""
        for value in ('"high"', "'high'", "high", ' "high"'):
            for argv in (["-c", "model_reasoning_effort=" + value], ["--config=model_reasoning_effort=" + value]):
                with self.subTest(argv=argv):
                    self.assertEqual(archive_binding._efforts(argv), ["high"])

    def test_a_changed_identity_of_the_job_is_refused(self):
        """Integration (D3): case, pair or repetition changed in the plan job of an operation run: rejected instead of a
        booking for a foreign case."""
        for kind, experiment, action in self.targets():
            for key, value in (("case_id", "other"), ("pair_id", "other"), ("repetition", 7)):
                with self.subTest(kind=kind, action=action, binding=key):
                    self.refused(
                        kind,
                        experiment,
                        action,
                        self.plan_change(
                            lambda plan, key=key, value=value: [job.update({key: value}) for job in plan["jobs"]]
                        ),
                    )

    def test_a_missing_planned_key_is_refused_before_the_lock(self):
        """Integration (D3): a missing key does not count as an empty plan value; ValueError before the lock."""
        for kind, experiment, action in self.targets():
            for key in ("run_id", "case_id", "arm", "repetition", "reference_version", "pair_id", "input_hash"):
                with self.subTest(kind=kind, action=action, key=key):
                    self.refused(
                        kind,
                        experiment,
                        action,
                        self.plan_change(lambda plan, key=key: [job.pop(key) for job in plan["jobs"]]),
                        key,
                    )
            for key in ("cli_version", "isolation_hash", "recipes", "reviewer", "jobs", "experiment_id"):
                with self.subTest(kind=kind, action=action, key=key):
                    self.refused(kind, experiment, action, self.plan_change(lambda plan, key=key: plan.pop(key)), key)
            for key in ("kind", "provider", "model", "effort"):
                with self.subTest(kind=kind, action=action, reviewer=key):
                    self.refused(
                        kind, experiment, action, self.plan_change(lambda plan, key=key: plan["reviewer"].pop(key)), key
                    )

    def interrupted(self, kind, experiment):
        """An archive whose reparse stopped after the planned rows were kept and before the first booking."""
        root = self.copy(kind, switched=True)
        with (
            mock.patch.object(recheck, "_book_planned", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            recheck.reparse_experiment(root / "project", experiment)
        pending = list((self.experiment(root, experiment) / "reparse").glob("*.json"))
        self.assertEqual(len(pending), 1)
        return root, pending[0]

    def test_changed_pending_rows_of_an_interrupted_reparse_are_refused(self):
        """Integration (D3): reserved bookings of an interrupted new reading changed: rejected before the lock;
        unchanged the restart runs through."""

        def provider(planned):
            planned["rows"][0]["reviewer_provider"] = "other"

        def boolean(planned):
            planned["rows"][0]["repetition"] = True

        def extra(planned):
            planned["rows"].append(dict(planned["rows"][0]))

        def status(planned):
            planned["file"]["run_status"] = "failed"

        for kind, experiment, action in self.targets()[1:]:
            for name, change in (("provider", provider), ("true", boolean), ("extra row", extra), ("file", status)):
                with self.subTest(kind=kind, change=name):
                    root, pending = self.interrupted(kind, experiment)
                    planned = read(pending)
                    change(planned)
                    write(pending, planned)
                    before = tree(root)
                    with (
                        mock.patch.object(recheck, "_lock", side_effect=AssertionError("locked")),
                        self.assertRaisesRegex(ValueError, "pending"),
                    ):
                        self.act(root, experiment, action)
                    self.assertEqual(tree(root), before)
            with self.subTest(kind=kind, change=None):
                root, _ = self.interrupted(kind, experiment)
                self.assertEqual(self.act(root, experiment, action)["reparsed"], 1)

    def test_the_model_option_of_an_archived_command(self):
        """Unit: beside --model, -m is a module name (python -m modelquorum); alone it is the short form of Codex."""
        for argv, wanted in (
            (["python", "-m", "modelquorum", "ask", "--model", "gpt-6-astra"], ["gpt-6-astra"]),
            (["codex", "exec", "-m", "gpt-6-astra"], ["gpt-6-astra"]),
            (["codex"], []),
            (None, []),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(archive_binding._models(argv), wanted)


if __name__ == "__main__":
    unittest.main()
