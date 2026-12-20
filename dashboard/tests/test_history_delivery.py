import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
import api
from history.collector import connect
from history.delivery import delivery


class DeliveryHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        api.DB = str(Path(self.tmp.name) / "history.sqlite")
        db = connect(api.DB)
        with db:
            db.executemany(
                "INSERT INTO events(id,event_id,kind,at,origin,project,issue,session,run_id,attempt,role,model,state,"
                "retry_of,worker_limit,reserve) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    ("queue", None, "queue", "2026-12-18T10:00:00Z", "log", "example/repo", 5, "s1", "run-1", 1, "implementer", "gpt-6-luna", "queued", None, 4, 30),
                    ("verify-1", None, "post_merge_verification", "2026-12-18T10:10:00Z", "log", "example/repo", 5, "s1", "run-1", 1, "implementer", "gpt-6-luna", "completed", None, 4, 30),
                    ("verify-retry", None, "post_merge_verification", "2026-12-18T10:12:00Z", "log", "example/repo", 5, "s2", "run-2", 2, "implementer", "gpt-6-luna", "verified", "run-1", 4, 30),
                    ("usage", "turn-7", "token_count", "2026-12-18T10:13:00Z", "rollout", None, None, "s2", "run-2", 2, None, None, None, "run-1", None, None),
                    ("turn-context", "turn-7", "turn_context", "2026-12-18T10:12:30Z", "rollout", None, None, "s2", "run-2", 2, None, "gpt-6-luna", None, "run-1", None, None),
                    ("capacity", None, "capacity", "2026-12-18T10:14:00Z", "log", None, None, None, None, None, None, None, None, None, 4, 30),
                    ("hold-on", None, "hold_start", "2026-12-18T10:15:00Z", "log", None, None, None, None, None, None, None, "blocked", None, None, None),
                    ("hold-off", None, "hold_end", "2026-12-18T10:20:00Z", "log", None, None, None, None, None, None, None, "clear", None, None, None),
                ],
            )
            db.executemany("INSERT INTO agent_runs(run_id,retry_of,attempt) VALUES(?,?,?)",
                            [("run-1", None, 1), ("run-2", "run-1", 2)])
            db.execute("INSERT INTO agent_usage VALUES('usage','s2','run-2',0,'estimate','usage')")
            db.executemany("INSERT INTO capacity(event,sampled_at,window,minutes,used,remaining,resets_at,reserve) VALUES(?,?,?,?,?,?,?,?)", [
                ("capacity", "2026-12-18T10:14:00Z", "primary", 300, 0, 100, "2026-12-18T15:00:00Z", 30),
                ("capacity", "2026-12-18T10:14:00Z", "weekly", 10080, 25, 75, "2026-12-24T00:00:00Z", 30),
            ])
            db.executemany("INSERT INTO holds(event,kind,project,issue,active,cause,actor) VALUES(?,?,?,?,?,?,?)", [
                ("hold-on", "dispatch", "", 0, 1, "review queue", "coord-a"),
                ("hold-off", "dispatch", "", 0, 0, None, "coord-a"),
            ])
            db.execute("INSERT INTO work VALUES('verify-retry','example/repo','issue','5')")
            db.execute("INSERT INTO github(project,kind,number,state,updated_at) VALUES('example/repo','issues',5,'closed','2026-12-18T10:30:00Z')")
        db.close()
        api.refresh.update(running=False, local_success=None, github_success=None,
                           local_error=None, github_error=None, error=None)
        self.client = TestClient(api.app)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_delivery_payload_keeps_global_capacity_once_and_filters_direct_events(self):
        response = self.client.get("/api/history/delivery", params={
            "start": "2026-12-18T00:00:00Z", "end": "2026-12-19T00:00:00Z",
            "project": "example/repo", "role": "implementer", "model": "gpt-6-luna",
        })
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual({event["id"] for event in payload["events"]}, {"queue", "verify-1", "verify-retry"})
        self.assertEqual(len(payload["capacity"]["samples"]), 2)
        self.assertEqual(payload["capacity"]["scope"], "host-wide")
        self.assertEqual(payload["capacity"]["samples"][0]["used"], 0)
        self.assertEqual(payload["configuration"]["scope"], "host-wide")
        self.assertEqual(payload["configuration"]["samples"][0]["worker_limit"], 4)
        self.assertEqual(payload["configuration"]["samples"][0]["reserve"], 30)
        self.assertEqual(len(payload["usage"]), 1)
        self.assertEqual(payload["usage"][0]["tokens"], 0)
        self.assertEqual(payload["usage"][0]["project_attribution"], "run context")
        self.assertEqual(payload["usage"][0]["role_attribution"], "run context")
        self.assertEqual(payload["usage"][0]["model_attribution"], "turn context")
        self.assertEqual(payload["coverage"]["events"]["complete"], True)
        self.assertEqual(payload["holds"][0]["actor"], "coord-a")

    def test_missing_samples_are_explicit_and_details_follow_local_issue_and_run(self):
        empty = self.client.get("/api/history/delivery", params={
            "start": "2026-01-01T00:00:00Z", "end": "2026-01-02T00:00:00Z",
        }).json()
        self.assertEqual(empty["capacity"], {"samples": [], "scope": "host-wide"})
        self.assertEqual(empty["coverage"]["capacity"], {"total": 0, "returned": 0, "complete": True})
        issue = self.client.get("/api/history/detail", params={"project": "example/repo", "issue": 5}).json()
        self.assertEqual(issue["github"]["state"], "closed")
        self.assertEqual(len(issue["events"]), 3)
        run = self.client.get("/api/history/detail", params={"run_id": "run-2"}).json()
        self.assertEqual(run["run"]["retry_of"], "run-1")
        self.assertEqual(run["events"][0]["id"], "verify-retry")

    def test_rejects_timezone_free_or_reversed_ranges(self):
        self.assertEqual(self.client.get("/api/history/delivery", params={"start": "2026-12-18T00:00:00", "end": "2026-12-19T00:00:00Z"}).status_code, 422)
        self.assertEqual(self.client.get("/api/history/delivery", params={"start": "2026-12-19T00:00:00Z", "end": "2026-12-18T00:00:00Z"}).status_code, 422)

    def test_uninitialized_history_is_distinct_from_an_empty_measured_range(self):
        api.DB = str(Path(self.tmp.name) / "not-created.sqlite")
        response = self.client.get("/api/history/delivery")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["available"])
        self.assertEqual(payload["status"], "uninitialized")
        self.assertEqual(payload["coverage"]["capacity"]["total"], None)

    def test_registered_project_alias_includes_only_its_project_and_global_holds(self):
        db = connect(api.DB)
        with db:
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state) VALUES('meal-event','queue','2026-12-18T10:00:00Z','log','allen141/meal_tracker',6,'queued')")
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state) VALUES('alias-event','queue','2026-12-18T10:01:00Z','log','codex_orchestration',6,'queued')")
            db.execute("INSERT INTO agent_runs(run_id,attempt) VALUES('alias-run',1)")
            db.execute("INSERT INTO events(id,kind,at,origin,session,run_id,state) VALUES('alias-usage-event','token_count','2026-12-18T10:01:30Z','rollout','alias-session','alias-run',NULL)")
            db.execute("INSERT INTO agent_usage(event,session,run_id,tokens,measurement,source_event) VALUES('alias-usage-event','alias-session','alias-run',12,'estimate','turn-1')")
            db.executemany("INSERT INTO work VALUES('alias-usage-event',?,'issue','6')", [
                ('codex_orchestration',), ('allen141/Codex-orchestration',),
            ])
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state) VALUES('hold-global','hold_start','2026-12-18T10:02:00Z','log',NULL,NULL,'blocked')")
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state) VALUES('hold-meal','hold_start','2026-12-18T10:03:00Z','log','allen141/meal_tracker',NULL,'blocked')")
            db.executemany("INSERT INTO holds(event,kind,project,issue,active,cause,actor) VALUES(?,?,?,0,1,?,?)", [
                ('hold-global','dispatch','', 'shared hold','coord'),
                ('hold-meal','merge','allen141/meal_tracker','meal hold','coord'),
            ])
        db.close()
        payload = self.client.get("/api/history/delivery", params={
            "start": "2026-12-18T00:00:00Z", "end": "2026-12-19T00:00:00Z",
            "project": "codex_orchestration",
        }).json()
        self.assertIn("alias-event", {event["id"] for event in payload["events"]})
        self.assertNotIn("meal-event", {event["id"] for event in payload["events"]})
        self.assertEqual(len(payload["usage"]), 1)
        self.assertEqual(payload["usage"][0]["project"], "allen141/Codex-orchestration")
        self.assertEqual(payload["usage"][0]["project_attribution"], "run context")
        self.assertEqual([hold["cause"] for hold in payload["holds"]], ["shared hold"])

    def test_run_detail_keeps_shared_sessions_scoped_and_only_uses_unambiguous_fallback(self):
        db = connect(api.DB)
        with db:
            db.execute("INSERT INTO sessions(session,channel) VALUES('shared','worker')")
            db.execute("INSERT INTO sessions(session,channel) VALUES('solo','cli')")
            db.executemany("INSERT INTO agent_runs(run_id,attempt) VALUES(?,?)", [('rA', 1), ('rB', 2)])
            db.executemany("INSERT INTO run_sessions(run_id,session) VALUES(?,?)", [('rA', 'shared'), ('rB', 'shared')])
            db.executemany(
                "INSERT INTO events(id,kind,at,origin,project,issue,session,run_id,attempt,state) VALUES(?,?,?,?,?,?,?,?,?,?)",
                [
                    ('rA-event', 'implementation', '2026-12-18T10:00:00Z', 'log', 'allen141/Codex-orchestration', 5, 'shared', 'rA', 1, 'completed'),
                    ('rB-event', 'implementation', '2026-12-18T10:01:00Z', 'log', 'allen141/meal_tracker', 9, 'shared', 'rB', 2, 'completed'),
                    ('cross-work-event', 'implementation', '2026-12-18T10:01:30Z', 'log', 'allen141/meal_tracker', 5, 'shared', 'rA', 1, 'completed'),
                    ('ambiguous-event', 'token_count', '2026-12-18T10:02:00Z', 'rollout', 'allen141/meal_tracker', 9, 'shared', None, None, None),
                    ('solo-event', 'token_count', '2026-12-18T10:03:00Z', 'rollout', 'codex_orchestration', 7, 'solo', None, None, None),
                ],
            )
            db.executemany("INSERT INTO agent_usage(event,session,run_id,tokens,measurement,source_event) VALUES(?,?,?,?,?,?)", [
                ('rA-event', 'shared', 'rA', 11, 'estimate', 'rA-task'),
                ('rB-event', 'shared', 'rB', 22, 'estimate', 'rB-task'),
                ('ambiguous-event', 'shared', None, 33, 'estimate', 'ambiguous-task'),
                ('solo-event', 'solo', None, 44, 'estimate', 'solo-task'),
            ])
            db.execute("INSERT INTO work VALUES('rA-event','allen141/Codex-orchestration','issue','5')")
            db.execute("INSERT INTO work VALUES('cross-work-event','allen141/Codex-orchestration','issue','9')")
        db.close()
        r_a = self.client.get("/api/history/detail", params={
            "run_id": "rA", "project": "codex_orchestration", "issue": 5,
        }).json()
        self.assertEqual([event["id"] for event in r_a["events"]], ['rA-event'])
        self.assertEqual([row["event"] for row in r_a["usage"]], ['rA-event'])
        self.assertEqual(r_a["work"], [{"project": "allen141/Codex-orchestration", "kind": "issue", "value": "5"}])
        solo = self.client.get("/api/history/detail", params={
            "run_id": "session:solo", "project": "allen141/Codex-orchestration", "issue": 7,
        }).json()
        self.assertEqual([event["id"] for event in solo["events"]], ['solo-event'])
        self.assertEqual([row["event"] for row in solo["usage"]], ['solo-event'])

    def test_terminal_outcomes_survive_bounded_high_volume_timeline(self):
        db = connect(api.DB)
        with db:
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,pr,state) VALUES('delivery-old','observation','2026-12-18T01:00:00Z','log','allen141/Codex-orchestration',3,11,'D03_verified_pending_issue_close')")
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state) VALUES('missing-state','task_started','2026-12-18T23:59:59Z','log',NULL,NULL,NULL)")
            db.executemany(
                "INSERT INTO events(id,kind,at,origin,session,state) VALUES(?, 'task_started',?,'rollout','busy', 'started')",
                [(f'busy-{n}', f'2026-12-18T22:{(n // 60) % 60:02d}:{n % 60:02d}Z') for n in range(2200)],
            )
        db.close()
        payload = self.client.get("/api/history/delivery", params={
            "start": "2026-12-18T00:00:00Z", "end": "2026-12-19T00:00:00Z",
        }).json()
        self.assertEqual(len(payload["events"]), 2000)
        self.assertIn("delivery-old", {event["id"] for event in payload["events"]})
        self.assertIn("missing-state", {event["id"] for event in payload["events"]})
        self.assertEqual(payload["coverage"]["events"]["complete"], False)
        self.assertEqual(payload["coverage"]["outcomes"], {"total": 3, "returned": 3, "complete": True})

    def test_actual_independent_review_observations_survive_priority_and_scope(self):
        db = connect(api.DB)
        rows = [
            (f'review-{i}', f'D{project}_', project, issue, attempt, f'sha-{project}-{attempt}', f'reviewer-{project}')
            for i, (project, issue, attempt) in enumerate([
                ('01', 1, 1), ('01', 1, 2), ('02', 2, 2), ('02', 2, 3), ('02', 2, 4), ('02', 2, 5),
                ('03', 3, 3), ('03', 3, 4), ('03', 3, 5), ('13', 13, 1), ('13', 13, 3), ('13', 13, 4),
            ])
        ]
        verdicts = ['changes_requested', 'approved', 'changes_requested', 'changes_requested', 'changes_requested', 'approved',
                    'changes_requested', 'changes_requested', 'approved', 'changes_requested', 'changes_requested', 'approved']
        with db:
            for i, ((event_id, prefix, _project, issue, attempt, sha, session), verdict) in enumerate(zip(rows, verdicts)):
                state = f'{prefix}{verdict}' if prefix.startswith('D') else f'repair13_{verdict}'
                db.execute("INSERT INTO events(id,kind,at,origin,project,issue,attempt,sha,session,run_id,role,state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (event_id, 'observation', f'2026-12-18T10:{i:02d}:00Z', 'log', 'allen141/Codex-orchestration', issue, attempt, sha, session, f'run-{i}', 'independent_review', state))
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,attempt,sha,session,run_id,role,state) VALUES('review-repeat','observation','2026-12-18T11:00:00Z','log','allen141/Codex-orchestration',1,1,'sha-01-1','reviewer-01','repeat-run','independent_review','D01_changes_requested')")
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,role,state) VALUES('review-preparing','observation','2026-12-18T11:01:00Z','log','allen141/Codex-orchestration',1,'independent_review','preparing')")
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,role,state) VALUES('review-snapshot','observation','2026-12-18T11:02:00Z','snapshot','allen141/Codex-orchestration',1,'independent_review','D01_approved')")
            db.executemany("INSERT INTO events(id,kind,at,origin,project,session,state) VALUES(?, 'task_started',?,'rollout','busy','later','started')",
                           [(f'review-noise-{i}', f'2026-12-18T12:{i % 60:02d}:00Z') for i in range(2200)])
        db.close()
        params = {"start": "2026-12-18T00:00:00Z", "end": "2026-12-19T00:00:00Z",
                  "project": "codex_orchestration", "role": "independent_review"}
        filtered = self.client.get("/api/history/delivery", params=params).json()
        self.assertEqual(filtered["coverage"]["outcomes"], {"total": 12, "returned": 12, "complete": True})
        self.assertEqual(len([e for e in filtered["events"] if e["role"] == "independent_review" and e["origin"] == "log" and e["state"] not in ('preparing',)]), 12)
        all_projects = self.client.get("/api/history/delivery", params={"start": params["start"], "end": params["end"]}).json()
        self.assertGreaterEqual(all_projects["coverage"]["outcomes"]["total"], 12)
        self.assertTrue(all_projects["coverage"]["outcomes"]["complete"])

    def test_usage_attribution_scales_without_correlated_lookups_or_row_multiplication(self):
        db = connect(api.DB)
        events = []
        usage = []
        sessions = [(f'session-{i:03d}', 'worker') for i in range(159)]
        runs = [(f'run-{i:03d}', None, i + 1) for i in range(190)]
        for i in range(7600):
            event = f'usage-event-{i:05d}'
            session = 'session-150' if i >= 7590 else f'session-{i % 159:03d}'
            run = None if i >= 7590 else f'run-{i % 190:03d}'
            # Sparse direct fields force run and turn context attribution.
            events.append((event, f'turn-{i:05d}', 'token_count',
                           f'2026-12-18T{i // 3600:02d}:{(i // 60) % 60:02d}:{i % 60:02d}Z',
                           'rollout', None, None, session, run, None,
                           'implementer' if i >= 7590 else None, None, None))
            usage.append((event, session, run, i % 400, 'estimate', f'task-{i:05d}'))
        for i in range(7700):
            events.append((f'ordinary-{i:05d}', None, 'task_started',
                           f'2026-12-19T{i // 3600:02d}:{(i // 60) % 60:02d}:{i % 60:02d}Z',
                           'rollout', None, None, None, None, None, None, None, 'started'))
        with db:
            db.execute("DELETE FROM agent_usage")
            db.executemany("INSERT INTO sessions(session,channel) VALUES(?,?)", sessions)
            db.executemany("INSERT INTO agent_runs(run_id,retry_of,attempt) VALUES(?,?,?)", runs)
            db.executemany(
                "INSERT INTO events(id,event_id,kind,at,origin,project,issue,session,run_id,attempt,role,model,state) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", events)
            db.executemany(
                "INSERT INTO agent_usage(event,session,run_id,tokens,measurement,source_event) "
                "VALUES(?,?,?,?,?,?)", usage)
            db.executemany("INSERT INTO run_sessions(run_id,session) VALUES(?,?)",
                           [(f'run-{i:03d}', f'session-{i:03d}') for i in range(58)])
            db.executemany("INSERT INTO run_sessions(run_id,session) VALUES(?,?)",
                           [('run-150', 'session-150'), ('run-151', 'session-150')])
            db.executemany("INSERT INTO work(event,project,kind,value) VALUES(?,?,?,?)", [
                (f'usage-event-{i:05d}', 'codex_orchestration' if i % 2 else 'meal_tracker', 'issue', str(i))
                for i in range(78)])
            db.execute("INSERT INTO work(event,project,kind,value) VALUES(?,?,?,?)",
                       ('usage-event-00191', 'meal_tracker', 'issue', 'duplicate-project'))
            db.executemany(
                "INSERT INTO events(id,event_id,kind,at,origin,session,run_id,role,model) "
                "VALUES(?,?, 'turn_context',?,'rollout',?,?,?,?)",
                [(f'context-{i:05d}', f'turn-{i:05d}', '2026-12-18T00:00:00Z',
                  ('session-150' if i >= 7590 else f'session-{i % 159:03d}'),
                  (None if i >= 7590 else f'run-{i % 190:03d}'), 'implementer', 'gpt-6-luna')
                 for i in range(7600)])
        captured = []

        def select(sql, args=()):
            if 'count(*) OVER() AS total_count' in sql:
                captured.append((sql, tuple(args)))
            return [dict(row) for row in db.execute(sql, args).fetchall()]

        result = delivery(select, start='2026-12-18T00:00:00Z', end='2026-12-19T00:00:00Z')
        self.assertEqual(len(captured), 1, 'usage page and total should be read in one pass')
        self.assertEqual(result['coverage']['usage'], {'total': 7600, 'returned': 2000, 'complete': False})
        self.assertEqual(len({row['event'] for row in result['usage']}), 2000)
        self.assertTrue(all(row['tokens'] is not None for row in result['usage']))
        plan = db.execute('EXPLAIN QUERY PLAN ' + captured[0][0], captured[0][1]).fetchall()
        details = ' '.join(row[-1].upper() for row in plan)
        # The run_work view has one scope-resolution subquery per work row;
        # the previous six correlated lookups per usage row are absent.
        self.assertLessEqual(details.count('CORRELATED SCALAR SUBQUERY'), 1)

        scoped = delivery(select, start='2026-12-18T00:00:00Z', end='2026-12-19T00:00:00Z',
                          project='codex_orchestration')
        self.assertEqual(scoped['coverage']['usage']['total'], 1520)
        self.assertTrue(all(row['project'] == 'allen141/Codex-orchestration' for row in scoped['usage']))
        unambiguous = delivery(select, start='2026-12-18T00:00:00Z', end='2026-12-19T00:00:00Z',
                               role='implementer', model='gpt-6-luna')
        self.assertEqual(unambiguous['coverage']['usage']['total'], 7600)
        self.assertTrue(all(row['role'] == 'implementer' and row['model'] == 'gpt-6-luna'
                            for row in unambiguous['usage']))
        ambiguous = [row for row in result['usage'] if row['run_id'] == 'run-001']
        self.assertTrue(ambiguous)
        self.assertTrue(all(row['project'] is None and row['project_attribution'] == 'unavailable'
                            for row in ambiguous))
        unassigned = [row for row in result['usage'] if row['run_id'] is None]
        self.assertEqual(len(unassigned), 10)
        self.assertTrue(all(row['project'] is None and row['project_attribution'] == 'unavailable'
                            and row['model'] == 'gpt-6-luna' for row in unassigned))
        db.close()


if __name__ == "__main__":
    unittest.main()
