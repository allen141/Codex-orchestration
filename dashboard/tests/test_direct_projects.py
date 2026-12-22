import copy
import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone

from direct_projects import REPO, capacity_snapshot, project_snapshot


NOW = datetime(2026, 12, 22, 8, 20, tzinfo=timezone.utc)
HEAD = "a" * 40


def sample(at, used=40, remaining=60):
    return {"source": "native app-server account/rateLimits/read", "checked_at": at.isoformat(),
            "primary": {"window_minutes": 10080, "used_percent": used, "remaining_percent": remaining,
                        "resets_at": (NOW + timedelta(days=3)).timestamp()},
            "secondary": {"available": False}, "reserve_percent": 30, "paid_fallback": False}


def bound_sample(value, issue=5, role="implementation", revision=3):
    return {"repository": REPO, "issue": issue, "revision": revision, "role": role,
            "thread_id": "worker", "turn_id": "turn", "started_at": NOW.isoformat(),
            "usage_before": value}


def coordinator_receipt(value, issue=5):
    return {"revision": 3, "worker": bound_sample(value, issue)}


def release_fixture():
    baseline_at = NOW - timedelta(hours=2)
    authorized_at = NOW - timedelta(hours=1)
    release_at = NOW
    def claim(issue, revision, pr, head):
        return {"repository": REPO, "issue": issue, "revision": revision, "pr": pr,
                "merge_commit": head, "delivery_verified": True, "verified_at": baseline_at.isoformat()}
    claims = {33: claim(33, 2, 43, "b" * 40), 36: claim(36, 1, 48, HEAD)}
    receipts = {str(i): {"issue": i, "revision": c["revision"], "pr": c["pr"],
                         "sha": c["merge_commit"], "verified_at": c["verified_at"]} for i, c in claims.items()}
    authorization = {"issue": 38, "scope": "release_verified_36_baseline_without_37",
                     "target_sha": HEAD, "excluded_issue": 37, "dependency_37": False,
                     "authorized_at": authorized_at.isoformat()}
    boundary = dict(authorization, actual_deployed_sha=HEAD, production_verified=True, retirement_verified=True)
    claims[38] = dict(claim(38, 1, None, HEAD), state="verified", verified_at=release_at.isoformat(),
                      production_deployed=True, production_verified=True, retirement_verified=True,
                      release_authorization=authorization)
    receipts["38"] = {"issue": 38, "revision": 1, "sha": HEAD, "verified_at": release_at.isoformat(),
                      "production_verified": True, "retirement_verified": True}
    roadmap = {"repository": REPO, "revision": 1, "updated_at": baseline_at.isoformat(),
               "ready_verified": [33, 36, 37, 38], "verified_increments": receipts,
               "release_boundary": boundary, "promotion_hold": "private"}
    return {"dashboard_release": roadmap}, claims, authorized_at


class ProjectViewsTest(unittest.TestCase):
    def test_release_only_verified_at_cutoff_and_dependency_boundary(self):
        coordinator, claims, authorized = release_fixture()
        def row(cutoff):
            snapshot = project_snapshot(coordinator, claims, cutoff, False)
            self.assertTrue(snapshot["promotion_hold"])
            self.assertNotEqual(next(r for r in snapshot["issues"] if r["issue"] == 37)["status"], "Verified increment")
            return next(r for r in snapshot["issues"] if r["issue"] == 38)
        before = row(authorized - timedelta(microseconds=1))
        self.assertEqual(before["dependencies_pending"], [37])
        self.assertNotIn("release_boundary", before)
        for cutoff in (authorized, NOW - timedelta(microseconds=1)):
            partial = row(cutoff)
            self.assertNotEqual(partial["status"], "Verified release of #36")
            self.assertEqual(partial["dependencies_pending"], [])
            self.assertEqual(partial["release_boundary"]["authorized_at"], authorized.isoformat())
        actual = row(NOW)
        self.assertEqual(actual["status"], "Verified release of #36")
        self.assertEqual(actual["observed_at"], NOW.isoformat())
        self.assertEqual(actual["dependencies_pending"], [])
        self.assertIsNone(actual["pr"])
        self.assertEqual(actual["release_boundary"]["baseline_issue"], 36)
        self.assertNotIn(HEAD, repr(actual))
        historical = project_snapshot(coordinator, claims, NOW, True)
        self.assertNotIn(38, {r["issue"] for r in historical["issues"]})

    def test_release_authority_requires_verified_baseline_and_matching_scope(self):
        coordinator, claims, _ = release_fixture()
        for field, value in (("issue", 37), ("repository", "other/repository"), ("scope", "unapproved"), ("target_sha", "c" * 40),
                             ("excluded_issue", 33), ("dependency_37", 0), ("authorized_at", None)):
            with self.subTest(field=field):
                changed = copy.deepcopy(coordinator)
                changed["dashboard_release"]["release_boundary"][field] = value
                row = next(r for r in project_snapshot(changed, claims, NOW, False)["issues"] if r["issue"] == 38)
                self.assertEqual(row["dependencies_pending"], [37])
                self.assertNotEqual(row["status"], "Verified release of #36")
        reduced = {i: c for i, c in claims.items() if i != 36}
        row = next(r for r in project_snapshot(coordinator, reduced, NOW, False)["issues"] if r["issue"] == 38)
        self.assertEqual(row["dependencies_pending"], [37])
        self.assertNotIn("release_boundary", row)
        conflicting = copy.deepcopy(claims)
        conflicting[38]["release_authorization"]["target_sha"] = "d" * 40
        row = next(r for r in project_snapshot(coordinator, conflicting, NOW, False)["issues"] if r["issue"] == 38)
        self.assertEqual(row["dependencies_pending"], [37])

    def test_release_receipt_partial_conflicting_or_unverified_stays_unknown(self):
        coordinator, claims, _ = release_fixture()
        def row(c, a):
            return next(r for r in project_snapshot(c, a, NOW, False)["issues"] if r["issue"] == 38)
        for location, key, value in [
            ("boundary", "actual_deployed_sha", "c" * 40), ("boundary", "retirement_verified", False),
            ("receipt", "sha", "c" * 40), ("receipt", "repository", "other/repository"), ("receipt", "revision", True), ("receipt", "pr", 55),
            ("receipt", "production_verified", False), ("receipt", "verified_at", (NOW + timedelta(seconds=1)).isoformat()),
            ("receipt", "verified_at", (NOW - timedelta(hours=3)).isoformat()),
            ("claim", "merge_commit", "c" * 40), ("claim", "verified_at", (NOW - timedelta(seconds=1)).isoformat()),
            ("claim", "pr", 55), ("claim", "production_verified", False), ("claim", "retirement_verified", False),
            ("claim", "production_deployed", False), ("claim", "delivery_verified", False),
        ]:
            with self.subTest(location=location, key=key):
                c, a = copy.deepcopy(coordinator), copy.deepcopy(claims)
                record = {"boundary": c["dashboard_release"]["release_boundary"],
                          "receipt": c["dashboard_release"]["verified_increments"]["38"], "claim": a[38]}[location]
                record[key] = value
                self.assertNotEqual(row(c, a)["status"], "Verified release of #36")
                self.assertEqual(row(c, a)["dependencies_pending"], [])
        c = copy.deepcopy(coordinator)
        del c["dashboard_release"]["verified_increments"]["38"]
        self.assertNotEqual(row(c, claims)["status"], "Verified release of #36")
        self.assertNotEqual(row(coordinator, {i: a for i, a in claims.items() if i != 38})["status"], "Verified release of #36")
        wrong = copy.deepcopy(claims)
        wrong[38]["repository"] = "other/repository"
        self.assertEqual(row(coordinator, wrong)["dependencies_pending"], [37])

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
        coordinator = {"usage": sample(past), "issue_records": {f"{REPO}#5": coordinator_receipt(sample(NOW, 20, 80))}}
        prior = capacity_snapshot(coordinator, {}, NOW - timedelta(microseconds=1), True)
        self.assertEqual(prior["windows"][0]["headroom_percent"], 30)
        self.assertEqual(prior["windows"][0]["freshness"], "Stale")
        actual = capacity_snapshot(coordinator, {}, NOW, True)
        self.assertEqual(actual["windows"][0]["headroom_percent"], 50)
        self.assertEqual(actual["windows"][0]["freshness"], "Observed")
        self.assertEqual(actual["windows"][1]["freshness"], "Unavailable")
        self.assertIsNone(actual["windows"][1]["headroom_percent"])

    def test_native_receipts_are_bound_and_temporally_ordered(self):
        past = NOW - timedelta(minutes=1)
        real = sample(past, 70, 30)
        forged = sample(NOW, 1, 99)
        coordinator = {"usage": real}
        claim = {"repository": REPO, "issue": 37, "revision": 1,
                 "candidate": {"user_supplied_evidence": forged}, "usage_before": forged}
        actual = capacity_snapshot(coordinator, {37: claim}, NOW, False)
        self.assertEqual(actual["windows"][0]["used_percent"], 70)
        self.assertEqual(actual["observed_at"], past.isoformat())
        wrong = bound_sample(forged, 6)
        coordinator["issue_records"] = {f"{REPO}#5": {"revision": 3, "worker": wrong}}
        self.assertEqual(capacity_snapshot(coordinator, {}, NOW, False)["observed_at"], past.isoformat())
        # A malformed later receipt cannot replace the earlier valid window.
        coordinator["issue_records"][f"{REPO}#5"] = coordinator_receipt(sample(NOW, 20, 10))
        self.assertEqual(capacity_snapshot(coordinator, {}, NOW, False)["observed_at"], past.isoformat())
        coordinator["issue_records"][f"{REPO}#5"] = coordinator_receipt(forged)
        self.assertEqual(capacity_snapshot(coordinator, {}, NOW, False)["windows"][0]["used_percent"], 1)
        # A before sample dated after its bound start is not eligible.
        coordinator["issue_records"][f"{REPO}#5"]["worker"]["started_at"] = past.isoformat()
        self.assertEqual(capacity_snapshot(coordinator, {}, NOW, False)["observed_at"], past.isoformat())
        worker = coordinator["issue_records"][f"{REPO}#5"]["worker"]
        worker["usage_after"] = worker.pop("usage_before")
        worker["ended_at"] = (NOW + timedelta(seconds=1)).isoformat()
        self.assertEqual(capacity_snapshot(coordinator, {}, NOW, False)["observed_at"], past.isoformat())
        worker["ended_at"] = NOW.isoformat()
        self.assertEqual(capacity_snapshot(coordinator, {}, NOW, False)["observed_at"], NOW.isoformat())

    def test_ledger_requires_bounded_project_event_and_native_observation_time(self):
        previous = NOW - timedelta(minutes=1)
        entries = [
            {"repository": REPO, "issue": 5, "time": (NOW + timedelta(seconds=1)).isoformat(), "capacity": sample(previous)},
            {"repository": "unrelated", "issue": 5, "time": NOW.isoformat(), "capacity": sample(NOW, 1, 99)},
            {"repository": REPO, "issue": 38, "time": NOW.isoformat(), "capacity": sample(NOW, 1, 99)},
            {"repository": REPO, "issue": 5, "time": previous.isoformat(), "capacity": sample(NOW, 1, 99)},
        ]
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "ledger.jsonl"
            ledger.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
            data = capacity_snapshot({}, {}, NOW, True, [ledger])
            self.assertEqual(data["observed_at"], previous.isoformat())
            self.assertEqual(data["windows"][0]["used_percent"], 40)
            self.assertIsNone(capacity_snapshot({}, {}, NOW, False, [ledger])["observed_at"])

    def test_duration_only_receipt_does_not_replace_usable_observation(self):
        past = NOW - timedelta(minutes=15)
        old = sample(past, 70, 30)
        invalid = [
            {"primary": {"window_minutes": 10080}},
            {"primary": {"window_minutes": 10080, "used_percent": None,
                         "remaining_percent": None, "resets_at": None}, "secondary": {"available": False}},
            {"primary": {"window_minutes": 10080, "available": True}, "secondary": {"available": False}},
            {"primary": {"window_minutes": 10080, "used_percent": 0}, "secondary": {"window_minutes": 300}},
        ]
        for fields in invalid:
            with self.subTest(fields=fields):
                receipt = {key: value for key, value in sample(NOW).items() if key not in ("primary", "secondary")}
                receipt.update(fields)
                coordinator = {"usage": old, "issue_records": {f"{REPO}#5": coordinator_receipt(receipt)}}
                for historical in (False, True):
                    result = capacity_snapshot(coordinator, {}, NOW, historical)
                    self.assertEqual(result["observed_at"], past.isoformat())
                    self.assertEqual(result["age_seconds"], 900)
                    self.assertEqual(result["windows"][0]["used_percent"], 70)
                    self.assertEqual(result["windows"][0]["headroom_percent"], 0)
                    self.assertEqual(result["windows"][0]["freshness"], "Stale")
                # Invalid at the same timestamp must not poison a valid receipt.
                receipt["checked_at"] = past.isoformat()
                self.assertEqual(capacity_snapshot(coordinator, {}, NOW, False)["windows"][0]["used_percent"], 70)
                missing = capacity_snapshot({"usage": receipt}, {}, NOW, False)
                self.assertIsNone(missing["observed_at"])
                self.assertIsNone(missing["age_seconds"])
                self.assertIsNone(missing["source"])
                self.assertTrue(all(window["freshness"] == "Unavailable" for window in missing["windows"]))

    def test_valid_partial_and_explicitly_unavailable_receipts_remain_observations(self):
        past = NOW - timedelta(minutes=1)
        old = sample(past)
        registry = {"dashboard_release": {"repository": REPO, "revision": 1},
                    "defaults": {"reserve_percent": 10, "paid_fallback": False}}
        partials = [
            ({"window_minutes": 10080, "used_percent": 0}, (0, None, None, "Observed")),
            ({"window_minutes": 10080, "remaining_percent": 0}, (None, 0, 0, "Observed")),
            ({"window_minutes": 10080, "resets_at": (NOW + timedelta(hours=1)).timestamp()},
             (None, None, None, "Observed")),
            ({"window_minutes": 10080, "resets_at": past.timestamp()},
             (None, None, None, "Reset elapsed")),
            ({"window_minutes": 10080, "available": False}, (None, None, None, "Unavailable")),
        ]
        for primary, expected in partials:
            with self.subTest(primary=primary):
                receipt = dict(sample(NOW), primary=primary)
                coordinator = {"usage": old, "issue_records": {f"{REPO}#5": coordinator_receipt(receipt)}}
                before = capacity_snapshot(coordinator, {}, NOW - timedelta(microseconds=1), True, registry=registry)
                self.assertEqual(before["observed_at"], past.isoformat())
                actual = capacity_snapshot(coordinator, {}, NOW, True, registry=registry)
                window = actual["windows"][0]
                self.assertEqual(actual["observed_at"], NOW.isoformat())
                self.assertEqual(actual["age_seconds"], 0)
                self.assertEqual((window["used_percent"], window["remaining_percent"],
                                  window["headroom_percent"], window["freshness"]), expected)
                self.assertEqual(actual["windows"][1]["freshness"], "Unavailable")
                self.assertEqual(actual["dispatch_policy"]["reserve_percent"], 30)
                live = capacity_snapshot(coordinator, {}, NOW, False, registry=registry)
                self.assertEqual(live["dispatch_policy"]["reserve_percent"], 10)
                self.assertEqual(live["windows"], actual["windows"])

    def test_incomplete_replay_ledger_entry_does_not_advance_observation_cutoff(self):
        past = NOW - timedelta(minutes=15)
        incomplete = dict(sample(NOW), primary={"window_minutes": 10080})
        entries = [
            {"repository": REPO, "issue": 5, "time": past.isoformat(), "capacity": sample(past)},
            {"repository": REPO, "issue": 5, "time": NOW.isoformat(), "capacity": incomplete},
            {"repository": REPO, "issue": 5, "time": (NOW + timedelta(seconds=1)).isoformat(),
             "capacity": sample(NOW + timedelta(seconds=1), 0, 100)},
        ]
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "ledger.jsonl"
            ledger.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
            for cutoff in (NOW - timedelta(microseconds=1), NOW):
                actual = capacity_snapshot({}, {}, cutoff, True, [ledger])
                self.assertEqual(actual["observed_at"], past.isoformat())
                self.assertEqual(actual["windows"][0]["freshness"], "Stale")
                self.assertEqual(actual["windows"][0]["headroom_percent"], 30)
            actual = capacity_snapshot({}, {}, NOW + timedelta(seconds=1), True, [ledger])
            self.assertEqual(actual["observed_at"], entries[2]["capacity"]["checked_at"])
            self.assertEqual(actual["windows"][0]["used_percent"], 0)
            self.assertEqual(actual["windows"][0]["headroom_percent"], 70)

    def test_current_policy_distinct_from_replay_and_stale_headroom(self):
        past = NOW - timedelta(hours=2)
        coordinator = {"usage": sample(past, 16, 84)}
        registry = {"dashboard_release": {"repository": REPO, "revision": 1},
                    "defaults": {"reserve_percent": 10, "paid_fallback": False}}
        data = capacity_snapshot(coordinator, {}, NOW, False, registry=registry)
        self.assertEqual(data["dispatch_policy"]["reserve_percent"], 10)
        self.assertEqual(data["reserve_percent"], 30)
        self.assertEqual(data["windows"][0]["headroom_percent"], 54)
        historical = capacity_snapshot(coordinator, {}, NOW, True, registry=registry)
        self.assertEqual(historical["dispatch_policy"]["reserve_percent"], 30)
        self.assertIsNone(capacity_snapshot(coordinator, {}, NOW, False)["dispatch_policy"]["reserve_percent"])
        registry["dashboard_release"]["repository"] = "unrelated"
        self.assertIsNone(capacity_snapshot(coordinator, {}, NOW, False, registry=registry)["dispatch_policy"]["reserve_percent"])

    def test_historical_active_turn_boundaries_and_hold(self):
        start, end = NOW - timedelta(minutes=1), NOW + timedelta(minutes=1)
        worker = bound_sample(sample(start), issue=5)
        worker.update(started_at=start.isoformat(), ended_at=end.isoformat())
        claim = {"repository": REPO, "issue": 5, "revision": 3, "worker_history": [worker]}
        ids = ["worker", "coordinator", "reviewer", "interactive"]
        coordinator = {"issue_records": {f"{REPO}#5": {"release_intervention": {"started_at": NOW.isoformat()}}}}
        lookup = lambda thread, turn: (start, end) if (thread, turn) == ("worker", "turn") else None

        def row(cutoff, native=lookup, scope=ids):
            return next(r for r in project_snapshot(coordinator, {5: claim}, cutoff, True, scope, native)["issues"] if r["issue"] == 5)

        self.assertEqual(row(start - timedelta(microseconds=1))["active_assignments"], [])
        self.assertEqual(row(start)["status"], "Assigned")
        self.assertEqual(row(NOW)["status"], "Held")
        self.assertEqual(row(NOW)["active_assignments"], [{"role": "implementation", "started_at": start.isoformat()}])
        self.assertEqual(row(end)["active_assignments"], [])
        self.assertEqual(row(NOW, None)["assignment_coverage"], "Unknown")
        self.assertEqual(row(NOW, scope=["a", "b", "c", "d"])["active_assignments"], [])
        # A duplicated record that does not yet contain a future end is
        # equivalent at this cutoff; do not leak or conflict on future evidence.
        claim["worker_history"] = [worker, dict(worker, ended_at=None)]
        self.assertEqual(row(NOW)["active_assignments"], [{"role": "implementation", "started_at": start.isoformat()}])
        claim["worker_history"] = [worker]
        # An identity conflict on the identical native turn cannot attribute it.
        claim["review_history"] = [dict(worker, role="independent_review")]
        self.assertEqual(row(NOW)["active_assignments"], [])
        self.assertEqual(row(NOW)["assignment_coverage"], "Unknown")

    def test_assigned_and_candidate_keep_unverified_dependencies(self):
        active = {"repository": REPO, "issue": 38, "revision": 1, "thread_id": "t", "turn_id": "u"}
        claim = dict(active, started_at=NOW.isoformat(), state="in_progress")
        roadmap = {"repository": REPO, "revision": 1, "updated_at": NOW.isoformat(),
                   "active_workers": {"38": active}, "ready_verified": [38]}
        coordinator = {"dashboard_release": roadmap}
        row = next(row for row in project_snapshot(coordinator, {38: claim}, NOW, False)["issues"] if row["issue"] == 38)
        self.assertEqual(row["status"], "Assigned")
        self.assertEqual(row["dependencies_pending"], [33, 37])
        claim.update(candidate_at=NOW.isoformat(), pr=51, sha=HEAD,
                     candidate=dict(active, role="implementation", status="candidate", pr=51, sha=HEAD))
        row = next(row for row in project_snapshot(coordinator, {38: claim}, NOW, False)["issues"] if row["issue"] == 38)
        self.assertEqual(row["status"], "Candidate recorded")
        self.assertEqual(row["dependencies_pending"], [33, 37])

    def test_partial_roadmap_preserves_dated_hold(self):
        coordinator = {"issue_records": {f"{REPO}#5": {"release_intervention": {"started_at": NOW.isoformat()}}}}
        result = project_snapshot(coordinator, {}, NOW, False)
        self.assertFalse(result["available"])
        self.assertTrue(result["holds_available"])
        self.assertIsNone(result["promotion_hold"])
        self.assertEqual(result["holds"][0]["issue"], 5)

    def test_unknown_conflicting_and_missing_values(self):
        for coordinator in ({}, {"usage": sample(NOW, True, None)}, {"usage": sample(NOW, 10, 70)},
                            {"usage": sample(NOW), "issue_records": {f"{REPO}#5": coordinator_receipt(sample(NOW, 5, 95))}}):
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
