"""Read-only HTTP interface over the D01 SQLite history store."""
import asyncio
import os
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

DB = os.getenv("DASHBOARD_DB", "/data/history.sqlite")
STATE = os.getenv("DASHBOARD_STATE", "/inputs/state")
ARTIFACTS = os.getenv("DASHBOARD_ARTIFACTS", "/inputs/artifacts")
SOURCE_DB = os.getenv("DASHBOARD_SOURCE_DB", "/projection/history.sqlite")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
if not GITHUB_TOKEN and os.getenv("GITHUB_TOKEN_FILE"):
    try: GITHUB_TOKEN = Path(os.environ["GITHUB_TOKEN_FILE"]).read_text().strip()
    except OSError: GITHUB_TOKEN = None
GITHUB_REPOS = [x.strip() for x in os.getenv("GITHUB_REPOS", "").split(",") if x.strip()]
LOCK = threading.Lock()
refresh = {"running": False, "started_at": None, "finished_at": None, "local_success": None, "github_success": None, "error": None}


def now():
    return datetime.now(timezone.utc).isoformat()


def query(sql, args=()):
    if not Path(DB).is_file():
        return []
    db = sqlite3.connect("file:" + str(Path(DB).resolve()) + "?mode=ro", uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in db.execute(sql, args)]
    finally:
        db.close()


def collect(include_github=True):
    from history.collector import connect, reconcile
    acquired = LOCK.acquire(blocking=False)
    if not acquired:
        return
    db = None
    errors = []
    try:
        Path(DB).parent.mkdir(parents=True, exist_ok=True)
        db = connect(DB)
        refresh.update(running=True, started_at=now(), error=None)
        try:
            if Path(SOURCE_DB).is_file():
                source_uri = "file:" + str(Path(SOURCE_DB).resolve()) + "?mode=ro"
                db.execute("ATTACH DATABASE ? AS projection", (source_uri,))
                for table in ("sources","events","agent_runs","sessions","work","evidence","capacity","agent_usage","holds","github","run_sessions"):
                    columns = [x[1] for x in db.execute("PRAGMA table_info("+table+")")]
                    cols=','.join('"'+c+'"' for c in columns)
                    db.execute("INSERT OR IGNORE INTO main."+table+" ("+cols+") SELECT "+cols+" FROM projection."+table)
                db.execute("DETACH DATABASE projection")
                refresh["local_success"] = now()
            else:
                count = reconcile(db, STATE, ARTIFACTS)
                if count: errors.append("local collection reported source errors")
                else: refresh["local_success"] = now()
        except Exception as exc:
            errors.append("local collection failed: " + type(exc).__name__)
        try:
            if include_github and GITHUB_REPOS:
                from history.github import synchronize
                from urllib.request import Request, urlopen
                import json
                headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
                if GITHUB_TOKEN: headers["Authorization"] = "Bearer " + GITHUB_TOKEN
                with db:
                    for repo in GITHUB_REPOS:
                        data = {"project": repo}
                        for key, endpoint in (("issues", "issues?state=all&per_page=100"), ("milestones", "milestones?state=all&per_page=100"), ("prs", "pulls?state=all&per_page=100")):
                            items = []
                            url = "https://api.github.com/repos/" + repo + "/" + endpoint
                            while url:
                                req = Request(url, headers=headers)
                                with urlopen(req, timeout=20) as response:
                                    page = json.load(response)
                                    link = response.headers.get("Link", "")
                                items.extend(page)
                                url = next((part.split(";",1)[0].strip()[1:-1] for part in link.split(",") if 'rel="next"' in part), None)
                            if key == "issues": items = [x for x in items if "pull_request" not in x]
                            data[key] = items
                        runs = []
                        url = "https://api.github.com/repos/" + repo + "/actions/runs?per_page=100"
                        while url:
                            req = Request(url, headers=headers)
                            with urlopen(req, timeout=20) as response:
                                page = json.load(response); link = response.headers.get("Link", "")
                            runs.extend(page.get("workflow_runs", []))
                            url = next((part.split(";",1)[0].strip()[1:-1] for part in link.split(",") if 'rel="next"' in part), None)
                        data["ci"] = [{"id":x["id"],"status":x["status"],"conclusion":x.get("conclusion"),"head_sha":x.get("head_sha"),"updated_at":x.get("updated_at")} for x in runs]
                        synchronize(db, data)
                refresh["github_success"] = now()
        except Exception as exc:
            errors.append("GitHub collection failed: " + type(exc).__name__)
        refresh.update(error="; ".join(errors) or None, finished_at=now())
    finally:
        if db is not None: db.close()
        if acquired: LOCK.release()
        refresh["running"] = False


async def scheduled():
    github_due = 0
    while True:
        github_due += 20
        await asyncio.to_thread(collect, github_due >= 300)
        if github_due >= 300: github_due = 0
        await asyncio.sleep(20)


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(scheduled())
    try:
        yield
    finally:
        task.cancel()
        try: await task
        except asyncio.CancelledError: pass

app = FastAPI(title="Codex read-only dashboard", lifespan=lifespan)

@app.get("/health")
def health():
    return {"status": "ok" if Path(DB).is_file() else "starting", "database_present": Path(DB).is_file(), "at": now()}

@app.get("/api/refresh")
def refresh_status():
    return dict(refresh)

@app.post("/api/refresh")
def refresh_now():
    if not refresh["running"]:
        threading.Thread(target=collect, daemon=True).start()
    return dict(refresh)

@app.get("/api/state")
def state(project: Optional[str] = None, feature: Optional[str] = None, issue: Optional[int] = None):
    rows = query("SELECT project,issue,revision,pr,sha,state,at,run_id,attempt,role,model,session FROM job_state")
    if feature:
        scoped = {x["issue"] for x in query("SELECT DISTINCT e.issue FROM work w JOIN events e ON e.id=w.event WHERE w.kind='feature' AND w.value=?", (feature,))}
        rows = [r for r in rows if r["issue"] in scoped]
    return [r for r in rows if (not project or r["project"] == project) and (not issue or r["issue"] == issue)]

@app.get("/api/history")
def history(project: Optional[str] = None, issue: Optional[int] = None, feature: Optional[str] = None, limit: int = 500):
    sql = "SELECT DISTINCT e.id,e.kind,e.at,e.origin,e.project,e.issue,e.revision,e.pr,e.sha,e.session,e.run_id,e.attempt,e.role,e.state FROM events e"
    args = []
    if feature:
        sql += " JOIN work w ON w.event=e.id AND w.kind='feature' AND w.value=?"
        args.append(feature)
    sql += " WHERE (? IS NULL OR e.project=?) AND (? IS NULL OR e.issue=?) ORDER BY e.at DESC LIMIT ?"
    args += [project, project, issue, issue, min(limit,2000)]
    return query(sql, args)

@app.get("/api/capacity")
def capacity(project: Optional[str] = None, issue: Optional[int] = None, feature: Optional[str] = None):
    sql = "SELECT c.* FROM capacity c JOIN events e ON e.id=c.event"
    args = []
    if feature:
        sql += " JOIN work w ON w.event=e.id AND w.kind='feature' AND w.value=?"
        args.append(feature)
    sql += " WHERE (? IS NULL OR e.project=?) AND (? IS NULL OR e.issue=?) ORDER BY c.sampled_at DESC LIMIT 500"
    args += [project, project, issue, issue]
    samples = query(sql,args)
    return {"samples": samples, "freshness": freshness("capacity"), "unknown": not bool(samples)}

@app.get("/api/freshness")
def freshness(kind: Optional[str] = None):
    rows = query("SELECT kind,checked,succeeded,error FROM sources WHERE (? IS NULL OR kind=?) ORDER BY checked DESC", (kind,kind))
    return [{**x,"age_seconds": max(0,int((datetime.now(timezone.utc)-datetime.fromisoformat(x["checked"].replace('Z','+00:00'))).total_seconds())) if x["checked"] else None, "stale": not x["checked"] or (datetime.now(timezone.utc)-datetime.fromisoformat(x["checked"].replace('Z','+00:00'))).total_seconds()>300} for x in rows]

@app.get("/api/agents")
def agents(project: Optional[str] = None, feature: Optional[str] = None, issue: Optional[int] = None):
    runs = query("SELECT * FROM runs")
    work = query("SELECT run_id,project,kind,value FROM run_work")
    mapped = {}
    for w in work: mapped.setdefault(w["run_id"], []).append(w)
    chosen = set()
    feature_ids = {w["run_id"] for w in work if w["kind"] == "feature" and w["value"] == feature} if feature else None
    for r in runs:
        items = mapped.get(r["run_id"], [])
        if (not project or any(x["project"] == project for x in items)) and (not issue or any(x["kind"] == "issue" and x["value"] == str(issue) for x in items)) and (feature is None or r["run_id"] in feature_ids):
            chosen.add(r["run_id"])
    by_id = {r["run_id"]:r for r in runs}
    context = set()
    for run_id in tuple(chosen):
        parent = by_id.get(run_id, {}).get("parent_run_id")
        depth = 0
        while parent and parent in by_id and parent not in chosen and depth < 3:
            context.add(parent); parent = by_id[parent].get("parent_run_id"); depth += 1
    result = []
    for r in runs:
        if r["run_id"] not in chosen and r["run_id"] not in context: continue
        result.append({**r, "work": mapped.get(r["run_id"],[]) if r["run_id"] in chosen else [], "context_only": r["run_id"] in context, "outside_filter": r["run_id"] in context})
    return result

if Path(__file__).with_name("ui").is_dir():
    if (Path(__file__).with_name("ui") / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=Path(__file__).with_name("ui") / "assets"), name="assets")
    @app.get("/")
    def index(): return FileResponse(Path(__file__).with_name("ui") / "index.html")
