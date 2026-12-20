import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from history.collector import connect, reconcile
from history.emit import emit, emit_best_effort, launch_event, milestone
from history.events import record


class EventsTest(unittest.TestCase):
    def test_launch_retry_handoff_hold_capacity_and_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state, logs, home, docker = [root / x for x in ("state", "logs", "home", "docker")]
            for path in (state, logs, home, docker): path.mkdir()
            stream = logs / "orchestration-demo.jsonl"
            for event in [
                launch_event("launch_requested", run_id="parent", role="coordinator", actor_type="developer", actor_id="dev", project="repo", issue=2),
                launch_event("launch_confirmed", run_id="parent", role="coordinator", actor_type="developer", actor_id="dev", project="repo", issue=2),
                launch_event("launch_confirmed", run_id="left", role="implementer", actor_type="coordinator", actor_id="parent", parent_run_id="parent", project="repo", issue=2),
                launch_event("launch_failed", run_id="right", role="reviewer", actor_type="coordinator", actor_id="parent", parent_run_id="parent", project="repo", issue=2),
                launch_event("launch_confirmed", run_id="retry", role="implementer", actor_type="coordinator", actor_id="replacement", parent_run_id="parent", retry_of="left", attempt=2, project="repo", issue=2),
            ]: emit(stream, event)
            emit(stream, {"event":"hold_start", "hold_type":"dispatch", "cause":"capacity", "actor":"replacement", "at":100})
            emit(stream, {"event":"hold_end", "hold_type":"dispatch", "actor":"replacement", "at":200})
            emit(stream, {"event":"hold_start", "hold_type":"merge", "actor_id":"coord-merge", "cause":"ci", "project":"repo", "issue":2, "at":210})
            emit(stream, {"event":"hold_end", "hold_type":"merge", "actor_id":"coord-merge", "project":"repo", "issue":2, "at":220})
            emit(stream, {"event":"capacity", "time":300, "rate_limits":{"primary":{"used_percent":40,"window_minutes":300},"secondary":{"used_percent":20,"window_minutes":10080}}})
            session = home / "sessions" / "2026" / "01" / "session.jsonl"
            session.parent.mkdir(parents=True)
            session.write_text(json.dumps({"timestamp":100,"type":"session_meta","payload":{"id":"thread"}})+"\n"+json.dumps({"timestamp":110,"type":"event_msg","payload":{"type":"task_started"}})+"\n"+json.dumps({"timestamp":200,"type":"event_msg","payload":{"type":"token_count","info":{"total_token_usage":{"total_tokens":42}}}})+"\n"+json.dumps({"timestamp":250,"type":"event_msg","payload":{"type":"token_count","info":{"total_token_usage":{"total_tokens":65}}}})+"\n"+json.dumps({"timestamp":300,"type":"event_msg","payload":{"type":"task_complete"}})+"\n")
            db = connect(root / "db.sqlite")
            self.assertEqual(reconcile(db, state, logs, [home], [docker]), 0)
            self.assertEqual(tuple(db.execute("select launcher_type,launcher_id,parent_run_id,retry_of,attempt from runs where run_id='retry'").fetchone()), ("coordinator","replacement","parent","left",2))
            self.assertEqual(db.execute("select count(*) from events where kind in ('launch_requested','launch_confirmed','launch_failed')").fetchone()[0], 5)
            self.assertEqual(db.execute("select count(*) from hold_intervals where ended_at is not null").fetchone()[0], 2)
            self.assertEqual(tuple(db.execute("select actor,cause from hold_intervals where kind='merge'").fetchone()), ("coord-merge", "ci"))
            self.assertEqual(db.execute("select count(*) from capacity").fetchone()[0], 2)
            self.assertEqual(db.execute("select tokens from events where kind='token_count'").fetchone()[0], 42)
            self.assertEqual(tuple(db.execute("select sum(tokens),min(measurement) from agent_usage where session='thread'").fetchone()), (65, "estimate"))
            self.assertEqual(db.execute("select lifecycle_status from session_status where session='thread'").fetchone()[0], "terminated")
            db.close()

    def test_usage_null_out_of_order_replay_and_late_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = connect(Path(tmp) / "db.sqlite")
            db.execute("insert into sources(source,kind,checked) values('source','log','now')")
            for eid, at, tokens in (("later", 200, 20), ("null", 100, None), ("earlier", 150, 10)):
                record(db, "source", "log", {"event_id":eid,"event":"token_count","session_id":"s","tokens_used":tokens,"time":at}, kind="token_count")
            self.assertEqual(tuple(db.execute("select sum(tokens),count(*) from agent_usage where session='s'").fetchone()), (20, 3))
            record(db, "source", "log", {"event_id":"run","run_id":"r","session_id":"s"})
            self.assertEqual(db.execute("select count(distinct run_id) from agent_usage where session='s'").fetchone()[0], 1)
            record(db, "source", "log", {"event_id":"later","event":"token_count","session_id":"s","tokens_used":20,"time":200}, kind="token_count")
            self.assertEqual(db.execute("select sum(tokens) from agent_usage where session='s'").fetchone()[0], 20)
            db.close()

    def test_session_status_boundary_resume_identity_and_failure_safe_emit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state, logs, home, docker = [root / x for x in ("state", "logs", "home", "docker")]
            for path in (state, logs, home, docker): path.mkdir()
            stream = logs / "orchestration-status.jsonl"
            emit_best_effort(root / "absent" / "never", launch_event("launch_failed", run_id="bad", role="worker"))
            emit(stream, milestone("test", actor_id="coord", task_id="task-safe", project="repo", issue=2))
            session_dir = home / "sessions" / "2026" / "01"
            session_dir.mkdir(parents=True)
            path = session_dir / "sessions.jsonl"
            now = datetime.now(timezone.utc)
            at = lambda delta: (now + timedelta(seconds=delta)).isoformat()
            rows = [
                {"timestamp":at(-300),"type":"session_meta","payload":{"id":"cli","source":"cli","model":"m"}},
                {"timestamp":at(-300),"type":"event_msg","payload":{"type":"task_started","turn_id":"turn-1"}},
                {"timestamp":at(-299),"type":"event_msg","payload":{"type":"task_complete"}},
                {"timestamp":at(-10),"type":"event_msg","payload":{"type":"task_started","turn_id":"turn-2"}},
                {"timestamp":at(-1),"type":"event_msg","payload":{"type":"task_complete"}},
                {"timestamp":at(-1),"type":"session_meta","payload":{"id":"ide","source":"vscode","model":"m"}},
            ]
            path.write_text("".join(json.dumps(x)+"\n" for x in rows))
            db = connect(root / "db.sqlite")
            self.assertEqual(reconcile(db, state, logs, [home], [docker]), 0)
            self.assertEqual(db.execute("select channel from sessions where session='ide'").fetchone()[0], "ide")
            self.assertEqual(db.execute("select count(*) from events where event_id='turn-2'").fetchone()[0], 1)
            self.assertEqual(db.execute("select lifecycle_status from session_status where session='cli'").fetchone()[0], "terminated")
            db.close()

    def test_coordinator_snapshot_projects_current_queue_and_issue_status(self):
        from history.events import orchestration
        with tempfile.TemporaryDirectory() as tmp:
            db = connect(Path(tmp) / "db.sqlite")
            db.execute("INSERT INTO sources(source,kind,checked) VALUES('coordinator','snapshot','now')")
            fixture = {"project":"example/repo", "queue":[
                {"issue":8,"state":"queued","role":"implementer"},
                {"issue":9,"state":"queued","role":"reviewer"}],
                "issue_records":[{"project":"example/repo","issue":8,"state":"blocked",
                    "blocker":{"state":"blocked","cause":"ci"},
                    "decision":{"state":"pending"}, "review":{"state":"completed","role":"reviewer"},
                    "ci":{"state":"failure","sha":"abcdef1234567"},
                    "deployment":{"state":"unknown"}}],
                "merge_holds":{"example/repo":"release"}}
            orchestration(db, "coordinator", "snapshot", fixture, fallback="2026-03-01T00:00:00Z")
            self.assertEqual([tuple(x) for x in db.execute("SELECT issue,queue_position,state FROM events WHERE kind='queue' ORDER BY queue_position")], [(8,0,'queued'),(9,1,'queued')])
            self.assertEqual({x[0] for x in db.execute("SELECT kind FROM events WHERE issue=8")}, {'snapshot','blocker','decision','review','ci','deployment','queue'})
            self.assertTrue(db.execute("SELECT 1 FROM holds WHERE kind='merge' AND active=1").fetchone())
            db.close()

    def test_safe_branch_evidence_is_projected_and_invalid_refs_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = connect(Path(tmp) / "db.sqlite")
            db.execute("INSERT INTO sources(source,kind,checked) VALUES('s','log','now')")
            record(db, "s", "log", {"run_id": "run-branch", "branch": "codex/overview-fix", "role": "reviewer", "revision": 3}, kind="implementation", at="2026-03-01T00:00:00Z")
            record(db, "s", "log", {"run_id": "run-invalid", "branch": "../../secret"}, kind="implementation", at="2026-03-01T00:00:00Z")
            self.assertEqual(db.execute("SELECT branch FROM events WHERE run_id='run-branch'").fetchone()[0], "codex/overview-fix")
            self.assertIsNone(db.execute("SELECT branch FROM events WHERE run_id='run-invalid'").fetchone()[0])
            db.close()

    def test_elapsed_pairs_by_session_turn_replays_and_upgrades_old_view(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "db.sqlite"
            db = connect(path)
            db.execute("insert into sources(source,kind,checked) values('s','log','now')")
            # Deliberately record the terminal first: event time, turn and session govern the pair.
            for eid, kind, at in (("end-1","task_complete",17),("start-1","task_started",1),
                                  ("start-2","task_started",20)):
                record(db,"s","rollout",{"event_id":"turn-1" if eid.endswith("1") else "turn-2",
                    "session_id":"session-a","time":at},kind=kind,at=at)
            record(db,"s","rollout",{"event_id":"turn-other","session_id":"session-b","time":1},kind="task_started",at=1)
            self.assertEqual(tuple(db.execute("select elapsed_seconds,elapsed_status from task_elapsed where session='session-a' and turn_id='turn-1'").fetchone()), (16,"complete"))
            self.assertEqual(tuple(db.execute("select latest_turn_id,elapsed_status from session_status where session='session-a'").fetchone()), ("turn-2","open"))
            self.assertEqual(db.execute("select elapsed_status from session_status where session='session-b'").fetchone()[0], "open")
            db.execute("drop view session_status")
            db.execute("create view session_status as select session from sessions")
            db.close()
            db = connect(path)
            self.assertIn("elapsed_seconds", [row[1] for row in db.execute("pragma table_info(session_status)")])
            db.close()


if __name__ == "__main__": unittest.main()
