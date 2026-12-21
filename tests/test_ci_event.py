from pathlib import Path
import runpy
import unittest
from unittest.mock import Mock, patch

ci = runpy.run_path(str(Path(__file__).resolve().parents[1] / ".agents/skills/dispatch-work/scripts/ci_event.py"))


class RunEventTests(unittest.TestCase):
    def setUp(self):
        self.binding = dict(run_id=11, attempt=2, sha="1"*40, event="push")
        self.event = dict(id=11, repository=dict(full_name=ci["REPO"]), run_attempt=2,
                          path=".github/workflows/dashboard.yml", head_sha="1"*40,
                          event="push", head_branch="main", status="completed")

    def test_terminal_and_pending(self):
        self.assertTrue(ci["verify"](self.binding, self.event))
        self.assertFalse(ci["verify"](self.binding, dict(self.event, status="queued")))

    def test_reject_wrong_origin_or_revision(self):
        for k,v in dict(id=22, repository=dict(full_name="other/repo"), run_attempt=1,
                        path="other.yml", head_sha="2"*40, event="pull_request", head_branch="other").items():
            with self.subTest(k=k), self.assertRaises(RuntimeError):
                ci["verify"](self.binding, dict(self.event, **{k:v}))

    def test_no_wake_on_stale_binding(self):
        send = Mock()
        with patch.dict(ci["sender"], deliver=send, load_issue=lambda n: ("target",dict(pending_ci=None))):
            with self.assertRaises(RuntimeError):
                ci["signal"](30, self.binding)
        send.assert_not_called()
