"""Project run membership from sanitized session evidence."""

from .fields import identifier


UPSERT_RUN = """
    INSERT INTO agent_runs VALUES(:run_id,:launcher_type,:launcher_id,:parent_run_id,
                                 :launched_at,:retry_of,:attempt)
    ON CONFLICT(run_id) DO UPDATE SET
        launcher_type=coalesce(launcher_type,excluded.launcher_type),
        launcher_id=coalesce(launcher_id,excluded.launcher_id),
        parent_run_id=coalesce(parent_run_id,excluded.parent_run_id),
        launched_at=coalesce(launched_at,excluded.launched_at),
        retry_of=coalesce(retry_of,excluded.retry_of),
        attempt=coalesce(attempt,excluded.attempt)
"""

# A legacy event ID may represent both an observer and an explicitly named
# child. Keep positive evidence when either representation is replayed.
ATTRIBUTION_CONFLICT = """
    ON CONFLICT(event) DO UPDATE SET
        session=coalesce(event_session_attribution.session, excluded.session),
        observer_session=coalesce(event_session_attribution.observer_session, excluded.observer_session)
    WHERE (event_session_attribution.session IS NULL AND excluded.session IS NOT NULL)
       OR (event_session_attribution.observer_session IS NULL AND excluded.observer_session IS NOT NULL)
"""


def record_attribution(db, event, data, session, child_fields_present):
    coordinator = identifier(data.get("coordinator_session_id"))
    if coordinator or child_fields_present:
        observed = identifier(data.get("session_id"))
        if not child_fields_present and session == coordinator:
            session = None
        observer = coordinator or (observed if observed != session else None)
        db.execute("INSERT INTO event_session_attribution VALUES(?,?,?) " + ATTRIBUTION_CONFLICT,
                   (event, session, observer))


def update_run_session(db, event, run, recorded_session):
    session = db.execute("SELECT session FROM event_run_sessions WHERE event=?", (event,)).fetchone()[0]
    if session and db.execute("INSERT OR IGNORE INTO run_sessions VALUES(?,?)",
                              (run, session)).rowcount:
        update_usage_links(db, session)
    if recorded_session and recorded_session != session:
        removed = db.execute("""
            DELETE FROM run_sessions WHERE run_id=? AND session=? AND NOT EXISTS (
                SELECT 1 FROM event_run_sessions e
                WHERE e.run_id=run_sessions.run_id AND e.session=run_sessions.session
            )
        """, (run, recorded_session)).rowcount
        if removed:
            update_usage_links(db, recorded_session)


def update_usage_links(db, session):
    db.execute("""
        UPDATE agent_usage SET run_id=(
            SELECT CASE WHEN count(*)=1 THEN min(run_id) END FROM run_sessions WHERE session=?
        ) WHERE session=?
    """, (session, session))


def reconcile_run_sessions(db):
    """Repair derived links after opening a checkpoint or merging any release's projection."""
    # Restore a missing run from its own evidence before rebuilding membership.
    # The original insertion order preserves the first known launch fields.
    missing = db.execute("""
        SELECT run_id,launcher_type,launcher_id,parent_run_id,launched_at,retry_of,attempt
        FROM events WHERE run_id IN (
            SELECT DISTINCT run_id FROM events WHERE run_id IS NOT NULL
            EXCEPT SELECT run_id FROM agent_runs
        ) ORDER BY rowid
    """)
    columns = [column[0] for column in missing.description]
    db.executemany(UPSERT_RUN, (dict(zip(columns, row)) for row in missing.fetchall()))
    # SQLite permits repeated NULL primary keys. These rows cannot identify a
    # session and only create anonymous entries in the derived runs view.
    db.execute("DELETE FROM sessions WHERE session IS NULL")
    db.execute("""
        INSERT OR IGNORE INTO run_sessions
        SELECT e.run_id, e.session FROM event_run_sessions e
        JOIN agent_runs r ON r.run_id=e.run_id WHERE e.session IS NOT NULL
    """)
    db.execute("""
        DELETE FROM run_sessions WHERE NOT EXISTS (
            SELECT 1 FROM event_run_sessions e
            WHERE e.run_id=run_sessions.run_id AND e.session=run_sessions.session
        )
    """)
    # Imported estimates already contain the event-time deltas. Reconcile only
    # their links against the combined service history, including ambiguity.
    db.execute("""
        WITH mapping AS (
            SELECT session, min(run_id) AS run_id FROM run_sessions GROUP BY session HAVING count(*)=1
        )
        UPDATE agent_usage SET run_id=(SELECT run_id FROM mapping WHERE session=agent_usage.session)
        WHERE run_id IS NOT (SELECT run_id FROM mapping WHERE session=agent_usage.session)
    """)
