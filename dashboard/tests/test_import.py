import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from history.events import rollout
from history.collector import collect_file, connect, reconcile


def append(path, *records):
    with path.open("a") as stream:
        for record in records:
            stream.write(json.dumps(record) + "\n")


def meta(session, source="cli"):
    return dict(type="session_meta", payload=dict(id=session, source=source,
                timestamp="2020-01-01T00:00:00Z", instructions="PRIVATE_TEXT"))


class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.state, self.logs, self.home, self.docker = [root / x for x in
                                                        ("state", "logs", "app", "docker")]
        for directory in (self.state, self.logs, self.home, self.docker):
            directory.mkdir()
        self.database = root / "test.sqlite"
        self.log = self.logs / "orchestration-a.jsonl"
        self.rollout = self.home / "sessions" / "2020" / "01" / "session.jsonl"
        self.rollout.parent.mkdir(parents=True)
        self.db = connect(self.database)
        self.addCleanup(lambda: self.db.close())

    def collect(self, errors=0, github=()):
        self.assertEqual(reconcile(self.db, self.state, self.logs, [self.home],
                                   [self.docker], github), errors)

    def rows(self, query):
        return list(map(tuple, self.db.execute(query)))

    def count(self, table):
        return self.rows("SELECT count(*) FROM " + table)[0][0]

    def restart(self):
        self.db.close()
        self.db = connect(self.database)

    def test_legacy_log_and_snapshots(self):
        append(self.log, dict(time="2020-01-02T03:00:00+03:00", issue=6, pr=2,
                              session_id="old", head="abcdef0", to="review", **{"from": "queued"}))
        (self.state / "coordinator.json").write_text(json.dumps(dict(
            last_checked_at="2020-01-01T00:00:00Z", session_id="owner", status="running",
            defaults=dict(max_workers=1, reserve_percent=30), active_worker_count=1)))
        snapshot = self.state / "p-6.json"
        snapshot.write_text(json.dumps(dict(repository="p", issue=6, revision=3, pr=2,
                                            worker_session_id="implementer", attempt=1,
                                            review_history=[dict(session_id="reviewer")],
                                            last_reconciled_at="2020-01-03T00:00:00Z", state="testing")))
        self.collect()
        self.assertEqual(self.rows("SELECT previous,state,sha,substr(at,1,13) FROM events WHERE origin='log'"),
                         [("queued", "review", "abcdef0", "2020-01-02T00")])
        self.assertEqual(self.rows("SELECT revision,attempt,pr,state FROM job_state WHERE project='p'"),
                         [(3, 1, 2, "testing")])
        self.assertEqual(self.rows("SELECT active_workers,worker_limit,reserve FROM job_state "
                                   "WHERE session='owner'"), [(1, 1, 30)])
        self.assertEqual(self.count("runs WHERE launcher_type='unknown'"), 4)
        self.assertEqual(self.count("run_work WHERE project='p'"), 2)
        snapshot.write_text(json.dumps(dict(repository="p", issue=6, state="verified",
                                            last_reconciled_at="2020-01-05T00:00:00Z")))
        append(self.log, dict(repository="p", issue=6, state="queued", time="2020-01-04T00:00:00Z"))
        self.collect()
        self.assertEqual(self.rows("SELECT state FROM job_state WHERE project='p'"), [("verified",)])
        self.assertEqual(self.count("events WHERE project='p'"), 4)

    def test_children_before_parents_and_retry(self):
        append(self.rollout, meta("child"))
        self.collect()
        self.assertEqual(self.count("runs"), 1)
        child = dict(run_id="r2", session_id="child", project="p", issues=[1, 2],
                     feature_ids=["a", "b"], launcher_type="agent", launcher_id="starter",
                     parent_run_id="r1", retry_of="r0", attempt=2, launched_at=1600000000)
        append(self.log, child, child)
        self.collect()
        self.assertEqual(self.count("runs"), 1)
        self.assertEqual(self.count("run_work"), 4)
        self.assertEqual(self.rows("SELECT parent_run_id,retry_of,attempt,launcher_type,launcher_id,"
                                   "substr(launched_at,1,10) FROM runs"),
                         [("r1", "r0", 2, "agent", "starter", "2020-09-13")])
        self.restart()
        append(self.log, dict(run_id="r1"), dict(run_id="r2", launcher_id="successor",
                                                project="q", issue=3))
        self.collect()
        self.assertEqual(self.rows("SELECT a.launcher_id FROM runs a JOIN runs b "
                                   "ON a.parent_run_id=b.run_id"), [("starter",)])
        self.assertEqual(self.count("run_work"), 5)
        self.assertEqual(self.count("events"), 4)

    def test_nested_run_keeps_parent_owner_and_child_association_after_restart(self):
        append(self.log, dict(time=100, run_id="r1", session_id="owner",
            worker=dict(run_id="r2", thread_id="child", parent_run_id="r1",
                        project="p", issue=2)))
        self.collect()
        self.assertEqual(self.rows("SELECT run_id,session FROM run_sessions ORDER BY run_id"),
                         [("r1", "owner"), ("r2", "child")])
        self.assertEqual(self.rows("SELECT run_id,value FROM run_work ORDER BY run_id"),
                         [("r2", "2")])
        self.restart()
        self.collect()
        self.assertEqual(self.rows("SELECT run_id,session FROM run_sessions ORDER BY run_id"),
                         [("r1", "owner"), ("r2", "child")])
        self.assertEqual(self.rows("SELECT run_id,value FROM run_work"), [("r2", "2")])

    def test_capacity_reads_rate_limits_alongside_reserve(self):
        append(self.log, dict(time=100, capacity=dict(reserve_percent=30),
            rate_limits=dict(primary=dict(used_percent=40, window_minutes=300),
                             secondary=dict(used_percent=20, window_minutes=10080))))
        self.collect()
        self.assertEqual(self.rows("SELECT window,used,reserve FROM capacity ORDER BY window"),
                         [("primary", 40, 30), ("secondary", 20, 30)])

    def test_explicit_hold_also_keeps_dispatch_observation(self):
        append(self.log, dict(time=100, event="hold_start", hold_type="merge",
            project="p", issue=2, dispatch_hold=True),
            dict(time=200, event="hold_end", hold_type="merge",
            project="p", issue=2, dispatch_hold=False))
        self.collect()
        self.assertEqual(self.rows("SELECT kind,project,issue,started_at,ended_at FROM hold_intervals "
                                   "ORDER BY kind,project"),
                         [("dispatch", None, None, "1970-01-01T00:01:40.000000+00:00",
                           "1970-01-01T00:03:20.000000+00:00"),
                          ("merge", "p", 2, "1970-01-01T00:01:40.000000+00:00",
                           "1970-01-01T00:03:20.000000+00:00")])

    def test_snapshot_filename_supplies_project_and_issue_identity(self):
        for issue in (1, 2):
            (self.state / f"p-{issue}.json").write_text(json.dumps({"state": "queued", "at": 10}))
        self.collect()
        self.assertEqual(self.rows("SELECT project,issue,state FROM job_state ORDER BY issue"),
                         [("p", 1, "queued"), ("p", 2, "queued")])
        self.assertEqual(self.count("events WHERE state='queued'"), 2)

    def test_credentials_blocked_and_auth_repository_allowed(self):
        path = self.database.parent / "github.json"
        path.write_text(json.dumps({"project":"org/auth-service",
            "issues":[{"number":1,"state":"open","updated_at":"2026-01-01T00:00:00Z"}]}))
        append(self.log, dict(time=10, run_id="safe", launcher_id="xoxb-123456-secret",
                              model="sk_live_secret", session_id="xoxp-secret"))
        self.collect(github=[path])
        self.assertEqual(self.rows("SELECT project,number FROM github"), [("org/auth-service", 1)])
        self.assertNotIn(b"xoxb-", self.database.read_bytes())
        self.assertNotIn(b"sk_live_", self.database.read_bytes())
        self.assertNotIn(b"xoxp-", self.database.read_bytes())

    def test_full_discovery_offline_recovery_and_archive(self):
        archive = self.home / "archived_sessions"
        archive.mkdir()
        append(archive / "old.jsonl", meta("ide", "vscode"))
        append(self.rollout, meta("cli"))
        (self.docker / "sessions").mkdir()
        append(self.docker / "sessions" / "worker.jsonl", meta("worker", "exec"))
        append(self.log, dict(run_id="run", thread_id="worker", session_id="owner",
                              worker=dict(run_id="run", thread_id="worker", project="a", issue=1)))
        self.collect()
        self.assertEqual(self.rows("SELECT session,channel FROM sessions ORDER BY session"),
                         [("cli", "cli"), ("ide", "ide"), ("owner", None), ("worker", "docker")])
        self.assertEqual(self.count("runs WHERE standalone_session IS NOT NULL"), 3)
        self.assertEqual(self.rows("SELECT observer_session FROM events WHERE origin='log'"), [("owner",)])
        self.assertEqual(self.rows("SELECT run_id,session FROM run_sessions"), [("run", "worker")])
        self.restart()
        append(self.rollout, dict(timestamp="2026-01-01T00:00:00Z", type="event_msg",
                                  payload=dict(type="task_complete", last_agent_message="PRIVATE_TEXT")))
        append(self.rollout.parent / "new.jsonl", meta("new"))
        with patch("history.collector.rollout", wraps=rollout) as read:
            self.collect()
            self.assertEqual(read.call_count, 2)
        self.rollout.rename(archive / "moved.jsonl")
        self.collect(errors=0)
        self.assertEqual(self.count("sessions"), 5)
        self.assertEqual(self.count("events WHERE origin='rollout'"), 5)
        self.assertEqual(self.rows("SELECT session FROM events WHERE kind='task_complete'"), [("cli",)])
        self.assertEqual(self.count("sources WHERE succeeded IS NOT NULL AND error='missing'"), 0)
        self.restart()
        self.collect(errors=0)
        self.collect(errors=0)
        self.assertEqual(self.count("events WHERE origin='rollout'"), 5)

    def test_archive_relocation_transfers_checkpoint_and_appends_once(self):
        archive = self.home / "archived_sessions"
        archive.mkdir()
        append(self.rollout, meta("before"))
        self.collect()
        original_offset = self.db.execute("SELECT offset FROM sources WHERE kind='rollout'").fetchone()[0]
        moved = archive / "moved.jsonl"
        self.rollout.rename(moved)
        append(moved, meta("after"))
        with patch("history.collector.rollout", wraps=rollout) as read:
            self.collect()
            self.assertEqual(read.call_count, 1)
        self.assertEqual(self.db.execute("SELECT offset FROM sources WHERE source=?",
                                         (self.db.execute("SELECT source FROM sources WHERE error IS NULL AND kind='rollout' ORDER BY checked DESC LIMIT 1").fetchone()[0],)).fetchone()[0], moved.stat().st_size)
        self.assertGreater(original_offset, 0)
        self.assertEqual(self.rows("SELECT session FROM sessions ORDER BY session"), [("after",), ("before",)])
        self.assertEqual(self.count("sources WHERE error='missing'"), 0)

    def test_same_inode_rewrite_keeps_missing_source_degraded(self):
        archive = self.home / "archived_sessions"
        archive.mkdir()
        append(self.rollout, meta("original"))
        self.collect()
        moved = archive / "rewritten.jsonl"
        self.rollout.rename(moved)
        moved.write_text(json.dumps(meta("replacement")) + "\n")
        self.collect(errors=1)
        self.assertEqual(self.count("sources WHERE error='missing'"), 1)
        self.assertEqual(self.rows("SELECT session FROM sessions ORDER BY session"),
                         [("original",), ("replacement",)])

    def test_verified_alias_degrades_when_successor_disappears_or_changes(self):
        archive = self.home / "archived_sessions"
        archive.mkdir()
        append(self.rollout, meta("kept"))
        self.collect()
        moved = archive / "moved.jsonl"
        self.rollout.rename(moved)
        self.collect()
        self.assertEqual(self.db.execute("SELECT count(*) FROM source_relocations").fetchone()[0], 1)
        self.restart()
        moved.rename(archive / "gone.jsonl")
        (archive / "gone.jsonl").unlink()
        self.collect(errors=2)
        self.assertEqual(self.count("sources WHERE error='missing'"), 2)

    def test_upgrade_recovers_precollected_archive_without_replay(self):
        archive = self.home / "archived_sessions"
        archive.mkdir()
        append(self.rollout, meta("legacy"))
        self.collect()
        old_source, old_offset = self.db.execute(
            "SELECT source,offset FROM sources WHERE kind='rollout'").fetchone()
        moved = archive / "already-collected.jsonl"
        self.rollout.rename(moved)
        collect_file(self.db, moved, "rollout")  # models the legacy scan ordering
        new_source = self.db.execute(
            "SELECT source FROM sources WHERE kind='rollout' AND source<>?", (old_source,)).fetchone()[0]
        new_offset = self.db.execute("SELECT offset FROM sources WHERE source=?", (new_source,)).fetchone()[0]
        self.assertEqual(new_offset, old_offset)
        self.db.execute("UPDATE sources SET error='missing' WHERE source=?", (old_source,))
        self.db.commit()
        with patch("history.collector.rollout", wraps=rollout) as read:
            self.collect()
            self.assertEqual(read.call_count, 0)
        self.assertEqual(self.db.execute("SELECT offset FROM sources WHERE source=?", (new_source,)).fetchone()[0], old_offset)
        self.assertEqual(self.count("source_relocations"), 1)
        self.restart()
        self.collect()
        self.collect()
        self.assertEqual(self.count("events WHERE origin='rollout'"), 1)
        self.assertEqual(self.count("sources WHERE error IS NOT NULL"), 0)

    def test_index_only_session_and_old_schema(self):
        path = self.home / "state_4.sqlite"
        with closing(sqlite3.connect(path)) as source:
            source.executescript("""
                CREATE TABLE threads (id TEXT,created_at INTEGER,title TEXT);
                CREATE TABLE thread_spawn_edges (child_thread_id TEXT,parent_thread_id TEXT);
                INSERT INTO threads VALUES('a',1500000000,'PRIVATE_TEXT');
                INSERT INTO thread_spawn_edges VALUES('a','unresolved');
            """)
        original = path.read_bytes()
        self.collect()
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.rows("SELECT session,parent_session,substr(created_at,1,4) FROM sessions"),
                         [("a", "unresolved", "2017")])
        append(self.rollout, meta("a"))
        self.collect()
        self.assertEqual(self.count("runs"), 1)
        self.assertNotIn(b"PRIVATE_TEXT", self.database.read_bytes())

    def test_checkpoint_partial_record_replay_and_rotation(self):
        append(self.log, dict(event_id=1))
        offset = self.log.stat().st_size
        with self.log.open("a") as stream:
            stream.write('{"event_id":')
        self.collect()
        self.assertEqual(self.rows("SELECT offset FROM sources WHERE kind='log'"), [(offset,)])
        self.restart()
        with self.log.open("a") as stream:
            stream.write('2}\n')
        self.collect()
        (self.logs / "orchestration-copy.jsonl").write_bytes(self.log.read_bytes())
        self.collect()
        self.assertEqual(self.count("events"), 2)
        self.assertEqual(self.count("evidence"), 4)
        self.log.write_text('{"event_id":3}\n')
        self.collect()
        self.log.write_text('{"event_id":4}\nthis fails\n{"event_id":5}\n')
        self.collect(errors=1)
        self.assertEqual(self.count("events"), 5)
        self.assertEqual(self.rows("SELECT sum(rejected) FROM sources"), [(1,)])

    def test_wal_only_committed_evidence_and_broken_index(self):
        path = self.home / "state_5.sqlite"
        with closing(sqlite3.connect(path)) as source:
            source.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE threads (id TEXT, source TEXT, updated_at_ms INTEGER);
                INSERT INTO threads VALUES('first','cli',1600000000000);
                BEGIN;
                INSERT INTO threads VALUES('second','vscode',1600000000001);
            """)
            self.collect()
            self.assertEqual(self.count("sessions"), 1)
            source.commit()
            self.collect()
            self.assertEqual(self.count("sessions"), 2)
        path.write_bytes(b"invalid")
        append(self.rollout, meta("third"))
        self.collect(errors=1)
        self.assertEqual(self.count("sessions"), 3)

    def test_shared_session_no_implicit_attribution(self):
        append(self.log, dict(session_id="thread", issue=3),
               dict(run_id="a", session_id="thread", issue=1),
               dict(run_id="b", session_id="thread", issue=2, retry_of="a"))
        self.collect()
        self.assertEqual(self.rows("SELECT run_id,value FROM run_work ORDER BY run_id"),
                         [("a", "1"), ("b", "2")])
        self.assertEqual(self.count("work WHERE value='3'"), 1)

    def test_explicit_hold_and_new_session_after_offline_root(self):
        self.docker.rmdir()
        append(self.log, dict(event="hold_end", hold_type="merge", project="p", issue=5, at=3),
               dict(event="hold_start", hold_type="merge", project="p", issue=5, at=1))
        self.collect(errors=1)
        self.assertEqual(self.count("hold_intervals WHERE ended_at IS NOT NULL"), 1)
        (self.docker / "sessions").mkdir(parents=True)
        append(self.docker / "sessions" / "first.jsonl", meta("new"))
        self.restart()
        self.collect()
        self.assertEqual(self.count("sessions WHERE channel='docker'"), 1)

    def test_capacity_retained_across_restarts_and_rollups(self):
        for year in (2016, 2025):
            for value in (0, 80):
                at = f"{year}-01-01T00:00:{value // 2:02}Z"
                append(self.log, dict(time=at, capacity=dict(checked_at=at, reserve_percent=30,
                    primary=dict(used_percent=value, remaining_percent=100-value,
                                 window_minutes=300, resets_at=1800000000),
                    secondary=dict(used_percent=20, window_minutes=10080))))
        append(self.rollout, meta("cli"), dict(timestamp=1600000000, type="event_msg", payload=dict(
            type="token_count", info=dict(total_token_usage=dict(total_tokens=42)),
            rate_limits=dict(primary=dict(used_percent=91, window_minutes=300)))))
        self.collect()
        self.restart()
        self.collect()
        self.assertEqual(self.count("capacity"), 9)
        self.assertEqual(self.count("capacity WHERE resets_at IS NOT NULL AND reserve=30"), 4)
        self.assertEqual(self.rows("SELECT observations,minimum_used,peak_used FROM capacity_daily "
                                   "WHERE day='2016-01-01' AND window='primary'"), [(2, 0, 80)])
        self.assertEqual(self.rows("SELECT tokens FROM events WHERE kind='token_count'"), [(42,)])

    def test_hold_intervals_ordered_by_evidence(self):
        append(self.log, dict(time=200, dispatch_hold=True), dict(time=300, dispatch_hold=False),
               dict(time=100, dispatch_hold=True, dispatch_hold_reason="capacity", actor="owner"),
               dict(time=400, dispatch_hold=True), dict(time=250, project="p", issue=2, merge_hold=True))
        self.collect()
        self.assertEqual(self.rows("SELECT project,issue,cause,actor,ended_at IS NULL FROM hold_intervals "
                                   "ORDER BY started_at"),
                         [(None, None, "capacity", "owner", 0), ("p", 2, None, None, 1),
                          (None, None, None, None, 1)])

    def test_github_authority_and_invalid_snapshot_isolation(self):
        path = self.database.parent / "github.json"
        path.write_text(json.dumps(dict(project="repo", issues=[dict(number=1, state="open", milestone=2)],
            milestones=[dict(number=2, state="open")], prs=[dict(number=3, state="closed", draft=False)],
            ci=[dict(id=4, status="completed", conclusion="success", head_sha="abcdef0")])))
        append(self.log, dict(project="repo", issue=1, state="verified"))
        self.collect(github=[path])
        path.write_text('{"project":"repo","issues":[{"number":1,"state":"closed"},null]}')
        self.collect(errors=1, github=[path])
        self.assertEqual(self.count("github"), 4)
        self.assertEqual(self.rows("SELECT milestone,state FROM github WHERE kind='issues'"), [(2, "open")])
        self.assertEqual(self.rows("SELECT state FROM job_state"), [("verified",)])
        self.assertEqual(self.count("sources WHERE error='ValueError' AND succeeded IS NOT NULL"), 1)

    def test_no_transcripts_credentials_or_path_text(self):
        append(self.log, dict(event="PRIVATE_TEXT is a free-form message", prompt="PRIVATE_TEXT",
                              model="ghp_PRIVATE_TEXT", session_id="sk-PRIVATE_TEXT",
                              run_id="safe", project=["PRIVATE_TEXT"], issue=2**80,
                              capacity=dict(primary=dict(used_percent="PRIVATE_TEXT"))))
        append(self.rollout, meta("cli"), dict(type="response_item", payload=dict(text="PRIVATE_TEXT")),
               dict(type="event_msg", payload=dict(type="user_message", message="PRIVATE_TEXT")))
        self.collect()
        self.assertNotIn(b"PRIVATE_TEXT", self.database.read_bytes())
        self.assertNotIn(str(self.home).encode(), self.database.read_bytes())
        self.assertEqual(self.count("events"), 2)

    def test_cli_rejects_output_in_source(self):
        path = self.home / "state_5.sqlite"
        result = subprocess.run([sys.executable, "-m", "history", "--once", "--state", str(self.state),
                                 "--artifacts", str(self.logs), "--home", str(self.home),
                                 "--database", str(path)], capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(path.exists())
