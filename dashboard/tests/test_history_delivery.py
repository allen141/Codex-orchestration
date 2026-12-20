import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
import api
from history.collector import connect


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


if __name__ == "__main__":
    unittest.main()
