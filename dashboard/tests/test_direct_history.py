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
                           "verification": {"repository": REPO, "issue": 5, "revision": 2, "pr": 8,
                                            "role": "verification", "thread_id": "verify", "turn_id": "verify-turn",
                                            "sha": MERGE, "verdict": "pass", "completed_at": LATER},
                           "last_checkpoint": {"repository": REPO, "issue": 5, "revision": 2, "pr": 8,
                                               "role": "verification", "thread_id": "verify", "turn_id": "verify-turn",
                                               "sha": MERGE, "verdict": "pass", "verified_at": LATER,
                                               "evidence_complete": True,
                                               "gates": dict.fromkeys(("acceptance", "safety", "privacy", "runtime",
                                                                      "merge_identity", "image_verified"), True),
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
        unverified = self.snapshot()["rows"][0]
        self.assertEqual(unverified["status"], "Rollback recorded · unverified")
        self.assertEqual(unverified["stages"]["Production hold"], "Held")
        self.assertEqual(self.snapshot(LATER)["rows"][0]["status"], "Verified merge")
        image = "ghcr.io/allen141/codex-dashboard@sha256:" + "d" * 64
        self.claim["rollback_baseline"]["production_image"] = image
        for key, head in (("operator_gates", HEAD), ("independent_gates", MERGE)):
            path = self.root / "controlled-delivery-fixture" / key / "gates.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"head": head, "merge_sha": MERGE, "verdict": "APPROVE",
                                        "protected_image": image,
                                        **dict.fromkeys(("previous_image", "rollback_restored", "health",
                                                         "freshness", "controller_hold", "complete"), "PASS")}))
            self.claim["rollback_baseline"][key] = "/artifacts/" + str(path.relative_to(self.root))
        row = self.snapshot()["rows"][0]
        self.assertEqual(row["status"], "Rolled back")
        restored = next(event for event in row["events"] if event["outcome"] == "Rolled back")
        self.assertFalse(restored["restored_commit_verified"])
        path = self.root / "controlled-delivery-fixture/independent_gates/gates.json"
        receipt = json.loads(path.read_text())
        receipt["protected_image"] = "ghcr.io/allen141/codex-dashboard@sha256:" + "e" * 64
        path.write_text(json.dumps(receipt))
        self.assertEqual(self.snapshot()["rows"][0]["status"], "Rollback recorded · unverified")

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

    def test_repair_output_and_processed_time(self):
        repaired = "d" * 40
        result = {**self.claim["candidate"], "sha": repaired, "turn_id": "repair-turn",
                  "pass_number": 1, "observed_at": None}
        repair = {"role": "implementation", "sha": HEAD, "head_sha": repaired,
                  "thread_id": "private-worker", "turn_id": "repair-turn", "pr": 8,
                  "attempt": 2, "pass_number": 1, "status": "candidate", "result": result,
                  "completed_at": STAMP, "processed_at": LATER}
        self.claim["repair_history"] = [repair]
        self.claim["implementation_history"] = [dict(repair)]
        self.assertFalse(any(row["sha"] == repaired for row in self.snapshot("2026-12-20T21:00:00Z")["rows"]))
        new = next(row for row in self.snapshot()["rows"] if row["sha"] == repaired)
        events = [e for e in new["events"] if e["stage"] == "Worker"]
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]["attempt"], events[0]["repair_pass"]), (2, 1))
        self.assertEqual(events[0]["effective_at"], history.timestamp(STAMP).isoformat())
        self.assertEqual(events[0]["observed_at"], history.timestamp(LATER).isoformat())

    def test_legacy_alias_and_connector_receipt(self):
        self.claim["candidate"] = {"role": "implementation", "thread": "private-worker", "turn": "w1",
                                   "sha": HEAD, "status": "candidate", "pr": 8, "observed_at": STAMP}
        self.claim["review_history"] = [{"role": "independent_review", "thread": "reviewer",
                                         "turn": "r1", "pr": 8, "reviewed_sha": HEAD, "verdict": "changes_requested",
                                         "at": STAMP, "processed_at": LATER}]
        self.claim["ci"] = {"source": "GitHub connector", "event": "pull_request", "sha": HEAD,
                            "candidate_sha": HEAD, "pr": 8, "passed": True, "required": ["dashboard-tests"],
                            "verified_at": LATER, "run": {"id": 10, "name": "Dashboard", "status": "completed",
                            "conclusion": "success"}, "jobs": [{"id": 12, "name": "dashboard-tests",
                            "status": "completed", "conclusion": "success"}]}
        before = self.snapshot("2026-12-20T21:00:00Z")["rows"][0]
        self.assertNotIn("CI", before["stages"])
        self.assertNotIn("Review", before["stages"])
        after = self.snapshot()["rows"][0]
        self.assertEqual(after["stages"]["CI"], "Passed")
        self.assertEqual(after["stages"]["Review"], "Changes requested")
        self.claim["ci"]["run"]["head_sha"] = MERGE
        self.assertNotIn("CI", self.snapshot()["rows"][0]["stages"])
        del self.claim["ci"]["run"]["head_sha"]
        self.claim["ci"]["candidate_sha"] = MERGE
        self.assertTrue(self.snapshot()["coverage_incomplete"])
        self.assertNotIn("CI", self.snapshot()["rows"][0]["stages"])

    def test_review_role_conflicts_and_observation(self):
        review = self.claim["review_history"][0]
        review["recorded_at"] = LATER
        self.assertNotIn("Review", self.snapshot("2026-12-20T21:00:00Z")["rows"][0]["stages"])
        self.assertEqual(self.snapshot()["rows"][0]["stages"]["Review"], "Approved")
        review["approved"] = False
        self.assertEqual(self.snapshot()["rows"][0]["stages"]["Review"], "Unknown")
        review.pop("approved")
        review["thread_id"] = "private-worker"
        self.claim["candidate"]["observed_at"] = LATER
        review["recorded_at"] = STAMP
        before = self.snapshot("2026-12-20T21:00:00Z")["rows"]
        self.assertFalse(any(r["stages"].get("Review") == "Approved" for r in before))

    def test_review_summary_waits_for_bound_assignment_and_conflicts(self):
        review = self.claim["review_history"][0]
        review.pop("role")
        review["reviewer"] = review.pop("thread_id")
        review["approved"] = True
        self.claim["reviewer"] = {"role": "independent_review", "thread_id": review["reviewer"],
                                  "turn_id": review["turn_id"], "pr": 8, "reviewed_sha": HEAD,
                                  "attempt": 2, "verdict": "approve", "approved": True,
                                  "completed_at": STAMP, "processed_at": LATER}
        self.assertNotIn("Review", self.snapshot("2026-12-20T21:00:00Z")["rows"][0]["stages"])
        self.assertEqual(self.snapshot()["rows"][0]["stages"]["Review"], "Approved")
        self.claim["reviewer"]["approved"] = False
        self.assertEqual(self.snapshot()["rows"][0]["stages"]["Review"], "Unknown")

    def test_review_assignment_must_target_exact_head(self):
        review = self.claim["review_history"][0]
        review.pop("role")
        assignment = {"role": "independent_review", "thread_id": review["thread_id"],
                      "turn_id": review["turn_id"], "pr": 8, "sha": RESTORED}
        self.claim["reviewer"] = assignment
        self.assertEqual(self.snapshot()["rows"][0]["stages"]["Review"], "Unknown")
        assignment.update(sha=HEAD, processed_at=LATER)
        self.assertNotIn("Review", self.snapshot("2026-12-20T21:00:00Z")["rows"][0]["stages"])
        self.assertEqual(self.snapshot()["rows"][0]["stages"]["Review"], "Approved")
        assignment["candidate_sha"] = RESTORED
        self.assertEqual(self.snapshot()["rows"][0]["stages"]["Review"], "Unknown")

    def test_archived_handoff_and_repair_receipts_keep_original_cutoffs(self):
        old_candidate = self.claim["candidate"]
        original_ci = self.claim.pop("ci")
        original_ci.pop("verified_at")
        old_candidate["observed_at"] = LATER
        self.claim["implementation_history"] = [{"role": "implementation", "candidate": old_candidate,
                                                  "completed_at": STAMP, "processed_at": LATER}]
        self.claim["github_at_handoff"] = {"pr": {"head": HEAD, "number": 8}, "prci": original_ci}
        self.claim["ci_history"] = [original_ci]
        old_review = self.claim["review_history"][0]
        old_review.pop("role")
        old_review["at"] = "2026-12-20T23:00:00Z"
        self.claim["notification_binding_history"] = [{"role": "independent_review", "thread_id": old_review["thread_id"],
                                                       "turn_id": old_review["turn_id"]}]
        repaired = {**old_candidate, "sha": RESTORED, "turn_id": "repair", "pass_number": 1, "observed_at": CUTOFF}
        self.claim.update(candidate=repaired, completed_at=CUTOFF, updated_at=CUTOFF, turn_id="repair")
        repair_ci = ci(RESTORED, 103)
        repair_ci.pop("verified_at")
        repair_ci["updated_at"] = LATER
        repair = {"role": "implementation", "thread_id": repaired["thread_id"], "turn_id": "repair", "sha": HEAD,
                  "head_sha": RESTORED, "result": repaired, "completed_at": CUTOFF, "processed_at": CUTOFF,
                  "ci_after": repair_ci, "pr": 8}
        self.claim["repair_history"] = [repair]
        self.claim["implementation_history"].append(repair)
        self.claim["ci"] = {"head_sha": RESTORED, "id": 104, "event": "pull_request", "conclusion": "success"}
        before_review = self.snapshot(LATER)["rows"][0]
        self.assertEqual(before_review["stages"]["CI"], "Passed")
        self.assertNotIn("Review", before_review["stages"])
        rows = {row["sha"]: row for row in self.snapshot()["rows"]}
        old_ci = next(event for event in rows[HEAD]["events"] if event["stage"] == "CI")
        self.assertEqual(old_ci["observed_at"], history.timestamp(LATER).isoformat())
        self.assertEqual(rows[HEAD]["stages"]["Review"], "Approved")
        self.assertEqual(rows[RESTORED]["stages"]["CI"], "Passed")
        self.assertEqual([e["run"] for e in rows[RESTORED]["events"] if e["stage"] == "CI"], [103])
        self.assertEqual(sum(e["stage"] == "Worker" for e in rows[RESTORED]["events"]), 1)
        self.claim["review_history"].append({**old_review, "turn_id": "second-review", "reviewed_sha": RESTORED,
                                             "at": CUTOFF, "verdict": "changes_requested"})
        self.claim["notification_binding_history"].append({"role": "independent_review", "thread_id": old_review["thread_id"],
                                                           "turn_id": "second-review"})
        rows = {row["sha"]: row for row in self.snapshot()["rows"]}
        self.assertEqual(rows[RESTORED]["stages"]["Review"], "Changes requested")
        self.assertEqual(rows[HEAD]["stages"]["Review"], "Approved")

    def test_review_bound_ci_retains_earliest_processed_observation(self):
        check = self.claim.pop("ci")
        check.pop("verified_at")
        review = {**self.claim["review_history"][0], "repository": REPO, "issue": 5,
                  "sha": HEAD, "status": "reviewed", "verdict": "changes_requested",
                  "completed_at": STAMP, "processed_at": LATER, "ci": check}
        self.claim["review_history"] = []
        self.claim["prior_review_assignments"] = [review]
        self.claim["repair_history"] = [{"role": "implementation", "thread_id": "private-worker",
                                         "turn_id": "repair", "sha": HEAD, "pr": 8,
                                         "confirmed_at": CUTOFF, "ci": check}]
        self.assertNotIn("CI", self.snapshot("2026-12-20T21:00:00Z")["rows"][0]["stages"])
        for cutoff in (LATER, CUTOFF):
            row = self.snapshot(cutoff)["rows"][0]
            self.assertEqual(row["stages"]["Review"], "Changes requested")
            events = [e for e in row["events"] if e["stage"] == "CI"]
            self.assertEqual(len(events), 1)
            self.assertEqual((events[0]["outcome"], events[0]["run"], events[0]["attempt"]), ("Passed", 101, 1))
            self.assertEqual(events[0]["effective_at"], history.timestamp(STAMP).isoformat())
            self.assertEqual(events[0]["observed_at"], history.timestamp(LATER).isoformat())

    def test_review_bound_ci_requires_exact_dated_receipt(self):
        check = self.claim.pop("ci")
        check.pop("verified_at")
        review = {**self.claim["review_history"][0], "repository": REPO, "issue": 5,
                  "sha": HEAD, "status": "reviewed", "processed_at": LATER, "ci": check}
        self.claim["review_history"] = []
        for field, value in (("processed_at", None), ("processed_at", "bad timestamp"),
                             ("processed_at", "2026-12-20T19:00:00Z"), ("issue", 6),
                             ("revision", 3), ("repository", "other/repo"), ("sha", RESTORED),
                             ("pr", 9), ("pr_number", 9), ("turn_id", None),
                             ("role", "implementation"), ("thread_id", "private-worker"),
                             ("status", "assigned"), ("completed_at", CUTOFF)):
            with self.subTest(field=field, value=value):
                self.claim["prior_review_assignments"] = [{**review, field: value}]
                self.assertFalse(any(e["stage"] == "CI" for r in self.snapshot()["rows"] for e in r["events"]))
        for field, value in (("head_sha", RESTORED), ("linked", [9]), ("pr", 9), ("updated_at", None),
                             ("run_attempt", 2), ("jobs", []), ("head_branch", "other")):
            with self.subTest(ci_field=field):
                self.claim["prior_review_assignments"] = [{**review, "ci": {**check, field: value}}]
                self.assertFalse(any(e["stage"] == "CI" for r in self.snapshot()["rows"] for e in r["events"]))
        # A completed same-schema review can contain ci_after rather than ci.
        self.claim.pop("prior_review_assignments")
        self.claim["review_history"] = [{**review, "ci": None, "ci_after": check}]
        self.assertEqual(self.snapshot(LATER)["rows"][0]["stages"]["CI"], "Passed")

    def test_verification_and_publication_wait_for_receipt_observations(self):
        self.merge()
        checkpoint = self.claim["last_checkpoint"]
        checkpoint["recorded_at"] = CUTOFF
        checkpoint["production_promotion_held"] = True
        self.claim["deployment_status"] = None
        before = self.snapshot(LATER)["rows"][0]
        self.assertNotIn("Verification", before["stages"])
        self.assertNotIn("Release", before["stages"])
        after = self.snapshot()["rows"][0]
        verification = next(e for e in after["events"] if e["stage"] == "Verification")
        self.assertEqual(verification["observed_at"], history.timestamp(CUTOFF).isoformat())
        for invalid in ("bad timestamp", STAMP):
            checkpoint["processed_at"] = invalid
            self.assertNotIn("Verification", self.snapshot()["rows"][0]["stages"])
        checkpoint.pop("processed_at")
        checkpoint.pop("recorded_at")
        fields = {"image_sha": MERGE, "image_run_id": 102, "image_run_attempt": 1,
                  "image_digest": "sha256:" + "f" * 64, "image_verified": True}
        checkpoint.update(fields)
        self.claim["published_image"] = {**fields, "observed_at": CUTOFF}
        self.assertNotIn("Publication", self.snapshot(LATER)["rows"][0]["stages"])
        publication = next(e for e in self.snapshot()["rows"][0]["events"] if e["stage"] == "Publication")
        self.assertEqual(publication["observed_at"], history.timestamp(CUTOFF).isoformat())

    def test_invalid_verification_and_hold(self):
        self.merge()
        self.claim["deployment_status"] = None
        self.claim["last_checkpoint"]["production_promotion_held"] = True
        self.claim["last_checkpoint"]["gates"]["safety"] = False
        row = self.snapshot()["rows"][0]
        self.assertNotIn("Verification", row["stages"])
        self.assertNotIn("Release", row["stages"])
        self.claim["last_checkpoint"]["gates"]["safety"] = True
        self.claim["verification"]["gates"] = {"safety": False}
        self.assertNotIn("Verification", self.snapshot()["rows"][0]["stages"])
        del self.claim["verification"]["gates"]
        self.claim["verification"]["status"] = "failed"
        self.assertNotIn("Verification", self.snapshot()["rows"][0]["stages"])
        del self.claim["verification"]["status"]
        self.claim["last_checkpoint"]["sha"] = HEAD
        self.assertNotIn("Release", self.snapshot()["rows"][0]["stages"])
        self.claim["last_checkpoint"]["sha"] = MERGE
        for record in (self.claim["last_checkpoint"], self.claim["verification"]):
            record.pop("turn_id")
        self.assertNotIn("Verification", self.snapshot()["rows"][0]["stages"])

    def test_publication_and_assignment_hold(self):
        self.merge()
        fields = {"image_sha": MERGE, "image_run_id": 102, "image_run_attempt": 1,
                  "image_digest": "sha256:" + "f" * 64, "image_verified": True}
        self.claim["published_image"] = fields
        self.claim["last_checkpoint"].update(fields)
        self.claim.update(production_hold="private hold reason", requested_at=STAMP,
                          production_authorized_for_assignment=False)
        before = self.snapshot("2026-12-20T21:00:00Z")["rows"][0]
        self.assertNotIn("Publication", before["stages"])
        self.assertEqual(before["stages"]["Production hold"], "Held")
        after = self.snapshot()["rows"][0]
        self.assertEqual(after["stages"]["Publication"], "Image verified")
        self.assertNotIn("private hold reason", json.dumps(after))
        self.claim["published_image"]["image_run_id"] = 999
        self.assertNotIn("Publication", self.snapshot()["rows"][0]["stages"])

    def test_owner_override_does_not_approve_acceptance(self):
        self.merge()
        self.claim["merge_intent"].update(owner_override=True, acceptance_met=False,
                                         recorded_at=LATER, review_turn="private-review-turn")
        self.claim["handoff"] = {"candidate_sha": HEAD, "status": "blocked_owner_decision",
                                 "independent_turn": "private-review-turn", "owner_verdict": "pending",
                                 "owner_acceptance": False, "merge": False}
        before = self.snapshot("2026-12-20T21:00:00Z")["rows"][0]
        self.assertNotIn("Owner decision", before["stages"])
        after = self.snapshot()["rows"][0]
        self.assertEqual(after["stages"]["Merge decision"], "Owner override")
        self.assertEqual(after["stages"]["Product acceptance"], "Acceptance not met")
        self.assertEqual(after["stages"]["Owner acceptance"], "Pending")

    def test_pr_amendment_cutoff_and_conflict(self):
        original = {**self.claim["candidate"], "pr": None}
        self.claim["worker_history"] = [original]
        self.claim["candidate"]["recorded_at"] = LATER
        early = self.snapshot("2026-12-20T21:00:00Z")["rows"]
        self.assertEqual([r["pr"] for r in early if r["stages"].get("Worker")], [None])
        later = self.snapshot()["rows"]
        worker_rows = [r for r in later if r["stages"].get("Worker")]
        self.assertEqual([(r["pr"], r["stages"]["Worker"]) for r in worker_rows], [(8, "Candidate reported")])
        original["pr"] = 9
        later = self.snapshot()["rows"]
        self.assertEqual([r["stages"]["Worker"] for r in later if "Worker" in r["stages"]], ["Unknown"])

    def test_api_preview_precedence(self):
        self.snapshot()
        with patch.dict("os.environ", {"HISTORICAL_PREVIEW": "1", "LIVE_OVERVIEW": "1",
                                       "HISTORICAL_THREAD_IDS": "a,b,c,d"}), patch.object(api, "STATE", str(self.root)):
            data = json.loads(api.direct_delivery_history(historical=False, step=0).body)
            self.assertEqual(data["cutoff_utc"], "2026-12-20T20:24:30+00:00")
            with self.assertRaises(api.HTTPException):
                api.direct_delivery_history(end=CUTOFF)
