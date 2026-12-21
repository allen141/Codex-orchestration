import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import api


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        api.DB = str(Path(self.tmp.name) / "synthetic.sqlite")
        from history.collector import connect
        db = connect(api.DB)
        with db:
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state) VALUES('synthetic','snapshot','2026-01-01T00:00:00Z','snapshot','example/repo',3,'open')")
        with db:
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state) VALUES('other','snapshot','2026-01-02T00:00:00Z','snapshot','other/repo',3,'open')")
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state,run_id,pr,sha) VALUES('agent-a','snapshot','2026-01-03T00:00:00Z','snapshot','example/repo',8,'open','run-a',88,'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa')")
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state,run_id) VALUES('agent-b','snapshot','2026-01-03T00:00:00Z','snapshot','other/repo',9,'open','run-b')")
            db.execute("INSERT INTO work VALUES('synthetic','example/repo','feature','dash')")
            db.execute("INSERT INTO work VALUES('agent-a','example/repo','issue','8')")
            db.execute("INSERT INTO work VALUES('agent-b','other/repo','issue','8')")
            db.execute("INSERT INTO work VALUES('agent-a','example/repo','feature','shared')")
            db.execute("INSERT INTO work VALUES('agent-b','other/repo','feature','shared')")
            db.execute("INSERT INTO agent_runs(run_id) VALUES('run-a'),('run-b')")
        db.close()
        api.refresh.update(running=False,local_success=None,github_success=None,local_error=None,github_error=None,error=None)
        self.client = TestClient(api.app)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_historical_http_surface_excludes_live_routes(self):
        # The fixture legacy database exists and is readable in normal mode.
        # An inherited live flag must not activate live reads in an isolated replay.
        with patch.dict(os.environ, {"HISTORICAL_PREVIEW": "1", "LIVE_OVERVIEW": "1",
                                     "CODEX_STATE_DB": str(Path(self.tmp.name) / "missing-state.sqlite"),
                                     "CODEX_HISTORY_DB": str(Path(self.tmp.name) / "missing-history.sqlite")}), \
                patch.object(api, "_cached_live_snapshot") as live_snapshot:
            for path in ("/api/live/overview", "/api/state", "/api/agents", "/api/overview",
                         "/api/history", "/api/history/detail", "/api/history/delivery",
                         "/api/capacity", "/api/freshness", "/api/refresh", "/docs",
                         "/redoc", "/openapi.json"):
                with self.subTest(path=path):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 404)
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                for path in ("/api/refresh", "/api/historical/overview", "/api/direct/agents"):
                    with self.subTest(method=method, path=path):
                        self.assertEqual(self.client.request(method, path).status_code, 404)
            response = self.client.get("/", follow_redirects=False)
            self.assertEqual(response.status_code, 307)
            self.assertEqual(response.headers["Location"], "/?historical=1")
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            response = self.client.get("/api/historical/overview?step=-1")
            self.assertEqual(response.json(), {"detail": "Unknown checkpoint"})
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            response = self.client.get("/api/view-mode")
            self.assertEqual(response.json(), {"mode": "historical"})
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            response = self.client.get("/health")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(self.client.get("/api/historical/overview?step=0").status_code, 503)
            with patch.object(api, "_live_records", side_effect=AssertionError("live read in preview")):
                response = self.client.get("/api/direct/agents?historical=false&step=-1")
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json(), {"detail": "Unknown checkpoint"})
                self.assertEqual(response.headers["Cache-Control"], "no-store")
            live_snapshot.assert_not_called()
        self.assertEqual(self.client.get("/api/state?project=example/repo").status_code, 200)

    def test_health_and_scoped_state_are_read_only(self):
        self.assertEqual(self.client.get('/health').status_code, 503)
        self.assertEqual(self.client.get('/api/state?project=example/repo').json()[0]['issue'], 3)
        self.assertEqual(self.client.get('/api/state?project=else/repo').json(), [])
        self.assertEqual(self.client.get('/api/refresh').status_code, 200)
        self.assertEqual(self.client.get('/api/history?feature=unrelated').json(), [])
        self.assertEqual(self.client.get('/api/agents?project=else/repo').json(), [])
        self.assertEqual(self.client.get('/api/freshness').status_code, 200)
        self.assertEqual(self.client.get('/api/capacity?project=example/repo').json()['samples'], [])
        self.assertTrue(self.client.get('/api/capacity').json()['freshness']['stale'])
        self.assertEqual([x['project'] for x in api.state(feature='dash')], ['example/repo'])
        self.assertEqual([x['run_id'] for x in api.agents(project='example/repo',issue=8)], ['run-a'])
        self.assertEqual([x['run_id'] for x in api.agents(project='example/repo',feature='shared')], ['run-a'])
        self.assertEqual([x['run_id'] for x in api.agents(project='other/repo',feature='shared')], ['run-b'])
        self.assertEqual(self.client.get('/api/agents?feature=shared').status_code, 422)

    def test_agents_include_standalone_and_assigned_interactive_sessions_only_globally(self):
        from history.collector import connect
        db = connect(api.DB)
        with db:
            db.execute("INSERT INTO sessions(session,channel,created_at,last_activity) VALUES('interactive-free','ide','2026-03-01T00:00:00Z','2026-03-01T00:01:00Z')")
            db.execute("INSERT INTO events(id,kind,at,origin,session,model,effort) VALUES('interactive-free-event','task_started','2026-03-01T00:01:00Z','session','interactive-free','fixture-model','high')")
            db.execute("INSERT INTO sessions(session,channel,created_at,last_activity) VALUES('interactive-linked','cli','2026-03-01T00:00:00Z','2026-03-01T00:01:00Z')")
            db.execute("INSERT INTO run_sessions(run_id,session) VALUES('run-a','interactive-linked')")
            db.execute("INSERT INTO events(id,kind,at,origin,event_id,session,role,model,effort,revision,attempt,pr,branch) VALUES('interactive-linked-event','task_started','2026-03-01T00:01:00Z','session','turn-live','interactive-linked','reviewer','fixture-model','medium',4,2,88,'codex/review-work')")
            db.execute("INSERT INTO sessions(session,channel,created_at,last_activity) VALUES('interactive-linked-two','cli','2026-03-01T00:00:00Z','2026-03-01T00:02:00Z')")
            db.execute("INSERT INTO run_sessions(run_id,session) VALUES('run-a','interactive-linked-two')")
            db.execute("INSERT INTO events(id,kind,at,origin,session,role,model,effort) VALUES('interactive-linked-two-event','turn_context','2026-03-01T00:02:00Z','session','interactive-linked-two','implementer','second-model','high')")
        db.close()
        all_agents = {x['run_id']: x for x in api.agents()}
        self.assertIn('session:interactive-free', all_agents)
        self.assertEqual(all_agents['session:interactive-free']['sessions'][0]['channel'], 'ide')
        self.assertEqual(all_agents['session:interactive-free']['sessions'][0]['model'], 'fixture-model')
        self.assertEqual({x['session'] for x in all_agents['run-a']['sessions']}, {'interactive-linked', 'interactive-linked-two'})
        self.assertIn('reviewer', all_agents['run-a']['roles'])
        self.assertIn('implementer', all_agents['run-a']['roles'])
        self.assertIn('second-model', all_agents['run-a']['models'])
        self.assertEqual(all_agents['run-a']['role'], 'implementer')
        self.assertEqual(all_agents['run-a']['revision'], 4)
        self.assertEqual(all_agents['run-a']['attempt'], 2)
        self.assertEqual(all_agents['run-a']['pr'], 88)
        self.assertEqual(all_agents['run-a']['branch'], 'codex/review-work')
        self.assertEqual(all_agents['run-a']['current_turn_id'], 'turn-live')
        self.assertEqual(all_agents['run-a']['task_description'], None)
        self.assertEqual(all_agents['run-b']['role'], None)
        self.assertEqual(all_agents['run-b']['branch'], None)
        self.assertNotIn('session:interactive-free', [x['run_id'] for x in api.agents(project='example/repo')])
        self.assertNotIn('run-b', [x['run_id'] for x in api.agents(project='example/repo')])
        self.assertEqual([x['run_id'] for x in api.agents(project='example/repo', issue=8)], ['run-a'])

    def test_overview_returns_structured_queue_blocker_ci_deploy_hold_and_github(self):
        from history.collector import connect
        db = connect(api.DB)
        with db:
            for event_id, kind, at, state in (("q-1", "queue", "2026-03-01T00:00:00Z", "queued"),
                                               ("block-1", "blocked", "2026-03-01T00:01:00Z", "blocked"),
                                               ("ci-1", "ci", "2026-03-01T00:02:00Z", "failure"),
                                               ("deploy-1", "deployment", "2026-03-01T00:03:00Z", "failed"),
                                               ("hold-1", "hold_start", "2026-03-01T00:04:00Z", "active")):
                db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state) VALUES(?,?,?,'log','example/repo',8,?)", (event_id, kind, at, state))
            db.execute("INSERT INTO events(id,kind,at,origin,project,state) VALUES('queue-snapshot','queue_snapshot','2026-03-01T00:00:00Z','coordinator','example/repo','observed')")
            db.execute("UPDATE events SET pr=88 WHERE id='ci-1'")
            db.execute("INSERT INTO holds VALUES('hold-1','dispatch','',0,1,'capacity','coordinator')")
            db.execute("INSERT INTO github(project,kind,number,state,updated_at,conclusion,branch) VALUES('example/repo','prs',88,'open','2026-03-01T00:05:00Z',NULL,'codex/review-work')")
            db.execute("INSERT INTO github(project,kind,number,state,updated_at,conclusion) VALUES('example/repo','ci',9,'completed','2026-03-01T00:06:00Z','failure')")
        db.close()
        result = api.overview(project='example/repo', issue=8)
        self.assertEqual([x['state'] for x in result['queue']], ['queued'])
        self.assertEqual(result['queue_observed_at'], '2026-03-01T00:00:00Z')
        self.assertEqual(result['signals']['blockers']['state'], 'blocked')
        self.assertEqual(result['signals']['ci']['state'], 'failure')
        self.assertEqual(result['signals']['deployment']['state'], 'failed')
        self.assertEqual(result['holds'][0]['cause'], 'capacity')
        self.assertTrue(any(x['kind'] == 'prs' and x['branch'] == 'codex/review-work' for x in result['github']))

    def test_agent_scopes_drop_ambiguous_and_foreign_shared_session_evidence(self):
        from history.collector import connect
        db = connect(api.DB)
        with db:
            db.execute("INSERT INTO agent_runs(run_id,parent_run_id) VALUES('run-shared','ancestor')")
            db.execute("INSERT INTO agent_runs(run_id) VALUES('ancestor')")
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state,run_id) VALUES('shared-a-work','snapshot','2026-01-03T00:00:00Z','snapshot','example/repo',10,'open','run-shared')")
            db.execute("INSERT INTO work VALUES('shared-a-work','example/repo','issue','10')")
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state,run_id) VALUES('shared-b-work','snapshot','2026-01-04T00:00:00Z','snapshot','other/repo',20,'open','run-shared')")
            db.execute("INSERT INTO work VALUES('shared-b-work','other/repo','issue','20')")
            db.execute("INSERT INTO sessions(session,channel) VALUES('shared-session','cli')")
            db.execute("INSERT INTO run_sessions VALUES('run-shared','shared-session')")
            db.execute("INSERT INTO run_sessions VALUES('ancestor','shared-session')")
            db.execute("INSERT INTO events(id,kind,at,origin,session,role,revision) VALUES('shared-anon','task_started','2026-01-05T00:00:00Z','session','shared-session','ambiguous-role',99)")
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,session,role,revision) VALUES('shared-foreign','task_started','2026-01-06T00:00:00Z','session','other/repo',20,'shared-session','foreign-role',20)")
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,session,role,revision) VALUES('shared-local','task_started','2026-01-07T00:00:00Z','session','example/repo',10,'shared-session','local-role',10)")
        db.close()
        rows = {x['run_id']: x for x in api.agents(project='example/repo', issue=10)}
        self.assertIn('run-shared', rows)
        self.assertEqual(rows['run-shared']['roles'], ['local-role'])
        self.assertEqual(rows['run-shared']['revision'], 10)
        self.assertEqual(rows['run-shared']['sessions'][0]['role'], 'local-role')
        self.assertTrue(rows['ancestor']['context_only'])
        self.assertEqual(rows['ancestor']['sessions'], [])
        self.assertIsNone(rows['ancestor']['role'])

    def test_issue_github_metadata_requires_authoritative_links(self):
        from history.collector import connect
        db = connect(api.DB)
        with db:
            for row in (("example/repo", "issues", 8, "open", 5, None, None),
                        ("other/repo", "issues", 8, "open", 5, None, None),
                        ("example/repo", "milestones", 5, "open", None, None, None),
                        ("other/repo", "milestones", 5, "open", None, None, None),
                        ("example/repo", "prs", 88, "open", None, "a"*40, "codex/a"),
                        ("example/repo", "prs", 89, "open", None, "b"*40, "codex/unrelated"),
                        ("other/repo", "prs", 88, "open", None, "c"*40, "codex/other"),
                        ("example/repo", "ci", 1, "completed", None, "a"*40, None),
                        ("example/repo", "ci", 2, "completed", None, "b"*40, None),
                        ("other/repo", "ci", 1, "completed", None, "a"*40, None)):
                repo, kind, number, state, milestone, sha, branch = row
                db.execute("INSERT INTO github(project,kind,number,state,updated_at,milestone,sha,branch) VALUES(?,?,?,?,'2026-01-08T00:00:00Z',?,?,?)", (repo,kind,number,state,milestone,sha,branch))
        db.close()
        linked = api.overview(project='example/repo', issue=8)['github']
        self.assertEqual({(x['kind'],x['number']) for x in linked}, {('issues',8),('milestones',5),('prs',88),('ci',1)})
        self.assertEqual({(x['kind'],x['number']) for x in api.overview(project='other/repo',issue=8)['github']}, {('issues',8),('milestones',5)})
        feature = api.overview(project='example/repo',feature='shared')['github']
        self.assertTrue(any(x['kind']=='issues' and x['number']==8 for x in feature))
        self.assertEqual(self.client.get('/api/overview?feature=shared').status_code, 422)

    def test_coordinator_snapshot_api_exposes_current_order_and_delivery_states(self):
        from history.events import orchestration
        from history.collector import connect
        db = connect(api.DB)
        db.execute("INSERT INTO sources(source,kind,checked) VALUES('coordinator-api','snapshot','2026-03-01T00:00:00Z')")
        orchestration(db, 'coordinator-api', 'snapshot', {
            'project':'example/repo', 'queue':[{'issue':8,'state':'queued'},{'issue':9,'state':'queued'}],
            'issue_records':[{'project':'example/repo','issue':8,
                'blocker':{'state':'blocked','cause':'ci'}, 'decision':{'state':'pending'},
                'worker_status':{'state':'running','role':'implementer'},
                'review':{'state':'changes_requested'}, 'ci':{'state':'failure'},
                'deployment':{'state':'rolled_back'}}]}, fallback='2026-03-01T00:00:00Z')
        db.commit(); db.close()
        view = api.overview(project='example/repo', issue=8)
        self.assertEqual(view['queue'][0]['issue'], 8)
        self.assertEqual(view['signals']['blockers']['state'], 'blocked')
        self.assertEqual(view['signals']['worker']['state'], 'running')
        self.assertEqual(view['signals']['review']['state'], 'changes_requested')
        self.assertEqual(view['signals']['ci']['state'], 'failure')
        self.assertEqual(view['signals']['deployment']['state'], 'rolled_back')

    def test_legacy_projection_does_not_invent_or_erase_branch(self):
        import sqlite3
        target = api.DB
        db = sqlite3.connect(target)
        db.execute("INSERT INTO events(id,kind,origin,branch) VALUES('migration-known','snapshot','snapshot','codex/known')")
        db.commit(); db.close()
        legacy_target = Path(self.tmp.name) / 'old-destination.sqlite'
        from history.collector import connect
        migrated = connect(legacy_target); migrated.close()
        old = sqlite3.connect(legacy_target)
        old.execute("ALTER TABLE events DROP COLUMN queue_position")
        old.execute("ALTER TABLE events DROP COLUMN branch")
        old.execute("ALTER TABLE github DROP COLUMN branch")
        old.commit(); old.close()
        upgraded = connect(legacy_target)
        self.assertIn('branch', [x[1] for x in upgraded.execute('PRAGMA table_info(events)')])
        upgraded.close()
        source = Path(self.tmp.name) / 'legacy.sqlite'
        legacy = connect(source)
        legacy.execute("ALTER TABLE events DROP COLUMN queue_position")
        legacy.execute("ALTER TABLE events DROP COLUMN branch")
        legacy.execute("ALTER TABLE github DROP COLUMN branch")
        legacy.execute("INSERT INTO events(id,kind,origin) VALUES('migration-known','snapshot','snapshot')")
        legacy.execute("INSERT INTO events(id,kind,origin) VALUES('migration-new','snapshot','snapshot')")
        legacy.execute("INSERT INTO github(project,kind,number,state,updated_at) VALUES('example/repo','prs',77,'closed','2026-03-01T00:00:00Z')")
        legacy.commit(); legacy.close()
        db = sqlite3.connect(target)
        db.execute("INSERT INTO github(project,kind,number,state,updated_at,branch) VALUES('example/repo','prs',77,'open','2026-02-01T00:00:00Z','codex/known-pr')")
        db.commit(); db.close()
        api.merge_projection(sqlite3.connect(target), source)
        api.merge_projection(sqlite3.connect(target), source)
        self.assertEqual(api.query("SELECT branch FROM events WHERE id='migration-known'")[0]['branch'], 'codex/known')
        self.assertIsNone(api.query("SELECT branch FROM events WHERE id='migration-new'")[0]['branch'])
        self.assertEqual(api.query("SELECT branch,state FROM github WHERE number=77")[0], {'branch':'codex/known-pr','state':'closed'})
        modern = Path(self.tmp.name) / 'modern.sqlite'
        current = connect(modern)
        current.execute("INSERT INTO events(id,kind,origin,branch) VALUES('migration-valid','snapshot','snapshot','codex/current')")
        current.commit(); current.close()
        api.merge_projection(sqlite3.connect(target), modern)
        self.assertEqual(api.query("SELECT branch FROM events WHERE id='migration-valid'")[0]['branch'], 'codex/current')
        self.assertEqual(api.health().status_code, 503)

    def test_github_error_keeps_health_degraded_after_local_success(self):
        api.refresh.update(local_success=api.now(),github_success=api.now(),local_error=None,github_error='GitHub collection failed: HTTPError')
        response=self.client.get('/health')
        self.assertEqual(response.status_code,503)
        self.assertEqual(response.json()['status'],'degraded')

    def test_projection_updates_same_event_and_github_row_across_reopen(self):
        from history.collector import connect
        projection = Path(self.tmp.name) / 'projection.sqlite'
        api.SOURCE_DB = str(projection)
        db = connect(projection)
        with db:
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state) VALUES('mutable','snapshot','2026-02-01T00:00:00Z','snapshot','example/repo',11,'open')")
            db.execute("INSERT INTO github(project,kind,number,state,updated_at) VALUES('example/repo','issues',11,'open','2026-02-01T00:00:00Z')")
        db.close()
        api.collect(False)
        db = connect(projection)
        with db:
            db.execute("UPDATE events SET state='closed' WHERE id='mutable'")
            db.execute("UPDATE github SET state='closed',updated_at='2026-02-02T00:00:00Z' WHERE number=11")
        db.close()
        api.collect(False)
        self.assertEqual(api.query("SELECT state FROM events WHERE id='mutable'")[0]['state'], 'closed')
        self.assertEqual(api.query("SELECT state FROM github WHERE number=11")[0]['state'], 'closed')
        from history.collector import connect
        fresh = connect(api.DB); fresh.close()
        self.assertEqual(api.query("SELECT state FROM github WHERE number=11")[0]['state'], 'closed')

if __name__ == '__main__': unittest.main()
