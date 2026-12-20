"""Scheduled GitHub reads and atomic publication of sanitized repository snapshots."""
import json
import re
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .fields import identifier, number, obj, timestamp
from .github import synchronize

API = "https://api.github.com"
MAX_PAGES = 100
MAX_RELATIONSHIP_REQUESTS = 500


def repository(value):
    safe = identifier(value)
    if safe and re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", safe):
        if safe.split("/")[1] not in (".", ".."):
            return safe


def api_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme, parsed.netloc) != ("https", "api.github.com"):
        raise ValueError("unexpected GitHub API origin")
    return url


class GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, api_url(newurl))


class GitHub:
    def __init__(self, token):
        self.headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            self.headers["Authorization"] = "Bearer " + token
        self.open = build_opener(GitHubRedirect()).open

    def read(self, url):
        with self.open(Request(api_url(url), headers=self.headers), timeout=20) as response:
            return json.load(response), response.headers.get("Link", "")

    def pages(self, url, key=None, read=None):
        read = read or self.read
        visited = set()
        while url:
            url = api_url(url)
            if url in visited or len(visited) >= MAX_PAGES:
                raise ValueError("incomplete GitHub pagination")
            visited.add(url)
            data, links = read(url)
            page = obj(data).get(key) if key else data
            if not isinstance(page, list) or any(not isinstance(row, dict) for row in page):
                raise ValueError("invalid GitHub page")
            yield from page
            next_link = re.search(r'<([^<>]+)>\s*;\s*rel="next"(?:\s*[,;]|\s*$)', links)
            url = urljoin(url, next_link[1]) if next_link else None


def issue_ref(item):
    """Use the REST repository URL and issue number as the relationship identity."""
    row = obj(item)
    url = row.get("repository_url")
    repo = repository(url[len(API + "/repos/"):]) if isinstance(url, str) and url.startswith(API + "/repos/") else None
    if repo and number(row.get("number")) and "pull_request" not in row:
        return {"project": repo, "number": row["number"]}


def unique(rows):
    by_number = {}
    for row in rows:
        key = number(row.get("number"))
        if not key or row.get("state") not in ("open", "closed"):
            raise ValueError("invalid GitHub issue or milestone")
        before = by_number.get(key, {})
        if (timestamp(row.get("updated_at")) or "") >= (timestamp(before.get("updated_at")) or ""):
            by_number[key] = row
    return by_number


def collect_repository(client, repo, previous):
    base = API + "/repos/" + repo + "/"
    raw = unique(row for row in client.pages(base + "issues?state=all&per_page=100")
                 if "pull_request" not in row)
    milestones = unique(client.pages(base + "milestones?state=all&per_page=100"))
    requests = 0

    def relationship_read(url):
        nonlocal requests
        requests += 1
        if requests > MAX_RELATIONSHIP_REQUESTS:
            raise ValueError("incomplete GitHub relationship collection")
        return client.read(url)

    issues = {}
    listed_children = set()
    for key, row in raw.items():
        total = number(obj(row.get("sub_issues_summary")).get("total"))
        old = previous.get(key, {})
        children = {}
        if total or (total is None and (old.get("children") or old.get("sub_issue_total"))):
            url = base + f"issues/{key}/sub_issues?per_page=100"
            for child in client.pages(url, read=relationship_read):
                ref = issue_ref(child)
                if not ref:
                    raise ValueError("invalid GitHub sub-issue")
                identity = (ref["project"].lower(), ref["number"])
                children[identity] = ref
                listed_children.add(identity)
        issues[key] = dict(
            number=key, state=row["state"], updated_at=timestamp(row.get("updated_at")),
            milestone=number(obj(row.get("milestone")).get("number")) or None,
            sub_issue_total=total, children=list(children.values()),
            blocked_by=number(obj(row.get("issue_dependencies_summary")).get("blocked_by")),
        )
    for key, row in raw.items():
        # GitHub usually omits a parent pointer. Parent-side lists cover known
        # features. Resolve explicit hints and previously resolved external links.
        old = previous.get(key, {})
        hinted = any(row.get(field) for field in ("parent_issue_id", "parent_issue_url", "parent"))
        if not hinted and ((repo.lower(), key) in listed_children or not old.get("parent")):
            continue
        try:
            parent, _ = relationship_read(base + f"issues/{key}/parent")
        except HTTPError as exc:
            if exc.code != 404:
                raise
            issues[key]["parent_absent"] = True
            continue
        ref = issue_ref(parent)
        if not ref:
            raise ValueError("invalid GitHub parent issue")
        issues[key]["parent"] = ref

    data = {
        "project": repo, "issues": list(raw.values()), "milestones": list(milestones.values()),
        "prs": list(client.pages(base + "pulls?state=all&per_page=100")),
        "ci": list(client.pages(base + "actions/runs?per_page=100", "workflow_runs")),
    }
    metadata = {
        "issues": list(issues.values()),
        "milestones": [{"number": key, "state": row["state"], "updated_at": timestamp(row.get("updated_at"))}
                       for key, row in milestones.items()],
    }
    return data, metadata


def sync_repositories(db, repos, token, now, client=None):
    client = client or GitHub(token)
    failures = []
    seen = set()
    for name in repos:
        repo = repository(name)
        if not repo:
            failures.append("InvalidRepository")
            continue
        if repo.lower() in seen:
            continue
        seen.add(repo.lower())
        old = db.execute("SELECT metadata FROM github_project_sync WHERE project=?", (repo,)).fetchone()
        previous = {row["number"]: row for row in json.loads(old[0])["issues"]} if old and old[0] else {}
        try:
            data, metadata = collect_repository(client, repo, previous)
            checked = now()
            with db:
                synchronize(db, data)
                db.execute("""INSERT INTO github_project_sync VALUES(?,?,?,NULL,?)
                              ON CONFLICT(project) DO UPDATE SET checked=excluded.checked,
                              succeeded=excluded.succeeded, error=NULL, metadata=excluded.metadata""",
                           (repo, checked, checked, json.dumps(metadata, separators=(",", ":"))))
        except Exception as exc:
            error = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            failures.append(error)
            with db:
                db.execute("""INSERT INTO github_project_sync VALUES(?,?,NULL,?,NULL)
                              ON CONFLICT(project) DO UPDATE SET checked=excluded.checked, error=excluded.error""",
                           (repo, now(), error))
    return ", ".join(sorted(set(failures))) or None
