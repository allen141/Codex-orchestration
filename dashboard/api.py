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
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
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


def collect():
    from history.collector import connect, reconcile
    Path(DB).parent.mkdir(parents=True, exist_ok=True)
    db = connect(DB)
    acquired = LOCK.acquire(blocking=False)
    if not acquired:
        db.close()
        return
    errors = []
    try:
        refresh.update(running=True, started_at=now(), error=None)
        try:
            count = reconcile(db, STATE, ARTIFACTS)
            if count:
                errors.append("local collection reported source errors")
            else:
                refresh["local_success"] = now()
        except Exception as exc:
            errors.append("local collection failed: " + type(exc).__name__)
        try:
            if GITHUB_REPOS:
                if not GITHUB_TOKEN:
                    raise RuntimeError("GitHub token unavailable")
                from history.github import synchronize
                from urllib.request import Request, urlopen
                import json
                headers = {"Accept": "application/vnd.github+json", "Authorization": "Bearer " + GITHUB_TOKEN, "X-GitHub-Api-Version": "2022-11-28"}
                with db:
                    for repo in GITHUB_REPOS:
                        data = {"project": repo}
                        for key, endpoint in (("issues", "issues?state=all&per_page=100"), ("milestones", "milestones?state=all&per_page=100"), ("prs", "pulls?state=all&per_page=100")):
                            req = Request("https://api.github.com/repos/" + repo + "/" + endpoint, headers=headers)
                            with urlopen(req, timeout=20) as response:
                                items = json.load(response)
                            if key == "issues": items = [x for x in items if "pull_request" not in x]
                            data[key] = items
                        synchronize(db, data)
                refresh["github_success"] = now()
        except Exception as exc:
            errors.append("GitHub collection failed: " + type(exc).__name__)
        refresh.update(error="; ".join(errors) or None, finished_at=now())
    finally:
        if acquired: LOCK.release()
        db.close()
        refresh["running"] = False


async def scheduled():
    while True:
        await asyncio.to_thread(collect)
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
def capacity():
    return {"samples": query("SELECT * FROM capacity ORDER BY sampled_at DESC LIMIT 500"), "freshness": query("SELECT kind,checked,succeeded,error FROM sources WHERE kind='capacity' ORDER BY checked DESC LIMIT 1")}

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
        if (not project or any(x["project"] == project for x in items)) and (not issue or any(x["kind"] == "issue" and x["value"] == str(issue) for x in items)) and (not feature_ids or r["run_id"] in feature_ids):
            chosen.add(r["run_id"])
    result = []
    for r in runs:
        if r["run_id"] not in chosen: continue
        result.append({**r, "work": mapped.get(r["run_id"], []), "outside_filter": bool(r["parent_run_id"] and r["parent_run_id"] not in chosen)})
    return result

if Path(__file__).with_name("ui").is_dir():
    app.mount("/static", StaticFiles(directory=Path(__file__).with_name("ui")), name="static")
    @app.get("/")
    def index(): return FileResponse(Path(__file__).with_name("ui") / "index.html")
