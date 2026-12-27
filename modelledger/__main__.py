"""Command line of modelledger: run, probe, score, report, assess, verify-ledger, selftest (RFC 0029).

Exit 0 on success, 1 on a domain error (message on stderr), 2 on a usage error (argparse) or when a
probe failed (``run``, ``probe``): no run starts and the probe report is written along with any raw probe records.
A start with a reviewer kind removed in package D is exit 2 as well; nothing is written then.
House rounds (package M3): ``import-round`` and ``import-rounds --apply`` exit 4 on a conflict and 5 on incomplete
evidence (nothing of that attempt written); ``known`` (read in before) is exit 0 like a new booking.
``import-panel`` exits like ``import-round``, 4 and 5 also when it refuses the files of the panel. ``init``: 0 set up or
already set up, 2 unreadable defect class catalog, 1 any other error.
``house-settle``: 0 complete and booked, 2 input error, 3 open findings, 4 conflict, 5 incomplete evidence of a round,
1 any other error. ``house-check``: 0 the assignment may be used, 2 refused (also a ``--path`` without an area) or
invalid settings of the house home, 1 any other error. ``house-assign-areas``: 0 done, shown or nothing to do, 2 wrong
input or invalid settings, 1 any other error; 1 and 2 change no setting.
``house-repair``: 2 when the form of the fix is wrong or its patch or test does not exist.
``house-assess``: 2 for a wrong defect class, 3 when an assessed finding (booked all the same) still needs one.
``house-refresh``: 2 without the setting ``rounds_dir``. An unreadable defect class catalog is exit 2 for every
command of the house rounds. ``house-audit``: 0 no finding, 1 findings, 2 any error.
A finding of the check of the required fields (``audit: <rule> ...``) is exit 3 of every command that books, but
``house-repair``, which checks no field; 4 and 5 go first. The rows stay booked,
``house-settle`` writes nothing of its file; after rule
R8 (a ledger lost rows) nothing is booked in that ledger, other ledgers go on.
Package M2d: ``run`` and ``run --retry-failed`` exit 6 when an applicable run of this call ended failed, aborted or
invalid (each named on stderr).
"""

import argparse
import json
import sys
from datetime import datetime

from modelledger import (
    home_setup,
    house_areas,
    house_audit,
    house_round,
    operation,
    panel_import,
    pipeline,
    recheck,
    report,
    scoring,
)
from modelledger.matching import load_assignments
from modelledger.scoring import experiment_dir
from modelledger.settings import ReviewerRemoved, load_settings

# the exit 3 shared by the commands that book rows of a house round
GAPS_HELP = (
    "3 (after 4 and 5, where they apply) a line 'audit: <rule> ...' names a gap of the booked rows and its way out (after R8 nothing is booked in that "
    "ledger)"
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="modelledger", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "probe", "recheck", "score", "report", "assess"):
        sub.add_parser(name).add_argument("--project", required=True)
    assess = sub.choices["assess"]
    assess.add_argument("--experiment", required=True, help="operation experiment id")
    assess.add_argument("--assignments", required=True, help="assignments file: every finding of the experiment once")
    sub.choices["recheck"].add_argument(
        "--reparse", action="store_true", help="read stored unparsable answers again with parser 1.1, no model call"
    )
    sub.choices["score"].add_argument(
        "--write-assessments", action="store_true", help="write the assignments of the experiment into its finding rows"
    )
    rep = sub.choices["report"]
    rep.add_argument("--operations", action="store_true", help="one line per operation experiment")
    rep.add_argument(
        "--compare",
        nargs=2,
        metavar="[PROJECT::]EXPERIMENT/EVALUATION",
        help="table reviewer x arm of two evaluation packages; PROJECT:: names the project folder of a "
        "package (without it: --project)",
    )
    for name in ("run", "recheck", "score", "report"):
        sub.choices[name].add_argument("--experiment", help="experiment id (score, report: the only one)")
    for name in ("run", "probe", "recheck", "score"):
        sub.choices[name].add_argument("--references", help="reference folder instead of the store")
    score = sub.choices["score"]
    score.add_argument(
        "--reevaluate", action="store_true", help="write an evaluation package against other references, no model call"
    )
    score.add_argument("--assignments", help="assignments file for the evaluation package (all findings)")
    score.add_argument("--eval", help="evaluation id (a new file name under <experiment>/evaluations)")
    score.add_argument("--parser", choices=("1.0", "1.1"), help="parser version of the run files (default 1.0)")
    sub.choices["run"].add_argument("--arm", action="append", help="arm to run (repeatable)")
    sub.choices["run"].add_argument("--repetitions", type=int, help="runs per case and arm (default 1)")
    sub.choices["run"].add_argument(
        "--retry-failed", metavar="EXPERIMENT_ID", help="repeat the failed runs of this experiment once"
    )
    home_help = (
        f"house home, the folder of the settings and ledgers (default: the environment variable {house_round.HOME_ENV}, "
        f"without it {house_round.DEFAULT_HOME} in the user folder)"
    )
    sub.add_parser(
        "init",
        help="set up the house home: folders and settings",
        description="Set up the house home: the folder itself, panel/ and rounds/ in it and the settings file "
        f"{house_round.SETTINGS_FILE}. Settings that are there are never changed. Prints the path for --log of "
        "modelquorum panel and the next commands. The folder must lie outside the project folder that is reviewed.",
        epilog="exit: 0 set up or already set up, 2 unreadable defect class catalog, 1 any other error",
    )
    import_exits = (
        "exit: 0 booked or known, 2 unreadable defect class catalog, 4 conflict, 5 incomplete evidence, "
        f"{GAPS_HELP}; 1 any other error"
    )
    panel = sub.add_parser(
        "import-panel",
        help="import one finished panel of ModelQuorum (modelquorum panel)",
        description="Import one finished panel: check the lineup file, the folder of its --out and the run log (setting "
        "runs_log) against each other, copy the results into panel_dir, write the round file into rounds_dir and book "
        "the round. The folder of --panel is only read. The same call again books nothing twice and does the rest of a "
        "call that was stopped. Project, package and gate of a panel cannot be changed after its import. Each consists of "
        "ASCII letters, digits, dots, underscores or hyphens, the first an ASCII letter or digit.",
        epilog="exit: 0 booked or known, 2 unreadable defect class catalog, 4 the files contradict each other or what is "
        f"recorded, 5 incomplete evidence, {GAPS_HELP}; 1 any other error",
    )
    panel.add_argument(
        "--lineup", required=True, help="the lineup file, unchanged since it was the --request of the panel"
    )
    panel.add_argument("--panel", required=True, help="the folder of --out of the panel")
    panel.add_argument("--package", help="package name, the subject of the review")
    panel.add_argument("--gate", help="gate of the round, for example plan or code")
    one = sub.add_parser("import-round", help="import one finished ModelQuorum house round", epilog=import_exits)
    one.add_argument("--file", required=True, help="the round file <stem>-runde.json")
    many = sub.add_parser(
        "import-rounds",
        help="catch-up: every round file of a folder (counts only without --apply)",
        epilog=f"Without --apply exit 0 after counting, conflicts and incomplete evidence included (rule R8 is "
        f"not checked). With --apply {import_exits}",
    )
    many.add_argument("--dir", required=True, help="folder of the round files")
    many.add_argument("--apply", action="store_true", help="book; without it nothing is written")
    h_assess = sub.add_parser(
        "house-assess",
        help="assess findings of house rounds",
        epilog="exit: 0 booked, 2 wrong defect class or unreadable catalog (nothing booked), 3 booked, "
        f"but a finding still needs its defect class or a given one did not arrive; {GAPS_HELP}; 1 any other error",
    )
    h_assess.add_argument(
        "--assignments",
        required=True,
        help="assignments file (form ASSIGNMENT_FORM, may add defect_class: an id of the catalog defect_classes)",
    )
    h_repair = sub.add_parser("house-repair", help="book the fix and test of one confirmed finding")
    h_repair.add_argument(
        "--repair", required=True, help="JSON object: repair_id, finding_id, patch_ref, test_ref, test_evidence"
    )
    h_settle = sub.add_parser(
        "house-settle",
        help="book assessments and fixes of a package and check that no finding is open",
        epilog="exit: 0 complete and booked, 2 input error, 3 open findings, 4 conflict, "
        "5 incomplete evidence of a round, 1 any other error; 3 also with a line 'audit: <rule> ...', which names a gap "
        "and its way out (nothing of the file written; R5 and R7 only with --close)",
    )
    h_settle.add_argument("--package", required=True, help="package name")
    h_settle.add_argument(
        "--file",
        required=True,
        help="JSON object: assignments (list, as in house-assess), repairs (list, fields as in house-repair)",
    )
    h_settle.add_argument("--rounds", required=True, help="folder of the round files; missing rounds are imported")
    h_settle.add_argument("--gate", help="gate of the next round (with --before-round)")
    until = h_settle.add_mutually_exclusive_group(required=True)
    until.add_argument("--before-round", type=int, metavar="N", help="check the rounds of --gate before round N")
    until.add_argument("--close", action="store_true", help="check every gate and round of the package")
    for parser_ in (h_repair, h_settle):
        parser_.add_argument(
            "--repo",
            required=True,
            help="folder in which patch_ref (commit:<hash>, file:<path>) and "
            "test_ref (<path>[::<test name>]) must exist; a risk taken: "
            "patch_ref accepted:<who> with test_ref none",
        )
    h_check = sub.add_parser(
        "house-check",
        help="check project, package, gate and changed paths before a round; writes nothing",
        description="Check project, package and gate before a round; writes nothing. The setting "
        "projects in house-rounds.json of the house home must list the project letter "
        "for letter. Each name has 1 to 64 ASCII letters, digits, dots, underscores "
        "or hyphens, the first an ASCII letter or digit. A package already booked "
        "in another letter case is refused and the booked spelling shown; the note "
        "'new package' says that no attempt of the package is booked yet. After that every --path must have an area. If "
        "any path has the wrong form, all paths of wrong form are named and the command stops before it looks for areas. "
        "Otherwise, for each path without an area, the call of house-assign-areas is printed, for PowerShell; if an entry "
        "of areas itself names the path unassigned, a line says instead to change that entry by hand.",
        epilog="exit: 0 the assignment may be used, 2 refused, invalid settings of the house home or an unreadable defect "
        "class catalog, 1 any other error",
    )
    h_check.add_argument("--package", required=True, help="package name")
    h_check.add_argument("--gate", required=True, help="gate of the round")
    h_check.add_argument("--path", action="append", help="changed file, relative to the repo, with / (repeatable)")
    h_report = sub.add_parser("house-report", help="the house rounds of a project")
    h_report.add_argument("--package", help="only this package, closed by its line of figures")
    h_refresh = sub.add_parser(
        "house-refresh",
        help="take area, effort, recipe and pending guest sessions of booked runs again (counts only without --apply)",
        epilog="exit: 0 done, 2 the setting rounds_dir is missing or the defect class catalog is unreadable, "
        f"{GAPS_HELP}; 1 any other error",
    )
    h_refresh.add_argument("--project", help="only this project (default: every ledger of the house home)")
    h_refresh.add_argument("--apply", action="store_true", help="book; without it nothing is written")
    sub.add_parser(
        "house-audit",
        help="check the required fields of every booked house round and the copies of the ledgers; writes nothing",
        description="Check every ledger of the house home against the run log, the round files (setting rounds_dir) and "
        "the copies (setting mirror_dir); writes nothing. One line per finding with the way out, at the end the number "
        "per rule. R1: a run of a panel in no ledger (from audit_since on, older than 24 hours). R2: a required field "
        "is empty or differs although the source has the value. R3: a field without a connection, or the round file "
        "lacks procedure, the seat in it or a value of it the tool needs (from procedure_since on). R4: a source "
        "delivers what the table calls not_supported. R5: for a tool with a not_supported field, the version of the "
        "latest run that names one is not checked (checked_versions). R6: a confirmed MUST or SHOULD, or the confirmed "
        "original of one, has no defect class. R7: a changed file without an area. R8: a ledger lost rows its copy "
        "has. The setting audit_accepted excepts single runs from R1 and from the procedure part of R3.",
        epilog="exit: 0 no finding, 1 findings, 2 wrong use, invalid settings or an unreadable file",
    )
    h_areas = sub.add_parser(
        "house-areas",
        help="propose the setting areas of a project; changes no setting",
        epilog="exit: 0 proposal printed, 2 the folder is no git work tree or the defect class catalog is "
        "unreadable, 1 any other error (also other invalid settings)",
    )
    h_areas.add_argument("--repo", required=True, help="git work tree of the project")
    h_assign = sub.add_parser(
        "house-assign-areas",
        help="give paths of a project an area (shows only without --apply)",
        description="Give paths of a project an area, as entries at the end of the setting areas. A path that has an area "
        "keeps it, and the area is shown. The first entry that matches a path applies: an entry added later has no effect "
        "on a path that an earlier one covers.",
        epilog="exit: 0 done, shown or nothing to do (also when only the copy in mirror_dir was not written), 2 wrong "
        "option, project, path or area, invalid settings or an unreadable defect class catalog, 1 any other error; 1 and 2 "
        "change no setting",
    )
    h_assign.add_argument(
        "--area",
        required=True,
        help="area: ASCII letters, digits, - _ . / & and spaces, none at either end; not unassigned or multiple",
    )
    h_assign.add_argument(
        "--path", action="append", required=True, help="file or folder, relative to the repo, with / (repeatable)"
    )
    h_assign.add_argument("--apply", action="store_true", help="write; without it nothing is written")
    for parser_ in (panel, h_assess, h_repair, h_settle, h_check, h_report, h_areas, h_assign):
        parser_.add_argument("--project", required=True, help="project name of the house ledger")
    for name in HOUSE_COMMANDS:
        sub.choices[name].add_argument("--home", help=home_help)
    sub.add_parser("verify-ledger").add_argument("path")
    sub.add_parser("selftest").add_argument("--out", help="missing or empty work folder (default: temp)")
    return parser


RUN_UNFINISHED_EXIT = 6  # ``run``: at least one applicable run is failed, aborted or invalid (package M2d)


LINE_BREAKS = "\n\r\v\f\x1c\x1d\x1e\x85  "


def _unfinished(project, experiment, run_ids=None) -> int:
    """Name every failed, aborted or invalid run on stderr; returns their number."""
    bad = pipeline.unfinished_runs(project, experiment, run_ids)
    for run_id, status, reason in bad:
        # exactly one stderr line per run: every line break of str.splitlines is escaped
        one_line = str(reason).translate({ord(c): ascii(c)[1:-1] for c in LINE_BREAKS})
        print(f"{run_id}: {status} ({one_line})", file=sys.stderr)
    return len(bad)


def _run(args) -> int:
    if args.retry_failed:
        done = pipeline.retry_failed(args.project, args.retry_failed, args.references)
        bad = _unfinished(args.project, done["experiment_id"], set(done["runs"])) if done["runs"] else 0
        print(f"{len(done['runs'])} runs retried, {done['completed']} completed, {bad} failed, aborted or invalid")
        return RUN_UNFINISHED_EXIT if bad else 0
    repetitions = 1 if args.repetitions is None else args.repetitions
    plan = pipeline.run_all(args.project, args.arm, args.references, args.experiment, repetitions)
    jobs = plan["jobs"]
    bad = _unfinished(args.project, plan["experiment_id"])
    print(
        f"{len(jobs)} runs written, {sum(not job['applicable'] for job in jobs)} not applicable, "
        f"{bad} failed, aborted or invalid"
    )
    return RUN_UNFINISHED_EXIT if bad else 0


def _probe(args) -> int:
    done = pipeline.probe_only(args.project, args.references)
    data = done["probes"]
    if data["passed"] is None:
        print(f"probes: not applicable: {data.get('reason')}")
        return 0
    print(f"probes: {'passed' if data['passed'] else 'FAILED'}: {done['dir'] / 'probes.json'}")
    return 0 if data["passed"] else 2


def _recheck(args) -> int:
    if args.reparse:
        done = recheck.reparse_experiment(args.project, args.experiment)
        print(
            f"{done['checked']} runs checked, {done['reparsed']} read again (parser 1.1), "
            f"{done['unreadable']} still unreadable, {done['already']} already read"
        )
        return 0
    done = recheck.recheck_experiment(args.project, args.experiment, args.references)
    print(
        f"{done['checked']} runs checked, {done['completed']} now completed, {done['invalid']} invalid, "
        f"{done['unchanged']} unchanged ({done['retried']} already retried, left as they are)"
    )
    return 0


def _score(args) -> int:
    s = load_settings(args.project)
    settled = operation.settle_aborted(s)
    if settled:
        print(f"closed operation experiments: {', '.join(settled)}")
    if args.experiment and operation.is_operation(experiment_dir(s, args.experiment)):
        print(f"{args.experiment}: operation experiment, nothing to score (see report --experiment, assess)")
        return 0
    if args.write_assessments and args.reevaluate:
        raise ValueError("score: --write-assessments does not go with --reevaluate")
    if args.reevaluate:
        if not (args.assignments and args.eval):
            raise ValueError("score --reevaluate: --assignments and --eval are required")
        package = scoring.evaluate(
            args.project, args.experiment, args.references, args.assignments, args.eval, args.parser or "1.0"
        )
        print(f"evaluation written: {package['label']}")
        return 0
    if args.assignments or args.eval or args.parser:
        raise ValueError("score: --assignments, --eval and --parser need --reevaluate")
    assignments = None
    if args.write_assessments:  # read once: the same list is scored and then written
        assignments = load_assignments(experiment_dir(s, args.experiment) / "assignments.json")
    print(f"{len(pipeline.score_all(args.project, args.experiment, args.references, assignments)['arms'])} arms scored")
    if args.write_assessments:
        done = operation.write_experiment_assessments(args.project, args.experiment, assignments)
        print(
            f"assessments: {done['written']} written, {done['unchanged']} unchanged, "
            f"{done['skipped']} without a finding row, "
            f"{done['further_not_written']} further defect ids not written (no ledger field)"
        )
    return 0


def _report(args) -> int:
    s = load_settings(args.project)
    if args.compare:
        packages = []
        for spec in args.compare:  # each package is read with the settings and ledger of its own project
            project, rest = report.split_spec(spec)
            own = load_settings(project) if project else s
            packages.append(report.load_package(own["out_dir"], rest, own) | {"spec": spec})  # shown as typed
        print(report.render_compare(*packages), end="")
    elif args.operations:
        print(report.render_operations(operation.operation_rows(s)), end="")
    elif args.experiment and operation.is_operation(experiment_dir(s, args.experiment)):
        exp_dir = experiment_dir(s, args.experiment)
        path = exp_dir / "report.md"
        path.write_text(report.render_package(operation.package_row(s, exp_dir)), encoding="utf-8", newline="\n")
        print(path)
    else:
        print(pipeline.report_all(args.project, args.experiment))
    return 0


def _assess(args) -> int:
    done = operation.assess(args.project, args.experiment, args.assignments)
    print(f"assessments: {done['written']} written, {done['unchanged']} unchanged")
    return 0


ROUND_EXIT = {"conflict": 4, "incomplete": 5}
GAP_EXIT = house_round.SETTLE_OPEN  # booked, but the check of the required fields found a gap; R8: nothing booked


def _gap_exit(lines) -> int:
    return GAP_EXIT if house_audit.findings(lines) else 0


def _init(args) -> int:
    _print_lines(home_setup.setup(args.home))
    return 0


def _import_panel(args) -> int:
    try:
        done = panel_import.import_panel(
            args.home, args.lineup, args.panel, args.project, package=args.package, gate=args.gate
        )
    except panel_import.EvidenceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return ROUND_EXIT[exc.state]
    code = _show_round(done)
    if done["state"] not in (*ROUND_EXIT, "lost"):
        print(f"python -m modelledger house-report --project {args.project}{house_round.home_option(args.home)}")
    return code


def _import_round(args) -> int:
    return _show_round(house_round.import_round(args.home, args.file))


def _show_round(done: dict) -> int:
    words = {
        "known": "already read in",
        "new": "booked",
        "void": "booked as void attempt",
        "partial": "completed (booking was stopped before)",
        "lost": "not booked",
    }
    text = words.get(done["state"], done["state"])
    _print_lines(done["notes"])
    print(  # the last line of import-round: a caller may show only this one
        f"{done['stem']}: {text}, project {done['project']}, {done['written']} rows written"
        + (f" ({done['reason']})" if done["reason"] else "")
    )
    return ROUND_EXIT.get(done["state"]) or _gap_exit(done["notes"])


def _import_rounds(args) -> int:
    done = house_round.import_rounds(args.home, args.dir, args.apply)
    for name, state, reason in done["details"]:
        print(f"{name}: {state}" + (f" ({reason})" if reason else ""))
    _print_lines(done["notes"])
    c = done["counts"]
    print(
        f"{'booked' if args.apply else 'counted, nothing written'}: new {c['new']}, known {c['known']}, "
        f"evidence incomplete {c['incomplete']}, booked in part {c['partial']}, void {c['void']}, "
        f"conflict {c['conflict']}, invalid {c['invalid']}"
        + (f", not booked after a loss {c['lost']}" if "lost" in c else "")
    )
    if not args.apply:
        return 0
    return 4 if c["conflict"] else 5 if c["incomplete"] else _gap_exit(done["notes"]) or int(c["invalid"] > 0)


def _house_assess(args) -> int:
    done = house_round.assess(
        args.home,
        args.project,
        load_assignments(args.assignments, house=True),
        _now(),
    )
    _print_lines(done["open"] + done["notes"])
    print(f"assessments: {done['written']} written, {done['unchanged']} unchanged")
    return GAP_EXIT if done["open"] else _gap_exit(done["notes"])


def _house_repair(args) -> int:
    with open(args.repair, encoding="utf-8") as handle:
        try:
            entry = json.load(handle)
        except ValueError as exc:
            raise house_round.HouseInputError(f"{args.repair}: cannot read JSON ({exc})") from exc
    done = house_round.repair(args.home, args.project, entry, args.repo)
    _print_lines(done["notes"])
    print(f"repair booked: {done['line_hash'][:12]}")
    return 0


def _utf8_output() -> None:
    """Places and reasons of findings are free text: a pipe gets UTF-8, whatever the code page of the system."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _print_lines(lines) -> None:
    for line in lines:
        print(line)


def _house_settle(args) -> int:
    done = house_round.settle(
        args.home,
        args.project,
        args.package,
        args.file,
        args.repo,
        args.rounds,
        _now(),
        args.gate,
        args.before_round,
    )
    _print_lines(done["lines"])
    return done["exit"]


def _house_check(args) -> int:
    lines = house_round.check(args.home, args.project, args.package, args.gate)
    if args.path:
        house_areas.check(args.home, args.project, args.path)
    _print_lines(lines)
    return 0


def _house_report(args) -> int:
    print(house_round.report(args.home, args.project, args.package), end="")
    return 0


def _house_refresh(args) -> int:
    done = house_round.refresh(args.home, _now(), args.project, args.apply)
    _print_lines(done["lines"])
    return done["exit"]


def _house_audit(args) -> int:
    done = house_round.audit(args.home, datetime.now().astimezone())
    _print_lines(done["lines"])
    return done["exit"]


def _house_areas(args) -> int:
    _print_lines(house_round.propose_areas(args.home, args.project, args.repo))
    return 0


def _house_assign_areas(args) -> int:
    _print_lines(house_areas.assign(args.home, args.project, args.area, args.path, args.apply))
    return 0


HOUSE_COMMANDS = {  # they take --home, print UTF-8 and name a missing setting first
    "init": _init,
    "import-panel": _import_panel,
    "import-round": _import_round,
    "import-rounds": _import_rounds,
    "house-assess": _house_assess,
    "house-repair": _house_repair,
    "house-settle": _house_settle,
    "house-check": _house_check,
    "house-report": _house_report,
    "house-refresh": _house_refresh,
    "house-areas": _house_areas,
    "house-assign-areas": _house_assign_areas,
    "house-audit": _house_audit,
}
BOOKING = (
    "import-panel",
    "import-round",
    "import-rounds",
    "house-assess",
    "house-repair",
    "house-settle",
    "house-refresh",
)
COMMANDS = HOUSE_COMMANDS | {
    "run": _run,
    "probe": _probe,
    "recheck": _recheck,
    "score": _score,
    "report": _report,
    "assess": _assess,
    "verify-ledger": lambda args: pipeline.verify_ledger(args.path),
    "selftest": lambda args: pipeline.selftest(args.out),
}


def main(argv=None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "run" and args.retry_failed and (args.experiment or args.arm or args.repetitions):
        parser.error("run --retry-failed takes no --experiment, --arm or --repetitions")
    if args.command == "house-settle" and (args.gate is None) != args.close:
        parser.error("house-settle: --gate goes with --before-round, not with --close")
    try:
        if args.command in HOUSE_COMMANDS:
            _utf8_output()
            booking = args.command in BOOKING and getattr(args, "apply", True)
            _print_lines(house_round.hints(args.home, booking))
        return COMMANDS[args.command](args)
    except house_round.HouseLossError as exc:
        print(exc)
        return GAP_EXIT
    except (pipeline.ProbeFailed, ReviewerRemoved, house_round.HouseInputError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2 if args.command == "house-audit" else 1  # there 1 means a finding


if __name__ == "__main__":
    sys.exit(main())
