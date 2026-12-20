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
from fastapi.responses import FileResponse, JSONResponse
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
refresh = {"running": False, "started_at": None, "finished_at": None, "local_success": None, "github_success": None, "local_error": None, "github_error": None, "error": None}


def now():
    return datetime.now(timezone.utc).isoformat()

def _age(value):
    if not value: return None
    return max(0, int((datetime.now(timezone.utc)-datetime.fromisoformat(value)).total_seconds()))


def query(sql, args=()):
    if not Path(DB).is_file():
        return []
    db = sqlite3.connect("file:" + str(Path(DB).resolve()) + "?mode=ro", uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in db.execute(sql, args)]
    finally:
        db.close()


def merge_projection(db, source_path):
    source_uri = "file:" + str(Path(source_path).resolve()) + "?mode=ro"
    db.execute("ATTACH DATABASE ? AS projection", (source_uri,))
    try:
        with db:
            columns = lambda table: [r[1] for r in db.execute("PRAGMA table_info(" + table + ")")]
            for table in ("sources", "events", "agent_runs", "sessions", "work", "evidence", "capacity", "agent_usage", "holds", "github", "run_sessions"):
                cols = columns(table)
                names = ",".join('"'+c+'"' for c in cols)
                keys = {"sources": ["source"], "events": ["id"], "agent_runs": ["run_id"], "sessions": ["session"], "work": ["event","project","kind","value"], "evidence": ["event","source"], "capacity": ["event","window"], "agent_usage": ["event","session"], "holds": ["event","kind","project","issue"], "github": ["project","kind","number"], "run_sessions": ["run_id","session"]}[table]
                mutable = {"sources", "events", "agent_runs", "sessions", "agent_usage", "github"}
                if table not in mutable:
                    sql = "INSERT OR IGNORE INTO main."+table+" ("+names+") SELECT "+names+" FROM projection."+table
                else:
                    updates = ",".join('"'+c+'"=excluded."'+c+'"' for c in cols if c not in keys)
                    predicate = ""
                    if table == "sources": predicate = " WHERE excluded.checked >= main.sources.checked"
                    elif table == "github": predicate = " WHERE excluded.updated_at IS NOT NULL AND (main.github.updated_at IS NULL OR excluded.updated_at >= main.github.updated_at)"
                    sql = "INSERT INTO main."+table+" ("+names+") SELECT "+names+" FROM projection."+table+" WHERE 1 ON CONFLICT ("+",".join('"'+k+'"' for k in keys)+") DO UPDATE SET "+updates+predicate
                db.execute(sql)
        db.execute("DETACH DATABASE projection")
    except Exception:
        if db.in_transaction: db.rollback()
        try: db.execute("DETACH DATABASE projection")
        except sqlite3.Error: pass
        raise


LOCAL_LOCK = threading.Lock()
GITHUB_LOCK = threading.Lock()
STATUS_LOCK = threading.Lock()
ACTIVE = set()

def _job_start(kind):
    with STATUS_LOCK:
        if not ACTIVE: refresh.update(started_at=now(), error=None)
        ACTIVE.add(kind); refresh["running"] = True

def _job_finish(kind, error=None, success_key=None, success_at=None):
    with STATUS_LOCK:
        refresh[kind + "_error"] = error
        if success_key and not error: refresh[success_key] = success_at or now()
        refresh["error"] = "; ".join(x for x in (refresh.get("local_error"),refresh.get("github_error")) if x) or None
        ACTIVE.discard(kind); refresh["running"] = bool(ACTIVE)
        if not ACTIVE: refresh["finished_at"] = now(); refresh["started_at"] = None

def collect(include_github=False):
    from history.collector import connect, reconcile
    if not LOCAL_LOCK.acquire(blocking=False): return
    _job_start("local")
    db = None
    try:
        Path(DB).parent.mkdir(parents=True, exist_ok=True)
        db = connect(DB)
        if Path(SOURCE_DB).is_file():
            merge_projection(db, SOURCE_DB)
            source_freshness = sqlite3.connect("file:"+str(Path(SOURCE_DB).resolve())+"?mode=ro",uri=True)
            try: observed = source_freshness.execute("SELECT max(checked) FROM sources WHERE succeeded IS NOT NULL AND error IS NULL").fetchone()[0]
            finally: source_freshness.close()
            if not observed: raise RuntimeError("projection has no successful source evidence")
            _job_finish("local", success_key="local_success", success_at=observed)
        else:
            count = reconcile(db, STATE, ARTIFACTS)
            if count: raise RuntimeError("source errors")
            _job_finish("local", success_key="local_success")
    except Exception as exc:
        _job_finish("local", "local collection failed: " + type(exc).__name__)
    finally:
        if db is not None: db.close()
        LOCAL_LOCK.release()

def collect_github():
    if not GITHUB_REPOS or not GITHUB_LOCK.acquire(blocking=False): return
    _job_start("github")
    db = None
    try:
        from history.collector import connect
        from history.github import synchronize
        from urllib.request import Request, urlopen
        import json
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if GITHUB_TOKEN: headers["Authorization"] = "Bearer " + GITHUB_TOKEN
        if not Path(DB).is_file():
            initializer = connect(DB); initializer.close()
        db = sqlite3.connect(DB, timeout=20)
        with db:
            for repo in GITHUB_REPOS:
                data = {"project": repo}
                for key, endpoint in (("issues", "issues?state=all&per_page=100"), ("milestones", "milestones?state=all&per_page=100"), ("prs", "pulls?state=all&per_page=100")):
                    items=[]; url="https://api.github.com/repos/"+repo+"/"+endpoint
                    while url:
                        with urlopen(Request(url,headers=headers),timeout=20) as response:
                            page=json.load(response); link=response.headers.get("Link","")
                        items.extend(page); url=next((x.split(";",1)[0].strip()[1:-1] for x in link.split(",") if 'rel="next"' in x),None)
                    if key=="issues": items=[x for x in items if "pull_request" not in x]
                    data[key]=items
                runs=[];url="https://api.github.com/repos/"+repo+"/actions/runs?per_page=100"
                while url:
                    with urlopen(Request(url,headers=headers),timeout=20) as response:
                        page=json.load(response);link=response.headers.get("Link","")
                    runs.extend(page.get("workflow_runs",[]));url=next((x.split(";",1)[0].strip()[1:-1] for x in link.split(",") if 'rel="next"' in x),None)
                data["ci"]=[{"id":x["id"],"status":x["status"],"conclusion":x.get("conclusion"),"head_sha":x.get("head_sha"),"updated_at":x.get("updated_at")} for x in runs]
                synchronize(db,data)
        _job_finish("github",success_key="github_success")
    except Exception as exc:
        _job_finish("github","GitHub collection failed: "+type(exc).__name__)
    finally:
        if db is not None: db.close()
        GITHUB_LOCK.release()


async def scheduled_local():
    while True:
        await asyncio.to_thread(collect)
        await asyncio.sleep(20)

async def scheduled_github():
    while True:
        await asyncio.to_thread(collect_github)
        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(_app):
    from history.collector import connect
    Path(DB).parent.mkdir(parents=True, exist_ok=True)
    initializer=connect(DB); initializer.close()
    tasks = [asyncio.create_task(scheduled_local()), asyncio.create_task(scheduled_github())]
    try:
        yield
    finally:
        for task in tasks: task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="Codex read-only dashboard", lifespan=lifespan)

@app.get("/health")
def health():
    try:
        rows = query("SELECT count(*) AS n, max(checked) AS checked FROM sources WHERE succeeded IS NOT NULL AND error IS NULL")
        usable = Path(DB).is_file() and bool(rows) and rows[0]["n"] > 0 and rows[0]["checked"] is not None
    except Exception:
        usable = False
    local_age = _age(refresh["local_success"])
    github_age = _age(refresh["github_success"]) if GITHUB_REPOS else 0
    healthy = usable and local_age is not None and local_age <= 60 and github_age is not None and github_age <= 600 and not refresh["local_error"] and not refresh["github_error"]
    return JSONResponse({"status": "ok" if healthy else "degraded", "database_present": Path(DB).is_file(), "local_age_seconds": local_age, "github_age_seconds": github_age, "error": refresh["error"], "at": now()}, status_code=200 if healthy else 503)

@app.get("/api/refresh")
def refresh_status():
    return dict(refresh)

@app.post("/api/refresh")
def refresh_now():
    threading.Thread(target=collect, daemon=True).start()
    if GITHUB_REPOS: threading.Thread(target=collect_github, daemon=True).start()
    return dict(refresh)

@app.get("/api/state")
def state(project: Optional[str] = None, feature: Optional[str] = None, issue: Optional[int] = None):
    rows = query("SELECT project,issue,revision,pr,sha,state,at,run_id,attempt,role,model,session FROM job_state")
    if feature:
        scoped = {(x["project"],x["issue"]) for x in query("SELECT DISTINCT e.project,e.issue FROM work w JOIN events e ON e.id=w.event WHERE w.kind='feature' AND w.value=?", (feature,))}
        rows = [r for r in rows if (r["project"],r["issue"]) in scoped]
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
    latest = query("SELECT max(c.sampled_at) AS observed_at FROM capacity c JOIN events e ON e.id=c.event" + (" JOIN work w ON w.event=e.id AND w.kind='feature' AND w.value=?" if feature else "") + " WHERE (? IS NULL OR e.project=?) AND (? IS NULL OR e.issue=?)", ([feature] if feature else [])+[project,project,issue,issue])
    observed = latest[0]["observed_at"] if latest else None
    age = max(0,int((datetime.now(timezone.utc)-datetime.fromisoformat(observed.replace('Z','+00:00'))).total_seconds())) if observed else None
    return {"samples": samples, "freshness": {"observed_at": observed, "age_seconds": age, "stale": age is None or age > 600}, "unknown": not bool(samples)}

@app.get("/api/freshness")
def freshness(kind: Optional[str] = None):
    rows = query("SELECT kind,checked,succeeded,error FROM sources WHERE (? IS NULL OR kind=?) ORDER BY checked DESC", (kind,kind))
    return [{**x,"age_seconds": max(0,int((datetime.now(timezone.utc)-datetime.fromisoformat(x["checked"].replace('Z','+00:00'))).total_seconds())) if x["checked"] else None, "stale": not x["checked"] or (datetime.now(timezone.utc)-datetime.fromisoformat(x["checked"].replace('Z','+00:00'))).total_seconds()>300} for x in rows]

@app.get("/api/agents")
def agents(project: Optional[str] = None, feature: Optional[str] = None, issue: Optional[int] = None):
    runs = query("SELECT * FROM runs")
    work = query("SELECT run_id,project,kind,value FROM run_work")
    sessions = query("SELECT session,channel,parent_session,created_at,last_activity FROM sessions")
    statuses = {x["session"]: x for x in query("SELECT * FROM session_status")}
    links = query("SELECT run_id,session FROM run_sessions")
    mapped = {}
    for w in work: mapped.setdefault(w["run_id"], []).append(w)
    sessions_by_run = {}
    for link in links: sessions_by_run.setdefault(link["run_id"], []).append(link["session"])
    session_by_id = {x["session"]: x for x in sessions}
    chosen = set()
    unfiltered = not project and not feature and issue is None
    if feature and not project:
        raise HTTPException(status_code=422, detail="feature scope requires project")
    for r in runs:
        items = mapped.get(r["run_id"], [])
        if unfiltered:
            # The global overview includes all explicit runs and standalone sessions.
            chosen.add(r["run_id"])
            continue
        associated_project = [x for x in items if project is None or x["project"] == project]
        has_feature = feature is None or any(x["kind"] == "feature" and x["value"] == feature for x in associated_project)
        has_issue = issue is None or any(x["kind"] == "issue" and x["value"] == str(issue) for x in associated_project)
        if has_feature and has_issue and associated_project:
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
        run_id = r["run_id"]
        if run_id not in chosen and run_id not in context: continue
        session_ids = sessions_by_run.get(run_id, [])
        if r.get("standalone_session") and r["standalone_session"] not in session_ids:
            session_ids = [r["standalone_session"], *session_ids]
        session_details = []
        for session_id in session_ids:
            record = session_by_id.get(session_id, {"session": session_id})
            latest = query("SELECT kind,at,model,effort,role FROM events WHERE session=? ORDER BY at DESC,rowid DESC LIMIT 1", (session_id,))
            detail = {**record, **statuses.get(session_id, {}), "session": session_id}
            if latest: detail.update({"last_event": latest[0]["kind"], "last_observation": latest[0]["at"], "model": latest[0]["model"], "reasoning_effort": latest[0]["effort"], "role": latest[0]["role"]})
            session_details.append(detail)
        run_work = mapped.get(run_id, []) if run_id in chosen else []
        visible_work = [x for x in run_work if not project or x["project"] == project]
        primary_session = session_details[0] if len(session_details) == 1 else {}
        result.append({**r, "session": session_ids[0] if len(session_ids) == 1 else None,
                       "sessions": session_details, "lifecycle_status": primary_session.get("lifecycle_status", "unknown"),
                       "model": primary_session.get("model"), "reasoning_effort": primary_session.get("reasoning_effort"),
                       "last_observation": primary_session.get("last_observation"), "elapsed_seconds": primary_session.get("elapsed_seconds"),
                       "work": visible_work,
                       "project": next((x["project"] for x in visible_work), None),
                       "issue": next((int(x["value"]) for x in visible_work if x["kind"] == "issue" and x["value"].isdigit()), None),
                       "context_only": run_id in context, "outside_filter": run_id in context})
    return result

if Path(__file__).with_name("ui").is_dir():
    if (Path(__file__).with_name("ui") / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=Path(__file__).with_name("ui") / "assets"), name="assets")
    @app.get("/")
    def index(): return FileResponse(Path(__file__).with_name("ui") / "index.html")
