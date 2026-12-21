import contextlib
import io
import json
import os
from pathlib import Path
from runpy import run_path
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4


class NotificationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.main = run_path(".agents/skills/dispatch-work/scripts/notify.py")["main"]
        self.sender, self.target, self.turn = [str(uuid4()) for _ in range(3)]
        self.file = self.root / "checkpoint.json"
        job = dict(thread_id=self.sender, turn_id=self.turn, role="implementation",
                   worktree=str(Path.cwd()), checkpoint=str(self.file), artifact_root=str(self.root))
        self.event = dict(thread=self.sender, turn=self.turn, issue=30, revision=1,
                          repository="allen141/Codex-orchestration", role="implementation",
                          status="candidate", transition_id="event", evidence="private")
        self.claim = self.root / "codex_orchestration-30.json"
        self.claim.write_text(json.dumps(dict(notification_binding=job, repository=self.event["repository"], issue=30, revision=1, processed_events=[],
            reviewer=dict(thread_id=str(uuid4())), coordination=dict(coordinator_thread_id=self.target))))
        (self.root / "coordinator.json").write_text(json.dumps(dict(
            dashboard_release=dict(supervisor=self.target, revision=1, enabled=True, repository=self.event["repository"], issues={"30": {"revision": 1}}))))
        self.reply = dict(thread=dict(id=self.target, status=dict(type="idle")))
        self.rpc = Mock(side_effect=[self.reply, dict(turn=dict(id=str(uuid4())))])
        self.addCleanup(os.umask, os.umask(0o077))

    def send(self):
        self.file.write_text(json.dumps(self.event))
        with patch.dict(self.main.__globals__, STATE=self.root, recorded_turn=lambda *_: None,
                        connect=lambda: self.rpc), patch.dict(os.environ, CODEX_THREAD_ID=self.sender), \
                patch("sys.argv", ["notify.py", "30"]), contextlib.redirect_stdout(io.StringIO()) as out:
            self.main()
        return json.loads(out.getvalue())

    def test_only_one_wake_and_no_private_payload(self):
        receipt = self.send()
        self.assertEqual(receipt["delivery"], "accepted")
        self.assertEqual(self.send(), receipt)
        self.assertEqual(self.rpc.call_count, 2)
        self.assertNotIn("private", str(self.rpc.call_args_list))

    def test_uncertain_send_cannot_be_repeated(self):
        self.event["status"] = "blocked"
        self.rpc.side_effect = [self.reply, ConnectionError()]
        with self.assertRaises(ConnectionError):
            self.send()
        self.assertEqual(self.send()["delivery"], "uncertain")
        self.assertEqual(self.rpc.call_count, 2)

    def test_reject_stale_turn(self):
        self.event["turn"] = str(uuid4())
        with self.assertRaises(RuntimeError):
            self.send()
        self.rpc.assert_not_called()

    def test_active_coordinator_steered_without_second_turn(self):
        import sqlite3
        self.reply["thread"]["status"]["type"] = "active"
        active = str(uuid4())
        history = self.root / "turns.sqlite"
        with sqlite3.connect(history) as db:
            db.execute("create table thread_turns(thread_id,turn_id,status)")
            db.execute("insert into thread_turns values(?,?,?)",(self.target,active,"inProgress"))
        self.rpc.side_effect = [self.reply, dict(turnId=active)]
        with patch.dict(self.main.__globals__, HISTORY=history):
            self.assertEqual(self.send()["coordinator_turn"],active)
        self.assertEqual(self.rpc.call_args[0][1],"turn/steer")
        self.assertEqual(self.rpc.call_args[0][2]["expectedTurnId"],active)

    def test_no_other_repo_or_injected_identity(self):
        for key, value in (("issue",31),("repository","allen141/meal_tracker"),
                           ("revision",2),("role","release_operator"),("status","running")):
            with patch.dict(self.event, {key:value}), self.assertRaises(RuntimeError):
                self.send()
        self.rpc.assert_not_called()

    def test_safe_connection_retry(self):
        self.rpc.side_effect = [ConnectionError(), self.reply, dict(turn=dict(id=str(uuid4())))]
        self.assertEqual(self.send()["delivery"],"accepted")
        self.assertEqual([c[0][1] for c in self.rpc.call_args_list],
                         ["thread/resume","thread/resume","turn/start"])

    def test_completed_delivery_recovered_from_marker(self):
        self.rpc.side_effect = [self.reply, ConnectionError()]
        with self.assertRaises(ConnectionError):
            self.send()
        recovered = str(uuid4())
        globals_ = self.main.__globals__
        with patch.dict(globals_, STATE=self.root, recorded_turn=lambda *_: recovered):
            receipt = globals_["deliver"](self.target, f"30-{self.turn}", "candidate")
        self.assertEqual(receipt["coordinator_turn"], recovered)
        self.assertEqual(self.rpc.call_count, 2)

    def test_hold_blocks_send(self):
        path = self.root / "coordinator.json"
        state = json.loads(path.read_text())
        state["dashboard_release"]["enabled"] = False
        path.write_text(json.dumps(state))
        with self.assertRaises(RuntimeError):
            self.send()
        self.rpc.assert_not_called()
