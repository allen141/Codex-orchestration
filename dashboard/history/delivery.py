"""Read-only, bounded queries used by the delivery history dashboard."""

EVENT_COLUMNS = (
    "id,event_id,kind,at,origin,project,issue,revision,pr,sha,session,observer_session,"
    "run_id,attempt,role,model,effort,state,launcher_type,launcher_id,"
    "parent_run_id,retry_of,worker_limit,reserve,active_workers"
)

PROJECT_SCOPES = {
    "codex_orchestration": "allen141/Codex-orchestration",
    "allen141/Codex-orchestration": "allen141/Codex-orchestration",
    "meal_tracker": "allen141/meal_tracker",
    "allen141/meal_tracker": "allen141/meal_tracker",
}


def _project_values(project):
    if project is None:
        return []
    canonical = PROJECT_SCOPES.get(project, project)
    aliases = [name for name, target in PROJECT_SCOPES.items() if target == canonical]
    return sorted(set(aliases + [canonical]))


def _project_clause(project, column="project", *, include_global=False):
    if project is None:
        return ("1=1", [])
    values = _project_values(project)
    clause = column + " IN (" + ",".join("?" for _ in values) + ")"
    if include_global:
        clause = "(" + clause + " OR " + column + " IS NULL)"
    return clause, values


def _event_scope_clause(project=None, issue=None, alias="e"):
    project_column = alias + ".project"
    issue_column = alias + ".issue"
    if project is not None and issue is not None:
        values = _project_values(project)
        marks = ",".join("?" for _ in values)
        return ("((" + project_column + " IN (" + marks + ") AND " + issue_column + "=?) OR EXISTS "
                "(SELECT 1 FROM work w WHERE w.event=" + alias + ".id AND w.project IN (" + marks + ") "
                "AND w.kind='issue' AND w.value=?))", values + [issue] + values + [str(issue)])
    if project is not None:
        values = _project_values(project)
        marks = ",".join("?" for _ in values)
        return ("(" + project_column + " IN (" + marks + ") OR EXISTS (SELECT 1 FROM work w WHERE "
                "w.event=" + alias + ".id AND w.project IN (" + marks + ")))", values + values)
    if issue is not None:
        return ("(" + issue_column + "=? OR EXISTS (SELECT 1 FROM work w WHERE w.event=" + alias +
                ".id AND w.kind='issue' AND w.value=?))", [issue, str(issue)])
    return "1=1", []


def _dedupe_review_outcomes(rows):
    seen, result = set(), []
    for row in rows:
        if row.get("kind") == "observation" and row.get("role") == "independent_review":
            state = (row.get("state") or "").lower()
            if any(state.endswith(suffix) for suffix in ("_approved", "_changes_requested")):
                identity = row.get("session") or row.get("observer_session") or row.get("run_id") or row.get("event_id") or row.get("id")
                key = ("review", row.get("project"), row.get("issue"), identity,
                       row.get("attempt"), row.get("sha"), state.rsplit("_", 1)[-1])
                if key in seen:
                    continue
                seen.add(key)
        result.append(row)
    return result


def _where(start, end, project=None, role=None, model=None, alias=""):
    col = lambda name: (alias + "." if alias else "") + name
    clauses, args = [], []
    if start is not None:
        clauses.append("(" + col("at") + " IS NOT NULL AND datetime(" + col("at") + ")>=datetime(?))")
        args.append(start)
    if end is not None:
        clauses.append("(" + col("at") + " IS NOT NULL AND datetime(" + col("at") + ")<datetime(?))")
        args.append(end)
    project_clause, project_args = _project_clause(project, col("project"))
    if project is not None:
        clauses.append(project_clause)
        args.extend(project_args)
    if role is not None:
        clauses.append(col("role") + "=?")
        args.append(role)
    if model is not None:
        clauses.append(col("model") + "=?")
        args.append(model)
    return (" AND ".join(clauses) if clauses else "1=1"), args


def _uninitialized():
    return {
        "available": False,
        "status": "uninitialized",
        "events": [],
        "runs": [],
        "capacity": {"samples": [], "scope": "host-wide"},
        "configuration": {"samples": [], "scope": "host-wide"},
        "usage": [],
        "holds": [],
        "facets": {"projects": [], "roles": [], "models": []},
        "sources": [],
        "coverage": {
            "events": {"total": None, "returned": 0, "complete": False},
            "capacity": {"total": None, "returned": 0, "complete": False},
            "configuration": {"total": None, "returned": 0, "complete": False},
            "usage": {"total": None, "returned": 0, "complete": False},
            "holds": {"total": None, "returned": 0, "complete": False},
            "outcomes": {"total": None, "returned": 0, "complete": False},
            "capacity_history_retained": True,
        },
    }


OUTCOME_SQL = """(
    (kind IN ('post_merge', 'post_merge_verification') AND
      (lower(state) IN ('verified','success','passed','complete','completed') OR
       lower(state) GLOB 'd[0-9]*_verified*' OR lower(state) GLOB 'repair[0-9]*_verified*'))
    OR (kind='observation' AND
      (lower(state) GLOB 'd[0-9]*_verified*' OR lower(state) GLOB 'repair[0-9]*_verified*' OR
       lower(state) GLOB 'review_*_approved' OR lower(state) GLOB 'review_*_changes_requested' OR
       lower(state) IN ('review_approved','review_changes_requested','review_change_requested','review_request_changes') OR
       (lower(role)='independent_review' AND
        (lower(state) GLOB 'd[0-9]*_approved' OR lower(state) GLOB 'd[0-9]*_changes_requested' OR
         lower(state) GLOB 'repair[0-9]*_approved' OR lower(state) GLOB 'repair[0-9]*_changes_requested'))))
    OR (kind IN ('review','review_completed','review_outcome','review_result','review_approved',
                 'review_changes_requested','independent_review') AND
      (lower(state) IN ('approved','approve','accepted','changes_requested','change_requested','request_changes') OR
       lower(state) GLOB '*_approved' OR lower(state) GLOB '*_changes_requested' OR
       lower(state) GLOB '*_change_requested' OR lower(state) GLOB '*_request_changes'))
    OR (kind IN ('ci','ci_completed','ci_failed','check_run') AND
      lower(state) IN ('failed','failure','error','cancelled'))
)"""


def delivery(select, *, start=None, end=None, project=None, role=None, model=None):
    """Return direct structured observations without joining or reallocating capacity."""
    where, args = _where(start, end, project, role, model)
    event_counts = select("SELECT count(*) AS n FROM events WHERE " + where, args)
    if not event_counts:
        return _uninitialized()
    event_count = event_counts[0]["n"]

    # Preserve terminal outcomes ahead of low-level activity when the selected
    # range is larger than the bounded timeline. The same 2,000-row cap applies
    # to the combined result; coverage reports whether outcome evidence itself
    # was truncated.
    outcome_sql = "(lower(coalesce(origin,''))<>'snapshot' AND COALESCE(" + OUTCOME_SQL + ",0))"
    outcome_count = select("SELECT count(*) AS n FROM events WHERE " + where + " AND " + outcome_sql, args)[0]["n"]
    outcomes = select("SELECT " + EVENT_COLUMNS + " FROM events WHERE " + where + " AND " + outcome_sql +
                      " ORDER BY datetime(at) DESC,id DESC LIMIT 2000", args)
    outcomes = _dedupe_review_outcomes(outcomes)
    if outcome_count <= 2000:
        outcome_count = len(outcomes)
    remaining = max(0, 2000 - len(outcomes))
    other_events = []
    if remaining:
        other_events = select("SELECT " + EVENT_COLUMNS + " FROM events WHERE " + where + " AND NOT " + outcome_sql +
                              " ORDER BY datetime(at) DESC,id DESC LIMIT " + str(remaining), args)
    events = sorted(outcomes + other_events,
                    key=lambda row: (row.get("at") or "", row.get("id") or ""), reverse=True)

    # Capacity samples are service-wide. Keep this query independent of issue,
    # run and session associations so joins cannot multiply shared usage.
    sample_where = ("(? IS NULL OR (sampled_at IS NOT NULL AND datetime(sampled_at)>=datetime(?))) "
                    "AND (? IS NULL OR (sampled_at IS NOT NULL AND datetime(sampled_at)<datetime(?)))")
    sample_args = [start, start, end, end]
    sample_count = select("SELECT count(*) AS n FROM capacity WHERE " + sample_where,
                          sample_args)[0]["n"]
    samples = select("SELECT event,sampled_at,window,minutes,used,remaining,resets_at,reserve "
                     "FROM capacity WHERE " + sample_where +
                     " ORDER BY datetime(sampled_at) DESC,event,window LIMIT 1000", sample_args)

    config_where = ("(? IS NULL OR (at IS NOT NULL AND datetime(at)>=datetime(?))) "
                    "AND (? IS NULL OR (at IS NOT NULL AND datetime(at)<datetime(?))) "
                    "AND (worker_limit IS NOT NULL OR reserve IS NOT NULL OR active_workers IS NOT NULL)")
    config_args = [start, start, end, end]
    config_count = select("SELECT count(*) AS n FROM events WHERE " + config_where,
                          config_args)[0]["n"]
    configuration = select("SELECT id,at,worker_limit,reserve,active_workers,origin,project "
                           "FROM events WHERE " + config_where +
                           " ORDER BY datetime(at) DESC,id DESC LIMIT 500", config_args)

    # agent_usage is already a per-session counter delta. Attribute only from
    # exact turn context or a run with a single observed project/role. Scalar
    # lookups avoid multiplying usage across issues, features or retries.
    usage_cte = """
        WITH usage_context AS (
            SELECT u.event,e.at,u.session,coalesce(u.run_id,e.run_id) AS run_id,
                   u.tokens,u.measurement,
                   CASE e.project WHEN 'codex_orchestration' THEN 'allen141/Codex-orchestration'
                                  WHEN 'meal_tracker' THEN 'allen141/meal_tracker'
                                  ELSE e.project END AS direct_project,e.role AS direct_role,
                   e.model AS direct_model,e.event_id,s.channel,
                   CASE WHEN (SELECT count(DISTINCT CASE rw.project
                                    WHEN 'codex_orchestration' THEN 'allen141/Codex-orchestration'
                                    WHEN 'meal_tracker' THEN 'allen141/meal_tracker'
                                    ELSE rw.project END) FROM run_work rw
                              WHERE rw.run_id=coalesce(u.run_id,e.run_id)
                              AND rw.kind IN ('issue','feature'))=1
                        THEN (SELECT min(CASE rw.project
                              WHEN 'codex_orchestration' THEN 'allen141/Codex-orchestration'
                              WHEN 'meal_tracker' THEN 'allen141/meal_tracker'
                              ELSE rw.project END) FROM run_work rw
                              WHERE rw.run_id=coalesce(u.run_id,e.run_id)
                              AND rw.kind IN ('issue','feature')) END AS context_project,
                   CASE WHEN (SELECT count(DISTINCT r.role) FROM events r
                              WHERE r.run_id=coalesce(u.run_id,e.run_id) AND r.role IS NOT NULL)=1
                        THEN (SELECT min(r.role) FROM events r
                              WHERE r.run_id=coalesce(u.run_id,e.run_id) AND r.role IS NOT NULL) END AS context_role,
                   CASE WHEN (SELECT count(DISTINCT t.model) FROM events t
                              WHERE t.session=u.session AND t.event_id=e.event_id
                              AND t.kind='turn_context' AND t.model IS NOT NULL)=1
                        THEN (SELECT min(t.model) FROM events t
                              WHERE t.session=u.session AND t.event_id=e.event_id
                              AND t.kind='turn_context' AND t.model IS NOT NULL) END AS context_model
            FROM agent_usage u JOIN events e ON e.id=u.event
            LEFT JOIN sessions s ON s.session=u.session
        ), attributed AS (
            SELECT event,at,session,run_id,tokens,measurement,channel,
                   coalesce(direct_project,context_project) AS project,
                   coalesce(direct_role,context_role) AS role,
                   coalesce(direct_model,context_model) AS model,
                   CASE WHEN direct_project IS NOT NULL THEN 'direct'
                        WHEN context_project IS NOT NULL THEN 'run context' ELSE 'unavailable' END AS project_attribution,
                   CASE WHEN direct_role IS NOT NULL THEN 'direct'
                        WHEN context_role IS NOT NULL THEN 'run context' ELSE 'unavailable' END AS role_attribution,
                   CASE WHEN direct_model IS NOT NULL THEN 'direct'
                        WHEN context_model IS NOT NULL THEN 'turn context' ELSE 'unavailable' END AS model_attribution
            FROM usage_context
        )
    """
    usage_where, usage_args = _where(start, end, project, role, model)
    usage_count = select(usage_cte + "SELECT count(*) AS n FROM attributed WHERE " +
                         usage_where, usage_args)[0]["n"]
    usage = select(usage_cte + "SELECT event,at,session,run_id,tokens,measurement,project,role,model,channel,"
                   "project_attribution,role_attribution,model_attribution FROM attributed WHERE " + usage_where +
                   " ORDER BY datetime(at) DESC,event,session LIMIT 2000", usage_args)

    hold_clauses, hold_args = [], []
    if start is not None:
        hold_clauses.append("(ended_at IS NULL OR datetime(ended_at)>datetime(?))")
        hold_args.append(start)
    if end is not None:
        hold_clauses.append("datetime(started_at)<datetime(?)")
        hold_args.append(end)
    hold_project_clause, hold_project_args = _project_clause(project, "project", include_global=True)
    if project is not None:
        hold_clauses.append(hold_project_clause)
        hold_args.extend(hold_project_args)
    hold_where = " AND ".join(hold_clauses) if hold_clauses else "1=1"
    hold_count = select("SELECT count(*) AS n FROM hold_intervals WHERE " + hold_where, hold_args)[0]["n"]
    holds = select("SELECT kind,project,issue,started_at,ended_at,cause,actor,event "
                   "FROM hold_intervals WHERE " + hold_where +
                   " ORDER BY datetime(started_at) DESC LIMIT 1000", hold_args)

    event_run_ids = sorted({row["run_id"] for row in events if row.get("run_id")})
    runs = []
    if event_run_ids:
        marks = ",".join("?" for _ in event_run_ids[:2000])
        runs = select("SELECT run_id,launcher_type,launcher_id,parent_run_id,launched_at,retry_of,attempt "
                      "FROM agent_runs WHERE run_id IN (" + marks + ") ORDER BY launched_at,run_id",
                      event_run_ids[:2000])

    facets = {
        "projects": sorted({PROJECT_SCOPES.get(row["value"], row["value"]) for row in select(
            "SELECT DISTINCT project AS value FROM events WHERE project IS NOT NULL ORDER BY project")}),
        "roles": [row["value"] for row in select(
            "SELECT DISTINCT role AS value FROM events WHERE role IS NOT NULL ORDER BY role")],
        "models": [row["value"] for row in select(
            "SELECT DISTINCT model AS value FROM events WHERE model IS NOT NULL ORDER BY model")],
    }
    sources = select("SELECT kind,checked,succeeded,error,rejected FROM sources "
                     "ORDER BY checked DESC LIMIT 50")
    return {
        "available": True,
        "status": "ready",
        "events": events,
        "runs": runs,
        "capacity": {"samples": samples, "scope": "host-wide"},
        "configuration": {"samples": configuration, "scope": "host-wide"},
        "usage": usage,
        "holds": holds,
        "facets": facets,
        "sources": sources,
        "coverage": {
            "events": {"total": event_count, "returned": len(events), "complete": event_count <= len(events)},
            "outcomes": {"total": outcome_count, "returned": len(outcomes), "complete": outcome_count <= len(outcomes)},
            "capacity": {"total": sample_count, "returned": len(samples), "complete": sample_count <= len(samples)},
            "configuration": {"total": config_count, "returned": len(configuration), "complete": config_count <= len(configuration)},
            "usage": {"total": usage_count, "returned": len(usage), "complete": usage_count <= len(usage)},
            "holds": {"total": hold_count, "returned": len(holds), "complete": hold_count <= len(holds)},
            "capacity_history_retained": True,
        },
    }


def detail(select, *, project=None, issue=None, run_id=None):
    """Fetch safe details while retaining explicit run/project boundaries."""
    if issue is not None and not run_id:
        if not project:
            return {"kind": "unavailable", "state": None, "events": [],
                    "coverage": {"events_returned": 0, "complete": True}}
        project_clause, project_args = _project_clause(project)
        state = select("SELECT project,issue,revision,pr,sha,state,at,run_id,attempt,role,model,session "
                       "FROM job_state WHERE " + project_clause + " AND issue=? "
                       "ORDER BY datetime(at) DESC LIMIT 1", project_args + [issue])
        github = select("SELECT project,kind,number,state,updated_at,milestone,parent,sha,conclusion,draft "
                        "FROM github WHERE " + project_clause + " AND kind='issues' AND number=? "
                        "ORDER BY datetime(updated_at) DESC LIMIT 1", project_args + [issue])
        scope_clause, scope_args = _event_scope_clause(project, issue)
        events = select("SELECT " + EVENT_COLUMNS + " FROM events e WHERE " + scope_clause +
                        " ORDER BY datetime(e.at),e.id LIMIT 1000", scope_args)
        return {"kind": "issue", "state": state[0] if state else None,
                "github": github[0] if github else None, "events": events,
                "coverage": {"events_returned": len(events), "complete": len(events) < 1000}}

    if not run_id:
        return {"kind": "unavailable", "state": None, "events": [],
                "coverage": {"events_returned": 0, "complete": True}}

    if run_id.startswith("session:"):
        session = run_id[len("session:"):]
        runs = [{"run_id": run_id, "launcher_type": "unknown", "launcher_id": None,
                 "parent_run_id": None, "launched_at": None, "retry_of": None, "attempt": None}]
        sessions = select("SELECT session,channel,parent_session,created_at,last_activity FROM sessions "
                          "WHERE session=? LIMIT 1", (session,))
        clauses = ["e.session=?", "e.run_id IS NULL", "NOT EXISTS "
                   "(SELECT 1 FROM run_sessions assigned WHERE assigned.session=e.session)"]
        args = [session]
        usage_identity = ("u.session=? AND u.run_id IS NULL AND e.run_id IS NULL AND NOT EXISTS "
                          "(SELECT 1 FROM run_sessions assigned WHERE assigned.session=u.session)")
        usage_args = [session]
        work_id = run_id
    else:
        runs = select("SELECT run_id,launcher_type,launcher_id,parent_run_id,launched_at,retry_of,attempt "
                      "FROM agent_runs WHERE run_id=? LIMIT 1", (run_id,))
        if not runs:
            return {"kind": "run", "run": None, "sessions": [], "events": [], "usage": [], "work": [],
                    "coverage": {"events_returned": 0, "complete": True}}
        clauses = ["(e.run_id=? OR (e.run_id IS NULL AND e.session IN ("
                   "SELECT rs.session FROM run_sessions rs WHERE rs.run_id=? AND NOT EXISTS "
                   "(SELECT 1 FROM run_sessions other WHERE other.session=rs.session AND other.run_id<>rs.run_id))))"]
        args = [run_id, run_id]
        usage_identity = ("((u.run_id=? AND (e.run_id IS NULL OR e.run_id=?)) OR "
                          "(e.run_id=? AND (u.run_id IS NULL OR u.run_id=?)) OR "
                          "(u.run_id IS NULL AND e.run_id IS NULL AND EXISTS "
                          "(SELECT 1 FROM run_sessions rs WHERE rs.run_id=? AND rs.session=u.session AND NOT EXISTS "
                          "(SELECT 1 FROM run_sessions other WHERE other.session=rs.session AND other.run_id<>rs.run_id))))")
        usage_args = [run_id, run_id, run_id, run_id, run_id]
        work_id = run_id

    scope_clause, scope_args = _event_scope_clause(project, issue)
    clauses.append(scope_clause)
    args.extend(scope_args)
    events = select("SELECT " + EVENT_COLUMNS + " FROM events e WHERE " + " AND ".join(clauses) +
                    " ORDER BY datetime(e.at),e.id LIMIT 1000", args)

    usage_clauses = [usage_identity, scope_clause]
    usage_args.extend(scope_args)
    usage = select("SELECT u.event,u.session,u.run_id,u.tokens,u.measurement FROM agent_usage u "
                   "JOIN events e ON e.id=u.event WHERE " + " AND ".join(usage_clauses) +
                   " ORDER BY e.at,u.event,u.session LIMIT 1000", usage_args)

    work_clause, work_args = _project_clause(project, "project")
    work_conditions = ["run_id=?", work_clause]
    work_query_args = [work_id] + work_args
    if issue is not None:
        work_conditions.append("(kind<>'issue' OR value=?)")
        work_query_args.append(str(issue))
    work_rows = select("SELECT project,kind,value FROM run_work WHERE " + " AND ".join(work_conditions) +
                       " ORDER BY project,kind,value LIMIT 500", work_query_args)
    work = list({(PROJECT_SCOPES.get(row["project"], row["project"]), row["kind"], row["value"]):
                 {"project": PROJECT_SCOPES.get(row["project"], row["project"]),
                  "kind": row["kind"], "value": row["value"]}
                 for row in work_rows}.values())
    session_ids = sorted({row["session"] for row in events if row.get("session")})
    sessions = []
    if session_ids:
        marks = ",".join("?" for _ in session_ids[:100])
        sessions = select("SELECT session,channel,parent_session,created_at,last_activity FROM sessions "
                          "WHERE session IN (" + marks + ") ORDER BY session LIMIT 100", session_ids[:100])
    return {"kind": "run", "run": runs[0] if runs else None, "sessions": sessions,
            "events": events, "usage": usage, "work": work,
            "coverage": {"events_returned": len(events), "complete": len(events) < 1000}}
