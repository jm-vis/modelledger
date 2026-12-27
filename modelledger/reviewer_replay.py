"""Replay reviewer: answers come from stored files, no model is called (RFC 0029, phase 1)."""

from datetime import UTC, datetime
from pathlib import Path

from modelledger.contracts import REVIEW_RESULT_USAGE_FIELDS, check_reviewer_input

# Consumption fields of an effort record; the replay reviewer observes none of them.
USAGE_FIELDS = REVIEW_RESULT_USAGE_FIELDS + ("retry", "cost")
NEW_FIELDS = ("session_ref", "model", "turns", "provider", "price_version", "cost", "currency", "start_record")


class ReplayReviewer:
    """Reads ``<replay_dir>/<case_id>__<arm>[__<role>].txt`` as the reviewer's answer."""

    KIND, PROVIDER = "replay", None

    def __init__(self, replay_dir: Path):
        self.replay_dir = Path(replay_dir)

    @staticmethod
    def probe_support(reviewer_settings: dict) -> tuple[bool, str | None]:
        """(applicable, reason): the replay reviewer has no isolation to probe."""
        return False, "replay reviewer has no isolation"

    @staticmethod
    def recipe_version(reviewer_settings: dict, version, instructions: str):
        return None

    @staticmethod
    def isolation_hash(reviewer_settings: dict, version):
        return None

    def review(self, reviewer_input: dict, role: str | None = None, run_dir=None, run_context=None) -> dict:
        """Return a review result (REVIEW_RESULT_FORM); a missing answer file is a failed run.

        ``run_dir`` and ``run_context`` are accepted for the common reviewer interface and ignored.
        """
        errors = check_reviewer_input(reviewer_input)
        for key in ("case_id", "arm"):
            if not isinstance(reviewer_input.get(key), str):
                errors.append(f"{key}: missing in the reviewer input")
        if errors:
            raise ValueError("; ".join(errors))
        name = "__".join([reviewer_input["case_id"], reviewer_input["arm"]] + ([role] if role else []))
        name += ".txt"
        if Path(name).name != name:
            raise ValueError(f"case_id/arm/role: not usable as a file name: {name!r}")
        path = self.replay_dir / name
        now = datetime.now(UTC).isoformat(timespec="seconds")
        status = {field: "not_observed" for field in USAGE_FIELDS} | {"usage": "not_observed"}
        extra = dict.fromkeys(NEW_FIELDS)
        if path.is_file():
            return {
                "run_status": "completed",
                "text": path.read_text(encoding="utf-8"),
                "started_at": now,
                "first_output_at": now,
                "finished_at": now,
                "usage": None,
                "status": status,
                "abort_reason": None,
            } | extra
        return {
            "run_status": "failed",
            "text": None,
            "started_at": now,
            "first_output_at": None,
            "finished_at": now,
            "usage": None,
            "status": status | {"first_output_at": "not_observed"},
            "abort_reason": f"replay missing: {name}",
        } | extra
