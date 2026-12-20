import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

from fastapi.testclient import TestClient

import api
from history.collector import connect
from history.github_collection import API, GitHubRedirect, sync_repositories
from tests.projects_fixture import DASHBOARD, MEALS, FixtureGitHub, github_issue, seed_evidence


class ProjectsTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        path = str(Path(scratch.name, "synthetic.sqlite"))
        self.db = connect(path)
        self.addCleanup(self.db.close)
        patcher = patch.multiple(api, DB=path, GITHUB_REPOS=[DASHBOARD, MEALS],
                                 GITHUB_TOKEN="dummy", refresh=api.refresh.copy())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(api.app)
        self.addCleanup(self.client.close)
        self.github = FixtureGitHub()

    def sync(self, expected_failure=False):
        with patch("history.github_collection.GitHub", return_value=self.github):
            api.collect_github()
        self.assertEqual(bool(api.refresh["github_error"]), expected_failure)

    def get(self):
        with patch("history.github_collection.GitHub", side_effect=AssertionError("unexpected network")):
            data = self.client.get("/api/projects").json()
        return {row["repository"]: row for row in data["projects"]}

    def test_nested_pagination_dedup_and_repository_identity(self):
        seed_evidence(self.db)
        self.sync()
        projects = self.get()
        dashboard = projects[DASHBOARD]
        issues = {row["number"]: row for row in dashboard["issues"]}
        self.assertEqual({row["number"] for row in dashboard["milestones"]}, {1, 2})
        self.assertEqual(issues[2]["parent"], {"project": DASHBOARD, "number": 12})
        self.assertEqual(issues[12]["parent"]["number"], 10)
        self.assertEqual(issues[6]["parent"]["number"], 10)
        self.assertEqual(issues[20]["parent"]["number"], 300)
        self.assertNotIn(300, issues)
        self.assertEqual(issues[4]["blocked_by"], 2)
        self.assertTrue(issues[4]["held"])
        self.assertEqual(issues[4]["orchestration_state"], "verified")
        self.assertNotIn(30, issues)
        self.assertNotIn("state", issues[99])
        meal = projects[MEALS]["issues"][0]
        self.assertEqual((meal["number"], meal["state"], meal["orchestration_state"]), (6, "open", "queued"))
        self.assertEqual(meal["parent"], {"project": DASHBOARD, "number": 18})
        self.assertEqual(issues[6]["orchestration_state"], "implementation")
        self.assertEqual({n for n, row in issues.items() if row.get("verified_at")}, {1, 2, 3, 13})
        self.assertEqual(issues[3]["verified_at"], "2026-12-20T06:57:32.000000+00:00")
        self.assertNotIn("private fixture", json.dumps(projects))
        self.assertNotIn("-source", json.dumps(projects))
        with patch("history.github_collection.GitHub", side_effect=AssertionError("unexpected network")):
            response = self.client.get("/api/projects/issue", params={"project": DASHBOARD, "issue": 3}).json()
        self.assertEqual(sum(e["verified"] for e in response["events"]), 2)
        other = self.client.get("/api/projects/issue", params={"project": MEALS, "issue": 6}).json()
        self.assertEqual([r["state"] for r in other["events"]], ["queued"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM github WHERE kind='ci'").fetchone()[0], 2)

    def test_ungrouped_reference_and_no_fan_out(self):
        seed_evidence(self.db)
        self.github.mode = "ungrouped"
        self.sync()
        projects = self.get()
        for project in projects.values():
            self.assertEqual(project["milestones"], [])
            self.assertTrue(all("parent" not in row for row in project["issues"]))
            self.assertEqual(next(row for row in project["issues"] if row["number"] == 6)["state"], "open")
        issues = [row for row in projects[DASHBOARD]["issues"] if row.get("state")]
        self.assertEqual(sum(row["state"] == "open" for row in issues), 9)
        self.assertEqual(sum(row["state"] == "closed" for row in issues), 4)
        self.assertEqual(len(self.github.calls), 8)

    def test_moved_removed_and_conflicting_relationships(self):
        self.sync()
        base = API + "/repos/" + DASHBOARD
        self.github.extra[base + "/issues/10/sub_issues?per_page=100"] = ([github_issue(4), github_issue(12)], "")
        self.github.extra[base + "/issues/12/sub_issues?per_page=100"] = ([github_issue(2), github_issue(1)], "")
        self.github.extra[base + "/issues/6/parent"] = (github_issue(12), "")
        self.sync()
        rows = {row["number"]: row for row in self.get()[DASHBOARD]["issues"]}
        self.assertEqual(rows[6]["parent"]["number"], 12)
        self.assertEqual(rows[1]["parent"]["number"], 12)
        self.assertNotIn("parent", rows[3])
        self.github.extra.pop(base + "/issues/6/parent")
        self.github.extra[base + "/issues/12/sub_issues?per_page=100"] = ([github_issue(2), github_issue(6)], "")
        self.github.mode = "nested"
        parent = base + "/issues/6/parent"
        read = self.github.read

        def missing_parent(url):
            if url == parent:
                raise HTTPError(url, 404, "missing", {}, None)
            return read(url)

        with patch.object(self.github, "read", side_effect=missing_parent):
            self.sync()
        rows = {row["number"]: row for row in self.get()[DASHBOARD]["issues"]}
        self.assertNotIn("parent", rows[6])
        self.assertTrue(rows[6]["hierarchy_conflict"])

    def test_partial_outage_total_outage_restart_and_recovery(self):
        seed_evidence(self.db)
        self.sync()
        before = self.get()
        self.github.outages = {"pulls"}
        self.github.mode = "ungrouped"
        self.sync(expected_failure=True)
        for key, project in self.get().items():
            self.assertEqual(project["issues"], before[key]["issues"])
            self.assertEqual(project["freshness"]["last_success"], before[key]["freshness"]["last_success"])
            self.assertEqual(project["freshness"]["error"], "HTTP 503")
            self.assertTrue(project["freshness"]["stale"])
        self.github.outages = {DASHBOARD}
        self.sync(expected_failure=True)
        self.assertFalse(self.get()[MEALS]["freshness"]["stale"])
        self.assertTrue(self.get()[DASHBOARD]["freshness"]["stale"])
        api.refresh.update(github_success=None, github_error=None)
        self.assertTrue(self.get()[DASHBOARD]["freshness"]["last_success"])
        self.github.outages.clear()
        self.sync()
        self.assertEqual(self.get()[DASHBOARD]["milestones"], [])
        self.assertFalse(self.get()[DASHBOARD]["freshness"]["stale"])

    def test_scheduled_sync_recovers_after_pull_service_outage(self):
        snapshots = []

        async def next_poll(seconds):
            self.assertEqual(seconds, 300)
            snapshots.append(api.refresh.copy())
            if len(snapshots) == 1:
                self.github.outages = {"pulls"}
            elif len(snapshots) == 2:
                self.github.outages.clear()
            else:
                raise asyncio.CancelledError

        with patch("history.github_collection.GitHub", return_value=self.github), patch("api.asyncio.sleep", next_poll):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(api.scheduled_github())
        first, failed, recovered = snapshots
        self.assertIsNotNone(first["github_success"])
        self.assertEqual(failed["github_success"], first["github_success"])
        self.assertIn("HTTP 503", failed["github_error"])
        self.assertGreater(recovered["github_success"], first["github_success"])
        self.assertIsNone(recovered["github_error"])

    def test_missing_legacy_and_aged_data(self):
        self.github.outages = {"issues"}
        self.sync(expected_failure=True)
        self.assertEqual(self.get()[DASHBOARD]["issues"], [])
        self.assertIsNone(self.get()[DASHBOARD]["freshness"]["last_success"])
        with self.db:
            self.db.execute("INSERT INTO github(project,kind,number,state) VALUES (?,'issues',17,'closed')", (DASHBOARD,))
        self.assertEqual(self.get()[DASHBOARD]["issues"][0]["number"], 17)
        old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        self.github.outages.clear()
        self.github.mode = "ungrouped"
        sync_repositories(self.db, [DASHBOARD], None, lambda: old, self.github)
        self.assertTrue(self.get()[DASHBOARD]["freshness"]["stale"])

    def test_pagination_origin_loop_and_relationship_budget(self):
        base = API + "/repos/" + DASHBOARD + "/issues?state=all&per_page=100"
        for link in ("https://different.invalid/page", base):
            self.github.extra[base] = ([], f'<{link}>; rel="next"')
            self.sync(expected_failure=True)
            self.assertNotIn("https://different.invalid/page", self.github.calls)
        self.github.extra.clear()
        with patch("history.github_collection.MAX_RELATIONSHIP_REQUESTS", 1):
            self.sync(expected_failure=True)
        self.assertIsNone(self.get()[DASHBOARD]["freshness"]["last_success"])
        redirect = GitHubRedirect()
        for url in ("https://different.invalid", "https://api.github.com@different.invalid",
                    "http://api.github.com", "https://api.github.com:8443"):
            with self.assertRaises(ValueError):
                redirect.redirect_request(Request(base), None, 302, "", {}, url)
