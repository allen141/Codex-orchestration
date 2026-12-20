"""Import only selected columns of optional, versioned Codex thread indexes."""

import sqlite3
from contextlib import closing

from .events import channel, record
from .fields import first, identifier, timestamp

THREAD_FIELDS = ("id", "created_at", "created_at_ms", "updated_at", "updated_at_ms",
                 "source", "archived", "model", "reasoning_effort", "agent_role",
                 "tokens_used", "git_sha")


def rows(conn, table, allowed, required):
    available = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    if not available:
        return
    if not available.issuperset(required):
        raise ValueError("unsupported columns")
    columns = ",".join(field for field in allowed if field in available)
    for row in conn.execute(f"SELECT {columns} FROM {table}"):
        yield dict(row)


def index(db, source, path, docker):
    # Never create sidecars for a checkpointed database. A WAL with existing
    # sidecars can be read through SQLite's normal read-only snapshot API.
    wal = path.with_name(path.name + "-wal")
    shm = path.with_name(path.name + "-shm")
    if wal.is_symlink() or shm.is_symlink() or (wal.exists() and not shm.exists()):
        raise ValueError("incomplete WAL")
    uri = path.as_uri() + "?mode=ro" + ("" if wal.exists() else "&immutable=1")
    with closing(sqlite3.connect(uri, uri=True, timeout=0.2)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("BEGIN")
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='threads'").fetchone():
            raise ValueError("missing threads")
        for thread in rows(conn, "threads", THREAD_FIELDS, {"id"}):
            session = identifier(thread["id"])
            if session:
                fields = dict(thread, session_id=session, role=thread.get("agent_role"),
                              created_at=first(thread, timestamp, "created_at_ms", "created_at"),
                              updated_at=first(thread, timestamp, "updated_at_ms", "updated_at"),
                              channel=channel(thread.get("source"), docker))
                record(db, source, "index", fields, kind="thread")
        edges = ("child_thread_id", "parent_thread_id")
        for edge in rows(conn, "thread_spawn_edges", edges, edges):
            if all(identifier(v) for v in edge.values()):
                record(db, source, "index", dict(edge, session_id=edge["child_thread_id"]),
                       kind="thread_spawn")
