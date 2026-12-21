import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_ci_window_deduplicates_records_and_capacity_uses_latest_native_pre_cutoff_sample(self):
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
        def usage(at, percent):
            return {"checked_at": at, "source": "native app-server account/rateLimits/read", "primary": {"used_percent": percent, "window_minutes": 10080, "resets_at": 1798346417}, "secondary": {"available": False, "remaining_percent": None}}
        records = self.root / "orchestration.jsonl"
        records.write_text("\n".join(json.dumps({"event_type": "coordinator_poll", "time": at, "capacity": usage(checked, percent)}) for at, checked, percent in [
            ("2026-12-20T20:23:18Z", "2026-12-20T20:23:17Z", 14),
            ("2026-12-20T20:24:38Z", "2026-12-20T20:24:38Z", 99),
        ]) + "\n")
        previous_records = os.environ.get("HISTORICAL_ORCHESTRATION_RECORDS")
        os.environ["HISTORICAL_ORCHESTRATION_RECORDS"] = str(records)
        try: context = api._historical_context(cutoff)
        finally:
            if previous_records is None: os.environ.pop("HISTORICAL_ORCHESTRATION_RECORDS", None)
            else: os.environ["HISTORICAL_ORCHESTRATION_RECORDS"] = previous_records
        self.assertEqual(context["checks"]["dashboard_tests_success"], 6)
        self.assertEqual(len(context["checks"]["events"]), 6)
        self.assertIsNone(context["checks"]["events"][0]["issue"])
        self.assertEqual(context["capacity"]["weekly"]["weekly_used_percent"], 14)
        self.assertEqual(context["capacity"]["weekly"]["observed_at"], "2026-12-20T20:23:17Z")
        self.assertEqual(context["capacity"]["weekly"]["age_seconds"], 73)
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
        self.assertIsNone(context["holds"])
        self.assertIsNone(context["release"])

    def test_assignment_coverage_controls_worker_count_without_changing_active_sessions(self):
        state_db = self.root / "state.sqlite"
        history_db = self.root / "history.sqlite"
        threads = ["fixture-coordinator", "fixture-worker", "fixture-chat", "fixture-reviewer"]
        start = int(api.datetime.fromisoformat("2026-12-20T20:05:00+00:00").timestamp())
        end = int(api.datetime.fromisoformat("2026-12-20T20:30:00+00:00").timestamp())
        with sqlite3.connect(state_db) as db:
            db.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, created_at_ms INTEGER, model TEXT, reasoning_effort TEXT, source TEXT)")
            db.executemany("INSERT INTO threads VALUES (?, ?, NULL, NULL, 'Codex')",
                           [(thread, start * 1000) for thread in threads])
        with sqlite3.connect(history_db) as db:
            db.execute("CREATE TABLE thread_turns (thread_id TEXT, started_at INTEGER, completed_at INTEGER, status TEXT, rollout_ordinal INTEGER)")
            db.execute("CREATE TABLE thread_items (thread_id TEXT, created_at_ms INTEGER, completed_at_ms INTEGER, item_type TEXT, item_json TEXT)")
            db.executemany("INSERT INTO thread_turns VALUES (?, ?, ?, 'completed', 1)",
                           [(thread, start, end) for thread in threads])
        coordinator = {"thread_id": threads[0], "role": "coordinator", "at": "2026-12-20T20:05:00Z"}
        worker = {"thread_id": threads[1], "role": "implementation", "issue": 5, "at": "2026-12-20T20:06:00Z"}
        chat = {"thread_id": threads[2], "role": "interactive", "at": "2026-12-20T20:07:00Z"}
        reviewer = {"thread_id": threads[3], "role": "independent_review", "issue": 5, "at": "2026-12-20T20:08:00Z"}
        future = {"thread_id": threads[2], "role": "implementation", "at": "2026-12-20T20:25:00Z"}
        coordinator_file = self.root / "coordinator.json"
        issue_file = self.root / "codex_orchestration-5.json"

        with patch.dict(os.environ, {
            "HISTORICAL_PREVIEW": "1", "HISTORICAL_THREAD_IDS": ",".join(threads),
            "CODEX_STATE_DB": str(state_db), "CODEX_HISTORY_DB": str(history_db),
        }):
            def check(roles, delegated, count, **cutoff):
                payload = api.historical_overview(**cutoff)
                self.assertEqual(payload["open_count"], len(roles))
                self.assertEqual([row["label"] for row in payload["sessions"]], roles)
                self.assertEqual([row["delegated"] for row in payload["sessions"]], delegated)
                self.assertEqual(payload["delegated_count"], count)
                for thread in threads:
                    self.assertNotIn(thread, json.dumps(payload))
                return payload

            known_roles = ["Coordinator", "Worker", "Interactive chat", "Independent reviewer"]
            known_delegated = [False, True, False, False]
            self._write("coordinator.json", {"assignments": [coordinator, chat, future]})
            self._write("codex_orchestration-5.json", {"assignments": [worker, reviewer]})
            known = check(known_roles, known_delegated, 1)
            self.assertEqual(known["sessions"][1]["issue"], 5)
            # A later recorded assignment must not change an earlier replay.
            check(known_roles[:2] + ["Worker", known_roles[3]], [False, True, True, False], 2,
                  at="2026-12-20T20:25:00Z")
            issue_file.unlink()
            check(["Coordinator", "Role unavailable", "Interactive chat", "Role unavailable"],
                  [False, None, False, None], None)
            coordinator_file.unlink()
            check(["Role unavailable"] * 4, [None] * 4, None)
            check([], [], 0, at="2026-12-20T20:30:00Z")
            # A readable file with no qualifying role still leaves it unknown.
            self._write("coordinator.json", {"assignments": [coordinator, future,
                {"thread_id": threads[2], "role": "unrecognized fixture role", "at": "2026-12-20T20:10:00Z"}]})
            self._write("codex_orchestration-5.json", {"assignments": [worker, reviewer]})
            check(["Coordinator", "Worker", "Role unavailable", "Independent reviewer"],
                  [False, True, None, False], None)
            self._write("coordinator.json", {"assignments": [coordinator, chat, future]})
            self.assertEqual(check(known_roles, known_delegated, 1), known)

            # Equally recent role observations are unordered across files.
            conflict = {**worker, "role": "interactive", "at": "2026-12-20T21:06:00+01:00"}
            unknown_roles = ["Coordinator", "Role unavailable", "Interactive chat", "Independent reviewer"]
            unknown_delegated = [False, None, False, False]
            for first, second in ((worker, conflict), (conflict, worker)):
                with self.subTest(first=first["role"], second=second["role"]):
                    self._write("coordinator.json", {"assignments": [coordinator, chat, second, second]})
                    self._write("codex_orchestration-5.json", {"assignments": [first, reviewer]})
                    ambiguous = check(unknown_roles, unknown_delegated, None)
                    self.assertIsNone(ambiguous["sessions"][1]["issue"])
                    # A later unambiguous observation resolves a prior conflict.
                    later = {**worker, "at": "2026-12-20T20:25:00Z"}
                    self._write("coordinator.json", {"assignments": [later, coordinator, chat, second]})
                    check(unknown_roles, unknown_delegated, None)
                    check(known_roles, known_delegated, 1, at="2026-12-20T20:25:00Z")

            # Agreeing duplicates preserve the known assignment. A future
            # contradiction is invisible until the instant it is observed.
            later = {**worker, "at": "2026-12-20T20:25:00Z"}
            later_conflict = {**later, "role": "interactive"}
            self._write("coordinator.json", {"assignments": [coordinator, chat, worker, later_conflict]})
            self._write("codex_orchestration-5.json", {"assignments": [worker, reviewer, later]})
            check(known_roles, known_delegated, 1)
            check(unknown_roles, unknown_delegated, None, at="2026-12-20T20:25:00Z")
            # A role link can also conflict with another link in the same record.
            self._write("coordinator.json", {"assignments": [coordinator, chat]})
            self._write("codex_orchestration-5.json", {
                "assignments": [{**worker, "reviewer_session_id": threads[1]}, reviewer]})
            check(unknown_roles, unknown_delegated, None)

            # Agreeing roles with distinct explicit issues keep the role known
            # while withholding the disputed issue.
            self._write("coordinator.json", {"assignments": [coordinator, chat, {**worker, "issue": 6}]})
            self._write("codex_orchestration-5.json", {"assignments": [worker, reviewer]})
            self.assertIsNone(check(known_roles, known_delegated, 1)["sessions"][1]["issue"])
            self._write("coordinator.json", {"assignments": [coordinator, chat, future]})
            self.assertEqual(check(known_roles, known_delegated, 1), known)
            # A fully classified active set may also have genuinely zero workers.
            self._write("codex_orchestration-5.json", {"assignments": [{**worker, "role": "interactive"}, reviewer]})
            check(["Coordinator", "Interactive chat", "Interactive chat", "Independent reviewer"],
                  [False] * 4, 0)

    def test_release_approval_forward_hold_and_history_delivery_are_distinct_and_cutoff_bounded(self):
        self._write("coordinator.json", {"issue_records": {"allen141/Codex-orchestration#5": {"release_intervention": {"started_at": "2026-12-20T22:57:57Z"}}}})
        self._write("codex_orchestration-5.json", {
            "review_history": [{"ended_at": "2026-12-21T00:01:56Z", "approved_rollback": "approved"}],
            "rollback_baseline": {"at": "2026-12-21T00:02:19Z", "forward_deployment_authorized": False, "history_delivered": False},
        })
        before = api._historical_context(api.datetime.fromisoformat("2026-12-20T23:58:30+00:00"))
        self.assertEqual(before["release"]["rollback_approval"]["status"], "not_recorded_by_cutoff")
        self.assertEqual(before["release"]["history_delivery"]["status"], "not_recorded_by_cutoff")
        cutoff = api._historical_context(api.datetime.fromisoformat("2026-12-21T00:03:00+00:00"))
        self.assertEqual(cutoff["release"]["rollback_approval"], {"status": "approved", "at": "2026-12-21T00:01:56Z"})
        self.assertEqual(cutoff["release"]["forward_release"], {"status": "held", "observed_at": "2026-12-21T00:02:19Z"})
        self.assertEqual(cutoff["release"]["history_delivery"], {"status": "undelivered", "observed_at": "2026-12-21T00:02:19Z"})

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

    def test_preview_accepts_bounded_unseen_utc_cutoff_without_fixed_checkpoint_number(self):
        state_db = self.root / "state.sqlite"
        history_db = self.root / "history.sqlite"
        with sqlite3.connect(state_db) as db:
            db.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, created_at_ms INTEGER, model TEXT, reasoning_effort TEXT, source TEXT)")
        with sqlite3.connect(history_db) as db:
            db.execute("CREATE TABLE thread_turns (thread_id TEXT, started_at INTEGER, completed_at INTEGER, status TEXT, rollout_ordinal INTEGER)")
            db.execute("CREATE TABLE thread_items (thread_id TEXT, created_at_ms INTEGER, completed_at_ms INTEGER, item_type TEXT, item_json TEXT)")
        previous = {key: os.environ.get(key) for key in ("HISTORICAL_PREVIEW", "HISTORICAL_THREAD_IDS", "CODEX_STATE_DB", "CODEX_HISTORY_DB")}
        try:
            os.environ["HISTORICAL_PREVIEW"] = "1"
            os.environ["HISTORICAL_THREAD_IDS"] = "a,b,c,d"
            os.environ["CODEX_STATE_DB"] = str(state_db)
            os.environ["CODEX_HISTORY_DB"] = str(history_db)
            payload = api.historical_overview(at="2026-12-20T21:19:00Z")
            self.assertIsNone(payload["checkpoint"])
            self.assertEqual(payload["cutoff_utc"], "2026-12-20T21:19:00Z")
            with self.assertRaises(HTTPException) as outside:
                api.historical_overview(at="2026-12-21T00:03:01Z")
            self.assertEqual(outside.exception.status_code, 404)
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
            db.execute("CREATE TABLE thread_items (thread_id TEXT, created_at_ms INTEGER, completed_at_ms INTEGER, item_type TEXT, item_json TEXT)")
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
            for _ in range(2): db.execute("INSERT INTO thread_items VALUES (?, ?, ?, 'commandExecution', ?)", (selected[0], safe_at, safe_at + 1000, safe_command))
            future_at = int(api.datetime.fromisoformat("2026-12-21T00:13:21+00:00").timestamp() * 1000)
            db.execute("INSERT INTO thread_items VALUES (?, ?, ?, 'commandExecution', ?)", (selected[0], future_at, future_at + 1000, safe_command))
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

    def test_command_result_becomes_observable_at_completion(self):
        with sqlite3.connect(":memory:") as history:
            history.execute("CREATE TABLE thread_items (thread_id TEXT, created_at_ms INTEGER, completed_at_ms INTEGER, item_type TEXT, item_json TEXT)")
            for thread, command in (("a", "sqlite check"), ("b", "npm test"), ("c", "backup check")):
                history.execute("INSERT INTO thread_items VALUES (?, 1000, NULL, 'commandExecution', ?)",
                                (thread, json.dumps({"command": command})))
            threads = ["a", "b", "c", "d"]
            before_completion = api._historical_activity(history, threads, 2000)
            self.assertEqual([event["result"] for event in before_completion], ["unconfirmed"] * 3)
            for thread, command, exit_code, completed_at in (
                ("a", "sqlite check", 0, 3000),
                ("b", "npm test", 1, 3000),
                ("c", "backup check", 0, None),
            ):
                history.execute("UPDATE thread_items SET completed_at_ms=?, item_json=? WHERE thread_id=?",
                                (completed_at, json.dumps({"command": command, "exitCode": exit_code, "output": "private fixture output"}), thread))
            history.execute("INSERT INTO thread_items VALUES ('d', 3000, 3000, 'commandExecution', ?)",
                            (json.dumps({"command": "rollback check", "exitCode": 0}),))

            # The final state and later command cannot change an earlier view.
            for cutoff in (2000, 2999):
                self.assertEqual(api._historical_activity(history, threads, cutoff), before_completion)
            for cutoff in (3000, 4000):
                activity = api._historical_activity(history, threads, cutoff)
                self.assertEqual([event["operation"] for event in activity],
                                 ["SQLite check", "Test run", "Backup check", "Rollback operation"])
                self.assertEqual([event["result"] for event in activity],
                                 ["passed", "failed", "unconfirmed", "passed"])
                self.assertNotIn("private fixture output", json.dumps(activity))
