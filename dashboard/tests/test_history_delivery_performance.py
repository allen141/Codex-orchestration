"""Large synthetic regression for bounded delivery usage queries."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from history.collector import connect
from history.delivery import delivery


class UsageAttributionSQLiteCompatibilityTests(unittest.TestCase):
    def test_usage_query_on_large_history_and_project_role_model_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = str(Path(tmp) / "history.sqlite")
            db = connect(database)
            events, contexts, usage, noise = [], [], [], []
            for i in range(7600):
                event = f"usage-{i:05d}"
                turn = f"turn-{i:05d}"
                session = f"session-{i % 159:03d}"
                run = f"run-{i % 190:03d}"
                at = f"2026-12-18T{i // 3600:02d}:{(i // 60) % 60:02d}:{i % 60:02d}Z"
                events.append((event, turn, at, session, run))
                contexts.append((f"context-{i:05d}", turn, session, run))
                usage.append((event, session, run, i % 400, "estimate", f"task-{i:05d}"))
            for i in range(7700):
                noise.append((f"noise-{i:05d}", f"2026-12-19T{i // 3600:02d}:{(i // 60) % 60:02d}:{i % 60:02d}Z"))
            with db:
                db.executemany("INSERT INTO sessions(session,channel) VALUES(?, 'worker')",
                               [(f"session-{i:03d}",) for i in range(159)])
                db.executemany("INSERT INTO agent_runs(run_id,attempt) VALUES(?,?)",
                               [(f"run-{i:03d}", i + 1) for i in range(190)])
                db.executemany(
                    "INSERT INTO events(id,event_id,kind,at,origin,session,run_id) "
                    "VALUES(?,?,'token_count',?,'rollout',?,?)", events)
                db.executemany(
                    "INSERT INTO events(id,kind,at,origin,state) "
                    "VALUES(?,'task_started',?,'rollout','started')", noise)
                db.executemany(
                    "INSERT INTO events(id,event_id,kind,at,origin,session,run_id,role,model) "
                    "VALUES(?,?,'turn_context','2026-12-18T00:00:00Z','rollout',?,?, 'implementer','gpt-6-luna')",
                    contexts)
                db.executemany(
                    "INSERT INTO agent_usage(event,session,run_id,tokens,measurement,source_event) "
                    "VALUES(?,?,?,?,?,?)", usage)
                db.executemany("INSERT INTO run_sessions(run_id,session) VALUES(?,?)",
                               [(f"run-{i:03d}", f"session-{i:03d}") for i in range(58)])

            captured = []

            def select(sql, args=()):
                if "count(*) OVER() AS total_count" in sql:
                    captured.append((sql, tuple(args)))
                return [dict(row) for row in db.execute(sql, args)]

            payload = delivery(select, start="2026-12-18T00:00:00Z", end="2026-12-19T00:00:00Z")
            self.assertEqual(payload["coverage"]["usage"],
                             {"total": 7600, "returned": 2000, "complete": False})
            self.assertEqual(len({row["event"] for row in payload["usage"]}), 2000)
            self.assertEqual(len(captured), 1)
            plan = db.execute("EXPLAIN QUERY PLAN " + captured[0][0], captured[0][1]).fetchall()
            plan_text = " ".join(str(row[-1]).upper() for row in plan)
            self.assertLessEqual(plan_text.count("CORRELATED SCALAR SUBQUERY"), 1)

            filtered = delivery(select, start="2026-12-18T00:00:00Z", end="2026-12-19T00:00:00Z",
                                role="implementer", model="gpt-6-luna")
            self.assertEqual(filtered["coverage"]["usage"]["total"], 7600)
            self.assertTrue(all(row["role"] == "implementer" and row["model"] == "gpt-6-luna"
                                for row in filtered["usage"]))

            def readonly_select(sql, args=()):
                conn = sqlite3.connect("file:" + database + "?mode=ro", uri=True, timeout=2)
                conn.row_factory = sqlite3.Row
                try:
                    return [dict(row) for row in conn.execute(sql, args)]
                finally:
                    conn.close()

            writer = sqlite3.connect(database, timeout=2)
            try:
                writer.execute("BEGIN IMMEDIATE")
                writer.execute("UPDATE sessions SET last_activity=last_activity WHERE session='session-000'")
                with ThreadPoolExecutor(max_workers=3) as pool:
                    all_projects = pool.submit(
                        delivery, readonly_select,
                        start="2026-12-18T00:00:00Z", end="2026-12-19T00:00:00Z")
                    scoped = pool.submit(
                        delivery, readonly_select,
                        start="2026-12-18T00:00:00Z", end="2026-12-19T00:00:00Z",
                        role="implementer", model="gpt-6-luna")
                    health = pool.submit(readonly_select, "SELECT count(*) AS n FROM events")
                    self.assertEqual(all_projects.result()["coverage"]["usage"]["total"], 7600)
                    self.assertEqual(scoped.result()["coverage"]["usage"]["total"], 7600)
                    self.assertEqual(health.result()[0]["n"], 22900)
                writer.rollback()
            finally:
                writer.close()
            db.close()


if __name__ == "__main__":
    unittest.main()
