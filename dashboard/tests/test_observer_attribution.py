import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import api
from history.collector import connect
from tests.test_import import append, meta


PROJECT = "synthetic/repo"


def rows(db, sql, args=()):
    return list(map(tuple, db.execute(sql, args)))


class ObserverAttributionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state, self.logs, self.home = (self.root / name for name in ("state", "logs", "home"))
        self.rollouts = self.home / "sessions"
        for directory in (self.state, self.logs, self.rollouts):
            directory.mkdir(parents=True)
        self.log = self.logs / "orchestration-synthetic.jsonl"
        self.projection = self.root / "history.sqlite"
        self.checkpoint = self.root / ".history.sqlite.checkpoint.sqlite"
        self.service = self.root / "service.sqlite"
        self.config = self.root / "projection.json"
        self.config.write_text(json.dumps(dict(database=str(self.projection), state=str(self.state),
                                              artifacts=str(self.logs), home=[str(self.home)])))
        for name, value in (("DB", str(self.service)), ("SOURCE_DB", str(self.projection)),
                            ("refresh", dict(api.refresh))):
            context = patch.object(api, name, value)
            context.start()
            self.addCleanup(context.stop)
        self.client = TestClient(api.app)
        self.addCleanup(self.client.close)

    def publish(self):
        subprocess.run([sys.executable, "-B", "project_sources.py", "--config", str(self.config)],
                       check=True, capture_output=True, text=True)

    def collect(self):
        api.collect()
        self.assertIsNone(api.refresh["local_error"])

    def scoped(self, issue):
        response = self.client.get("/api/agents", params={"project": PROJECT, "issue": issue})
        self.assertEqual(response.status_code, 200)
        return {item["run_id"]: item for item in response.json()}

    def rollout(self, session):
        def message(kind, timestamp, **fields):
            return dict(timestamp=timestamp, type="event_msg", payload=dict(type=kind, **fields))

        def tokens(timestamp, count):
            return message("token_count", timestamp, info={"total_token_usage": {"total_tokens": count}})

        path = self.rollouts / f"{session}.jsonl"
        append(path, meta(session), message("task_complete", 140, turn_id="t1"),
               tokens(130, 19), message("task_started", 100, turn_id="t1"),
               tokens(110, 0), tokens(120, None))
        return path

    def test_cold_projection_and_api_keep_observer_and_launcher_distinct(self):
        self.rollout("supervisor")
        self.rollout("worker-5")
        append(self.log,
               dict(time=10, repository=PROJECT, issue=4, session_id="supervisor"),
               dict(time=20, repository=PROJECT, issue=5, event_type="launch_requested",
                    session_id="supervisor", launcher_type="coordinator", launcher_id="initiator",
                    run_id="run-5", worker_session_id=None, thread_id=None),
               dict(time=30, repository=PROJECT, issue=5, event_type="launch_confirmed",
                    session_id="supervisor", worker_session_id="worker-5", thread_id="worker-5",
                    launcher_type="coordinator", launcher_id="replacement", run_id="run-5",
                    state="started", role="implementation"))
        self.publish()
        self.collect()
        for database in (self.checkpoint, self.projection, self.service):
            with self.subTest(database=database.name), closing(sqlite3.connect(database)) as db:
                self.assertEqual(rows(db, "SELECT * FROM run_sessions"), [("run-5", "worker-5")])
                self.assertEqual(rows(db, "SELECT session FROM sessions ORDER BY session"),
                                 [("supervisor",), ("worker-5",)])
                self.assertEqual(rows(db, "SELECT run_id,kind,value FROM run_work ORDER BY value"),
                                 [("session:supervisor", "issue", "4"), ("run-5", "issue", "5")])
                self.assertEqual(rows(db, "SELECT e.kind,r.session,r.observer_session FROM events e "
                                          "JOIN event_run_sessions r ON r.event=e.id "
                                          "ORDER BY e.at"),
                                 [("launch_requested", None, "supervisor"),
                                  ("launch_confirmed", "worker-5", "supervisor")])
                self.assertEqual(rows(db, "SELECT u.session,u.run_id,u.tokens,u.measurement FROM agent_usage u "
                                          "JOIN events e ON e.id=u.event ORDER BY u.session,e.at"),
                                 [("supervisor", None, 0, "estimate"), ("supervisor", None, None, "unavailable"),
                                  ("supervisor", None, 19, "estimate"), ("worker-5", "run-5", 0, "estimate"),
                                  ("worker-5", "run-5", None, "unavailable"), ("worker-5", "run-5", 19, "estimate")])
                self.assertEqual(rows(db, "SELECT session,elapsed_seconds,elapsed_status FROM task_elapsed ORDER BY session"),
                                 [("supervisor", 40, "complete"), ("worker-5", 40, "complete")])
        self.assertEqual(set(self.scoped(4)), {"session:supervisor"})
        self.assertEqual(set(self.scoped(5)), {"run-5"})
        self.assertEqual(self.scoped(5)["run-5"]["launcher_id"], "initiator")
        self.assertEqual(self.client.get("/api/state", params={"issue": 5}).json()[0]["session"], "worker-5")
        history = self.client.get("/api/history", params={"project": PROJECT, "issue": 5}).json()
        self.assertEqual([(item["kind"], item["session"]) for item in history if item["run_id"]],
                         [("launch_confirmed", "worker-5"), ("launch_requested", None)])

    def test_previous_release_checkpoints_and_mixed_projection_replays(self):
        # Mirror the observed cohort with 22 predecessors and one residual link.
        former_runs = [f"predecessor-{n}" for n in range(22)]
        unaffected_runs = [f"unaffected-{n}" for n in range(25)]
        observer_run = "session:supervisor"
        rollout = self.rollout("supervisor")
        append(self.log,
               dict(time=10, project=PROJECT, issue=4, run_id=observer_run, session_id="supervisor",
                    role="coordinator", launcher_type="developer", launcher_id="developer"),
               dict(time=11, project=PROJECT, issue=4, run_id=observer_run, session_id="supervisor",
                    role="implementation", launcher_type="coordinator", launcher_id="supervisor"))
        for n, run in enumerate(former_runs):
            append(self.log, dict(time=20+n, project=PROJECT, issue=100+n, run_id=run,
                                  event_type="observation", role="independent_review" if n % 2 else "implementation",
                                  session_id="supervisor", launcher_type="coordinator", launcher_id="supervisor"))
            result = {"event_type": "launch_confirmed", "thread_id": run + "-child"} if n else {
                "event_type": "launch_failed", "thread_id": None}
            append(self.log, dict(time=60+n, project=PROJECT, issue=100+n, run_id=run, **result))
        for n, run in enumerate(unaffected_runs):
            append(self.log, dict(time=200+n, project=PROJECT, issue=200+n, run_id=run,
                                  event_type="launch_confirmed", session_id=run+"-child"))
        append(self.log,
               dict(time=300, project=PROJECT, issue=5, run_id="current", event_type="launch_requested",
                    coordinator_session_id="supervisor", launcher_type="coordinator", launcher_id="supervisor"),
               dict(time=301, project=PROJECT, issue=5, run_id="current", event_type="launch_confirmed",
                    session_id="supervisor", worker_session_id="current-child", thread_id="current-child"))
        self.publish()
        archive = self.home / "archived_sessions"
        archive.mkdir()
        rollout.rename(archive / rollout.name)
        self.publish()

        # Previous binaries stored the same sanitized events and checkpoints,
        # lacked the new attribution table and published unsupported edges.
        old_projection = self.root / "previous-projection.sqlite"
        shutil.copyfile(self.projection, old_projection)
        with closing(sqlite3.connect(old_projection)) as db, db:
            db.execute("DROP VIEW run_work")
            db.execute("DROP VIEW event_run_sessions")
            db.execute("DROP TABLE event_session_attribution")
            db.executemany("INSERT INTO run_sessions VALUES(?,'supervisor')",
                           ((run,) for run in former_runs + ["current"]))
            db.execute("UPDATE agent_usage SET run_id=NULL WHERE session='supervisor'")
            preserved = {table: rows(db, f"SELECT * FROM {table} ORDER BY rowid")
                         for table in ("events", "work", "evidence", "agent_runs", "source_relocations")}
            offset = rows(db, "SELECT source,identity,size,modified,offset,anchor FROM sources ORDER BY source")
            self.assertEqual(len(preserved["source_relocations"]), 1)
        old_bytes = old_projection.read_bytes()
        shutil.copyfile(old_projection, self.checkpoint)
        shutil.copyfile(old_projection, self.service)
        with closing(sqlite3.connect(self.service)) as db, db:
            db.execute("DELETE FROM run_sessions WHERE run_id='current'")
            db.execute("DELETE FROM agent_runs WHERE run_id='current'")
            db.execute("UPDATE agent_usage SET run_id='current' WHERE session='supervisor'")
        with closing(connect(self.service)) as db:
            self.assertEqual(rows(db, "SELECT launcher_id FROM agent_runs WHERE run_id='current'"), [("supervisor",)])
            self.assertEqual(rows(db, "SELECT session FROM run_sessions WHERE run_id='current'"), [("current-child",)])
        with patch.object(api, "SOURCE_DB", str(old_projection)):
            self.collect()
            self.collect()
        self.assertEqual(old_projection.read_bytes(), old_bytes)
        self.publish()
        self.collect()
        self.publish()
        self.collect()

        for database in (self.checkpoint, self.projection, self.service):
            with self.subTest(database=database.name), closing(sqlite3.connect(database)) as db:
                for table, expected in preserved.items():
                    self.assertEqual(rows(db, f"SELECT * FROM {table} ORDER BY rowid"), expected, table)
                self.assertEqual(rows(db, "SELECT source,identity,size,modified,offset,anchor FROM sources ORDER BY source"), offset)
                self.assertEqual(rows(db, "SELECT run_id FROM run_sessions WHERE session='supervisor'"), [(observer_run,)])
                self.assertEqual(rows(db, "SELECT run_id FROM run_sessions WHERE session='current-child'"), [("current",)])
                self.assertEqual(rows(db, "SELECT count(*) FROM run_sessions"), [(48,)])
                self.assertEqual(rows(db, "SELECT count(*) FROM agent_runs"), [(49,)])
                self.assertEqual(rows(db, "SELECT DISTINCT run_id FROM agent_usage"), [(observer_run,)])
                self.assertEqual(rows(db, "PRAGMA foreign_key_check"), [])
        self.assertEqual(set(self.scoped(4)), {observer_run})
        self.assertEqual(set(self.scoped(5)), {"current"})
        self.assertEqual(set(self.scoped(100)), {former_runs[0]})
        self.assertEqual(self.scoped(100)[former_runs[0]]["launcher_id"], "supervisor")
        self.assertEqual(set(self.scoped(101)), {former_runs[1]})
        self.assertEqual(set(self.scoped(200)), {unaffected_runs[0]})

    def test_multiple_sessions_shared_work_and_legacy_snapshots_after_restart(self):
        self.rollout("shared")
        (self.state / "synthetic-7.json").write_text(json.dumps(dict(
            repository=PROJECT, issue=7, session_id="snapshot-observer", run_id="from-snapshot",
            worker=dict(session_id="legacy-worker", run_id="child", parent_run_id="from-snapshot"))))
        append(self.log,
               dict(time=10, event_type="launch_confirmed", run_id="old", project=PROJECT, issue=8),
               dict(time=11, event_type="launch_confirmed", run_id="retry", project=PROJECT, issues=[9, 10],
                    feature_ids=["tree"], session_id="observer", worker_session_id="real-child",
                    launcher_type="coordinator", launcher_id="actual-launcher", parent_run_id="old",
                    retry_of="old", attempt=2),
               dict(time=12, run_id="retry", project=PROJECT, session_id="shared"),
               dict(time=13, run_id="another", project=PROJECT, issue=11, thread_id="shared"),
               dict(time=14, run_id="missing", project=PROJECT, issue=12,
                    coordinator_session_id="observer", session_id="observer", worker_session_id=None),
               dict(time=15, run_id="explicit", project=PROJECT, issue=13, role="implementation",
                    launcher_type="coordinator", launcher_id="explicit-child", worker_session_id="explicit-child"),
               dict(time=16, project=PROJECT, issue=99, session_id="shared"),
               dict(time=17, session_id="observer", project=PROJECT, issue=98),
               dict(time=18, run_id="unknown", project=PROJECT, issue=14))
        self.publish()
        self.collect()
        self.publish()
        self.collect()
        with closing(connect(self.service)) as db:
            self.assertEqual(rows(db, "SELECT * FROM run_sessions ORDER BY run_id,session"),
                             [("another", "shared"), ("child", "legacy-worker"),
                              ("explicit", "explicit-child"), ("from-snapshot", "snapshot-observer"),
                              ("retry", "real-child"), ("retry", "shared")])
            self.assertEqual(rows(db, "SELECT DISTINCT run_id FROM agent_usage WHERE session='shared'"), [(None,)])
            self.assertEqual(rows(db, "SELECT value FROM run_work WHERE run_id='retry' AND kind='issue' ORDER BY value"),
                             [("10",), ("9",)])
        retry = self.scoped(9)
        self.assertTrue(retry["old"]["context_only"])
        self.assertEqual((retry["retry"]["launcher_id"], retry["retry"]["parent_run_id"],
                          retry["retry"]["retry_of"], retry["retry"]["attempt"]),
                         ("actual-launcher", "old", "old", 2))
        self.assertEqual(set(self.scoped(10)), {"old", "retry"})
        feature = self.client.get("/api/agents", params={"project": PROJECT, "feature": "tree"}).json()
        self.assertEqual({item["run_id"] for item in feature if not item["context_only"]}, {"retry"})
        self.assertEqual(set(self.scoped(7)), {"from-snapshot", "child"})
        self.assertEqual(set(self.scoped(98)), {"session:observer"})
        self.assertEqual(self.scoped(99), {})
        self.assertEqual(self.scoped(12)["missing"]["launcher_type"], "unknown")
        self.assertEqual(self.scoped(14)["unknown"]["launcher_type"], "unknown")

    def test_explicit_child_evidence_survives_replay_of_same_legacy_event(self):
        self.rollout("known")
        observation = dict(time=18, event_id="legacy-key", run_id="known-run", project=PROJECT, issue=5,
                           launcher_id="known", launcher_type="coordinator", role="implementation",
                           session_id="known")
        append(self.log, observation)
        self.publish()
        previous = self.root / "legacy.sqlite"
        shutil.copyfile(self.projection, previous)
        with closing(sqlite3.connect(previous)) as db, db:
            db.execute("DROP VIEW run_work")
            db.execute("DROP VIEW event_run_sessions")
            db.execute("DROP TABLE event_session_attribution")
            event_ids = rows(db, "SELECT id FROM events ORDER BY id")
        self.collect()

        append(self.log, dict(observation, worker_session_id="known"))
        self.publish()
        self.collect()
        with patch.object(api, "SOURCE_DB", str(previous)):
            self.collect()
        with closing(connect(self.service)) as db:
            self.assertEqual(rows(db, "SELECT id FROM events ORDER BY id"), event_ids)
            self.assertEqual(rows(db, "SELECT * FROM run_sessions"), [("known-run", "known")])
            self.assertEqual(rows(db, "SELECT DISTINCT run_id FROM agent_usage"), [("known-run",)])

    def test_run_level_launcher_repairs_legacy_reviews_without_event_launcher_fields(self):
        observer = "coordinator-session"
        run_ids = ["review-4-attempt-5", "review-13-attempt-1",
                   "review-13-attempt-3", "review-13-attempt-4"]
        append(self.log, *[
            dict(time=index, event="observation", run_id=run_id, project=PROJECT,
                 issue=4 if index == 1 else 13, role="independent_review", session_id=observer)
            for index, run_id in enumerate(run_ids, 1)
        ],
        *[
            dict(time=10+index, event="implementation", run_id=run_id,
                 project=PROJECT, issue=4 if index == 1 else 13,
                 role="implementation", launcher_type="coordinator", launcher_id=observer)
            for index, run_id in enumerate(run_ids, 1)
        ],
        dict(time=20, event="launch_failed", run_id=run_ids[0], project=PROJECT,
             issue=4, role="independent_review", launcher_type="coordinator",
             launcher_id=observer, session_id=observer, worker_session_id=None, thread_id=None),
        dict(time=21, event="launch_confirmed", run_id=run_ids[1], project=PROJECT,
             issue=13, role="independent_review", launcher_type="coordinator",
             launcher_id=observer, worker_session_id="review-worker-1", thread_id="review-worker-1"),
        dict(time=22, event="launch_confirmed", run_id=run_ids[2], project=PROJECT,
             issue=13, role="independent_review", launcher_type="coordinator",
             launcher_id=observer, worker_session_id="review-worker-3", thread_id="review-worker-3"),
        dict(time=23, event="launch_confirmed", run_id=run_ids[3], project=PROJECT,
             issue=13, role="independent_review", launcher_type="coordinator",
             launcher_id=observer, worker_session_id="review-worker-4", thread_id="review-worker-4"),
        dict(time=24, event="observation", run_id="session:coordinator-session",
             project=PROJECT, issue=4, role="coordinator", session_id=observer))
        self.publish()

        # Rehearse upgrade from a previous projection with stale memberships.
        previous = self.root / "previous-projection.sqlite"
        shutil.copyfile(self.projection, previous)
        with closing(sqlite3.connect(previous)) as db, db:
            db.execute("DROP VIEW run_work")
            db.execute("DROP VIEW event_run_sessions")
            db.execute("DROP TABLE event_session_attribution")
            db.executemany("INSERT OR IGNORE INTO run_sessions VALUES(?,?)",
                           ((run_id, observer) for run_id in run_ids))
        shutil.copyfile(previous, self.checkpoint)
        shutil.copyfile(previous, self.service)
        with closing(sqlite3.connect(self.checkpoint)) as db, db:
            db.execute("CREATE VIEW event_run_sessions AS SELECT id AS event,run_id,session,observer_session "
                       "FROM events WHERE run_id IS NOT NULL")
        shutil.copyfile(self.checkpoint, self.service)

        with closing(connect(self.checkpoint)) as db:
            memberships = rows(db, "SELECT run_id,session FROM run_sessions ORDER BY run_id,session")
            self.assertEqual(memberships, [(run_ids[1], "review-worker-1"),
                                           (run_ids[2], "review-worker-3"),
                                           (run_ids[3], "review-worker-4"),
                                           ("session:coordinator-session", "coordinator-session")])
            self.assertEqual(rows(db, "SELECT count(*) FROM events"), [(14,)])

        with patch.object(api, "SOURCE_DB", str(previous)):
            for _ in range(3):
                self.collect()
        with closing(connect(self.service)) as db:
            self.assertEqual(rows(db, "SELECT run_id,session FROM run_sessions ORDER BY run_id,session"),
                             [(run_ids[1], "review-worker-1"),
                              (run_ids[2], "review-worker-3"),
                              (run_ids[3], "review-worker-4"),
                              ("session:coordinator-session", "coordinator-session")])
            self.assertEqual(rows(db, "SELECT count(*) FROM events"), [(14,)])
            self.assertEqual(rows(db, "SELECT run_id FROM runs WHERE run_id IS NULL"), [])

    def test_null_sessions_are_removed_and_filtered_from_old_snapshots(self):
        observer = "real-coordinator"
        append(self.log,
               dict(time=1, run_id="real-run", project=PROJECT, issue=5,
                    event="launch_confirmed", worker_session_id="real-worker",
                    thread_id="real-worker"))
        self.publish()

        # Construct an older sanitized snapshot with anonymous session rows.
        previous = self.root / "previous-projection.sqlite"
        shutil.copyfile(self.projection, previous)
        with closing(sqlite3.connect(previous)) as db, db:
            db.execute("DROP VIEW run_work")
            db.execute("DROP VIEW event_run_sessions")
            db.execute("DROP TABLE event_session_attribution")
            db.executemany("INSERT INTO sessions(session,channel,parent_session,created_at,last_activity) "
                           "VALUES(NULL,?,?,?,?)", [(None, None, None, None)] * 5)
            db.execute("INSERT INTO sessions(session,channel,parent_session,created_at,last_activity) "
                       "VALUES(?,?,?,?,?)", (observer, "cli", None, "then", "now"))
        shutil.copyfile(previous, self.service)

        with closing(connect(self.service)) as db:
            self.assertEqual(rows(db, "SELECT session FROM sessions WHERE session IS NULL"), [])
            self.assertEqual(rows(db, "SELECT session FROM sessions WHERE session=?", (observer,)), [(observer,)])
            self.assertEqual(rows(db, "SELECT run_id FROM runs WHERE run_id IS NULL"), [])

        with patch.object(api, "SOURCE_DB", str(previous)):
            counts = []
            for _ in range(4):
                self.collect()
                with closing(connect(self.service)) as db:
                    counts.append((rows(db, "SELECT count(*) FROM sessions WHERE session IS NULL")[0][0],
                                   rows(db, "SELECT count(*) FROM runs WHERE run_id IS NULL")[0][0],
                                   rows(db, "SELECT session FROM sessions WHERE session=?", (observer,))))
            self.assertEqual(counts, [(0, 0, [(observer,)])] * 4)

        with closing(sqlite3.connect(previous)) as db:
            self.assertEqual(rows(db, "SELECT count(*) FROM sessions WHERE session IS NULL"), [(5,)])
            self.assertEqual(rows(db, "SELECT session FROM sessions WHERE session=?", ("real-worker",)),
                             [("real-worker",)])
