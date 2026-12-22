"""Read-only HTTP interface over the D01 SQLite history store."""
import asyncio
import hashlib
import json
import os
import sqlite3
import threading
import time
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
import agent_details
import direct_history
import direct_projects
from history.attribution import ATTRIBUTION_CONFLICT, reconcile_run_sessions

DB = os.getenv("DASHBOARD_DB", "/data/history.sqlite")
STATE = os.getenv("DASHBOARD_STATE", "/inputs/state")
ARTIFACTS = os.getenv("DASHBOARD_ARTIFACTS", "/inputs/artifacts")
SOURCE_DB = os.getenv("DASHBOARD_SOURCE_DB", "/projection/history.sqlite")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
if not GITHUB_TOKEN and os.getenv("GITHUB_TOKEN_FILE") and os.getenv("LIVE_OVERVIEW") != "1" and os.getenv("HISTORICAL_PREVIEW") != "1":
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
            target_columns = lambda table: [r[0] for r in db.execute("SELECT name FROM pragma_table_info(?, 'main')", (table,))]
            source_columns = lambda table: [r[0] for r in db.execute("SELECT name FROM pragma_table_info(?, 'projection')", (table,))]
            keys_by_table = {"sources": ["source"], "events": ["id"], "agent_runs": ["run_id"], "sessions": ["session"],
                "work": ["event", "project", "kind", "value"], "evidence": ["event", "source"],
                "capacity": ["event", "window"], "agent_usage": ["event", "session"],
                "holds": ["event", "kind", "project", "issue"], "github": ["project", "kind", "number"],
                "event_session_attribution": ["event"], "run_sessions": ["run_id", "session"]}
            mutable = {"sources", "events", "agent_runs", "sessions", "agent_usage", "github"}
            source_tables = {r[0] for r in db.execute("SELECT name FROM projection.sqlite_master WHERE type='table'")}
            for table, keys in keys_by_table.items():
                if table not in source_tables: continue
                target = target_columns(table)
                source = set(source_columns(table))
                if not target or not set(keys).issubset(source):
                    continue
                names = ",".join('"'+c+'"' for c in target)
                values = ",".join('"'+c+'"' if c in source else "NULL" for c in target)
                if table == "event_session_attribution":
                    db.execute("INSERT INTO main."+table+" ("+names+") SELECT "+values+
                               " FROM projection."+table+" WHERE 1 " + ATTRIBUTION_CONFLICT)
                    continue
                if table not in mutable:
                    db.execute("INSERT OR IGNORE INTO main."+table+" ("+names+") SELECT "+values+" FROM projection."+table)
                    continue
                updates = []
                for column in target:
                    if column in keys: continue
                    if table in ("events", "github") and column == "branch":
                        continue
                    else:
                        updates.append('"'+column+'"=excluded."'+column+'"')
                predicate = ""
                if table == "sources": predicate = " WHERE excluded.checked >= main.sources.checked"
                elif table == "github": predicate = " WHERE excluded.updated_at IS NOT NULL AND (main.github.updated_at IS NULL OR excluded.updated_at >= main.github.updated_at)"
                elif table == "agent_runs":
                    updates = ['"'+c+'"=coalesce(main.agent_runs."'+c+'",excluded."'+c+'")'
                               for c in target if c not in keys]
                elif table == "sessions":
                    updates = [
                        '"channel"=coalesce(main.sessions."channel",excluded."channel")',
                        '"parent_session"=coalesce(main.sessions."parent_session",excluded."parent_session")',
                        '"created_at"=coalesce(main.sessions."created_at",excluded."created_at")',
                        '"last_activity"=CASE WHEN main.sessions."last_activity" IS NULL OR '
                        'excluded."last_activity" > main.sessions."last_activity" '
                        'THEN excluded."last_activity" ELSE main.sessions."last_activity" END',
                    ]
                filter_null_sessions = " AND session IS NOT NULL" if table == "sessions" else ""
                db.execute("INSERT INTO main."+table+" ("+names+") SELECT "+values+" FROM projection."+table+
                           " WHERE 1"+filter_null_sessions+" ON CONFLICT ("+",".join('"'+k+'"' for k in keys)+") DO UPDATE SET "+",".join(updates)+predicate)
                if table in ("events", "github") and "branch" in target and "branch" in source:
                    match = " AND ".join('src."'+k+'"=main."'+table+'"."'+k+'"' for k in keys)
                    branch_guard = " AND src.\"branch\" IS NOT NULL"
                    if table == "github":
                        branch_guard += " AND src.\"updated_at\" IS NOT NULL AND (main.github.updated_at IS NULL OR src.\"updated_at\">=main.github.updated_at)"
                    db.execute("UPDATE main."+table+" SET branch=(SELECT src.\"branch\" FROM projection."+table+" src WHERE "+match+") WHERE EXISTS (SELECT 1 FROM projection."+table+" src WHERE "+match+branch_guard+")")
            # Membership is derived from the combined evidence. An older
            # projector may still publish stale links and usage assignments.
            reconcile_run_sessions(db)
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
    if _direct_mode():
        yield
        return
    from history.collector import connect
    Path(DB).parent.mkdir(parents=True, exist_ok=True)
    initializer=connect(DB); initializer.close()
    tasks = [asyncio.create_task(scheduled_local()), asyncio.create_task(scheduled_github())]
    try:
        yield
    finally:
        for task in tasks: task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _direct_mode():
    return os.getenv("HISTORICAL_PREVIEW") == "1" or os.getenv("LIVE_OVERVIEW") == "1"


app = FastAPI(title="Codex read-only dashboard", lifespan=lifespan)


@app.middleware("http")
async def direct_routes(request: Request, call_next):
    path = request.url.path
    if os.getenv("HISTORICAL_PREVIEW") == "1":
        allowed = path in ("/", "/health", "/api/historical/overview", "/api/direct/agents", "/api/direct/history", "/api/direct/projects", "/api/direct/capacity", "/api/view-mode") or path.startswith("/assets/")
        if request.method not in ("GET", "HEAD") or not allowed:
            response = JSONResponse({"detail": "Not available in historical preview"}, status_code=404)
        elif path == "/" and "historical" not in request.query_params:
            response = RedirectResponse("/?historical=1")
        else:
            response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    # The live direct mode must not reach the legacy stores or collector routes.
    if _direct_mode() and path.startswith("/api/"):
        allowed = {"/api/historical/overview", "/api/live/overview", "/api/direct/agents", "/api/direct/history", "/api/direct/projects", "/api/direct/capacity", "/api/view-mode"}
        if request.method != "GET" or path not in allowed:
            return JSONResponse({"detail": "Route unavailable in direct Overview mode"}, status_code=404)
    return await call_next(request)


@app.get("/api/view-mode")
def view_mode():
    return {"mode": "historical" if os.getenv("HISTORICAL_PREVIEW") == "1" else
            "live" if os.getenv("LIVE_OVERVIEW") == "1" else "legacy"}


def _read_assignment_records(paths):
    records = []
    for path in paths:
        try:
            with path.open() as handle:
                records.append(json.load(handle))
        except (OSError, ValueError):
            continue
    return records


def _historical_assignment(thread_id, cutoff, records=None):
    """Return only time-bounded role/issue links for an allowlisted thread."""
    root = Path(STATE)
    latest = None
    assignments = set()

    def record(observed, role, issue):
        nonlocal latest
        if latest is None or observed > latest:
            latest = observed
            assignments.clear()
        if observed == latest:
            assignments.add((role, issue if isinstance(issue, int) else None))

    def walk(value):
        if isinstance(value, dict):
            observed = None
            for key in ("started_at", "requested_at", "at"):
                candidate = value.get(key)
                if isinstance(candidate, str):
                    try: observed = datetime.fromisoformat(candidate.replace("Z", "+00:00")); break
                    except ValueError: pass
            if observed and observed.tzinfo is not None and observed <= cutoff:
                role = value.get("role")
                issue = value.get("issue")
                linked = value.get("thread_id") == thread_id or value.get("worker_session_id") == thread_id
                if linked and role:
                    record(observed, str(role), issue)
                if value.get("reviewer_session_id") == thread_id:
                    record(observed, "independent_review", issue)
                if value.get("coordinator_session_id") == thread_id:
                    record(observed, "coordinator", None)
            for child in value.values(): walk(child)
        elif isinstance(value, list):
            for child in value: walk(child)
    if records is None:
        records = _read_assignment_records((root / "codex_orchestration-5.json", root / "coordinator.json"))
    for value in records:
        walk(value)
    # Equally recent contradictory roles cannot establish a classification.
    # Agreement on a role can still leave the associated issue unresolved.
    roles = {role for role, _ in assignments}
    if len(roles) != 1: return None, None
    issues = {issue for _, issue in assignments if issue is not None}
    return next(iter(roles)), next(iter(issues)) if len(issues) == 1 else None

def _live_ci_receipts(claims, cutoff):
    """Select time-bounded, identity-checked current PR workflow receipts."""
    repo = "allen141/Codex-orchestration"
    runs = {}
    for issue, claim in claims.items():
        ci = claim.get("ci")
        if not isinstance(ci, dict):
            continue
        sha = claim.get("sha")
        branch = claim.get("branch")
        observed = _timestamp(claim.get("updated_at"))
        event_at = _timestamp(ci.get("updated_at"))
        run, attempt = ci.get("id"), ci.get("run_attempt")
        if (claim.get("repository") != repo or claim.get("issue") != issue
                or not isinstance(sha, str) or len(sha) != 40
                or any(ch not in "0123456789abcdef" for ch in sha)
                or not isinstance(branch, str) or not branch
                or ci.get("repo") != repo or ci.get("head_sha") != sha
                or ci.get("head_branch") != branch or ci.get("name") != "Dashboard"
                or ci.get("path") != ".github/workflows/dashboard.yml"
                or ci.get("event") != "pull_request" or ci.get("identity") is not True
                or type(run) is not int or run <= 0 or type(attempt) is not int or attempt <= 0
                or not observed or not event_at or not event_at <= observed <= cutoff):
            continue
        linked = ci.get("linked")
        if linked is not None and (not isinstance(linked, list)
                                   or claim.get("pr_number", claim.get("pr")) not in linked):
            continue
        jobs = ci.get("jobs")
        matching = [job for job in jobs if isinstance(job, dict) and job.get("name") == "dashboard-tests"
                    and type(job.get("id")) is int and job["id"] > 0
                    and type(job.get("run_id")) is int and job["run_id"] == run
                    and type(job.get("run_attempt")) is int and job["run_attempt"] == attempt
                    and job.get("head_sha") == sha] if isinstance(jobs, list) else []
        job_ids = {job["id"] for job in matching}
        success = (ci.get("pass") is True and ci.get("status") == "completed"
                   and ci.get("conclusion") == "success" and len(job_ids) == 1
                   and all(job.get("status") == "completed" and job.get("conclusion") == "success"
                           for job in matching))
        order = (attempt, event_at)
        evidence = (issue, success, next(iter(job_ids)) if len(job_ids) == 1 else None, sha)
        previous = runs.get(run)
        if previous is None or order > previous[0]:
            runs[run] = (order, {evidence})
        elif order == previous[0]:
            previous[1].add(evidence)
    # A rerun supersedes an older attempt of the same run. Count the run once
    # and withhold conflicting copies. A later enclosing snapshot is only
    # evidence that the result had been recorded by that observation time.
    result = {}
    for run, ((_, event_at), observations) in runs.items():
        event = None
        identities = {(job, sha) for _, _, job, sha in observations}
        if (cutoff - timedelta(hours=2) <= event_at and len(identities) == 1
                and all(success for _, success, _, _ in observations)):
            issues = {issue for issue, _, _, _ in observations}
            event = {"at": event_at.isoformat().replace("+00:00", "Z"),
                     "issue": next(iter(issues)) if len(issues) == 1 else None, "result": "passed"}
        result[str(run)] = event
    return result


def _check_window(cutoff, events, live=False):
    if live and not events:
        return None
    return {"dashboard_tests_success": len(events),
            "window_start_utc": (cutoff - timedelta(hours=2)).isoformat().replace("+00:00", "Z"),
            "window_end_utc": cutoff.isoformat().replace("+00:00", "Z"),
            "events": events,
            "coverage": ("Recorded, verified Dashboard PR checks and available timestamped CI history; "
                         "coverage may be partial." if live else
                         "deduplicated timestamped dashboard-tests successes from existing issue CI histories")}


def _historical_context(cutoff, live_records=None, coordinator=None):
    """Read bounded, time-stamped queue, hold, CI and capacity records."""
    def parse(value):
        try: return datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else None
        except ValueError: return None
    root = Path(STATE)
    if live_records is not None:
        state = coordinator
    else:
        try:
            with (root / "coordinator.json").open() as handle: state = json.load(handle)
        except (OSError, ValueError): state = None
    current_checks = _live_ci_receipts(live_records, cutoff) if live_records is not None else {}
    if not isinstance(state, dict):
        events = sorted((event for event in current_checks.values() if event), key=lambda event: event["at"])
        return {"queue": None, "holds": None,
                "checks": _check_window(cutoff, events, live=True), "capacity": None, "release": None}
    queue_at = parse(state.get("last_queue_poll_at"))
    queue = None
    unclaimed = state.get("queue", {}).get("dashboard", {}).get("unclaimed")
    if queue_at and queue_at <= cutoff and isinstance(unclaimed, list):
        queue = {"unclaimed": len(unclaimed), "observed_at": queue_at.isoformat().replace("+00:00", "Z"), "age_seconds": max(0, int((cutoff - queue_at).total_seconds()))}
    holds = []
    issues = state.get("issue_records", {})
    for number, key, start_key in ((5, "release_intervention", "started_at"), (6, "integration_hold", "at")):
        record = issues.get(f"allen141/Codex-orchestration#{number}", {}).get(key, {})
        started = parse(record.get(start_key)); ended = parse(record.get("ended_at"))
        if started and started <= cutoff and (ended is None or ended > cutoff):
            holds.append({"issue": number, "kind": "release hold" if number == 5 else "integration hold", "since": started.isoformat().replace("+00:00", "Z")})
    sources = []
    for number in ((4, 5, 6, 20) if live_records is None else live_records):
        record = issues.get(f"allen141/Codex-orchestration#{number}")
        if isinstance(record, dict): sources.append((number, record))
        if live_records is not None:
            sources.append((number, live_records[number]))
        else:
            try:
                with (root / f"codex_orchestration-{number}.json").open() as handle: sources.append((number, json.load(handle)))
            except (OSError, ValueError): pass

    lower = cutoff - timedelta(hours=2)
    checks = {}
    usage_samples = {}
    def add_usage_sample(value):
        checked = parse(value.get("checked_at")) if isinstance(value, dict) else None
        primary = value.get("primary") if isinstance(value, dict) else None
        if not checked or checked > cutoff or not isinstance(primary, dict): return
        if value.get("source") != "native app-server account/rateLimits/read" or primary.get("window_minutes") != 10080 or not isinstance(primary.get("used_percent"), (int, float)): return
        reset = primary.get("resets_at")
        try: reset_at = datetime.fromtimestamp(reset, timezone.utc).isoformat().replace("+00:00", "Z") if isinstance(reset, (int, float)) else None
        except (OverflowError, OSError, ValueError): reset_at = None
        usage_samples[checked.isoformat()] = {"observed_at": checked.isoformat().replace("+00:00", "Z"), "weekly_used_percent": primary["used_percent"], "weekly_window_minutes": 10080, "weekly_resets_at": reset_at, "five_hour_available": bool(value.get("secondary", {}).get("available")) if isinstance(value.get("secondary"), dict) else False, "five_hour_used_percent": value.get("secondary", {}).get("used_percent") if isinstance(value.get("secondary"), dict) else None}
    rollback_approval = None
    history_delivery = None
    forward_authorization = None
    for number, source in sources:
        def walk(value):
            nonlocal rollback_approval, history_delivery, forward_authorization
            if isinstance(value, dict):
                verified = parse(value.get("verified_at"))
                jobs = value.get("jobs")
                # The current receipt format is validated above, including its
                # enclosing claim identity and observation. It must not fall
                # through to the old replay CI history reader.
                current_format = any(key in value for key in ("run_attempt", "head_branch", "identity"))
                if (verified and lower <= verified <= cutoff and isinstance(jobs, list)
                        and (live_records is None or not current_format)):
                    for job in jobs:
                        if not isinstance(job, dict) or job.get("name") != "dashboard-tests" or job.get("status") != "completed" or job.get("conclusion") != "success": continue
                        run = value.get("run_id") or value.get("id") or value.get("head_sha") or "unknown"
                        signature = (str(run), verified.isoformat(), str(job.get("name")))
                        if signature in checks and checks[signature]["issue"] != number: checks[signature]["issue"] = None
                        else: checks[signature] = {"at": verified.isoformat().replace("+00:00", "Z"), "issue": number, "result": "passed"}
                add_usage_sample(value)
                approval_at = parse(value.get("ended_at"))
                if approval_at and approval_at <= cutoff and value.get("approved_rollback"):
                    if rollback_approval is None or approval_at > rollback_approval:
                        rollback_approval = approval_at
                baseline_at = parse(value.get("at"))
                if baseline_at and baseline_at <= cutoff and isinstance(value.get("history_delivered"), bool):
                    if history_delivery is None or baseline_at > history_delivery["at"]:
                        history_delivery = {"at": baseline_at, "delivered": value["history_delivered"]}
                if baseline_at and baseline_at <= cutoff and isinstance(value.get("forward_deployment_authorized"), bool):
                    if forward_authorization is None or baseline_at > forward_authorization["at"]:
                        forward_authorization = {"at": baseline_at, "authorized": value["forward_deployment_authorized"]}
                for child in value.values(): walk(child)
            elif isinstance(value, list):
                for child in value: walk(child)
        walk(source)
    # The event ledger is optional and read line-by-line. Only the native usage
    # sample object is extracted; each request retains samples no later than its
    # fixed replay cutoff and returns only the latest eligible observation.
    for record_path in (() if live_records is not None else filter(None, os.getenv("HISTORICAL_ORCHESTRATION_RECORDS", "").split(os.pathsep))):
        try:
            with open(record_path) as handle:
                for line in handle:
                    try: event = json.loads(line)
                    except (TypeError, ValueError): continue
                    if isinstance(event, dict): add_usage_sample(event.get("capacity"))
        except (OSError, ValueError): continue
    if live_records is not None:
        checks = {signature: event for signature, event in checks.items() if signature[0] not in current_checks}
        checks.update({(run,): event for run, event in current_checks.items() if event})
    check_events = sorted(checks.values(), key=lambda event: event["at"])
    latest_usage = max(usage_samples.values(), key=lambda sample: sample["observed_at"]) if usage_samples else None
    if latest_usage:
        observed = parse(latest_usage["observed_at"])
        latest_usage["age_seconds"] = max(0, int((cutoff - observed).total_seconds()))
    release = {
        "rollback_approval": {"status": "approved", "at": rollback_approval.isoformat().replace("+00:00", "Z")} if rollback_approval else {"status": "not_recorded_by_cutoff", "at": None},
        "forward_release": ({"status": "authorized" if forward_authorization["authorized"] else "held", "observed_at": forward_authorization["at"].isoformat().replace("+00:00", "Z")} if forward_authorization else ({"status": "held", "observed_at": next((h["since"] for h in holds or [] if h["issue"] == 5), None)} if holds is not None and any(h["issue"] == 5 for h in holds) else ({"status": "no_release_hold_recorded", "observed_at": None} if holds is not None else None))),
        "history_delivery": ({"status": "delivered" if history_delivery["delivered"] else "undelivered", "observed_at": history_delivery["at"].isoformat().replace("+00:00", "Z")} if history_delivery else {"status": "not_recorded_by_cutoff", "observed_at": None}),
    }
    if live_records is not None:
        roadmap = state.get("dashboard_release", {})
        stamp = parse(roadmap.get("updated_at"))
        if stamp and stamp.tzinfo is not None and stamp <= cutoff:
            blockers = roadmap.get("blockers")
            holds = [{"issue": int(number), "kind": "blocked", "since": stamp.isoformat()}
                     for number in blockers if isinstance(number, str) and number.isdecimal()] if isinstance(blockers, dict) else None
            release = {"forward_release": {"status": "held", "observed_at": stamp.isoformat()}}
            if not roadmap.get("promotion_hold"):
                release = None
        else:
            holds = release = None
        # Existing historical queue is a dated snapshot. Do not infer a live queue
        # or successful release from absent or incomplete current policy records.
    return {"queue": queue, "holds": holds, "release": release,
            "checks": _check_window(cutoff, check_events, live=live_records is not None),
            "capacity": {"weekly": latest_usage, "five_hour": None, "coverage": "weekly value uses latest native account sample at or before cutoff; five-hour utilization was not reported"}}

def _historical_activity(history, thread_ids, cutoff_ms, keys=None, lower_ms=0):
    labels = (("backup", "Backup check"), ("sqlite", "SQLite check"), ("rollback", "Rollback operation"), ("pytest", "Test run"), ("unittest", "Test run"), ("npm test", "Test run"))
    events = []
    for index, thread_id in enumerate(thread_ids):
        key = keys[thread_id] if keys is not None else f"session-{index + 1}"
        for at_ms, completed_at_ms, item_json in history.execute("SELECT created_at_ms,completed_at_ms,item_json FROM thread_items WHERE thread_id=? AND item_type='commandExecution' AND created_at_ms BETWEEN ? AND ? ORDER BY created_at_ms DESC LIMIT 120", (thread_id, lower_ms, cutoff_ms)):
            try: item = json.loads(item_json)
            except (TypeError, ValueError): continue
            command = item.get("command", "")
            if isinstance(command, list): command = " ".join(str(part) for part in command)
            if not isinstance(command, str): continue
            lower = command.lower(); label = next((name for token, name in labels if token in lower), None)
            if not label: continue
            # The stored item may contain the final result of a command that
            # was still running at the selected replay time.
            code = item.get("exitCode") if completed_at_ms is not None and completed_at_ms <= cutoff_ms else None
            events.append({"session": key, "at": datetime.fromtimestamp(at_ms/1000, timezone.utc).isoformat().replace("+00:00", "Z"), "operation": label, "result": "passed" if code == 0 else "failed" if isinstance(code, int) else "unconfirmed"})
    unique = {(e["session"], e["at"], e["operation"]): e for e in events}
    return sorted(unique.values(), key=lambda e: e["at"])[-6:]

def _codex_paths():
    codex_home = Path(os.getenv("CODEX_HOME", str(Path.home() / ".codex")))
    state_path = Path(os.getenv("CODEX_STATE_DB", str(codex_home / "state_5.sqlite")))
    history_path = Path(os.getenv("CODEX_HISTORY_DB", str(codex_home / "thread_history_1.sqlite")))
    return state_path, history_path


def _source_connection(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result.astimezone(timezone.utc) if result.tzinfo is not None else None
    except ValueError:
        return None


def _live_launches(claims, cutoff):
    """Latest explicit App launch(s) per thread, with same-turn terminal evidence."""
    launches = {}

    def walk(value):
        if isinstance(value, dict):
            receipt = value.get("launch_receipt")
            tid, turn = value.get("thread_id"), value.get("turn_id")
            if isinstance(receipt, dict) and isinstance(tid, str) and isinstance(turn, str):
                started = _timestamp(receipt.get("at"))
                if (tid and turn and receipt.get("thread_id") == tid and receipt.get("turn_id") == turn
                        and receipt.get("status") == "inProgress" and started and started <= cutoff):
                    completed = _timestamp(value.get("completed_at"))
                    terminal = (value.get("app_turn_status") in ("completed", "failed", "interrupted")
                                and completed is not None and started <= completed <= cutoff)
                    turns = launches.setdefault(tid, {})
                    previous = turns.get(turn)
                    turns[turn] = (min(started, previous[0]) if previous else started,
                                   terminal or bool(previous and previous[1]))
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    for claim in claims:
        walk(claim)
    latest = {}
    for tid, turns in launches.items():
        last = max(started for started, _ in turns.values())
        latest[tid] = [(turn, started, terminal) for turn, (started, terminal) in turns.items()
                       if started == last]
    return latest


def _live_turn_gap(history, tid, latest, receipts, cutoff_s, *, identity_only=False):
    """Check whether an eligible App receipt disagrees with readable history."""
    for turn, observed, terminal in receipts:
        if latest and turn == latest[0]:
            # Explicit native completion supersedes a possibly stale start
            # receipt. A terminal App receipt contradicts a native open turn.
            # Agents compares the full timestamped terminal outcomes separately.
            if not identity_only and terminal and (latest[2] is None or latest[2] > cutoff_s):
                return "App completion and native turn history disagree."
            continue
        if latest:
            # A recorded later turn supersedes an earlier launch, including
            # multiple turns within the same second when ordinals are known.
            earlier = history.execute(
                "SELECT started_at,rollout_ordinal FROM thread_turns WHERE thread_id=? "
                "AND turn_id=? AND started_at IS NOT NULL AND started_at<=?",
                (tid, turn, cutoff_s),
            ).fetchone()
            if earlier and (earlier[0] < latest[1] or
                            (earlier[0] == latest[1] and earlier[1] is not None and latest[4] is not None
                             and earlier[1] < latest[4])):
                continue
            if not earlier and latest[1] > int(observed.timestamp()):
                continue
        # The latest App launch itself is absent from the eligible history.
        # A same-turn terminal receipt can establish completion of that turn;
        # it cannot settle a conflicting open native turn.
        # A detail roster needs the latest native turn itself, even when an
        # App terminal receipt is sufficient to settle Overview's open count.
        if identity_only or not terminal or (latest and (latest[2] is None or latest[2] > cutoff_s)):
            return "Native turn history is incomplete for a recorded App launch."
    return None


def _overview_row(history, tid, key, cutoff, records=None, live=False, receipts=()):
    cutoff_ms = int(cutoff.timestamp() * 1000)
    cutoff_s = int(cutoff.timestamp())
    turn_identity = "turn_id" if live and receipts else "NULL"
    turn = history.execute(
        f"SELECT {turn_identity},started_at,completed_at,status,rollout_ordinal FROM thread_turns "
        "WHERE thread_id=? AND started_at IS NOT NULL AND started_at<=? "
        "ORDER BY started_at DESC,rollout_ordinal DESC LIMIT 1", (tid, cutoff_s)
    ).fetchone()
    gap = _live_turn_gap(history, tid, turn, receipts, cutoff_s) if live else None
    started, completed, status = turn[1:4] if turn else (None, None, None)
    closed = completed is not None and completed <= cutoff_s
    if live and closed and status == "inProgress":
        gap = "Native turn status and completion timestamp disagree."
    if not gap and (not turn or closed):
        return None
    if live and not gap and status != "inProgress":
        gap = "Native turn status is unconfirmed."
    uncertain = bool(gap)
    safe_item = history.execute(
        "SELECT max(created_at_ms) FROM thread_items WHERE thread_id=? "
        "AND created_at_ms<=? AND item_type IN ('userMessage','agentMessage','commandExecution','mcpToolCall')",
        (tid, cutoff_ms)
    ).fetchone()[0]
    count = history.execute(
        "SELECT count(*) FROM thread_turns WHERE thread_id=? AND started_at IS NOT NULL AND started_at<=?",
        (tid, cutoff_s)
    ).fetchone()[0]
    role, issue = _historical_assignment(tid, cutoff, records)
    labels = {"coordinator": "Coordinator", "implementation": "Worker",
              "independent_review": "Independent reviewer", "interactive": "Interactive chat"}
    if live:
        labels.update({"verification": "Verification worker", "release_operator": "Release operator"})
    role_label = labels.get(role)
    row = {"key": key, "label": role_label or "Role unavailable", "issue": issue,
            "source": "Codex", "status": (
                "Unconfirmed" if uncertain else "Active" if live else "active at cutoff"
            ), "last_event_utc": datetime.fromtimestamp(safe_item/1000, timezone.utc).isoformat().replace("+00:00", "Z") if safe_item else None,
            "elapsed_seconds": None if uncertain else max(0, cutoff_s - started), "turn_count": count,
            "delegated": role == "implementation" if role_label is not None else None}
    if gap:
        row["coverage"] = gap
    return row


def _worker_count(rows):
    return None if any(r["delegated"] is None for r in rows) else sum(r["delegated"] for r in rows)


@app.get("/health")
def health():
    if os.getenv("LIVE_OVERVIEW") == "1" and os.getenv("HISTORICAL_PREVIEW") != "1":
        try:
            snapshot = _cached_live_snapshot()
            if snapshot["open_count"] is None:
                return JSONResponse({"status": "degraded", "at": snapshot["cutoff_utc"],
                                     "reason": "Session coverage incomplete"}, status_code=503)
            return {"status": "ok", "at": snapshot["cutoff_utc"]}
        except HTTPException:
            return JSONResponse({"status": "degraded", "at": now()}, status_code=503)
    if _direct_mode():
        try:
            with closing(_source_connection(_codex_paths()[0])) as state, closing(_source_connection(_codex_paths()[1])) as history:
                state.execute("SELECT id FROM threads LIMIT 1").fetchone()
                history.execute("SELECT thread_id FROM thread_turns LIMIT 1").fetchone()
            return {"status": "ok", "at": now()}
        except sqlite3.Error:
            return JSONResponse({"status": "degraded", "at": now()}, status_code=503)
    try:
        rows = query("SELECT count(*) AS n, max(checked) AS checked FROM sources WHERE succeeded IS NOT NULL AND error IS NULL")
        usable = Path(DB).is_file() and bool(rows) and rows[0]["n"] > 0 and rows[0]["checked"] is not None
    except Exception:
        usable = False
    local_age = _age(refresh["local_success"])
    github_age = _age(refresh["github_success"]) if GITHUB_REPOS else 0
    healthy = usable and local_age is not None and local_age <= 60 and github_age is not None and github_age <= 600 and not refresh["local_error"] and not refresh["github_error"]
    return JSONResponse({"status": "ok" if healthy else "degraded", "database_present": Path(DB).is_file(), "local_age_seconds": local_age, "github_age_seconds": github_age, "error": refresh["error"], "at": now()}, status_code=200 if healthy else 503)

def _historical_cutoff(step, at):
    cutoffs = ["2026-12-20T20:24:30Z", "2026-12-20T23:49:30Z", "2026-12-20T23:58:30Z", "2026-12-21T00:03:00Z"]
    if at is None:
        if step < 0 or step >= len(cutoffs): raise HTTPException(status_code=404, detail="Unknown checkpoint")
        cutoff_text = cutoffs[step]
    else:
        try: requested_cutoff = datetime.fromisoformat(at.replace("Z", "+00:00"))
        except (AttributeError, ValueError): raise HTTPException(status_code=404, detail="Unknown historical time")
        lower_bound = datetime.fromisoformat("2026-12-20T20:00:00+00:00")
        upper_bound = datetime.fromisoformat(cutoffs[-1].replace("Z", "+00:00"))
        if requested_cutoff.tzinfo is None or requested_cutoff.utcoffset() != timezone.utc.utcoffset(requested_cutoff) or not lower_bound <= requested_cutoff <= upper_bound:
            raise HTTPException(status_code=404, detail="Historical time is outside the approved replay range")
        cutoff_text = requested_cutoff.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return cutoff_text


@app.get("/api/historical/overview")
def historical_overview(step: int = 0, at: Optional[str] = None):
    """Allowlisted, fixed-cutoff preview over selected source threads."""
    if not _direct_mode(): raise HTTPException(status_code=404, detail="Historical preview is disabled")
    cutoff_text = _historical_cutoff(step, at)
    state_path, history_path = _codex_paths()
    if not state_path.is_file() or not history_path.is_file(): raise HTTPException(status_code=503, detail="Historical source unavailable")
    cutoff = datetime.fromisoformat(cutoff_text.replace("Z", "+00:00")); cutoff_ms=int(cutoff.timestamp()*1000)
    threads = [value.strip() for value in os.getenv("HISTORICAL_THREAD_IDS", "").split(",") if value.strip()]
    if len(threads) != 4: raise HTTPException(status_code=503, detail="Historical source scope unavailable")
    try:
        with closing(_source_connection(state_path)) as state, closing(_source_connection(history_path)) as history:
            rows=[]
            for i,tid in enumerate(threads):
                meta=state.execute("SELECT created_at_ms,model,reasoning_effort,source FROM threads WHERE id=?",(tid,)).fetchone()
                if not meta or (meta[0] is not None and meta[0]>cutoff_ms): continue
                row = _overview_row(history, tid, f"session-{i+1}", cutoff)
                if row:
                    # Historical response compatibility for explicitly scoped sources.
                    row["source"] = meta[3] or "Codex"
                    rows.append(row)
            delegated_count = _worker_count(rows)
            return {"checkpoint":step if at is None else None,"cutoff_utc":cutoff_text,"sessions":rows,"open_count":len(rows),"delegated_count":delegated_count,"activity":_historical_activity(history,threads,cutoff_ms),"context":_historical_context(cutoff),"source":"Codex SQLite and time-bounded orchestration records"}
    except sqlite3.Error as exc: raise HTTPException(status_code=503,detail="Historical source unavailable") from exc

LIVE_CACHE_SECONDS = 5
LIVE_MAX_THREADS = 512
LIVE_CACHE_LOCK = threading.Lock()
_live_cache = None


def _live_records():
    root = Path(STATE)
    # Read only registered dashboard claim files; never scan chats or artifacts.
    result = {}
    for path in sorted(root.glob("codex_orchestration-*.json"))[:512]:
        try:
            issue = int(path.stem.rsplit("-", 1)[1])
            with path.open() as handle:
                value = json.load(handle)
            if isinstance(value, dict):
                result[issue] = value
        except (OSError, ValueError):
            continue
    return result


def _missing_live_state(state, history, visible, launches, cutoff_s):
    """Detect corroborated open turns missing from the state projection.

    Only check identities from eligible, bound App launch receipts. A state
    row explicitly outside the visible scope is excluded, even if history
    retains its open turn. Missing state metadata cannot establish visibility.
    """
    for tid, receipts in launches.items():
        if tid in visible or state.execute("SELECT 1 FROM threads WHERE id=?", (tid,)).fetchone():
            continue
        latest = history.execute(
            "SELECT turn_id,completed_at,status FROM thread_turns "
            "WHERE thread_id=? AND started_at IS NOT NULL AND started_at<=? "
            "ORDER BY started_at DESC,rollout_ordinal DESC LIMIT 1",
            (tid, cutoff_s),
        ).fetchone()
        if not latest or not any(turn == latest[0] for turn, _, _ in receipts):
            # A stale/unmatched receipt alone is insufficient to establish
            # an open native turn outside the known visible state scope.
            continue
        completed, status = latest[1:]
        if completed is None or completed > cutoff_s or status == "inProgress":
            return True
    return False


def _live_overview(cutoff):
    state_path, history_path = _codex_paths()
    claims = _live_records()
    coordinator_records = _read_assignment_records([Path(STATE) / "coordinator.json"])
    coordinator = coordinator_records[0] if coordinator_records else None
    records = list(claims.values()) + coordinator_records
    launches = _live_launches(claims.values(), cutoff)
    try:
        context = _historical_context(cutoff, live_records=claims, coordinator=coordinator)
    except (ValueError, TypeError, AttributeError, OverflowError):
        events = sorted((event for event in _live_ci_receipts(claims, cutoff).values() if event),
                        key=lambda event: event["at"])
        context = {"queue": None, "holds": None, "checks": _check_window(cutoff, events, live=True),
                   "capacity": None, "release": None}
    # The current roadmap stores an explicit supervisor identifier on claims.
    # Only timestamped links qualify, using the same resolver as replay.
    for claim in claims.values():
        supervisor = claim.get("supervisor_thread_id")
        observed = claim.get("started_at") or claim.get("requested_at")
        if supervisor and observed:
            records.append({"thread_id": supervisor, "role": "coordinator", "at": observed})
    cutoff_ms = int(cutoff.timestamp() * 1000)
    with closing(_source_connection(state_path)) as state, closing(_source_connection(history_path)) as history:
        state.execute("BEGIN")
        history.execute("BEGIN")
        # Validate the turn schema even when there are no visible threads or
        # bound launches to query; an unreadable history is not a known zero.
        history.execute("SELECT thread_id,started_at,completed_at,status,rollout_ordinal FROM thread_turns LIMIT 0")
        # App-visible user and agent-created threads. Guardian and nested
        # subagent sources are excluded before applying the limit or counting.
        threads = state.execute(
            "SELECT id FROM threads WHERE archived=0 "
            "AND coalesce(created_at_ms, created_at*1000)<=? "
            "AND (thread_source IN ('user','agent_created_thread') "
            "OR (thread_source IS NULL AND source IN ('vscode','cli','exec'))) "
            "AND source NOT LIKE '%guardian%' ORDER BY id LIMIT ?",
            (cutoff_ms, LIVE_MAX_THREADS + 1)
        ).fetchall()
        if len(threads) > LIVE_MAX_THREADS:
            raise sqlite3.OperationalError("Overview scope exceeds bounded read")
        keys = {tid: "session-" + hashlib.sha256(tid.encode()).hexdigest()[:16] for (tid,) in threads}
        rows = []
        for tid, key in keys.items():
            row = _overview_row(history, tid, key, cutoff, records, live=True, receipts=launches.get(tid, ()))
            if row:
                rows.append(row)
        rows.sort(key=lambda row: (row["last_event_utc"] or "", row["key"]), reverse=True)
        state_gap = _missing_live_state(state, history, keys, launches, int(cutoff.timestamp()))
        uncertain = state_gap or any(row["status"] == "Unconfirmed" for row in rows)
        return {
            "cutoff_utc": cutoff.isoformat().replace("+00:00", "Z"),
            "sessions": rows, "open_count": None if uncertain else len(rows),
            "delegated_count": None if uncertain else _worker_count(rows),
            "state_coverage_incomplete": state_gap,
            "activity": _historical_activity(history, list(keys), cutoff_ms, keys, cutoff_ms - 7200000),
            "context": context,
            "source": "Codex SQLite and timestamped orchestration records",
        }


def _cached_live_snapshot():
    global _live_cache
    # Scope is immutable during normal operation, including all source paths.
    scope = (*_codex_paths(), STATE)
    with LIVE_CACHE_LOCK:
        if _live_cache and _live_cache[0] == scope and time.monotonic() < _live_cache[1]:
            return _live_cache[2]
        try:
            result = _live_overview(datetime.now(timezone.utc))
        except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError):
            _live_cache = None
            raise HTTPException(status_code=503, detail="Live source unavailable") from None
        _live_cache = (scope, time.monotonic() + LIVE_CACHE_SECONDS, result)
        return result


@app.get("/api/live/overview")
def live_overview():
    if os.getenv("LIVE_OVERVIEW") != "1" or os.getenv("HISTORICAL_PREVIEW") == "1":
        raise HTTPException(status_code=404, detail="Live Overview is disabled")
    return JSONResponse(_cached_live_snapshot(), headers={"Cache-Control": "no-store"})


@app.get("/api/direct/agents")
def direct_agents(historical: bool = False, step: int = 0, at: Optional[str] = None):
    """Read a bounded session roster without consulting the legacy collector."""
    if not _direct_mode():
        raise HTTPException(status_code=404, detail="Direct Agents is disabled")
    if os.getenv("HISTORICAL_PREVIEW") == "1" or os.getenv("LIVE_OVERVIEW") != "1":
        historical = True
    cutoff = _timestamp(_historical_cutoff(step, at)) if historical else datetime.now(timezone.utc)
    cutoff_ms = int(cutoff.timestamp()*1000)
    ids = None
    if historical:
        ids = [v.strip() for v in os.getenv("HISTORICAL_THREAD_IDS", "").split(",") if v.strip()]
        if len(ids) != 4 or len(set(ids)) != 4:
            raise HTTPException(status_code=503, detail="Historical source scope unavailable")
    try:
        state_path, history_path = _codex_paths()
        root = Path(STATE)
        if historical:
            records = _read_assignment_records((root / "codex_orchestration-5.json", root / "coordinator.json"))
            launches = {}
        else:
            claims = _live_records()
            records = list(claims.values()) + _read_assignment_records([root / "coordinator.json"])
            for claim in claims.values():
                supervisor = claim.get("supervisor_thread_id")
                observed = claim.get("started_at") or claim.get("requested_at")
                if supervisor and observed:
                    records.append({"thread_id": supervisor, "role": "coordinator", "at": observed})
            launches = _live_launches(claims.values(), cutoff)
        bound = agent_details.bound_records(records, cutoff, _timestamp)
        detail_launches = _live_launches(records, cutoff)
        titles = agent_details.task_titles(records, cutoff, _timestamp)
        with closing(_source_connection(state_path)) as state, closing(_source_connection(history_path)) as history:
            state.execute("BEGIN")
            history.execute("BEGIN")
            history.execute("SELECT thread_id,turn_id,started_at,completed_at,status,rollout_ordinal FROM thread_turns LIMIT 0")
            history.execute("SELECT thread_id,turn_id,item_type,created_at_ms FROM thread_items LIMIT 0")
            columns = {row[1] for row in history.execute("PRAGMA table_info(thread_turns)")}
            error_column = "error_json IS NOT NULL" if "error_json" in columns else "NULL"
            metadata, incomplete, archive_limited = agent_details.session_metadata(state, cutoff_ms, ids, LIVE_MAX_THREADS)
            if not historical:
                visible = {meta[0] for meta, _ in metadata if meta[-1] == 0}
                incomplete = _missing_live_state(state, history, visible, launches, int(cutoff.timestamp()))
            assignments = agent_details.assignment_records(records, (meta[0] for meta, _ in metadata))
            rows = [agent_details.details(
                history, meta, key, cutoff, historical,
                _historical_assignment(meta[0], cutoff, assignments[meta[0]]), titles,
                detail_launches.get(meta[0], ()), bound, _live_turn_gap, _timestamp, error_column,
            ) for meta, key in metadata]
        rows.sort(key=lambda row: (row["status"] == "Working", row["last_update"] or "", row["key"]), reverse=True)
        return JSONResponse({
            "cutoff_utc": cutoff.isoformat().replace("+00:00", "Z"),
            "sessions": rows, "coverage_incomplete": incomplete or any(row["status"] == "Unknown" for row in rows),
            "archive_limited": archive_limited,
        }, headers={"Cache-Control": "no-store"})
    except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError, OverflowError):
        raise HTTPException(status_code=503, detail="Agent metadata unavailable") from None


@app.get("/api/direct/history")
def direct_delivery_history(historical: bool = False, step: int = 0, at: Optional[str] = None,
                            start: Optional[str] = None, end: Optional[str] = None, days: int = 7):
    """History is limited to the selected observation range and mode."""
    if not _direct_mode():
        raise HTTPException(status_code=404, detail="Direct History is disabled")
    historical = historical or os.getenv("HISTORICAL_PREVIEW") == "1"
    now_utc = datetime.now(timezone.utc)
    if historical:
        cutoff = _timestamp(_historical_cutoff(step, at))
        if end is not None:
            raise HTTPException(status_code=400, detail="Use the historical checkpoint as the end time")
    else:
        cutoff = direct_history.timestamp(end) if end is not None else now_utc
    if days not in (1, 7, 30, 90) or not cutoff or cutoff > now_utc:
        raise HTTPException(status_code=400, detail="Invalid history range")
    try:
        lower = direct_history.timestamp(start) if start is not None else cutoff - timedelta(days=days)
        if not lower or not cutoff - timedelta(days=90) <= lower <= cutoff:
            raise HTTPException(status_code=400, detail="Invalid history range")
        ids = [v.strip() for v in os.getenv("HISTORICAL_THREAD_IDS", "").split(",") if v.strip()] if historical else []
        if historical and (len(ids) != 4 or len(set(ids)) != 4):
            raise HTTPException(status_code=503, detail="Historical source scope unavailable")
        def load(native_lookup=None):
            return direct_history.history(STATE, ARTIFACTS, lower, cutoff, historical, ids, native_lookup)

        # Only explicit claim-linked turns are queried. No text, full item JSON
        # or latest mutable thread settings enter a delivery response.
        try:
            with closing(_source_connection(_codex_paths()[1])) as native:
                native.execute("BEGIN")
                cache = {}

                def lookup(thread, turn):
                    key = (thread, turn)
                    if key not in cache and len(cache) < 512:
                        rows = native.execute(
                            "SELECT started_at,completed_at,status FROM thread_turns "
                            "WHERE thread_id=? AND turn_id=? LIMIT 2", key
                        ).fetchall()
                        evidence = None
                        if len(rows) == 1:
                            started, completed, status = rows[0]
                            if isinstance(started, (int, float)) and started <= cutoff.timestamp():
                                closed = (isinstance(completed, (int, float)) and
                                          started <= completed <= cutoff.timestamp())
                                evidence = {
                                    "at": datetime.fromtimestamp(completed if closed else started, timezone.utc).isoformat(),
                                    "status": status if closed and status in ("completed", "failed", "interrupted")
                                    else "Start recorded",
                                }
                        cache[key] = evidence
                    return cache.get(key)

                payload = load(lookup)
        except (sqlite3.Error, OSError, OverflowError, ValueError):
            payload = load()
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})
    except (OSError, ValueError, OverflowError):
        raise HTTPException(status_code=503, detail="Delivery history unavailable") from None


@app.get("/api/direct/projects")
@app.get("/api/direct/capacity")
def direct_project_views(request: Request, historical: bool = False, step: int = 0, at: Optional[str] = None):
    if not _direct_mode():
        raise HTTPException(status_code=404, detail="Direct project views are disabled")
    historical = historical or os.getenv("HISTORICAL_PREVIEW") == "1"
    cutoff = _timestamp(_historical_cutoff(step, at)) if historical else datetime.now(timezone.utc)
    try:
        coordinator, claims = direct_projects.inputs(STATE, historical)
        if request.url.path.endswith("/capacity"):
            paths = filter(None, os.getenv("HISTORICAL_ORCHESTRATION_RECORDS", "").split(os.pathsep))
            registry_path = os.getenv("DASHBOARD_PROJECT_REGISTRY")
            registry = direct_projects.load(Path(registry_path)) if registry_path and not historical else None
            payload = direct_projects.capacity_snapshot(coordinator, claims, cutoff, historical, paths, registry)
        else:
            ids = [value.strip() for value in os.getenv("HISTORICAL_THREAD_IDS", "").split(",") if value.strip()]
            def projects(native_lookup=None):
                return direct_projects.project_snapshot(coordinator, claims, cutoff, historical, ids, native_lookup)
            if historical and len(ids) == len(set(ids)) == 4:
                try:
                    with closing(_source_connection(_codex_paths()[1])) as native:
                        native.execute("BEGIN")
                        def lookup(thread, turn):
                            rows = native.execute(
                                "SELECT started_at,completed_at,status FROM thread_turns "
                                "WHERE thread_id=? AND turn_id=? LIMIT 2", (thread, turn)
                            ).fetchall()
                            if len(rows) != 1:
                                return None
                            started, ended, status = rows[0]
                            if (type(started) not in (int, float)
                                    or (ended is not None and type(ended) not in (int, float))
                                    or (ended is None and status != "inProgress")):
                                return None
                            return (datetime.fromtimestamp(started, timezone.utc),
                                    datetime.fromtimestamp(ended, timezone.utc) if ended is not None else None)
                        payload = projects(lookup)
                except (sqlite3.Error, OSError, ValueError, OverflowError):
                    payload = projects()
            else:
                payload = projects()
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        raise HTTPException(status_code=503, detail="Project observation unavailable") from None


@app.get("/api/refresh")
def refresh_status():
    return dict(refresh)

@app.post("/api/refresh")
def refresh_now():
    if _direct_mode(): raise HTTPException(status_code=404, detail="Refresh is disabled in direct Overview mode")
    threading.Thread(target=collect, daemon=True).start()
    if GITHUB_REPOS: threading.Thread(target=collect_github, daemon=True).start()
    return dict(refresh)

@app.get("/api/state")
def state(project: Optional[str] = None, feature: Optional[str] = None, issue: Optional[int] = None):
    rows = query("""SELECT j.project,j.issue,j.revision,j.pr,j.sha,j.state,j.at,j.run_id,j.attempt,j.role,j.model,
                           CASE WHEN j.run_id IS NULL THEN j.session ELSE r.session END AS session
                    FROM job_state j LEFT JOIN event_run_sessions r ON r.event=j.id""")
    if feature:
        scoped = {(x["project"],x["issue"]) for x in query("SELECT DISTINCT e.project,e.issue FROM work w JOIN events e ON e.id=w.event WHERE w.kind='feature' AND w.value=?", (feature,))}
        rows = [r for r in rows if (r["project"],r["issue"]) in scoped]
    return [r for r in rows if (not project or r["project"] == project) and (not issue or r["issue"] == issue)]

@app.get("/api/history")
def history(project: Optional[str] = None, issue: Optional[int] = None, feature: Optional[str] = None, limit: int = 500):
    sql = """SELECT DISTINCT e.id,e.kind,e.at,e.origin,e.project,e.issue,e.revision,e.pr,e.sha,
               CASE WHEN e.run_id IS NULL THEN e.session ELSE r.session END AS session,
               e.run_id,e.attempt,e.role,e.state,e.queue_position
               FROM events e LEFT JOIN event_run_sessions r ON r.event=e.id"""
    args = []
    if feature:
        sql += " JOIN work w ON w.event=e.id AND w.kind='feature' AND w.value=?"
        args.append(feature)
    sql += " WHERE (? IS NULL OR e.project=?) AND (? IS NULL OR e.issue=?) ORDER BY e.at DESC LIMIT ?"
    args += [project, project, issue, issue, min(limit,2000)]
    return query(sql, args)

def _history_bound(value):
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        raise HTTPException(status_code=422, detail="history bounds must be ISO 8601 timestamps")
    if parsed.tzinfo is None:
        raise HTTPException(status_code=422, detail="history bounds must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()

@app.get("/api/history/delivery")
def delivery_history(start: Optional[str] = None, end: Optional[str] = None,
                     project: Optional[str] = None, role: Optional[str] = None,
                     model: Optional[str] = None):
    """Bounded, structured D05 history. All reads remain local and read-only."""
    from history.delivery import delivery
    start_at, end_at = _history_bound(start), _history_bound(end)
    if start_at and end_at and datetime.fromisoformat(start_at) >= datetime.fromisoformat(end_at):
        raise HTTPException(status_code=422, detail="history end must be later than start")
    return delivery(query, start=start_at, end=end_at,
                    project=project or None, role=role or None, model=model or None)

@app.get("/api/history/detail")
def history_detail(project: Optional[str] = None, issue: Optional[int] = None,
                   run_id: Optional[str] = None):
    """Expose linked issue and run evidence from the local history database."""
    from history.delivery import detail
    if issue is not None and not project:
        raise HTTPException(status_code=422, detail="issue detail requires a project")
    if issue is None and not run_id:
        raise HTTPException(status_code=422, detail="issue or run detail is required")
    return detail(query, project=project, issue=issue, run_id=run_id)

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

@app.get("/api/overview")
def overview(project: Optional[str] = None, feature: Optional[str] = None, issue: Optional[int] = None):
    if feature and not project: raise HTTPException(status_code=422, detail="feature scope requires project")
    history_rows = history(project=project, feature=feature, issue=issue, limit=1000)
    queue_snapshots = [x for x in history_rows if x["kind"] == "queue_snapshot"]
    if not queue_snapshots and project:
        queue_snapshots = query("SELECT at FROM events WHERE kind='queue_snapshot' AND project=? ORDER BY at DESC LIMIT 1", (project,))
    queue_observed_at = queue_snapshots[0].get("at") if queue_snapshots else None
    queue = [x for x in history_rows if x["kind"] == "queue" and (not queue_observed_at or (x.get("at") or "") >= queue_observed_at)]
    newest = {}
    for item in queue:
        key = (item.get("project"), item.get("issue"), item.get("run_id"))
        if key not in newest or (item.get("at") or "") >= (newest[key].get("at") or ""): newest[key] = item
    queue = list(newest.values())
    queue.sort(key=lambda x: (x.get("queue_position") is None, x.get("queue_position") or 0, x.get("at") or "", x.get("id") or ""))
    signals = {}
    aliases = {"blockers": ("blocked", "blocker"), "decisions": ("decision",),
               "review": ("review", "independent_review", "review_completed"),
               "ci": ("ci",), "deployment": ("deployment", "deploy", "post_merge", "post_merge_verification", "post_merge_verified"),
               "worker": ("worker", "worker_completed")}
    for name, kinds in aliases.items():
        found = [x for x in history_rows if x["kind"] in kinds]
        signals[name] = found[0] if found else None
    all_github = query("SELECT project,kind,number,state,updated_at,milestone,parent,sha,conclusion,draft,branch FROM github WHERE (? IS NULL OR project=?) ORDER BY updated_at DESC LIMIT 1000", (project, project))
    gh = all_github
    if feature:
        pairs = query("SELECT DISTINCT issue.project,issue.value FROM run_work feature JOIN run_work issue ON issue.run_id=feature.run_id WHERE feature.project=? AND feature.kind='feature' AND feature.value=? AND issue.kind='issue'", (project, feature))
        allowed_issues = {(row["project"], int(row["value"])) for row in pairs if row["value"].isdigit()}
        gh = [x for x in gh if x["kind"] == "issues" and (x["project"], x["number"]) in allowed_issues]
    elif issue is not None:
        allowed_issues = {(x["project"], x["issue"]) for x in history_rows if x.get("project") and x.get("issue") is not None}
        if project and any(x["kind"] == "issues" and x["number"] == issue for x in all_github):
            allowed_issues.add((project, issue))
        gh = [x for x in gh if x["kind"] == "issues" and (x["project"], x["number"]) in allowed_issues]
    if feature or issue is not None:
        issue_rows = [x for x in gh if x["kind"] == "issues"]
        milestone_links = {(x["project"], x["milestone"]) for x in issue_rows if x.get("milestone") is not None}
        milestone_rows = [x for x in all_github if x["kind"] == "milestones" and (x["project"], x["number"]) in milestone_links]
        links = {(x["project"], x["pr"]) for x in history_rows if x.get("project") and x.get("pr") is not None}
        pr_rows = [x for x in all_github if x["kind"] == "prs" and (x["project"], x["number"]) in links]
        shas = {(x["project"], x["sha"]) for x in pr_rows if x.get("sha")}
        shas |= {(x["project"], x["sha"]) for x in history_rows
                 if x.get("project") and x.get("sha") and x.get("kind") in ("ci", "test", "post_merge", "post_merge_verification")}
        ci_rows = [x for x in all_github if x["kind"] == "ci" and x.get("sha") and (x["project"], x["sha"]) in shas]
        gh = issue_rows + milestone_rows + pr_rows + ci_rows
    hold_sql = "SELECT kind,project,issue,started_at,ended_at,cause,actor FROM hold_intervals WHERE (? IS NULL OR project IS NULL OR project='' OR project=?) AND (? IS NULL OR issue IS NULL OR issue=0 OR issue=?)"
    holds_data = query(hold_sql, (project, project, issue, issue))
    source_status = freshness()
    return {"queue": queue, "queue_observed_at": queue_observed_at, "signals": signals, "github": gh, "holds": holds_data,
            "stale_sources": [x for x in source_status if x["stale"]], "capacity": capacity(project=project, feature=feature, issue=issue)}

@app.get("/api/agents")
def agents(project: Optional[str] = None, feature: Optional[str] = None, issue: Optional[int] = None):
    runs = query("SELECT * FROM runs")
    work = query("SELECT run_id,project,kind,value FROM run_work")
    sessions = query("SELECT session,channel,parent_session,created_at,last_activity FROM sessions")
    statuses = {x["session"]: x for x in query("SELECT * FROM session_status")}
    links = query("SELECT run_id,session FROM run_sessions")
    mapped, sessions_by_run, runs_by_session = {}, {}, {}
    for w in work: mapped.setdefault(w["run_id"], []).append(w)
    for link in links:
        sessions_by_run.setdefault(link["run_id"], []).append(link["session"])
        runs_by_session.setdefault(link["session"], set()).add(link["run_id"])
    session_by_id = {x["session"]: x for x in sessions}
    chosen = set()
    unfiltered = not project and not feature and issue is None
    if feature and not project:
        raise HTTPException(status_code=422, detail="feature scope requires project")
    for r in runs:
        items = mapped.get(r["run_id"], [])
        if unfiltered:
            chosen.add(r["run_id"]); continue
        scoped = [x for x in items if not project or x["project"] == project]
        if feature:
            scoped = [x for x in scoped if x["kind"] != "feature" or x["value"] == feature]
            has_feature = any(x["kind"] == "feature" and x["value"] == feature for x in scoped)
        else: has_feature = True
        has_issue = issue is None or any(x["kind"] == "issue" and x["value"] == str(issue) for x in scoped)
        if has_feature and has_issue and scoped: chosen.add(r["run_id"])
    by_id = {r["run_id"]:r for r in runs}
    context = set()
    for run_id in tuple(chosen):
        parent = by_id.get(run_id, {}).get("parent_run_id"); depth = 0
        while parent and parent in by_id and parent not in chosen and depth < 3:
            context.add(parent); parent = by_id[parent].get("parent_run_id"); depth += 1
    result = []
    for r in runs:
        run_id = r["run_id"]
        if run_id not in chosen and run_id not in context: continue
        all_work = mapped.get(run_id, [])
        session_ids = sessions_by_run.get(run_id, [])
        if r.get("standalone_session") and r["standalone_session"] not in session_ids: session_ids = [r["standalone_session"], *session_ids]
        visible_work = [x for x in all_work if (not project or x["project"] == project)
                        and (not issue or x["kind"] != "issue" or x["value"] == str(issue))
                        and (not feature or x["kind"] != "feature" or x["value"] == feature)] if run_id in chosen else []
        scope_pairs = {(x["project"], x["value"]) for x in all_work if x["kind"] == "issue"}
        if not scope_pairs: scope_pairs = {(x["project"], None) for x in all_work if x["kind"] == "feature"}
        def safe_evidence(e, session_evidence=False):
            if unfiltered: return True
            if run_id in context or not visible_work: return False
            ep, ei = e.get("project"), e.get("issue")
            if ep is not None:
                if project and ep != project: return False
                if issue is not None and ei != issue: return False
                if (ep, str(ei) if ei is not None else None) in scope_pairs: return True
                return ei is None and issue is None and any(pair[0] == ep for pair in scope_pairs)
            if ei is not None:
                projects = {p for p, n in scope_pairs if n == str(ei)}
                return len(projects) == 1 and (not project or project in projects) and (issue is None or issue == ei)
            # Anonymous evidence is usable only when the run has one unique work scope;
            # session evidence also needs a unique session-to-run mapping.
            unique_scopes = {(p, n) for p, n in scope_pairs if (not project or p == project) and (issue is None or n == str(issue))}
            unique_all = len(scope_pairs) == 1 and len(unique_scopes) == 1
            return unique_all and (not session_evidence or runs_by_session.get(e.get("session"), set()) == {run_id})
        if run_id in context:
            result.append({**r, "work": [], "sessions": [], "context_only": True, "outside_filter": True,
                           "project": None, "issue": None, "role": None, "revision": None, "attempt": r.get("attempt"), "branch": None, "pr": None})
            continue
        session_details = []
        for session_id in session_ids:
            record = session_by_id.get(session_id, {"session": session_id})
            rows = query("SELECT kind,at,event_id,role,model,effort,revision,attempt,pr,branch,project,issue FROM events WHERE session=? ORDER BY at DESC,rowid DESC LIMIT 200", (session_id,))
            safe_rows = [e for e in rows if safe_evidence(e, True)]
            detail = {**record, "session": session_id}
            if unfiltered or safe_rows:
                state = statuses.get(session_id, {})
                latest_at = safe_rows[0]["at"] if safe_rows else None
                if unfiltered or (state.get("evidence_at") == latest_at and runs_by_session.get(session_id, set()) == {run_id}):
                    detail.update(state)
                if safe_rows:
                    latest = safe_rows[0]
                    detail.update({"last_event": latest["kind"], "last_observation": latest["at"], "current_turn_id": state.get("latest_turn_id") or latest["event_id"]})
                for column, label in (("role", "role"), ("model", "model"), ("effort", "reasoning_effort")):
                    val = next((e[column] for e in safe_rows if e.get(column)), None)
                    if val: detail[label] = val
            if unfiltered or safe_rows:
                session_details.append(detail)
        evidence_args = [run_id]; session_clause = ""
        if session_ids:
            session_clause = " OR session IN (" + ",".join("?" for _ in session_ids) + ")"; evidence_args.extend(session_ids)
        evidence = query("SELECT kind,at,event_id,role,model,effort,revision,attempt,pr,branch,project,issue,session,run_id FROM events WHERE run_id=?" + session_clause + " ORDER BY at DESC,rowid DESC LIMIT 200", evidence_args)
        evidence = [e for e in evidence if safe_evidence(e, e.get("session") is not None and e.get("run_id") is None)]
        def latest_field(name): return next((event[name] for event in evidence if event.get(name) is not None), None)
        roles = list(dict.fromkeys(event["role"] for event in evidence if event.get("role")))
        models = list(dict.fromkeys(event["model"] for event in evidence if event.get("model")))
        efforts = list(dict.fromkeys(event["effort"] for event in evidence if event.get("effort")))
        project_name = next((x["project"] for x in visible_work), None)
        issue_number = next((int(x["value"]) for x in visible_work if x["kind"] == "issue" and x["value"].isdigit()), None)
        pr_number = latest_field("pr")
        github_pr = query("SELECT branch FROM github WHERE project=? AND kind='prs' AND number=?", (project_name, pr_number)) if project_name and pr_number else []
        primary = session_details[0] if len(session_details) == 1 else {}
        lifecycle = [x.get("lifecycle_status") for x in session_details]
        status_value = "potentially_stalled" if "potentially_stalled" in lifecycle else "running" if "running" in lifecycle else "unknown" if "unknown" in lifecycle or not lifecycle else "terminated"
        result.append({**r, "session": session_ids[0] if len(session_ids) == 1 else None, "sessions": session_details,
            "roles": roles, "models": models, "reasoning_efforts": efforts, "role": latest_field("role") or primary.get("role"),
            "model": latest_field("model") or primary.get("model"), "reasoning_effort": latest_field("effort") or primary.get("reasoning_effort"),
            "revision": latest_field("revision"), "attempt": latest_field("attempt") or r.get("attempt"), "pr": pr_number,
            "branch": latest_field("branch") or (github_pr[0]["branch"] if github_pr else None), "lifecycle_status": status_value,
            "last_observation": latest_field("at") or primary.get("last_observation"),
            "current_turn_id": primary.get("current_turn_id") or next((e["event_id"] for e in evidence if e["event_id"]), None),
            "current_activity": primary.get("last_event") or (evidence[0]["kind"] if evidence else None), "task_description": None,
            "elapsed_seconds": primary.get("elapsed_seconds"), "work": visible_work, "project": project_name, "issue": issue_number,
            "context_only": False, "outside_filter": False})
    return result

UI_DIST = Path(os.getenv("DASHBOARD_UI_DIST", str(Path(__file__).with_name("ui") / "dist")))
if UI_DIST.is_dir():
    if (UI_DIST / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=UI_DIST / "assets"), name="assets")
    @app.get("/")
    def index(): return FileResponse(UI_DIST / "index.html")
