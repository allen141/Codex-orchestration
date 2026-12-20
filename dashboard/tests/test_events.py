import json
import tempfile
import unittest
from pathlib import Path

from history.collector import connect, reconcile
from history.emit import emit, launch_event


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


if __name__ == "__main__": unittest.main()
