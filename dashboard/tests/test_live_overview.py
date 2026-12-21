import asyncio
import copy
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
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

    def launch_claim(self, *, turn="turn", at="2026-12-21T11:59:55Z", terminal=None):
        claim = {
            "thread_id": "fixture-worker", "turn_id": turn, "issue": 1,
            "role": "implementation", "started_at": at,
            "app_turn_status": "completed" if terminal else "inProgress",
            "launch_receipt": {"thread_id": "fixture-worker", "turn_id": turn,
                               "status": "inProgress", "at": at},
        }
        if terminal:
            claim["completed_at"] = terminal
        return claim

    def write_claim(self, claim):
        (self.root / "codex_orchestration-1.json").write_text(json.dumps(claim))

    def test_readable_history_missing_known_launch_and_recovery(self):
        self.assertEqual(self.read()["open_count"], 0)
        claim = self.launch_claim()
        self.write_claim(claim)
        missing = self.read()
        self.assertIsNone(missing["open_count"])
        self.assertIsNone(missing["delegated_count"])
        self.assertEqual(len(missing["sessions"]), 1)
        row = missing["sessions"][0]
        self.assertEqual(row["status"], "Unconfirmed")
        self.assertIn("incomplete", row["coverage"])
        self.assertIsNone(row["elapsed_seconds"])
        with patch.object(api, "_cached_live_snapshot", return_value=missing):
            self.assertEqual(api.health().status_code, 503)
        self.start("fixture-reviewer")
        partial = self.read()
        self.assertIsNone(partial["open_count"])
        self.assertEqual(sorted(r["status"] for r in partial["sessions"]), ["Active", "Unconfirmed"])
        self.start("fixture-worker")
        restored = self.read()
        self.assertEqual(restored["open_count"], 2)
        self.assertEqual(next(r["key"] for r in restored["sessions"] if r["label"]=="Worker"),row["key"])
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='completed',completed_at=? WHERE thread_id!='fixture-guardian'",
                       (self.seconds,))
        # A stale inProgress launch cannot revive its completed native turn.
        self.assertEqual(self.read()["open_count"], 0)

    def test_supersession_terminal_conflict_and_future_receipts(self):
        self.write_claim(self.launch_claim())
        self.start("fixture-worker", turn="old")
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='completed',completed_at=? WHERE turn_id='old'",
                       (self.seconds-3,))
        # Same-second different turn IDs cannot establish supersession without
        # the receipt's native turn row.
        self.assertIsNone(self.read()["open_count"])
        with sqlite3.connect(self.history) as db:
            db.execute("INSERT INTO thread_turns VALUES (?,?,?,?,?,?)",
                       ("fixture-worker","new",self.seconds-2,None,"inProgress",2))
        self.assertEqual(self.read()["open_count"], 1)
        self.start("fixture-worker",turn="turn",ordinal=1)
        self.assertEqual(self.read()["open_count"], 1)
        self.write_claim(self.launch_claim(turn="new", at="2026-12-21T11:59:58Z",
                                           terminal="2026-12-21T12:00:00Z"))
        self.assertIsNone(self.read()["open_count"])
        self.assertIn("disagree", self.read()["sessions"][0]["coverage"])
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET completed_at=?,status='completed' WHERE turn_id='new'", (self.seconds,))
        self.assertEqual(self.read()["open_count"], 0)
        self.write_claim(self.launch_claim(turn="future",at="2026-12-21T12:00:01Z"))
        self.assertEqual(self.read()["open_count"], 0)
        self.write_claim(self.launch_claim(turn="missing", at="2026-12-21T11:59:59Z",
                                           terminal="2026-12-21T12:00:01Z"))
        self.assertIsNone(self.read()["open_count"])
        self.write_claim(self.launch_claim(turn="missing", at="2026-12-21T11:59:59Z",
                                           terminal="2026-12-21T12:00:00Z"))
        self.assertEqual(self.read()["open_count"], 0)
        self.write_claim(self.launch_claim(turn="missing", at="2026-12-21T11:59:59Z"))
        with sqlite3.connect(self.state) as db:
            db.execute("UPDATE threads SET archived=1 WHERE id='fixture-worker'")
        self.assertEqual(self.read()["open_count"], 0)

    def test_launch_binding_and_nested_repair_do_not_create_phantom_worker(self):
        original = self.launch_claim(terminal="2026-12-21T11:59:58Z")
        newer = self.launch_claim(turn="repair", at="2026-12-21T11:59:59Z")
        original["repair_intent"] = newer
        original["duplicate"] = copy.deepcopy(newer)
        self.write_claim(original)
        self.assertEqual(len(self.read()["sessions"]), 1)
        self.assertIsNone(self.read()["open_count"])
        newer["launch_receipt"]["turn_id"] = "unrelated"
        original["duplicate"]["launch_receipt"]["thread_id"] = "fixture-guardian"
        self.write_claim(original)
        self.assertEqual(self.read()["open_count"], 0)
        # A valid Guardian receipt cannot introduce an excluded source row.
        guardian = self.launch_claim()
        guardian["thread_id"] = guardian["launch_receipt"]["thread_id"] = "fixture-guardian"
        self.write_claim(guardian)
        self.assertEqual(self.read()["open_count"], 0)

    def test_missing_state_for_corroborated_turn_preserves_known_rows(self):
        claim = self.launch_claim()
        claim["duplicate"] = copy.deepcopy(claim)
        claim["reviewer"] = {"thread_id": "fixture-reviewer", "role": "independent_review",
                             "at": "2026-12-21T11:59:00Z"}
        self.write_claim(claim)
        self.start("fixture-worker")
        before = self.read()
        self.assertEqual(before["open_count"], 1)
        worker_key = before["sessions"][0]["key"]
        with sqlite3.connect(self.state) as db:
            worker = db.execute("SELECT * FROM threads WHERE id='fixture-worker'").fetchone()
            db.execute("DELETE FROM threads WHERE id='fixture-worker'")
        missing = self.read()
        self.assertTrue(missing["state_coverage_incomplete"])
        self.assertIsNone(missing["open_count"])
        self.assertIsNone(missing["delegated_count"])
        self.assertEqual(missing["sessions"], [])
        with patch.object(api, "_cached_live_snapshot", return_value=missing):
            self.assertEqual(api.health().status_code, 503)
        self.start("fixture-reviewer")
        partial = self.read()
        self.assertTrue(partial["state_coverage_incomplete"])
        self.assertIsNone(partial["open_count"])
        self.assertEqual([r["label"] for r in partial["sessions"]], ["Independent reviewer"])
        self.assertEqual(partial["sessions"][0]["status"], "Active")
        self.assertNotIn("fixture-worker", json.dumps(partial))
        with sqlite3.connect(self.state) as db:
            db.execute("INSERT INTO threads VALUES (?,?,?,?,?,?)", worker)
        restored = self.read()
        self.assertFalse(restored["state_coverage_incomplete"])
        self.assertEqual(restored["open_count"], 2)
        self.assertIn(worker_key, [r["key"] for r in restored["sessions"]])

    def test_missing_state_exclusions_and_stale_or_unmatched_receipts(self):
        self.write_claim(self.launch_claim())
        self.start("fixture-worker")
        # The row exists but is expressly outside the currently visible scope.
        for column, value in (
            ("archived", 1), ("thread_source", "guardian_review"),
            ("thread_source", "subagent"), ("source", "guardian"),
            ("created_at_ms", self.ms + 1000),
        ):
            with self.subTest(column=column, value=value), sqlite3.connect(self.state) as db:
                db.execute("UPDATE threads SET archived=0, thread_source='agent_created_thread', "
                           "source='vscode', created_at_ms=? WHERE id='fixture-worker'", (self.ms - 5000,))
                db.execute(f"UPDATE threads SET {column}=? WHERE id='fixture-worker'", (value,))
                db.commit()
                view = self.read()
                self.assertEqual(view["open_count"], 0)
                self.assertFalse(view["state_coverage_incomplete"])
        with sqlite3.connect(self.state) as db:
            db.execute("DELETE FROM threads WHERE id='fixture-worker'")
        # An unmatched/future/malformed launch is not positive current native
        # corroboration, and a receipt for an excluded Guardian is ignored.
        for claim in (
            self.launch_claim(turn="unmatched"),
            self.launch_claim(at="2026-12-21T12:00:01Z"),
        ):
            self.write_claim(claim)
            self.assertEqual(self.read()["open_count"], 0)
        malformed = self.launch_claim()
        malformed["launch_receipt"]["thread_id"] = "fixture-other"
        self.write_claim(malformed)
        self.assertEqual(self.read()["open_count"], 0)
        guardian = self.launch_claim(turn="guardian-turn")
        guardian["thread_id"] = guardian["launch_receipt"]["thread_id"] = "fixture-guardian"
        self.write_claim(guardian)
        self.assertEqual(self.read()["open_count"],0)
        # A later recorded native turn supersedes an older bound receipt.
        self.write_claim(self.launch_claim())
        with sqlite3.connect(self.history) as db:
            db.execute("INSERT INTO thread_turns VALUES (?,?,?,?,?,?)", ("fixture-worker", "new",
                       self.seconds - 2, self.seconds, "completed", 2))
        view = self.read()
        self.assertEqual(view["open_count"], 0)
        self.assertFalse(view["state_coverage_incomplete"])

    def test_missing_state_terminal_and_contradictory_native_coverage(self):
        self.write_claim(self.launch_claim(terminal="2026-12-21T12:00:00Z"))
        self.start("fixture-worker")
        with sqlite3.connect(self.state) as db:
            db.execute("DELETE FROM threads WHERE id='fixture-worker'")
        # App terminal receipt disagrees with a still-open native turn.
        self.assertTrue(self.read()["state_coverage_incomplete"])
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET completed_at=? WHERE thread_id='fixture-worker'", (self.seconds,))
        # Native completion timestamp and inProgress status disagree.
        self.assertTrue(self.read()["state_coverage_incomplete"])
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET status='completed' WHERE thread_id='fixture-worker'")
        result = self.read()
        self.assertFalse(result["state_coverage_incomplete"])
        self.assertEqual(result["open_count"], 0)
        # A completion beyond the cutoff cannot establish an earlier idle turn.
        with sqlite3.connect(self.history) as db:
            db.execute("UPDATE thread_turns SET completed_at=? WHERE thread_id='fixture-worker'", (self.seconds+1,))
        self.assertTrue(self.read()["state_coverage_incomplete"])

    def test_state_gap_cache_expiry_reappearance_and_unavailable_state(self):
        self.write_claim(self.launch_claim())
        self.start("fixture-worker")
        read = api._live_overview
        with patch.object(api, "time") as fake_time, patch.object(api, "_live_overview", side_effect=lambda _:read(self.cutoff)):
            clock = fake_time.monotonic
            clock.return_value = 100
            first = api.live_overview()
            self.assertEqual(json.loads(first.body)["open_count"],1)
            with sqlite3.connect(self.state) as db:
                worker = db.execute("SELECT * FROM threads WHERE id='fixture-worker'").fetchone()
                db.execute("DELETE FROM threads WHERE id='fixture-worker'")
            clock.return_value = 104
            self.assertEqual(api.live_overview().body,first.body)
            self.assertEqual(api.health()["status"],"ok")
            clock.return_value = 106
            partial = api.live_overview()
            self.assertIsNone(json.loads(partial.body)["open_count"])
            self.assertEqual(api.health().status_code,503)
            with sqlite3.connect(self.state) as db:
                db.execute("INSERT INTO threads VALUES (?,?,?,?,?,?)", worker)
            clock.return_value = 112
            self.assertEqual(json.loads(api.live_overview().body)["open_count"],1)
            self.state.rename(self.root / "missing-state.sqlite")
            clock.return_value = 118
            with self.assertRaises(HTTPException) as error:
                api.live_overview()
            self.assertEqual(error.exception.status_code,503)
            self.assertEqual(api.health().status_code,503)

    def test_empty_state_requires_compatible_history(self):
        with sqlite3.connect(self.state) as db:
            db.execute("DELETE FROM threads")
        self.assertEqual(self.read()["open_count"],0)
        with sqlite3.connect(self.history) as db:
            db.execute("DROP TABLE thread_turns")
        with self.assertRaises(sqlite3.Error):
            self.read()
        read = api._live_overview
        with patch.object(api, "_live_overview", side_effect=lambda _:read(self.cutoff)):
            with self.assertRaises(HTTPException) as error:
                api.live_overview()
            self.assertEqual(error.exception.status_code,503)
            self.assertEqual(api.health().status_code,503)

    def ci_claim(self):
        sha = "a" * 40
        return {
            "repository":"allen141/Codex-orchestration", "issue":1, "sha":sha,
            "branch":"codex/fixture", "pr_number":1, "updated_at":"2026-12-21T11:30:00Z",
            "ci":{"repo":"allen141/Codex-orchestration", "head_sha":sha, "head_branch":"codex/fixture",
                  "name":"Dashboard", "path":".github/workflows/dashboard.yml", "event":"pull_request",
                  "id":101, "run_attempt":1, "identity":True, "pass":True, "linked":[1],
                  "status":"completed", "conclusion":"success", "updated_at":"2026-12-21T10:00:00Z",
                  "jobs":[{"name":"dashboard-tests", "id":201, "run_id":101, "run_attempt":1,
                           "head_sha":sha, "status":"completed", "conclusion":"success"}]},
        }

    def test_current_verified_ci_receipt_cutoffs_and_historical_exclusion(self):
        claim = self.ci_claim()
        self.write_claim(claim)
        result = self.read()["context"]["checks"]
        self.assertEqual(result["dashboard_tests_success"],1)
        self.assertEqual(result["events"],[{"at":"2026-12-21T10:00:00Z","issue":1,"result":"passed"}])
        self.assertIn("partial", result["coverage"])
        # The result is eligible only after the enclosing observed snapshot,
        # and leaves the two-hour window immediately after its inclusive edge.
        self.assertIsNone(api._live_ci_receipts({1:claim},self.cutoff-timedelta(minutes=31)).get("101"))
        self.assertIsNone(api._live_ci_receipts({1:claim},self.cutoff+timedelta(microseconds=1))["101"])
        self.assertIsNotNone(api._live_ci_receipts({1:claim},self.cutoff-timedelta(minutes=30))["101"])
        (self.root / "coordinator.json").write_text("{}")
        (self.root / "codex_orchestration-5.json").write_text(json.dumps(claim))
        historical = api._historical_context(self.cutoff)
        self.assertEqual(historical["checks"]["dashboard_tests_success"],0)

    def test_current_receipt_requires_exact_identity_and_success(self):
        for key,value in [
            ("head_sha","b"*40),("repo","example/other"),("head_branch","other"),
            ("path","other.yml"),("identity",False),("pass",False),
            ("conclusion","failure"),("status","in_progress"),("run_attempt",2),
            ("updated_at","2026-12-21T12:00:01Z"),("linked",[9]),
        ]:
            with self.subTest(key=key):
                claim = self.ci_claim()
                claim["ci"][key] = value
                self.write_claim(claim)
                self.assertIsNone(self.read()["context"]["checks"])
        for key,value in [
            ("status","queued"),("conclusion","skipped"),("head_sha","b"*40),
            ("run_attempt",2),("run_id",999),("name","dashboard-image"),
        ]:
            with self.subTest(job=key):
                claim = self.ci_claim()
                claim["ci"]["jobs"][0][key]=value
                self.write_claim(claim)
                self.assertIsNone(self.read()["context"]["checks"])

    def test_ci_deduplicates_copies_and_replaced_attempts(self):
        first = self.ci_claim()
        second = copy.deepcopy(first)
        second["issue"] = 2
        second["ci"]["jobs"].append(copy.deepcopy(second["ci"]["jobs"][0]))
        events = api._live_ci_receipts({1:first,2:second}, self.cutoff)
        self.assertEqual(len(events),1)
        self.assertIsNone(events["101"]["issue"])
        # Conflicting job identities in the same run attempt are not a
        # deduplicated successful check.
        second["ci"]["jobs"] = [dict(second["ci"]["jobs"][0], id=999)]
        self.assertIsNone(api._live_ci_receipts({1:first,2:second}, self.cutoff)["101"])
        second["ci"]["jobs"] = [copy.deepcopy(first["ci"]["jobs"][0])]
        second["ci"]["updated_at"] = "2026-12-21T11:00:00+01:00"
        self.assertEqual(api._live_ci_receipts({1:first,2:second}, self.cutoff)["101"]["at"],
                         "2026-12-21T10:00:00Z")
        second["ci"]["run_attempt"] = 2
        for job in second["ci"]["jobs"]:
            job["run_attempt"]=2
            job["id"]=202
        second["ci"]["updated_at"]="2026-12-21T10:30:00Z"
        events = api._live_ci_receipts({1:first,2:second}, self.cutoff)
        self.assertEqual(events["101"]["at"],"2026-12-21T10:30:00Z")
        second["ci"]["pass"]=False
        self.assertIsNone(api._live_ci_receipts({1:first,2:second},self.cutoff)["101"])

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
