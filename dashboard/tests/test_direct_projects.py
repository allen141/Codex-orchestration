import unittest
from datetime import datetime, timedelta, timezone

from direct_projects import REPO, capacity_snapshot, project_snapshot


NOW = datetime(2026, 12, 22, 8, 20, tzinfo=timezone.utc)
HEAD = "a" * 40


def sample(at, used=40, remaining=60):
    return {"source": "native app-server account/rateLimits/read", "checked_at": at.isoformat(),
            "primary": {"window_minutes": 10080, "used_percent": used, "remaining_percent": remaining,
                        "resets_at": (NOW + timedelta(days=3)).timestamp()},
            "secondary": {"available": False}, "reserve_percent": 30, "paid_fallback": False}


class ProjectViewsTest(unittest.TestCase):
    def test_verified_dependency_assignment_and_hold(self):
        claim = {"issue": 36, "repository": REPO, "revision": 1, "delivery_verified": True,
                 "verification_at": NOW.isoformat(), "merge_commit": HEAD, "pr": 48}
        active = {"repository": REPO, "issue": 37, "revision": 1, "thread_id": "private-thread", "turn_id": "private-turn"}
        assignment = dict(active, started_at=NOW.isoformat(), state="in_progress")
        roadmap = {"repository": REPO, "revision": 1, "updated_at": NOW.isoformat(), "ready_verified": [36, 37, 38],
                   "verified_increments": {"36": {"issue": 36, "revision": 1, "verified_at": NOW.isoformat(), "sha": HEAD, "pr": 48}},
                   "active_workers": {"37": active}, "promotion_hold": "/private/path",
                   "blockers": {"5": "unapproved", "38": "/private/detail"}}
        coordinator = {"dashboard_release": roadmap}
        result = project_snapshot(coordinator, {36: claim, 37: assignment}, NOW, False)
        rows = {row["issue"]: row for row in result["issues"]}
        self.assertEqual(rows[36]["status"], "Verified increment")
        self.assertEqual(rows[37]["status"], "Assigned")
        self.assertEqual(rows[38]["status"], "Blocked")
        self.assertEqual([hold["issue"] for hold in result["holds"]], [38])
        self.assertNotIn("private", repr(result))
        self.assertTrue(result["promotion_hold"])
        # Wrong head cannot establish a verified increment or satisfy its dependency.
        claim["merge_commit"] = "b" * 40
        assignment["state"] = "unknown"
        result = project_snapshot(coordinator, {36: claim, 37: assignment}, NOW, False)
        rows = {row["issue"]: row for row in result["issues"]}
        self.assertEqual(rows[36]["status"], "Unknown")
        self.assertEqual(rows[37]["dependencies_pending"], [36])

    def test_historical_isolation_and_unseen_hold(self):
        t = NOW - timedelta(seconds=1)
        coordinator = {"dashboard_release": {"repository": REPO, "revision": 1, "updated_at": t.isoformat()},
                       "issue_records": {f"{REPO}#6": {"integration_hold": {"at": NOW.isoformat()}}},
                       "queue": {"dashboard": {"unclaimed": []}}, "last_queue_poll_at": t.isoformat()}
        old = project_snapshot(coordinator, {}, t, True)
        result = project_snapshot(coordinator, {}, NOW, True)
        self.assertEqual({row["issue"] for row in result["issues"]}, {4, 5, 6, 20})
        self.assertIsNone(result["promotion_hold"])
        self.assertEqual(old["holds"], [])
        self.assertEqual(result["holds"][0]["issue"], 6)
        self.assertEqual(result["queue"]["unclaimed"], 0)

    def test_capacity_observation_boundary_and_staleness(self):
        past = NOW - timedelta(minutes=15)
        coordinator = {"usage": sample(past), "issue_records": {f"{REPO}#5": {"usage": sample(NOW, 20, 80)}}}
        prior = capacity_snapshot(coordinator, {}, NOW - timedelta(microseconds=1), True)
        self.assertEqual(prior["windows"][0]["headroom_percent"], 30)
        self.assertEqual(prior["windows"][0]["freshness"], "Stale")
        actual = capacity_snapshot(coordinator, {}, NOW, True)
        self.assertEqual(actual["windows"][0]["headroom_percent"], 50)
        self.assertEqual(actual["windows"][0]["freshness"], "Observed")
        self.assertEqual(actual["windows"][1]["freshness"], "Unavailable")
        self.assertIsNone(actual["windows"][1]["headroom_percent"])

    def test_unknown_conflicting_and_missing_values(self):
        for coordinator in ({}, {"usage": sample(NOW, True, None)}, {"usage": sample(NOW, 10, 70)},
                            {"usage": sample(NOW), "issue_records": {f"{REPO}#5": {"usage": sample(NOW, 5, 95)}}}):
            window = capacity_snapshot(coordinator, {}, NOW, False)["windows"][0]
            self.assertIsNone(window["used_percent"])
            self.assertIsNone(window["headroom_percent"])
        value = sample(NOW, 0, 100)
        value["secondary"] = {"window_minutes": 300, "used_percent": 70, "remaining_percent": 30}
        actual = capacity_snapshot({"usage": value}, {}, NOW, False)
        self.assertEqual(actual["windows"][0]["used_percent"], 0)
        self.assertEqual(actual["windows"][1]["headroom_percent"], 0)
        self.assertTrue(actual["windows"][1]["reserve_met"])


if __name__ == "__main__":
    unittest.main()
