import os
import tempfile
import unittest
from pathlib import Path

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
            db.execute("INSERT INTO events(id,kind,at,origin,project,issue,state,run_id) VALUES('agent-a','snapshot','2026-01-03T00:00:00Z','snapshot','example/repo',8,'open','run-a')")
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
            db.execute("UPDATE events SET pr=88 WHERE id='ci-1'")
            db.execute("INSERT INTO holds VALUES('hold-1','dispatch','',0,1,'capacity','coordinator')")
            db.execute("INSERT INTO github(project,kind,number,state,updated_at,conclusion,branch) VALUES('example/repo','prs',88,'open','2026-03-01T00:05:00Z',NULL,'codex/review-work')")
            db.execute("INSERT INTO github(project,kind,number,state,updated_at,conclusion) VALUES('example/repo','ci',9,'completed','2026-03-01T00:06:00Z','failure')")
        db.close()
        result = api.overview(project='example/repo', issue=8)
        self.assertEqual([x['state'] for x in result['queue']], ['queued'])
        self.assertEqual(result['signals']['blockers']['state'], 'blocked')
        self.assertEqual(result['signals']['ci']['state'], 'failure')
        self.assertEqual(result['signals']['deployment']['state'], 'failed')
        self.assertEqual(result['holds'][0]['cause'], 'capacity')
        self.assertTrue(any(x['kind'] == 'prs' and x['branch'] == 'codex/review-work' for x in result['github']))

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
