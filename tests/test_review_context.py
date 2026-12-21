"""Recover an incomplete App receipt only from the assigned turn's effective settings."""
import json
import runpy
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
check = runpy.run_path(str(ROOT / ".agents/skills/dispatch-work/scripts/review_context.py"))["review_context"]
profile = json.loads((ROOT / "projects.json").read_text())["defaults"]["independent_review_permissions"]


class ReviewContextTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "rollout.jsonl"
        self.claim = dict(thread_id="review", turn_id="current", worktree=temp.name,
                          model="gpt-6.2-sol", reasoning_effort="high", artifact_root="/private/review")
        self.context = dict(turn_id="current", cwd=temp.name, model="gpt-6.2-sol", effort="high",
                            approval_policy="on-request", approvals_reviewer="auto_review",
                            sandbox_policy=dict(type="workspace-write", network_access=False,
                                                writable_roots=["/private/review"]))

    def inspect(self, *contexts, thread="review"):
        rows = [dict(type="session_meta", payload=dict(id=thread))]
        rows.extend(dict(type="turn_context", payload=x) for x in contexts)
        self.path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return check(self.path, "current", self.claim, profile)

    def test_current_turn_overrides_stale_thread_defaults(self):
        old = dict(self.context, turn_id="setup", model="gpt-6-luna", approvals_reviewer="user")
        self.assertEqual(self.inspect(old, self.context), "confirmed")

    def test_no_setup_or_other_thread_can_authorize(self):
        self.assertEqual(self.inspect(dict(self.context, turn_id="setup")), "unconfirmed")
        self.assertEqual(self.inspect(self.context, thread="other"), "conflict")
        self.assertEqual(self.inspect(dict(turn_id="current")), "unconfirmed")
        self.assertEqual(check(None, "current", self.claim, profile), "unconfirmed")

    def test_mismatches_fail_closed(self):
        for change in [dict(approvals_reviewer="user"), dict(model="gpt-6-luna"), dict(effort="medium"),
                       dict(sandbox_policy=dict(self.context["sandbox_policy"], network_access=True)),
                       dict(sandbox_policy=dict(self.context["sandbox_policy"], writable_roots=["/tmp"]))]:
            with self.subTest(change=change):
                self.assertEqual(self.inspect(self.context, dict(self.context, **change)), "conflict")
