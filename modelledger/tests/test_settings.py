"""Tests for modelledger.settings (settings file, defaults, store name resolution; P1e)."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modelledger import contracts as c
from modelledger import settings

SETTINGS_SOURCE = Path(settings.__file__)
DEFAULT_MODEL = settings.MODELQUORUM_DEFAULTS["model"]


class TempRoot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write_settings(self, data):
        (self.root / "review-metrics.json").write_text(json.dumps(data), encoding="utf-8")


class DefaultsTests(TempRoot):
    def test_defaults_without_file_resolved_against_root(self):
        """Unit: without a file the defaults apply, paths are resolved against project_root."""
        s = settings.load_settings(self.root)
        self.assertEqual(s["project_root"], self.root)
        self.assertEqual(s["case_dir"], self.root / "review-metrics/cases")
        self.assertEqual(s["ledger_path"], self.root / "review-metrics/metrics-ledger.jsonl")
        self.assertEqual(s["out_dir"], self.root / "review-metrics/runs")
        self.assertNotIn("assignments_path", s)
        self.assertEqual(s["reviewer"], {"kind": "replay", "replay_dir": self.root / "review-metrics/replay"})
        self.assertEqual(s["reference_store"], "review-metrics-references")
        # an operation-only arm and the three requirements arms (addenda 1.4 and 1.5) are no default
        self.assertEqual(
            s["arms"],
            [
                a
                for a in c.ARMS
                if a not in ("house_operation", "house_requirements", "house_standard", "house_standard_v2")
            ],
        )
        self.assertEqual(s["counting_modes"], ["course", "contract"])

    def test_defaults_are_not_modified_by_loading(self):
        """Unit: load_settings does not change DEFAULTS."""
        before = json.dumps(settings.DEFAULTS, sort_keys=True)
        settings.load_settings(self.root)
        self.assertEqual(json.dumps(settings.DEFAULTS, sort_keys=True), before)

    def test_file_overrides_single_keys(self):
        """Unit: the file overrides single keys, the rest stays the default."""
        self.write_settings({"out_dir": "elsewhere/out", "arms": ["l4_diff_only"]})
        s = settings.load_settings(self.root)
        self.assertEqual(s["out_dir"], self.root / "elsewhere/out")
        self.assertEqual(s["arms"], ["l4_diff_only"])
        self.assertEqual(s["case_dir"], self.root / "review-metrics/cases")


class SessionLinkSettingsTests(TempRoot):
    def test_session_link_default_valid_and_unknown_key(self):
        """Unit: session_link has a default, takes up a valid setting and rejects an unknown key."""
        from modelledger import session_link

        self.assertEqual(settings.load_settings(self.root)["session_link"], session_link.normalize(None))
        self.write_settings({"session_link": {"host": "h1", "timeout_s": 5}})
        got = settings.load_settings(self.root)["session_link"]
        self.assertEqual((got["host"], got["timeout_s"], got["kanal"]), ("h1", 5, "cli-print"))
        self.write_settings({"session_link": {"colour": 1}})
        with self.assertRaises(ValueError) as caught:
            settings.load_settings(self.root)
        self.assertIn("session_link.colour", str(caught.exception))


class RejectTests(TempRoot):
    def assert_rejected(self, data, name):
        self.write_settings(data)
        with self.assertRaises(ValueError) as caught:
            settings.load_settings(self.root)
        self.assertIn(name, str(caught.exception))

    def test_unknown_key(self):
        """Functional: an unknown key names the key."""
        self.assert_rejected({"colour": "red"}, "colour")

    def test_wrong_types(self):
        """Functional: a wrong type names the key."""
        for key, value in (
            ("case_dir", 5),
            ("arms", "l4_diff_only"),
            ("counting_modes", [1]),
            ("reference_store", ["x"]),
            ("reviewer", "replay"),
            ("out_dir", ""),
        ):
            with self.subTest(key=key):
                self.assert_rejected({key: value}, key)

    def test_unknown_arm(self):
        """Functional: an unknown arm names the key arms."""
        self.assert_rejected({"arms": ["l4_diff_only", "l9_magic"]}, "arms")

    def test_unknown_counting_mode(self):
        """Functional: an unknown counting mode names the key counting_modes."""
        self.assert_rejected({"counting_modes": ["course", "other"]}, "counting_modes")

    def test_duplicate_arm(self):
        """Functional: a duplicate arm names the key arms."""
        self.assert_rejected({"arms": ["l4_diff_only", "l4_diff_only"]}, "arms")

    def test_both_counting_modes_are_required(self):
        """Functional: counting_modes must contain both counting modes."""
        self.assert_rejected({"counting_modes": ["course"]}, "counting_modes")

    def test_assignments_path_is_gone(self):
        """Functional: assignments belong to the experiment, assignments_path is unknown."""
        self.assert_rejected({"assignments_path": "x.json"}, "assignments_path")

    def test_unknown_reviewer_kind(self):
        """Functional: a reviewer.kind other than replay, modelquorum and the removed kinds is an error."""
        self.assert_rejected({"reviewer": {"kind": "model", "replay_dir": "r"}}, "reviewer.kind")

    def test_reference_store_must_be_a_name(self):
        """Functional: reference_store carries a name, never a path."""
        self.assert_rejected({"reference_store": "C:/somewhere/refs"}, "reference_store")

    def test_not_a_json_object(self):
        """Functional: a file that is no JSON object is reported as ValueError."""
        (self.root / "review-metrics.json").write_text("[1, 2]", encoding="utf-8")
        with self.assertRaises(ValueError):
            settings.load_settings(self.root)


class ModelQuorumSettingsTests(TempRoot):
    def load(self, reviewer):
        self.write_settings({"reviewer": reviewer})
        return settings.load_settings(self.root)["reviewer"]

    def test_defaults_when_only_the_kind_is_given(self):
        """Unit: modelquorum with only kind takes command, guest tool, model, effort, time limit and number of turns
        from the defaults."""
        r = self.load({"kind": "modelquorum"})
        self.assertEqual(
            r,
            {
                "kind": "modelquorum",
                "command": ["modelquorum"],
                "tool": "codex",
                "model": DEFAULT_MODEL,
                "effort": "high",
                "timeout_s": 600,
                "max_turns": 20,
            },
        )
        self.assertEqual(r["command"], settings.MODELQUORUM_DEFAULT_COMMAND)

    def test_default_model_stands_in_one_place_and_a_project_overrides_it(self):
        """Unit: the default model stands in the program only in settings.py and once in README.md; a model named in the
        project applies instead of the default."""
        package = SETTINGS_SOURCE.parent
        found = {
            p.name: n
            for p in [*sorted(package.glob("*.py")), package / "README.md"]
            if (n := p.read_text(encoding="utf-8").count(DEFAULT_MODEL))
        }
        self.assertEqual(found, {"settings.py": 1, "README.md": 1})
        with mock.patch.dict(settings.MODELQUORUM_DEFAULTS, {"model": "next-default"}):
            self.assertEqual(self.load({"kind": "modelquorum"})["model"], "next-default")
            self.assertEqual(self.load({"kind": "modelquorum", "model": "named"})["model"], "named")

    def test_given_keys_override_and_replay_stays_as_before(self):
        """Unit: keys that are set apply, the replay form stays unchanged."""
        r = self.load(
            {
                "kind": "modelquorum",
                "command": ["node", "mq.mjs"],
                "tool": "vibe",
                "model": "m",
                "effort": "max",
                "timeout_s": 2.5,
                "max_turns": 3,
            }
        )
        self.assertEqual(
            (r["command"], r["tool"], r["model"], r["effort"], r["timeout_s"], r["max_turns"]),
            (["node", "mq.mjs"], "vibe", "m", "max", 2.5, 3),
        )
        self.write_settings({})
        self.assertEqual(settings.load_settings(self.root)["reviewer"]["kind"], "replay")

    def test_defaults_constant_is_not_shared(self):
        """Unit: the loaded command list is a copy of the default."""
        r = self.load({"kind": "modelquorum"})
        r["command"].append("tamper")
        self.assertNotIn("tamper", settings.MODELQUORUM_DEFAULT_COMMAND)

    def test_rejections_name_the_key(self):
        """Functional: unknown key, wrong effort, wrong types, wrong guest tool."""
        base = {"kind": "modelquorum"}
        cases = [
            (base | {"colour": "red"}, "colour"),
            (base | {"replay_dir": "x"}, "replay_dir"),
            (base | {"max_output_tokens": 20000}, "max_output_tokens"),  # the cap of the direct reviewers is gone
            (base | {"effort": "extreme"}, "reviewer.effort"),
            (base | {"timeout_s": 0}, "reviewer.timeout_s"),
            (base | {"timeout_s": True}, "reviewer.timeout_s"),
            (base | {"timeout_s": "5"}, "reviewer.timeout_s"),
            (base | {"model": ""}, "reviewer.model"),
            (base | {"max_turns": 0}, "reviewer.max_turns"),
            (base | {"max_turns": True}, "reviewer.max_turns"),
            (base | {"tool": "gemini"}, "reviewer.tool"),
            (base | {"command": "modelquorum"}, "reviewer.command"),
            (base | {"command": []}, "reviewer.command"),
            (base | {"command": ["modelquorum", 5]}, "reviewer.command"),
        ]
        for reviewer, name in cases:
            with self.subTest(reviewer=reviewer):
                self.write_settings({"reviewer": reviewer})
                with self.assertRaises(ValueError) as caught:
                    settings.load_settings(self.root)
                self.assertIn(name, str(caught.exception))

    def test_every_effort_value_is_accepted(self):
        """Unit: low, medium, high, xhigh and max are allowed for the guest tool vibe (codex only medium and high)."""
        for effort in ("low", "medium", "high", "xhigh", "max"):
            self.assertEqual(self.load({"kind": "modelquorum", "tool": "vibe", "effort": effort})["effort"], effort)

    def test_isolation_hash_ignores_instructions_recipe_version_does_not(self):
        """Unit: isolation_hash does not depend on the text of the instruction, recipe_version does."""
        r = self.load({"kind": "modelquorum"})
        a = settings.isolation_hash(r, "0.166.0")
        self.assertRegex(a, r"^[0-9a-f]{64}$")
        self.assertEqual(a, settings.isolation_hash(dict(r), "0.166.0"))
        self.assertNotEqual(a, settings.isolation_hash(r, "0.167.0"))
        self.assertNotEqual(a, settings.isolation_hash(r | {"effort": "medium"}, "0.166.0"))
        self.assertNotEqual(a, settings.isolation_hash(r | {"model": "other"}, "0.166.0"))
        self.assertNotEqual(a, settings.isolation_hash(r | {"tool": "vibe"}, "0.166.0"))
        self.assertNotEqual(a, settings.isolation_hash(r | {"max_turns": 5}, "0.166.0"))
        self.assertNotEqual(a, settings.isolation_hash(r | {"command": r["command"] + ["--x"]}, "0.166.0"))
        self.assertEqual(a, settings.isolation_hash(r | {"timeout_s": 9}, "0.166.0"))
        v1 = settings.recipe_version(r, "0.166.0", "text one")
        self.assertRegex(v1, r"^[0-9a-f]{8}$")
        self.assertNotEqual(v1, settings.recipe_version(r, "0.166.0", "text two"))
        self.assertEqual(v1, settings.recipe_version(r, "0.166.0", "text one"))
        self.assertNotEqual(v1, settings.recipe_version(r, "0.167.0", "text one"))

    def test_hashes_follow_the_documented_formula(self):
        """Unit: the hashes are SHA-256 over compact, sorted JSON of the named fields."""
        import hashlib

        r = self.load({"kind": "modelquorum"})
        body = {
            "command": ["modelquorum"],
            "model": DEFAULT_MODEL,
            "effort": "high",
            "cli_version": "0.166.0",
            "tool": "codex",
            "max_turns": 20,
        }
        raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertEqual(settings.isolation_hash(r, "0.166.0"), hashlib.sha256(raw).hexdigest())
        full = dict(body, instructions="I", material_transport="question")
        raw = json.dumps(full, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertEqual(settings.recipe_version(r, "0.166.0", "I"), hashlib.sha256(raw).hexdigest()[:8])


class RemovedKindSettingsTests(TempRoot):
    """Package D: the kinds ``claude_cli`` and ``codex_cli`` are gone. Their settings stay readable (``report`` and
    ``recheck`` of an old project), every start refuses them."""

    def test_the_removed_kinds_are_exactly_the_two_direct_reviewers(self):
        """Unit: ``REMOVED_KINDS`` names exactly claude_cli and codex_cli."""
        self.assertEqual(settings.REMOVED_KINDS, ("claude_cli", "codex_cli"))

    def test_a_removed_setting_loads_as_it_is(self):
        """Functional: a setting of the removed kinds is taken over unchanged when loading (no check, no default), so
        that old experiments stay readable."""
        for reviewer in (
            {"kind": "claude_cli"},
            {"kind": "codex_cli", "codex": "codex", "isolation": "acl_lock", "timeout_s": 600},
            {"kind": "claude_cli", "colour": "red", "max_output_tokens": "x"},
        ):
            with self.subTest(reviewer=reviewer):
                self.write_settings({"reviewer": reviewer})
                self.assertEqual(settings.load_settings(self.root)["reviewer"], reviewer)

    def test_refuse_removed_names_the_kind_and_the_way_out(self):
        """Unit: ``refuse_removed`` raises ``ReviewerRemoved`` (a ValueError) with the kind and a hint to modelquorum;
        other kinds and values that are no object do not."""
        for kind in ("claude_cli", "codex_cli"):
            with self.subTest(kind=kind):
                with self.assertRaises(settings.ReviewerRemoved) as caught:
                    settings.refuse_removed({"kind": kind})
                self.assertIsInstance(caught.exception, ValueError)
                self.assertEqual(
                    str(caught.exception), f"reviewer.kind {kind}: this reviewer kind was removed, use modelquorum"
                )
        for fine in ({"kind": "replay"}, {"kind": "modelquorum"}, {"kind": "x"}, None, "claude_cli", []):
            with self.subTest(fine=fine):
                settings.refuse_removed(fine)

    def test_an_unknown_kind_is_no_removal(self):
        """Unit: any other unknown kind is an ordinary ValueError (no ReviewerRemoved) and names the two kinds."""
        with self.assertRaises(ValueError) as caught:
            settings.normalize_reviewer({"kind": "gemini"})
        self.assertNotIsInstance(caught.exception, settings.ReviewerRemoved)
        self.assertEqual(str(caught.exception), "reviewer.kind: unknown value 'gemini' (allowed: replay, modelquorum)")


class ArmDefaultsTests(TempRoot):
    def test_default_arms_are_the_arms_of_the_course_comparison(self):
        """Functional: the default of arms contains all arms with comparison_kinds course without the arms with
        requirements (these run only when they are named); an arm for operation only is neither a default nor
        allowed."""
        operation = dict(c.ARMS["house_diff_only"], comparison_kinds=["operation"])
        with mock.patch.dict(c.ARMS, {"house_operation": operation}):
            s = settings.load_settings(self.root)
            self.assertNotIn("house_operation", s["arms"])
            self.assertEqual(
                s["arms"],
                [a for a, v in c.ARMS.items() if "course" in v["comparison_kinds"] and not v["includes_requirements"]],
            )
            self.write_settings({"arms": ["house_operation"]})
            with self.assertRaises(ValueError) as caught:
                settings.load_settings(self.root)
            self.assertIn("arms", str(caught.exception))


class StoreResolutionTests(TempRoot):
    def stores(self, mapping):
        path = self.root / "stores.json"
        path.write_text(json.dumps(mapping), encoding="utf-8")
        return path

    def test_reads_mapping_from_given_path(self):
        """Functional: the name is resolved through the mapping that is handed in."""
        target = self.root / "sealed"
        path = self.stores({"review-metrics-references": str(target)})
        s = settings.load_settings(self.root)
        self.assertEqual(settings.resolve_reference_dir(s, path), target)

    def test_reads_mapping_from_environment(self):
        """Functional: without an argument REVIEW_METRICS_STORES applies."""
        target = self.root / "sealed-env"
        path = self.stores({"review-metrics-references": str(target)})
        s = settings.load_settings(self.root)
        with mock.patch.dict(os.environ, {"REVIEW_METRICS_STORES": str(path)}):
            self.assertEqual(settings.resolve_reference_dir(s), target)

    def test_default_location_uses_localappdata(self):
        """Functional: without an argument and a variable LOCALAPPDATA/modelledger/review-metrics applies."""
        target = self.root / "sealed-local"
        folder = self.root / "modelledger" / "review-metrics"
        folder.mkdir(parents=True)
        (folder / "stores.json").write_text(json.dumps({"review-metrics-references": str(target)}), encoding="utf-8")
        s = settings.load_settings(self.root)
        env = {k: v for k, v in os.environ.items() if k != "REVIEW_METRICS_STORES"}
        env["LOCALAPPDATA"] = str(self.root)
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(settings.resolve_reference_dir(s), target)

    def test_missing_name_names_name_and_path(self):
        """Functional: a missing name reports the name and the checked path."""
        path = self.stores({"other": "x"})
        s = settings.load_settings(self.root)
        with self.assertRaises(FileNotFoundError) as caught:
            settings.resolve_reference_dir(s, path)
        self.assertIn("review-metrics-references", str(caught.exception))
        self.assertIn(str(path), str(caught.exception))

    def test_missing_file_names_name_and_path(self):
        """Functional: a missing file reports the name and the checked path."""
        path = self.root / "nope.json"
        s = settings.load_settings(self.root)
        with self.assertRaises(FileNotFoundError) as caught:
            settings.resolve_reference_dir(s, path)
        self.assertIn("review-metrics-references", str(caught.exception))
        self.assertIn(str(path), str(caught.exception))


class StaticTests(unittest.TestCase):
    def test_source_has_no_fixed_machine_paths(self):
        """Static: settings.py contains neither drive paths nor user folders."""
        text = SETTINGS_SOURCE.read_text(encoding="utf-8")
        for needle in ("C:\\", "Users/", "Users\\"):
            self.assertNotIn(needle, text)


if __name__ == "__main__":
    unittest.main()
