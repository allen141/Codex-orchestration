"""Sanitized GitHub REST responses and structured D01/D02 observations."""
from copy import deepcopy
from urllib.error import HTTPError
from urllib.parse import urlsplit

from history.events import orchestration
from history.github_collection import API, GitHub

DASHBOARD = "allen141/Codex-orchestration"
MEALS = "allen141/meal_tracker"
DELIVERIES = (
    (1, 9, "D01_verified", "04:48:22"),
    (2, 10, "D02_verified", "05:21:51"),
    (3, 11, "D03_verified_pending_issue_close", "06:57:32"),
    (13, 17, "repair13_verified_pending_archive", "08:46:57"),
)


def github_issue(number, repo=DASHBOARD, state="open", total=0, milestone=None, blocked=0, **extra):
    return dict(number=number, state=state, repository_url=API + "/repos/" + repo,
                updated_at="2026-12-20T10:00:00Z", milestone={"number": milestone} if milestone else None,
                sub_issues_summary={"total": total, "completed": 0, "percent_completed": 0},
                issue_dependencies_summary={"blocked_by": blocked, "total_blocked_by": blocked,
                                            "blocking": 0, "total_blocking": 0},
                title="private fixture title", body="private fixture body", **extra)


class FixtureGitHub(GitHub):
    def __init__(self, mode="nested"):
        self.calls = []
        self.outages = set()
        self.extra = {}
        self.mode = mode

    def read(self, url):
        self.calls.append(url)
        path = urlsplit(url).path
        if url in self.extra:
            return deepcopy(self.extra[url])
        repo = "/".join(path.split("/")[2:4])
        endpoint = "/".join(path.split("/")[4:])
        kinds = (repo, repo + ":" + endpoint, endpoint)
        if self.outages.intersection(kinds):
            raise HTTPError(url, 503, "synthetic outage", {"Retry-After": "5"}, None)
        nested = self.mode == "nested"
        if endpoint == "issues":
            if repo == MEALS:
                return [github_issue(6, MEALS)], ""
            if not nested:
                closed = [github_issue(issue, state="closed") for issue, *_ in DELIVERIES]
                opened = [github_issue(issue) for issue in (4, 5, 6, 7, 8, 12, 14, 19, 20)]
                return closed + opened + [github_issue(11, pull_request={})], ""
            if "page=2" in urlsplit(url).query:
                return [github_issue(13, state="closed", milestone=1), github_issue(4, milestone=1, blocked=2),
                        github_issue(5, milestone=2), github_issue(6, parent_issue_url="ignored"),
                        github_issue(7, milestone=8, total=1), github_issue(8, total=1),
                        github_issue(18, total=1), github_issue(20, parent_issue_id=1234),
                        github_issue(30, pull_request={})], ""
            return [github_issue(1, state="closed", milestone=1), github_issue(2, state="closed", milestone=1),
                    github_issue(3, state="closed", milestone=1),
                    github_issue(10, milestone=1, total=4), github_issue(12, milestone=1, total=2),
                    github_issue(4, milestone=1, blocked=2)], \
                f'<{API}/repos/{repo}/issues?page=2>; rel="next"'
        if endpoint == "milestones":
            return ([{"number": 1, "state": "open"}, {"number": 2, "state": "closed"}]
                    if nested and repo == DASHBOARD else []), ""
        if endpoint == "issues/10/sub_issues":
            return ([github_issue(1), github_issue(12), github_issue(4)] if "page=2" in urlsplit(url).query
                    else [github_issue(1), github_issue(6)]), (
                "" if "page=2" in urlsplit(url).query else f'<{API}/repos/{repo}/issues/10/sub_issues?page=2>; rel="next"')
        if endpoint == "issues/12/sub_issues":
            return [github_issue(2), github_issue(3)], ""
        if endpoint == "issues/7/sub_issues":
            return [github_issue(8)], ""
        if endpoint == "issues/8/sub_issues":
            return [github_issue(7)], ""
        if endpoint == "issues/18/sub_issues":
            return [github_issue(6, MEALS)], ""
        if endpoint == "issues/20/parent":
            return github_issue(300), ""
        if endpoint == "issues/6/parent":
            return github_issue(10), ""
        if endpoint == "pulls":
            return [{"number": 30, "state": "closed"}], ""
        if endpoint == "actions/runs":
            return {"workflow_runs": [{"id": 11, "status": "completed", "conclusion": "success"}]}, ""
        if endpoint.endswith("/parent"):
            raise HTTPError(url, 404, "synthetic missing parent", {}, None)
        raise AssertionError(endpoint)


def seed_evidence(db):
    def emit(kind, issue, state=None, time="10:00:00", project=DASHBOARD, **fields):
        orchestration(db, "fixture", "log", dict(event=kind, project=project, issue=issue,
                      timestamp=f"2026-12-20T{time}Z", state=state, **fields))

    with db:
        db.execute("INSERT INTO sources(source,kind,checked,succeeded) VALUES(?,?,?,?)",
                   ("fixture", "orchestration", "2026-12-20T10:05:00Z", "2026-12-20T10:05:00Z"))
        for issue, pr, state, time in DELIVERIES:
            emit("historical milestone", issue, state, time, pr=pr)
        emit("historical milestone", 1, "verified", "03:43:14", pr=8)
        emit("ci", 4, "success", "09:20:00", pr=12)
        emit("test", 5, "verified")
        emit("retry", 3, "started", attempt=2)
        emit("post_merge_verified", 3, "passed", time="10:01:00", pr=11, attempt=2)
        emit("post_merge_verification", 20, "failed", pr=20)
        emit("hold_started", 4, time="09:02:00", hold_type="merge", cause="developer_hold")
        orchestration(db, "fixture", "log", dict(event_type="coordinator_handoff", project=DASHBOARD,
                      issue=4, timestamp="2026-12-20T09:43:48Z", state="verified", pr=12))
        emit("queued", 6, "queued", project="meal_tracker")
        emit("started", 6, "implementation", attempt=1)
        emit("retry", 99, "queued", attempt=2)
