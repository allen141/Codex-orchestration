import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
import api


class AgentDetailsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / "state.sqlite"
        self.history = self.root / "history.sqlite"
        self.cutoff = datetime(2026, 12, 20, 23, 49, 30, tzinfo=timezone.utc)
        self.seconds = int(self.cutoff.timestamp())
        self.ms = self.seconds * 1000
        env = patch.dict(os.environ, {
            "LIVE_OVERVIEW": "1", "HISTORICAL_PREVIEW": "0",
            "CODEX_STATE_DB": str(self.state), "CODEX_HISTORY_DB": str(self.history),
            "HISTORICAL_THREAD_IDS": "private-active,private-archive,private-no-turn,private-excluded",
        })
        env.start()
        self.addCleanup(env.stop)
        state = patch.object(api, "STATE", str(self.root))
        state.start()
        self.addCleanup(state.stop)
        # Freeze live observations without changing the native source timestamps.
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return self.cutoff
        clock = patch.object(api, "datetime", Clock)
        clock.start()
        self.addCleanup(clock.stop)
        with sqlite3.connect(self.state) as db:
            db.execute("""CREATE TABLE threads (
                id TEXT PRIMARY KEY, archived INT, created_at INT, created_at_ms INT,
                updated_at INT, updated_at_ms INT, source TEXT, thread_source TEXT,
                model TEXT, reasoning_effort TEXT, title TEXT)""")
            db.executemany("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
                (tid, archive, self.seconds-60, self.ms-60000, self.seconds-1,
                 self.ms-1000, source, kind, model, "high", "private title")
                for tid, archive, source, kind, model in [
                    ("private-active", 0, "vscode", "agent_created_thread", "gpt-6.2-sol"),
                    ("private-archive", 1, "vscode", "user", "gpt-6-luna"),
                    ("private-no-turn", 0, "vscode", "user", "private model string"),
                    ("private-excluded", 0, "guardian", "guardian_review", "gpt-6.2-sol"),
                    ("private-nested", 0, "vscode", "subagent", "gpt-6.2-sol"),
                ]
            ])
        with sqlite3.connect(self.history) as db:
            db.execute("""CREATE TABLE thread_turns(thread_id TEXT, turn_id TEXT, started_at INT,
                completed_at INT, status TEXT, rollout_ordinal INT, error_json TEXT)""")
            db.execute("""CREATE TABLE thread_items(thread_id TEXT, turn_id TEXT, item_type TEXT,
                created_at_ms INT, completed_at_ms INT, item_json TEXT)""")
            db.executemany("INSERT INTO thread_turns VALUES (?,?,?,?,?,1,NULL)", [
                ("private-active", "private-turn", self.seconds-20, None, "inProgress"),
                ("private-archive", "archive-turn", self.seconds-30, self.seconds-5, "completed"),
                ("private-excluded", "excluded-turn", self.seconds-10, None, "inProgress"),
                ("private-nested", "nested-turn", self.seconds-10, None, "inProgress"),
            ])
            db.executemany("INSERT INTO thread_items VALUES (?,?,?,?,?,?)", [
                ("private-active", "private-turn", "commandExecution", self.ms-2000, None, "private raw command"),
                ("private-active", "private-turn", "agentMessage", self.ms+1000, None, "private future item"),
                ("private-active", "private-turn", "reasoning", self.ms-1000, None, "private reasoning"),
            ])
        self.claim = {
            "thread_id": "private-active", "turn_id": "private-turn", "role": "implementation",
            "issue": 5, "started_at": "2026-12-20T23:49:10Z",
            "launch_receipt": {"thread_id": "private-active", "turn_id": "private-turn",
                               "status": "inProgress", "at": "2026-12-20T23:49:10Z",
                               "model": "gpt-6.2-sol", "reasoning_effort": "high"},
        }
        self.write_claim()

    def write_claim(self):
        (self.root / "codex_orchestration-5.json").write_text(json.dumps(self.claim))

    def snapshot(self, historical=False):
        return json.loads(api.direct_agents(historical=historical, step=1).body)

    def row(self, tid, snapshot=None):
        key = "session-" + hashlib.sha256(tid.encode()).hexdigest()[:16]
        return next(row for row in (snapshot or self.snapshot())["sessions"] if row["key"] == key)

    def test_bound_metadata_active_archive_unknown_and_privacy(self):
        data = self.snapshot()
        self.assertEqual(len(data["sessions"]), 3)
        active = self.row("private-active", data)
        self.assertEqual((active["status"], active["role"], active["issue"], active["model"], active["effort"]),
                         ("Working", "Worker", 5, "gpt-6.2-sol", "high"))
        self.assertEqual(active["activity"], "Command operation recorded")
        self.assertEqual(active["last_update"], "2026-12-20T23:49:28Z")
        archived = self.row("private-archive", data)
        self.assertEqual((archived["status"], archived["archived"], archived["task"]), ("Completed", True, None))
        unknown = self.row("private-no-turn", data)
        self.assertEqual((unknown["status"], unknown["role"], unknown["model"]), ("Unknown", None, None))
        self.assertTrue(data["coverage_incomplete"])
        self.assertNotIn("private", json.dumps(data))
        self.assertNotIn("item_json", json.dumps(data))
        self.assertNotIn("turn_id", json.dumps(data))

    def test_conflicting_nested_roles_remain_unavailable(self):
        self.claim["other"] = {"reviewer_session_id": "private-active", "issue": 5,
                               "at": "2026-12-20T23:49:10Z"}
        self.write_claim()
        row = self.row("private-active")
        self.assertEqual(row["status"], "Working")
        self.assertIsNone(row["role"])
        self.assertIsNone(row["task"])

    def test_task_title_requires_bound_registered_issue_observation(self):
        title = "Dashboard phase 3 · Fixture check"
        self.claim.update(repository="allen141/Codex-orchestration", issue_title=title,
                          pre_dispatch={"at": "2026-12-20T23:49:05Z"},
                          github_at_dispatch={"issue": {"number": 5, "title": title,
                              "html_url": "https://github.com/allen141/Codex-orchestration/issues/5"}})
        self.write_claim()
        row = self.row("private-active")
        self.assertEqual(row["task"], title)
        self.assertEqual(row["task_at"], "2026-12-20T23:49:05Z")
        self.claim["pre_dispatch"]["at"] = "2026-12-20T23:49:31Z"
        self.write_claim()
        self.assertEqual(self.row("private-active")["task"], "Worker · Issue #5")
        self.claim["pre_dispatch"]["at"] = "2026-12-20T23:49:05Z"
        self.claim["issue_title"] = "Dashboard /private/path"
        self.claim["github_at_dispatch"]["issue"]["title"] = self.claim["issue_title"]
        self.write_claim()
        self.assertEqual(self.row("private-active")["task"], "Worker · Issue #5")

    def test_idle_blocked_conflict_and_selection_identity_after_archive(self):
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='completed',completed_at=? WHERE thread_id='private-active'",
                       (self.seconds-3,))
        self.claim.update(app_turn_status="completed", completed_at="2026-12-20T23:49:27Z",
                          updated_at="2026-12-20T23:49:30Z", thread_status="idle")
        self.write_claim()
        row = self.row("private-active")
        self.assertEqual(row["status"], "Idle")
        self.claim.update(status="blocked", blocker_code="private blocker")
        self.write_claim()
        blocked = self.row("private-active")
        self.assertEqual(blocked["status"], "Blocked")
        self.assertNotIn("private blocker", json.dumps(blocked))
        with sqlite3.connect(self.state) as db:
            db.execute("UPDATE threads SET archived=1 WHERE id='private-active'")
        self.assertEqual(self.row("private-active")["key"], row["key"])
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='inProgress' WHERE thread_id='private-active'")
        self.assertEqual(self.row("private-active")["status"], "Unknown")

    def test_historical_cutoff_and_mutable_settings(self):
        with sqlite3.connect(self.state) as db:
            db.execute("UPDATE threads SET updated_at_ms=?,model='gpt-6.3-astra' WHERE id='private-active'",
                       (self.ms+20000,))
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='completed',completed_at=? WHERE thread_id='private-active'",
                       (self.seconds+10,))
        # The exact bound launch can establish its own settings at cutoff.
        data = self.snapshot(historical=True)
        row = next(r for r in data["sessions"] if r["key"] == "session-1")
        self.assertEqual(row["status"], "Working")
        self.assertEqual(row["model"], "gpt-6.2-sol")
        self.assertIsNone(row["archived"])
        self.assertEqual(row["last_update"], "2026-12-20T23:49:28Z")
        self.claim["launch_receipt"]["at"] = "2026-12-20T23:49:31Z"
        self.write_claim()
        row = next(r for r in self.snapshot(historical=True)["sessions"] if r["key"] == "session-1")
        self.assertIsNone(row["model"])

    def test_missing_or_conflicting_turn_evidence(self):
        with sqlite3.connect(self.history) as db:
            db.execute("DELETE FROM thread_turns WHERE thread_id='private-active'")
        row = self.row("private-active")
        self.assertEqual(row["status"], "Unknown")
        self.assertIn("incomplete", row["status_evidence"])
        with sqlite3.connect(self.history) as db:
            db.execute("INSERT INTO thread_turns VALUES (?,?,?,?,?,1,NULL)",
                       ("private-active", "private-turn", self.seconds-20, None, "inProgress"))
        self.claim["launch_receipt"]["model"] = "gpt-6-luna"
        self.write_claim()
        self.assertIsNone(self.row("private-active")["model"])
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='completed',completed_at=?,error_json='private error' WHERE thread_id='private-active'",
                       (self.seconds-1,))
        self.assertEqual(self.row("private-active")["status"], "Unknown")

    def test_terminal_conflict_and_error_bearing_open_turn(self):
        # R35-R1-001: a native completion cannot override an incompatible
        # same-turn App terminal outcome, even if a second receipt agrees.
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='completed',completed_at=? WHERE thread_id='private-active'",
                       (self.seconds-3,))
        self.claim.update(app_turn_status="failed", completed_at="2026-12-20T23:49:27Z",
                          updated_at="2026-12-20T23:49:29Z")
        self.claim["agreeing_copy"] = {**self.claim, "app_turn_status": "completed"}
        self.write_claim()
        row = self.row("private-active")
        self.assertEqual(row["status"], "Unknown")
        self.assertIn("disagree", row["status_evidence"])
        self.assertTrue(self.snapshot()["coverage_incomplete"])
        del self.claim["agreeing_copy"]
        self.claim.update(app_turn_status="completed", completed_at="2026-12-20T23:49:26Z")
        self.write_claim()
        self.assertEqual(self.row("private-active")["status"], "Unknown")
        self.claim["completed_at"] = "2026-12-20T23:49:27Z"
        self.write_claim()
        self.assertEqual(self.row("private-active")["status"], "Completed")
        self.claim.pop("app_turn_status")
        self.claim.pop("completed_at")
        self.write_claim()
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='inProgress',completed_at=NULL,error_json='private error' WHERE thread_id='private-active'")
        row = self.row("private-active")
        self.assertEqual(row["status"], "Unknown")
        self.assertIn("error evidence", row["status_evidence"])
        self.assertNotIn("private error", json.dumps(row))
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET error_json=NULL WHERE thread_id='private-active'")
        self.assertEqual(self.row("private-active")["status"], "Working")

    def test_later_error_and_terminal_observations_do_not_cross_historical_cutoff(self):
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='failed',completed_at=?,error_json='private error' WHERE thread_id='private-active'",
                       (self.seconds+2,))
        self.claim.update(app_turn_status="failed", completed_at="2026-12-20T23:49:32Z",
                          updated_at="2026-12-20T23:49:33Z")
        self.write_claim()
        row = next(r for r in self.snapshot(historical=True)["sessions"] if r["key"] == "session-1")
        self.assertEqual(row["status"], "Working")
        self.assertNotIn("error", row["status_evidence"])
        later = json.loads(api.direct_agents(historical=True, at="2026-12-20T23:49:34Z").body)
        row = next(r for r in later["sessions"] if r["key"] == "session-1")
        self.assertEqual(row["status"], "Unknown")
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='completed',completed_at=?,error_json=NULL WHERE thread_id='private-active'",
                       (self.seconds-3,))
        self.claim.update(completed_at="2026-12-20T23:49:27Z", updated_at="2026-12-20T23:49:31Z")
        self.write_claim()
        row = next(r for r in self.snapshot(historical=True)["sessions"] if r["key"] == "session-1")
        self.assertEqual(row["status"], "Completed")
        later = json.loads(api.direct_agents(historical=True, at="2026-12-20T23:49:31Z").body)
        self.assertEqual(next(r for r in later["sessions"] if r["key"] == "session-1")["status"], "Unknown")

    def test_latest_missing_terminal_turn_withholds_old_details_until_catchup(self):
        # R35-R1-002: Overview can settle its open count from a terminal
        # receipt, while Agents must wait for the matching native turn.
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='completed',completed_at=? WHERE thread_id='private-active'",
                       (self.seconds-3,))
        self.claim.update(turn_id="later-turn", started_at="2026-12-20T23:49:28Z",
                          app_turn_status="completed", completed_at="2026-12-20T23:49:29Z",
                          updated_at="2026-12-20T23:49:30Z")
        self.claim["launch_receipt"].update(turn_id="later-turn", at="2026-12-20T23:49:28Z")
        self.write_claim()
        row = self.row("private-active")
        self.assertEqual(row["status"], "Unknown")
        self.assertIn("incomplete", row["status_evidence"])
        for field in ("started_at", "last_update", "activity", "model", "effort", "model_at", "effort_at", "status_at"):
            self.assertIsNone(row[field], field)
        self.assertTrue(self.snapshot()["coverage_incomplete"])
        replay = next(r for r in self.snapshot(historical=True)["sessions"] if r["key"] == "session-1")
        self.assertEqual(replay["status"], "Unknown")
        self.assertIsNone(replay["started_at"])
        with sqlite3.connect(self.history) as db:
            db.execute("INSERT INTO thread_turns VALUES (?,?,?,?,?,2,NULL)",
                       ("private-active", "later-turn", self.seconds-2, self.seconds-1, "completed"))
        recovered = self.row("private-active")
        self.assertEqual(recovered["key"], row["key"])
        self.assertEqual(recovered["status"], "Completed")
        self.assertEqual(recovered["started_at"], "2026-12-20T23:49:28Z")
        self.assertEqual(recovered["last_update"], "2026-12-20T23:49:29Z")
        self.assertEqual(recovered["activity"], "Turn ended")
        # A native turn ordered after the old receipt supersedes it, including
        # when the older turn row was pruned.
        with sqlite3.connect(self.history) as db:
            db.execute("DELETE FROM thread_turns WHERE turn_id='later-turn'")
            db.execute("INSERT INTO thread_turns VALUES (?,?,?,?,?,3,NULL)",
                       ("private-active", "newest-turn", self.seconds-1, None, "inProgress"))
        newest = self.row("private-active")
        self.assertEqual(newest["status"], "Working")
        self.assertEqual(newest["started_at"], "2026-12-20T23:49:29Z")

    def test_historical_preview_overrides_live_flag_for_agents(self):
        with patch.dict(os.environ, {"HISTORICAL_PREVIEW": "1", "LIVE_OVERVIEW": "1"}), \
                patch.object(api, "_live_records", side_effect=AssertionError("live read in preview")):
            payload = self.snapshot(historical=False)
            self.assertEqual(payload["cutoff_utc"], "2026-12-20T23:49:30Z")
            self.assertEqual({r["key"] for r in payload["sessions"]},
                             {"session-1", "session-2", "session-3"})
            self.assertTrue(all(r["archived"] is None for r in payload["sessions"]))

    def test_unavailable_empty_and_disabled(self):
        with sqlite3.connect(self.state) as db:
            db.execute("DELETE FROM threads")
        (self.root / "codex_orchestration-5.json").unlink()
        rows = self.snapshot()
        self.assertEqual(rows["sessions"], [])
        self.assertFalse(rows["coverage_incomplete"])
        self.history.unlink()
        with self.assertRaises(HTTPException) as unavailable:
            self.snapshot()
        self.assertEqual(unavailable.exception.status_code, 503)
        with patch.dict(os.environ, {"LIVE_OVERVIEW": "0"}):
            with self.assertRaises(HTTPException) as disabled:
                self.snapshot()
            self.assertEqual(disabled.exception.status_code, 404)
