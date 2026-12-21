import asyncio
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
import api


class LiveOverviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / "state.sqlite"
        self.history = self.root / "history.sqlite"
        self.cutoff = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
        self.seconds = int(self.cutoff.timestamp())
        self.ms = self.seconds * 1000
        self.env = patch.dict("os.environ", {
            "LIVE_OVERVIEW": "1", "CODEX_STATE_DB": str(self.state),
            "CODEX_HISTORY_DB": str(self.history), "HISTORICAL_PREVIEW": "0",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.settings = patch.multiple(api, STATE=str(self.root), DB=str(self.root / "legacy.sqlite"),
                                       SOURCE_DB=str(self.root / "projection.sqlite"), _live_cache=None)
        self.settings.start()
        self.addCleanup(self.settings.stop)
        with sqlite3.connect(self.state) as db:
            db.execute("CREATE TABLE threads(id TEXT PRIMARY KEY, archived INT, created_at INT, created_at_ms INT, source TEXT, thread_source TEXT)")
            db.executemany("INSERT INTO threads VALUES (?,0,?,?,?,?)", [
                ("fixture-worker", self.seconds - 100, self.ms - 100000, "vscode", "agent_created_thread"),
                ("fixture-reviewer", self.seconds - 100, self.ms - 100000, "vscode", "agent_created_thread"),
                ("fixture-guardian", self.seconds - 100, self.ms - 100000, '{"subagent":{"other":"guardian"}}', "guardian_review"),
            ])
        with sqlite3.connect(self.history) as db:
            db.execute("CREATE TABLE thread_turns(thread_id TEXT, turn_id TEXT, started_at INT, completed_at INT, status TEXT, rollout_ordinal INT)")
            db.execute("CREATE TABLE thread_items(thread_id TEXT, turn_id TEXT, item_type TEXT, created_at_ms INT, completed_at_ms INT, item_json TEXT)")
            db.execute("INSERT INTO thread_turns VALUES (?,?,?,?,?,?)",
                       ("fixture-guardian", "guardian-turn", self.seconds - 100, None, "inProgress", 1))
        (self.root / "codex_orchestration-1.json").write_text(json.dumps({
            "issue": 1, "thread_id": "fixture-worker", "role": "implementation", "started_at": "2026-12-21T11:58:00Z",
            "reviewer": {"thread_id": "fixture-reviewer", "role": "independent_review", "at": "2026-12-21T11:59:00Z"},
        }))

    def read(self):
        return api._live_overview(self.cutoff)

    def start(self, tid, turn="turn", ordinal=1):
        with sqlite3.connect(self.history) as db:
            db.execute("INSERT INTO thread_turns VALUES (?,?,?,?,?,?)",
                       (tid, turn, self.seconds - 5, None, "inProgress", ordinal))

    def test_idle_start_progress_finish_archive_and_handoff(self):
        self.assertEqual(self.read()["open_count"], 0)
        self.start("fixture-worker")
        started = self.read()
        self.assertEqual((started["open_count"], started["delegated_count"]), (1, 1))
        key = started["sessions"][0]["key"]
        with sqlite3.connect(self.history) as db:
            db.execute("INSERT INTO thread_items VALUES (?,?,?,?,?,?)", (
                "fixture-worker", "turn", "commandExecution", self.ms - 1000, self.ms + 1000,
                json.dumps({"command": "sqlite private fixture text", "exitCode": 0}),
            ))
        progress = self.read()
        self.assertEqual(progress["sessions"][0]["key"], key)
        self.assertEqual(progress["sessions"][0]["last_event_utc"], "2026-12-21T11:59:59Z")
        self.assertEqual(progress["activity"][0]["result"], "unconfirmed")
        self.assertNotIn("private fixture text", json.dumps(progress))
        self.assertNotIn("fixture-worker", json.dumps(progress))
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='completed',completed_at=? WHERE thread_id='fixture-worker'", (self.seconds,))
        self.start("fixture-reviewer")
        handoff = self.read()
        self.assertEqual((handoff["open_count"], handoff["delegated_count"]), (1, 0))
        self.assertEqual(handoff["sessions"][0]["label"], "Independent reviewer")
        with sqlite3.connect(self.state) as db:
            db.execute("UPDATE threads SET archived=1 WHERE id='fixture-worker'")
        self.assertEqual(handoff["sessions"], self.read()["sessions"])
        with sqlite3.connect(self.state) as db:
            db.execute("UPDATE threads SET archived=1 WHERE id='fixture-reviewer'")
        self.assertEqual(self.read()["open_count"], 0)

    def test_unknown_role_and_contradictory_terminal_evidence(self):
        self.start("fixture-worker")
        (self.root / "codex_orchestration-1.json").unlink()
        result = self.read()
        self.assertEqual(result["open_count"], 1)
        self.assertIsNone(result["delegated_count"])
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='failed' WHERE thread_id='fixture-worker'")
        result = self.read()
        self.assertIsNone(result["open_count"])
        self.assertEqual(result["sessions"][0]["status"], "Unconfirmed")

    def test_cache_expiry_outage_and_direct_mode_never_initializes_legacy(self):
        read = api._live_overview
        with patch.object(api, "time") as fake_time, patch.object(api, "_live_overview", side_effect=lambda _: read(self.cutoff)):
            clock = fake_time.monotonic
            clock.return_value = 100
            first = api.live_overview()
            self.assertEqual(first.status_code, 200)
            self.assertEqual(json.loads(first.body)["open_count"], 0)
            self.start("fixture-worker")
            clock.return_value = 104
            self.assertEqual(api.live_overview().body, first.body)
            clock.return_value = 106
            self.assertEqual(json.loads(api.live_overview().body)["open_count"], 1)
            self.history.rename(self.root / "missing.sqlite")
            clock.return_value = 112
            with self.assertRaises(HTTPException) as error:
                api.live_overview()
            self.assertEqual(error.exception.status_code, 503)
            with self.assertRaises(HTTPException):
                api.refresh_now()
            self.assertEqual(api.view_mode(), {"mode": "live"})

        async def isolated_startup():
            async with api.lifespan(api.app):
                self.assertFalse((self.root / "legacy.sqlite").exists())
                self.assertFalse((self.root / "projection.sqlite").exists())
        asyncio.run(isolated_startup())
