PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS sources (
    source TEXT PRIMARY KEY, kind TEXT NOT NULL, checked TEXT NOT NULL,
    succeeded TEXT, error TEXT, rejected INTEGER DEFAULT 0,
    identity TEXT, size INTEGER, modified INTEGER, offset INTEGER,
    anchor TEXT, session TEXT
);
CREATE TABLE IF NOT EXISTS source_relocations (
    predecessor TEXT PRIMARY KEY REFERENCES sources(source),
    successor TEXT NOT NULL REFERENCES sources(source),
    identity TEXT NOT NULL, consumed INTEGER NOT NULL, anchor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, at TEXT, origin TEXT NOT NULL,
    event_id TEXT, project TEXT, issue INTEGER, revision INTEGER, pr INTEGER,
    sha TEXT, branch TEXT, queue_position INTEGER, session TEXT, observer_session TEXT, run_id TEXT, attempt INTEGER,
    role TEXT, model TEXT, effort TEXT, previous TEXT, state TEXT,
    launcher_type TEXT, launcher_id TEXT, parent_run_id TEXT,
    launched_at TEXT, retry_of TEXT, parent_session TEXT,
    channel TEXT, tokens INTEGER, archived INTEGER,
    worker_limit INTEGER, reserve REAL, active_workers INTEGER
);
CREATE INDEX IF NOT EXISTS issue_history ON events(project, issue, at);
CREATE INDEX IF NOT EXISTS agent_history ON events(run_id, at);
CREATE INDEX IF NOT EXISTS session_history ON events(session, at);
CREATE TABLE IF NOT EXISTS evidence (
    event TEXT REFERENCES events, source TEXT REFERENCES sources,
    PRIMARY KEY(event, source)
);
CREATE TABLE IF NOT EXISTS work (
    event TEXT REFERENCES events, project TEXT, kind TEXT, value TEXT,
    PRIMARY KEY(event, project, kind, value)
);
CREATE TABLE IF NOT EXISTS capacity (
    event TEXT REFERENCES events, sampled_at TEXT, window TEXT, minutes INTEGER,
    used REAL, remaining REAL, resets_at TEXT, reserve REAL,
    PRIMARY KEY(event, window)
);
CREATE TABLE IF NOT EXISTS agent_usage (
    event TEXT REFERENCES events, session TEXT, run_id TEXT, tokens INTEGER,
    measurement TEXT NOT NULL, source_event TEXT,
    PRIMARY KEY(event,session)
);
CREATE INDEX IF NOT EXISTS agent_usage_session ON agent_usage(session,event);
CREATE INDEX IF NOT EXISTS sample_time ON capacity(sampled_at);
CREATE TABLE IF NOT EXISTS holds (
    event TEXT REFERENCES events, kind TEXT, project TEXT, issue INTEGER,
    active INTEGER, cause TEXT, actor TEXT, PRIMARY KEY(event, kind, project, issue)
);
-- Only explicit run identifiers belong here. Keep dangling edges as supplied.
CREATE TABLE IF NOT EXISTS agent_runs (
    run_id TEXT PRIMARY KEY, launcher_type TEXT, launcher_id TEXT,
    parent_run_id TEXT, launched_at TEXT, retry_of TEXT, attempt INTEGER
);
CREATE TABLE IF NOT EXISTS run_sessions (
    run_id TEXT REFERENCES agent_runs, session TEXT, PRIMARY KEY(run_id, session)
);
CREATE INDEX IF NOT EXISTS by_session ON run_sessions(session);
-- Supplemental evidence keyed by the existing, replay-stable event ID.
CREATE TABLE IF NOT EXISTS event_session_attribution (
    event TEXT PRIMARY KEY REFERENCES events(id), session TEXT, observer_session TEXT
);
CREATE VIEW IF NOT EXISTS event_run_sessions AS
WITH recorded AS (
    SELECT e.id, e.run_id, e.session, e.observer_session,
           e.origin='log' AND e.run_id <> 'session:' || e.session AND e.observer_session IS NULL
               AND (e.launcher_type='coordinator' AND e.session=e.launcher_id OR
                    (e.launcher_type IS NULL AND e.launcher_id IS NULL
                     AND r.launcher_type='coordinator' AND e.session=r.launcher_id))
               AND (e.kind IN ('launch_requested','launch_failed') OR
                    (e.kind IN ('observation','implementation','independent_review') AND
                     e.role IN ('implementation','implementer','independent_review','reviewer')))
               AS legacy_observer
    FROM events e LEFT JOIN agent_runs r ON r.run_id=e.run_id WHERE e.run_id IS NOT NULL
)
SELECT r.id AS event, r.run_id,
       CASE WHEN a.event IS NOT NULL THEN a.session
            WHEN r.legacy_observer THEN NULL ELSE r.session END AS session,
       coalesce(a.observer_session, r.observer_session,
                CASE WHEN r.legacy_observer THEN r.session END) AS observer_session
FROM recorded r LEFT JOIN event_session_attribution a ON a.event=r.id;
CREATE TABLE IF NOT EXISTS sessions (
    session TEXT PRIMARY KEY, channel TEXT, parent_session TEXT,
    created_at TEXT, last_activity TEXT
);
-- Pair turns only within a session and only when a safe turn identifier exists.
CREATE VIEW IF NOT EXISTS task_elapsed AS
WITH starts AS (
    SELECT session,event_id AS turn_id,at AS started_at,rowid AS seq
    FROM events WHERE kind='task_started' AND session IS NOT NULL AND event_id IS NOT NULL AND at IS NOT NULL
), paired AS (
    SELECT s.session,s.turn_id,s.started_at,
           (SELECT e.at FROM events e WHERE e.session=s.session AND e.event_id=s.turn_id
            AND e.kind IN ('task_complete','turn_aborted') AND e.at>=s.started_at
            ORDER BY e.at,e.rowid LIMIT 1) AS ended_at,
           (SELECT max(e.at) FROM events e WHERE e.session=s.session) AS observed_at,
           row_number() OVER (PARTITION BY s.session,s.turn_id ORDER BY s.started_at,s.seq) AS attempt
    FROM starts s
)
SELECT session,turn_id,started_at,ended_at,
       CASE WHEN ended_at IS NOT NULL THEN max(0,round((julianday(ended_at)-julianday(started_at))*86400))
            WHEN observed_at IS NOT NULL THEN max(0,round((julianday(observed_at)-julianday(started_at))*86400))
            ELSE NULL END AS elapsed_seconds,
       CASE WHEN ended_at IS NOT NULL THEN 'complete' ELSE 'open' END AS elapsed_status
FROM paired WHERE attempt=1;

-- Derived lifecycle view: observation never signals or terminates a worker.
CREATE VIEW IF NOT EXISTS session_status AS
WITH activity AS (
    SELECT session, max(at) AS last_observed,
           (SELECT e2.kind FROM events e2 WHERE e2.session=e.session
            AND e2.kind IN ('task_started','task_complete','turn_aborted')
            ORDER BY e2.at DESC,e2.rowid DESC LIMIT 1) AS boundary
    FROM events e WHERE session IS NOT NULL GROUP BY session
)
SELECT s.session, s.channel, s.parent_session, s.last_activity,
       CASE WHEN a.boundary IN ('task_complete','turn_aborted') THEN 'terminated'
            WHEN a.boundary='task_started' AND a.last_observed <= strftime('%Y-%m-%dT%H:%M:%f+00:00','now','-5 minutes') THEN 'potentially_stalled'
            WHEN a.boundary='task_started' THEN 'running'
            WHEN a.last_observed IS NULL THEN 'unknown'
            WHEN a.last_observed <= strftime('%Y-%m-%dT%H:%M:%f+00:00','now','-5 minutes') THEN 'potentially_stalled'
            ELSE 'unknown' END AS lifecycle_status,
       a.last_observed AS evidence_at,
       (SELECT t.turn_id FROM task_elapsed t WHERE t.session=s.session
        ORDER BY t.started_at DESC LIMIT 1) AS latest_turn_id,
       (SELECT t.elapsed_seconds FROM task_elapsed t WHERE t.session=s.session
        ORDER BY t.started_at DESC LIMIT 1) AS elapsed_seconds,
       coalesce((SELECT t.elapsed_status FROM task_elapsed t WHERE t.session=s.session
                 ORDER BY t.started_at DESC LIMIT 1),'unavailable') AS elapsed_status
FROM sessions s LEFT JOIN activity a ON a.session=s.session;
-- Surface unassigned threads once, even when an explicit run arrives later.
CREATE VIEW IF NOT EXISTS runs AS
SELECT run_id, coalesce(launcher_type,'unknown') AS launcher_type, launcher_id,
       parent_run_id, launched_at, retry_of, attempt, NULL AS standalone_session
FROM agent_runs
UNION ALL
SELECT 'session:' || session, 'unknown', NULL, NULL, NULL, NULL, NULL, session
FROM sessions s WHERE NOT EXISTS (SELECT 1 FROM run_sessions r WHERE r.session=s.session);
CREATE VIEW IF NOT EXISTS run_work AS
WITH mapping AS (
    SELECT session, CASE WHEN count(*)=1 THEN min(run_id) END AS run_id
    FROM run_sessions GROUP BY session
)
SELECT DISTINCT coalesce(e.run_id, r.run_id, 'session:' || e.session) AS run_id,
       w.project, w.kind, w.value
FROM work w JOIN events e ON e.id=w.event
LEFT JOIN mapping r ON r.session=e.session AND e.run_id IS NULL
WHERE e.run_id IS NOT NULL OR (
    e.session IS NOT NULL AND (r.session IS NULL OR r.run_id IS NOT NULL)
    AND NOT (e.origin='reference' AND e.kind IN ('session_id','coordinator_session_id')
        AND EXISTS (
            SELECT 1 FROM events parent
            JOIN evidence pe ON pe.event=parent.id
            JOIN evidence re ON re.event=e.id AND re.source=pe.source
            JOIN event_run_sessions resolved ON resolved.event=parent.id
            WHERE parent.origin IN ('log','snapshot') AND parent.project IS e.project
              AND parent.issue IS e.issue AND parent.revision IS e.revision AND parent.pr IS e.pr
              AND parent.at IS e.at AND resolved.session IS NOT e.session
              AND (resolved.observer_session=e.session OR parent.observer_session=e.session
                   OR e.kind='coordinator_session_id'
                   OR (resolved.observer_session IS NULL AND parent.session IS NULL))
        )
    )
);

CREATE VIEW IF NOT EXISTS job_state AS
WITH ranked AS (
    SELECT *, row_number() OVER (PARTITION BY project,issue ORDER BY at DESC,
        (origin='snapshot') DESC, rowid DESC) AS position
    FROM events WHERE state IS NOT NULL AND origin IN ('snapshot','log')
)
SELECT * FROM ranked WHERE position=1;
CREATE VIEW IF NOT EXISTS hold_intervals AS
WITH observations AS (
    SELECT h.*, e.at, e.rowid AS seq, lag(active) OVER (
        PARTITION BY h.kind,h.project,h.issue ORDER BY e.at,e.rowid) AS previous
    FROM holds h JOIN events e ON h.event=e.id WHERE e.at IS NOT NULL
), changes AS (
    SELECT *, lead(at) OVER (
        PARTITION BY kind,project,issue ORDER BY at,seq) AS ended_at
    FROM observations WHERE previous IS NOT active
)
SELECT kind, nullif(project,'') AS project, nullif(issue,0) AS issue,
       at AS started_at, ended_at, cause, actor, event
FROM changes WHERE active=1;
CREATE VIEW IF NOT EXISTS capacity_daily AS
SELECT substr(sampled_at,1,10) AS day, window, minutes, count(*) AS observations,
       min(used) AS minimum_used, max(used) AS peak_used
FROM capacity WHERE sampled_at IS NOT NULL GROUP BY day,window,minutes;

-- Authoritative metadata is independent of local orchestration observations.
CREATE TABLE IF NOT EXISTS github (
    project TEXT, kind TEXT, number INTEGER, state TEXT, updated_at TEXT,
    milestone INTEGER, parent INTEGER, sha TEXT, conclusion TEXT, draft INTEGER, branch TEXT,
    PRIMARY KEY(project,kind,number)
);
