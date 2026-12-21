import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException
import api


class HistoricalContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.original_state = api.STATE
        api.STATE = self.tmp.name

    def tearDown(self):
        api.STATE = self.original_state
        self.tmp.cleanup()

    def _write(self, name, value):
        (self.root / name).write_text(json.dumps(value))

    def test_ci_window_deduplicates_records_and_capacity_uses_last_pre_cutoff_sample(self):
        cutoff = api.datetime.fromisoformat("2026-12-20T20:24:30+00:00")
        ci = [{
            "verified_at": "2026-12-20T19:00:%02dZ" % second,
            "head_sha": "sha-%d" % second,
            "jobs": [{"name": "dashboard-tests", "status": "completed", "conclusion": "success"}],
        } for second in range(6)]
        issue_records = {
            "allen141/Codex-orchestration#4": {"ci_history": ci},
            "allen141/Codex-orchestration#5": {"ci": ci[0], "release_intervention": {"started_at": "2026-12-20T20:00:00Z"}},
            "allen141/Codex-orchestration#6": {"integration_hold": {"at": "2026-12-20T19:00:00Z"}},
        }
        self._write("coordinator.json", {
            "last_queue_poll_at": "2026-12-20T17:54:22Z",
            "queue": {"dashboard": {"unclaimed": []}},
            "issue_records": issue_records,
        })
        sample = {
            "checked_at": "2026-12-20T20:14:35Z",
            "source": "native app-server account/rateLimits/read",
            "primary": {"used_percent": 14, "remaining_percent": 86, "window_minutes": 10080, "resets_at": 1798346417},
            "secondary": {"available": False, "remaining_percent": None},
        }
        self._write("codex_orchestration-4.json", {"ci_history": ci, "usage_before": sample})
        self._write("codex_orchestration-5.json", {"ci_history": ci + [{
            "verified_at": "2026-12-20T20:24:31Z", "head_sha": "future",
            "jobs": [{"name": "dashboard-tests", "status": "completed", "conclusion": "success"}],
        }], "usage_before": {**sample, "checked_at": "2026-12-20T20:24:31Z", "primary": {**sample["primary"], "used_percent": 99}}})

        context = api._historical_context(cutoff)
        self.assertEqual(context["checks"]["dashboard_tests_success"], 6)
        self.assertEqual(len(context["checks"]["events"]), 6)
        self.assertIsNone(context["checks"]["events"][0]["issue"])
        self.assertEqual(context["capacity"]["weekly"]["weekly_used_percent"], 14)
        self.assertEqual(context["capacity"]["weekly"]["observed_at"], "2026-12-20T20:14:35Z")
        self.assertEqual(context["capacity"]["weekly"]["age_seconds"], 595)
        self.assertFalse(context["capacity"]["weekly"]["five_hour_available"])
        self.assertIsNone(context["capacity"]["five_hour"])
        self.assertEqual(context["queue"]["unclaimed"], 0)
        self.assertEqual(context["holds"], [
            {"issue": 5, "kind": "release hold", "since": "2026-12-20T20:00:00Z"},
            {"issue": 6, "kind": "integration hold", "since": "2026-12-20T19:00:00Z"},
        ])

    def test_missing_state_is_distinct_from_zero_checks_and_capacity(self):
        context = api._historical_context(api.datetime.fromisoformat("2026-12-20T20:24:30+00:00"))
        self.assertIsNone(context["checks"])
        self.assertIsNone(context["capacity"])
        self.assertIsNone(context["queue"])

    def test_preview_requires_explicit_historical_mode_and_four_scoped_thread_ids(self):
        previous = {key: os.environ.get(key) for key in ("HISTORICAL_PREVIEW", "HISTORICAL_THREAD_IDS", "CODEX_STATE_DB", "CODEX_HISTORY_DB")}
        state_db = self.root / "state.sqlite"
        history_db = self.root / "history.sqlite"
        state_db.touch()
        history_db.touch()
        try:
            os.environ.pop("HISTORICAL_PREVIEW", None)
            os.environ.pop("HISTORICAL_THREAD_IDS", None)
            with self.assertRaises(HTTPException) as disabled:
                api.historical_overview(0)
            self.assertEqual(disabled.exception.status_code, 404)
            os.environ["HISTORICAL_PREVIEW"] = "1"
            with self.assertRaises(HTTPException) as refresh_disabled:
                api.refresh_now()
            self.assertEqual(refresh_disabled.exception.status_code, 404)
            os.environ["CODEX_STATE_DB"] = str(state_db)
            os.environ["CODEX_HISTORY_DB"] = str(history_db)
            with self.assertRaises(HTTPException) as unscoped:
                api.historical_overview(0)
            self.assertEqual(unscoped.exception.status_code, 503)
        finally:
            for key, value in previous.items():
                if value is None: os.environ.pop(key, None)
                else: os.environ[key] = value

    def test_replay_excludes_out_of_scope_future_guardians_and_closed_or_superseded_turns(self):
        state_db = self.root / "state.sqlite"
        history_db = self.root / "history.sqlite"
        selected = ["scope-worker", "scope-coordinator", "scope-chat", "scope-reviewer"]
        guard = ["outside-guardian-a", "outside-guardian-b"]
        cutoff = api.datetime.fromisoformat("2026-12-21T00:03:00+00:00")
        cutoff_ms = int(cutoff.timestamp() * 1000)
        def seconds(value):
            return int(api.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
        with sqlite3.connect(state_db) as db:
            db.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, created_at_ms INTEGER, model TEXT, reasoning_effort TEXT, source TEXT)")
            for thread_id in selected[:2] + guard:
                db.execute("INSERT INTO threads VALUES (?, ?, NULL, NULL, 'Codex')", (thread_id, cutoff_ms - 60000))
        with sqlite3.connect(history_db) as db:
            db.execute("CREATE TABLE thread_turns (thread_id TEXT, started_at INTEGER, completed_at INTEGER, status TEXT, rollout_ordinal INTEGER)")
            db.execute("CREATE TABLE thread_items (thread_id TEXT, created_at_ms INTEGER, item_type TEXT, item_json TEXT)")
            # An earlier superseded D04 turn is still open; the later interrupted turn controls the cutoff state.
            db.execute("INSERT INTO thread_turns VALUES (?, ?, NULL, 'running', 1)", (selected[0], seconds("2026-12-20T23:59:00Z")))
            db.execute("INSERT INTO thread_turns VALUES (?, ?, ?, 'interrupted', 2)", (selected[0], seconds("2026-12-21T00:02:00Z"), seconds("2026-12-21T00:02:44Z")))
            # An error-bearing completion must not become an open worker.
            db.execute("INSERT INTO thread_turns VALUES (?, ?, ?, 'failed', 1)", (selected[1], seconds("2026-12-20T23:58:00Z"), seconds("2026-12-21T00:02:30Z")))
            # These Guardian-like sessions start after the fixed cutoff and are outside the allowlist.
            for thread_id, at in zip(guard, ("2026-12-21T00:13:21Z", "2026-12-21T00:13:25Z")):
                db.execute("INSERT INTO thread_turns VALUES (?, ?, NULL, 'running', 1)", (thread_id, seconds(at)))
            safe_command = json.dumps({"command": "sqlite check", "exitCode": 0})
            safe_at = int(api.datetime.fromisoformat("2026-12-21T00:02:20+00:00").timestamp() * 1000)
            # Archive relocation can duplicate the same safe activity item; the view should show it once.
            for _ in range(2): db.execute("INSERT INTO thread_items VALUES (?, ?, 'commandExecution', ?)", (selected[0], safe_at, safe_command))
            future_at = int(api.datetime.fromisoformat("2026-12-21T00:13:21+00:00").timestamp() * 1000)
            db.execute("INSERT INTO thread_items VALUES (?, ?, 'commandExecution', ?)", (selected[0], future_at, safe_command))
        previous = {key: os.environ.get(key) for key in ("HISTORICAL_PREVIEW", "HISTORICAL_THREAD_IDS", "CODEX_STATE_DB", "CODEX_HISTORY_DB")}
        try:
            os.environ["HISTORICAL_PREVIEW"] = "1"
            os.environ["HISTORICAL_THREAD_IDS"] = ",".join(selected)
            os.environ["CODEX_STATE_DB"] = str(state_db)
            os.environ["CODEX_HISTORY_DB"] = str(history_db)
            payload = api.historical_overview(3)
        finally:
            for key, value in previous.items():
                if value is None: os.environ.pop(key, None)
                else: os.environ[key] = value
        self.assertEqual(payload["open_count"], 0)
        self.assertEqual(payload["delegated_count"], 0)
        self.assertEqual(payload["sessions"], [])
        self.assertEqual(len(payload["activity"]), 1)
        self.assertEqual(payload["activity"][0]["at"], "2026-12-21T00:02:20Z")
        self.assertEqual(payload["activity"][0]["result"], "passed")
