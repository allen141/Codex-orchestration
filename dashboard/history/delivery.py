"""Read-only, bounded queries used by the delivery history dashboard."""

EVENT_COLUMNS = (
    "id,kind,at,origin,project,issue,revision,pr,sha,session,observer_session,"
    "run_id,attempt,role,model,effort,state,launcher_type,launcher_id,"
    "parent_run_id,retry_of,worker_limit,reserve,active_workers"
)


def _where(start, end, project=None, role=None, model=None, alias=""):
    col = lambda name: (alias + "." if alias else "") + name
    clauses = ["(? IS NULL OR (" + col("at") + " IS NOT NULL AND datetime(" + col("at") + ")>=datetime(?)))",
               "(? IS NULL OR (" + col("at") + " IS NOT NULL AND datetime(" + col("at") + ")<datetime(?)))",
               "(? IS NULL OR " + col("project") + "=?)", "(? IS NULL OR " + col("role") + "=?)",
               "(? IS NULL OR " + col("model") + "=?)"]
    args = [start, start, end, end, project, project, role, role, model, model]
    return " AND ".join(clauses), args


def delivery(select, *, start=None, end=None, project=None, role=None, model=None):
    """Return direct structured observations without joining or reallocating capacity."""
    where, args = _where(start, end, project, role, model)
    event_count = select("SELECT count(*) AS n FROM events WHERE " + where, args)[0]["n"]
    events = select("SELECT " + EVENT_COLUMNS + " FROM events WHERE " + where +
                    " ORDER BY datetime(at) DESC,id DESC LIMIT 2000", args)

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
                   u.tokens,u.measurement,e.project AS direct_project,e.role AS direct_role,
                   e.model AS direct_model,e.event_id,s.channel,
                   CASE WHEN (SELECT count(DISTINCT rw.project) FROM run_work rw
                              WHERE rw.run_id=coalesce(u.run_id,e.run_id)
                              AND rw.kind IN ('issue','feature'))=1
                        THEN (SELECT min(rw.project) FROM run_work rw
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
    usage_conditions = ["(? IS NULL OR (at IS NOT NULL AND datetime(at)>=datetime(?)))",
                        "(? IS NULL OR (at IS NOT NULL AND datetime(at)<datetime(?)))",
                        "(? IS NULL OR project=?)", "(? IS NULL OR role=?)", "(? IS NULL OR model=?)"]
    usage_args = [start, start, end, end, project, project, role, role, model, model]
    usage_count = select(usage_cte + "SELECT count(*) AS n FROM attributed WHERE " +
                         " AND ".join(usage_conditions), usage_args)[0]["n"]
    usage = select(usage_cte + "SELECT event,at,session,run_id,tokens,measurement,project,role,model,channel,"
                   "project_attribution,role_attribution,model_attribution FROM attributed WHERE " +
                   " AND ".join(usage_conditions) +
                   " ORDER BY datetime(at) DESC,event,session LIMIT 2000", usage_args)

    hold_clauses = ["(? IS NULL OR (ended_at IS NULL OR datetime(ended_at)>=datetime(?)))",
                    "(? IS NULL OR datetime(started_at)<datetime(?))",
                    "(? IS NULL OR project=? OR project IS NULL)"]
    hold_args = [start, start, end, end, project, project]
    hold_count = select("SELECT count(*) AS n FROM hold_intervals WHERE " +
                        " AND ".join(hold_clauses), hold_args)[0]["n"]
    holds = select("SELECT kind,project,issue,started_at,ended_at,cause,actor,event "
                   "FROM hold_intervals WHERE " + " AND ".join(hold_clauses) +
                   " ORDER BY datetime(started_at) DESC LIMIT 1000", hold_args)

    event_run_ids = sorted({row["run_id"] for row in events if row.get("run_id")})
    runs = []
    if event_run_ids:
        marks = ",".join("?" for _ in event_run_ids[:2000])
        runs = select("SELECT run_id,launcher_type,launcher_id,parent_run_id,launched_at,retry_of,attempt "
                      "FROM agent_runs WHERE run_id IN (" + marks + ") ORDER BY launched_at,run_id",
                      event_run_ids[:2000])

    facets = {
        "projects": [row["value"] for row in select(
            "SELECT DISTINCT project AS value FROM events WHERE project IS NOT NULL ORDER BY project")],
        "roles": [row["value"] for row in select(
            "SELECT DISTINCT role AS value FROM events WHERE role IS NOT NULL ORDER BY role")],
        "models": [row["value"] for row in select(
            "SELECT DISTINCT model AS value FROM events WHERE model IS NOT NULL ORDER BY model")],
    }
    sources = select("SELECT kind,checked,succeeded,error,rejected FROM sources "
                     "ORDER BY checked DESC LIMIT 50")
    return {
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
            "capacity": {"total": sample_count, "returned": len(samples), "complete": sample_count <= len(samples)},
            "configuration": {"total": config_count, "returned": len(configuration), "complete": config_count <= len(configuration)},
            "usage": {"total": usage_count, "returned": len(usage), "complete": usage_count <= len(usage)},
            "holds": {"total": hold_count, "returned": len(holds), "complete": hold_count <= len(holds)},
            "capacity_history_retained": True,
        },
    }


def detail(select, *, project=None, issue=None, run_id=None):
    """Fetch safe issue or run detail from the local read-only history store."""
    if issue is not None:
        state = select("SELECT project,issue,revision,pr,sha,state,at,run_id,attempt,role,model,session "
                       "FROM job_state WHERE project=? AND issue=? LIMIT 1", (project, issue))
        github = select("SELECT project,kind,number,state,updated_at,milestone,parent,sha,conclusion,draft "
                        "FROM github WHERE project=? AND kind='issues' AND number=? LIMIT 1",
                        (project, issue))
        events = select("SELECT " + EVENT_COLUMNS + " FROM events WHERE project=? AND issue=? "
                        "ORDER BY datetime(at),id LIMIT 1000", (project, issue))
        return {"kind": "issue", "state": state[0] if state else None,
                "github": github[0] if github else None, "events": events,
                "coverage": {"events_returned": len(events), "complete": len(events) < 1000}}
    if run_id:
        if run_id.startswith("session:"):
            session = run_id[len("session:"):]
            runs = [{"run_id": run_id, "launcher_type": "unknown", "launcher_id": None,
                     "parent_run_id": None, "launched_at": None, "retry_of": None, "attempt": None}]
            sessions = select("SELECT session,channel,parent_session,created_at,last_activity FROM sessions "
                              "WHERE session=? LIMIT 1", (session,))
            events = select("SELECT " + EVENT_COLUMNS + " FROM events WHERE session=? "
                            "ORDER BY datetime(at),id LIMIT 1000", (session,))
            usage = select("SELECT event,session,run_id,tokens,measurement FROM agent_usage "
                           "WHERE session=? ORDER BY event LIMIT 1000", (session,))
        else:
            runs = select("SELECT run_id,launcher_type,launcher_id,parent_run_id,launched_at,retry_of,attempt "
                          "FROM agent_runs WHERE run_id=? LIMIT 1", (run_id,))
            sessions = select("SELECT session,channel,parent_session,created_at,last_activity FROM sessions "
                              "WHERE session IN (SELECT session FROM run_sessions WHERE run_id=?) "
                              "ORDER BY session LIMIT 100", (run_id,))
            session_ids = [row["session"] for row in sessions]
            clauses = ["run_id=?"]
            args = [run_id]
            if session_ids:
                clauses.append("session IN (" + ",".join("?" for _ in session_ids) + ")")
                args.extend(session_ids)
            events = select("SELECT " + EVENT_COLUMNS + " FROM events WHERE " +
                            " OR ".join(clauses) + " ORDER BY datetime(at),id LIMIT 1000", args)
            usage = select("SELECT event,session,run_id,tokens,measurement FROM agent_usage "
                           "WHERE run_id=? ORDER BY event,session LIMIT 1000", (run_id,))
        return {"kind": "run", "run": runs[0] if runs else None, "sessions": sessions,
                "events": events, "usage": usage,
                "coverage": {"events_returned": len(events), "complete": len(events) < 1000}}
    return {"kind": "unavailable", "state": None, "events": [],
            "coverage": {"events_returned": 0, "complete": True}}
