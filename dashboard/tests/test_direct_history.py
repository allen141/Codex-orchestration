import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import api
import direct_history as history

HEAD = "a" * 40
MERGE = "b" * 40
RESTORED = "c" * 40
REPO = history.REPO
STAMP = "2026-12-20T20:12:00Z"
LATER = "2026-12-20T22:12:00Z"
CUTOFF = "2026-12-21T00:03:00Z"


def ci(head, run, event="pull_request"):
    names = ["dashboard-tests"] if event == "pull_request" else ["dashboard-tests", "dashboard-image"]
    return {"name": "Dashboard", "event": event, "head_sha": head, "id": run, "run_attempt": 1,
            "identity": True, "repo": REPO, "path": ".github/workflows/dashboard.yml",
            "head_branch": "main" if event == "push" else "candidate", "linked": [8],
            "updated_at": STAMP, "verified_at": STAMP, "status": "completed", "conclusion": "success", "pass": True,
            "jobs": [{"name": name, "id": run * 10 + index, "head_sha": head, "run_id": run, "run_attempt": 1,
                      "status": "completed", "conclusion": "success"} for index, name in enumerate(names)]}


class DirectHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.claim = {"repository": REPO, "issue": 5, "revision": 2, "pr": 8, "sha": HEAD,
                      "branch": "candidate", "updated_at": LATER, "thread_id": "private-worker",
                      "candidate": {"repository": REPO, "issue": 5, "revision": 2, "pr": 8,
                                    "sha": HEAD, "role": "implementation", "status": "candidate",
                                    "thread_id": "private-worker", "turn_id": "private-turn", "observed_at": STAMP,
                                    "private_content": "do not display"},
                      "review_history": [{"role": "independent_review", "thread_id": "private-reviewer",
                                          "turn_id": "private-review-turn", "pr": 8, "revision": 2,
                                          "reviewed_sha": HEAD, "at": STAMP, "verdict": "approved"}],
                      "ci": ci(HEAD, 101)}

    def snapshot(self, at=CUTOFF, start=None, historical=False):
        (self.root / "codex_orchestration-5.json").write_text(json.dumps(self.claim))
        cutoff = history.timestamp(at)
        return history.history(self.root, self.root, history.timestamp(start) if start else cutoff-timedelta(days=7),
                               cutoff, historical, ("private-worker",))

    def merge(self):
        self.claim.update({"merge_commit": MERGE, "merge_intent": {"head": HEAD, "pr": 8, "revision": 2,
                           "verified_at": LATER},
                           "merge_evidence": {"match": True, "main": {"sha": MERGE},
                                              "pr": {"number": 8, "target": "main", "repo": REPO, "head": HEAD,
                                                     "merged": True, "merged_at": LATER, "merge_commit_sha": MERGE}},
                           "post_merge_ci": {**ci(MERGE, 102, "push"), "verified_at": LATER, "updated_at": LATER},
                           "verification": {"role": "verification", "thread_id": "verify", "turn_id": "verify-turn",
                                            "sha": MERGE, "verdict": "pass", "completed_at": LATER},
                           "last_checkpoint": {"role": "verification", "thread_id": "verify", "turn_id": "verify-turn",
                                               "sha": MERGE, "verdict": "pass", "verified_at": LATER,
                                               "status": "verification_result"}, "deployment_status": "held_for_38"})

    def test_merge_requires_independent_evidence_and_cutoff(self):
        self.merge()
        self.assertEqual(self.snapshot()["rows"][0]["status"], "Verified merge")
        self.assertEqual(self.snapshot()["rows"][0]["release"], "Held")
        earlier = self.snapshot("2026-12-20T21:00:00Z")["rows"][0]
        self.assertNotIn("Merge", earlier["stages"])
        self.assertNotIn("Release", earlier["stages"])
        self.claim["review_history"][0]["thread_id"] = "private-worker"
        self.assertEqual(self.snapshot()["rows"][0]["status"], "Merged")

    def test_attempts_and_conflicting_same_turn(self):
        review = self.claim["review_history"][0]
        self.claim["review_history"].append(dict(review))
        self.assertEqual(sum(e["stage"] == "Review" for e in self.snapshot()["rows"][0]["events"]), 1)
        self.claim["review_history"].append({**review, "verdict": "changes_requested"})
        self.assertEqual(self.snapshot()["rows"][0]["stages"]["Review"], "Unknown")
        self.claim["review_history"][-1]["turn_id"] = "new-turn"
        self.claim["review_history"][-1]["at"] = LATER
        self.assertEqual(self.snapshot()["rows"][0]["status"], "Changes requested")

    def test_invalid_rerun_cannot_reuse_previous_success(self):
        self.claim["ci_history"] = [self.claim["ci"]]
        self.claim["ci"] = {**self.claim["ci"], "run_attempt": 2, "updated_at": LATER, "verified_at": LATER}
        self.assertEqual(self.snapshot()["rows"][0]["stages"]["CI"], "Unknown")
        self.assertEqual(self.snapshot("2026-12-20T21:00:00Z")["rows"][0]["stages"]["CI"], "Passed")

    def test_scope_range_and_privacy(self):
        self.merge()
        other = {**self.claim, "issue": 35}
        (self.root / "codex_orchestration-35.json").write_text(json.dumps(other))
        data = self.snapshot(historical=True)
        self.assertTrue(all(row["issue"] == 5 for row in data["rows"]))
        encoded = json.dumps(data)
        for secret in ("private-worker", "private-reviewer", "private-turn", "do not display"):
            self.assertNotIn(secret, encoded)
        self.assertEqual(self.snapshot(start="2026-12-20T23:00:00Z")["rows"], [])
        self.assertEqual(self.snapshot(start=LATER)["rows"][0]["sha"], HEAD)

    def test_rollback_requires_exact_receipts(self):
        self.merge()
        self.claim["rollback_baseline"] = {"issue": 5, "revision": 2, "pr": 8, "protected_main": MERGE,
                                           "production_commit": RESTORED, "status": "independently_verified_rollback",
                                           "release_held": True, "forward_deployment_authorized": False, "at": CUTOFF}
        self.assertEqual(self.snapshot()["rows"][0]["status"], "Rollback recorded · unverified")
        self.assertEqual(self.snapshot(LATER)["rows"][0]["status"], "Verified merge")
        for key, head in (("operator_gates", HEAD), ("independent_gates", MERGE)):
            path = self.root / "controlled-delivery-fixture" / key / "gates.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"head": head, "merge_sha": MERGE, "verdict": "APPROVE",
                                        **dict.fromkeys(("previous_image", "rollback_restored", "health",
                                                         "freshness", "controller_hold", "complete"), "PASS")}))
            self.claim["rollback_baseline"][key] = "/artifacts/" + str(path.relative_to(self.root))
        self.assertEqual(self.snapshot()["rows"][0]["status"], "Rolled back")

    def test_reported_rollback_and_observed_deployment(self):
        self.merge()
        path = self.root / "controlled-delivery-fixture" / "release-5-bbbbbbbbbbbb.json"
        path.parent.mkdir()
        image = "ghcr.io/allen141/codex-dashboard@sha256:" + "d" * 64
        self.claim["rollout_evidence"] = "/artifacts/" + str(path.relative_to(self.root))
        record = {"issue": 5, "sha": MERGE, "image": image, "updated_at": CUTOFF, "phase": "rolled_back"}
        path.write_text(json.dumps(record))
        self.assertEqual(self.snapshot()["rows"][0]["status"], "Rollback reported")
        self.assertEqual(self.snapshot(LATER)["rows"][0]["status"], "Verified merge")
        record.update({"phase": "deployed", "verified_at": CUTOFF, "samples": [
            {"container": image, "/health": {"status": "ok", "database_present": True, "at": stamp}}
            for stamp in (LATER, CUTOFF)]})
        path.write_text(json.dumps(record))
        self.assertEqual(self.snapshot()["rows"][0]["release"], "Deployment verified")
        record["samples"][0]["container"] = "different image"
        path.write_text(json.dumps(record))
        self.assertEqual(self.snapshot()["rows"][0]["release"], "Held")

    def test_legacy_verification_uses_exact_protected_receipt(self):
        self.merge()
        directory = self.root / "controlled-delivery-fixture"
        directory.mkdir()
        merge_path = directory / "merge-5-bbbbbbbbbbbb.json"
        verify_path = directory / "verified-5-bbbbbbbbbbbb.json"
        self.claim["merge_evidence"] = "/artifacts/" + str(merge_path.relative_to(self.root))
        self.claim["post_merge_evidence"] = "/artifacts/" + str(verify_path.relative_to(self.root))
        self.claim["review_evidence"] = "review receipt"
        merge_path.write_text(json.dumps({"merge": MERGE, "protected": True, "at": LATER,
                                          "merged_at": LATER, "pr": {"number": 8, "head": HEAD,
                                          "target": "main", "source_repo": REPO, "merged": True}}))
        self.claim.pop("verification")
        self.claim.pop("last_checkpoint")
        verification = {"issue": 5, "pr": 8, "commit": MERGE, "head": HEAD, "protected": True,
                        "merge": self.claim["merge_evidence"], "independent_review": self.claim["review_evidence"],
                        "ci": self.claim["post_merge_ci"], "verified_at": CUTOFF}
        verify_path.write_text(json.dumps(verification))
        self.assertEqual(self.snapshot()["rows"][0]["status"], "Verified merge")
        self.assertEqual(self.snapshot(LATER)["rows"][0]["status"], "Merged")
        verification["commit"] = RESTORED
        verify_path.write_text(json.dumps(verification))
        self.assertEqual(self.snapshot()["rows"][0]["status"], "Merged")

    def test_explicit_prior_revision_and_missing_source(self):
        self.claim["worker_history"] = [{
            "repository": REPO, "issue": 5, "revision": 1, "pr": 7, "commit": HEAD,
            "role": "implementation", "thread_id": "old-worker", "turn_id": "old-turn",
            "ended_at": STAMP, "attempt": 1,
        }]
        data = self.snapshot()
        self.assertEqual({(row["revision"], row["pr"]) for row in data["rows"]}, {(1, 7), (2, 8)})
        old = next(row for row in data["rows"] if row["revision"] == 1)
        self.assertEqual(set(old["stages"]), {"Worker"})
        (self.root / "codex_orchestration-5.json").unlink()
        cutoff = history.timestamp(CUTOFF)
        missing = history.history(self.root, self.root, cutoff-timedelta(days=1), cutoff, historical=True)
        self.assertFalse(missing["source_available"])
        self.assertTrue(missing["coverage_incomplete"])
        (self.root / "codex_orchestration-5.json").write_text('{"unsupported":true}')
        invalid = history.history(self.root, self.root, cutoff-timedelta(days=1), cutoff)
        self.assertFalse(invalid["source_available"])
        self.assertTrue(invalid["coverage_incomplete"])

    def test_api_preview_precedence(self):
        self.snapshot()
        with patch.dict("os.environ", {"HISTORICAL_PREVIEW": "1", "LIVE_OVERVIEW": "1",
                                       "HISTORICAL_THREAD_IDS": "a,b,c,d"}), patch.object(api, "STATE", str(self.root)):
            data = json.loads(api.direct_delivery_history(historical=False, step=0).body)
            self.assertEqual(data["cutoff_utc"], "2026-12-20T20:24:30+00:00")
            with self.assertRaises(api.HTTPException):
                api.direct_delivery_history(end=CUTOFF)
