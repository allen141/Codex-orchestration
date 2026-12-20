"""One transaction per input file, including its durable checkpoint."""

import hashlib
import json
import os
import re
import sqlite3
import time
from pathlib import Path

from .attribution import reconcile_run_sessions
from .events import orchestration, rollout
from .fields import timestamp
from .github import synchronize
from .indexes import index


def fingerprint(value):
    return hashlib.sha256(value).hexdigest()


def anchor(stream, offset):
    stream.seek(0)
    start = stream.read(min(1024, offset))
    stream.seek(max(0, offset - 1024))
    return fingerprint(start + stream.read(min(1024, offset)))


def tail(db, source, path, old, stat, docker, kind):
    offset, session, rejected = 0, None, 0
    with path.open("rb") as stream:
        if identity(os.fstat(stream.fileno())) != identity(stat):
            raise OSError("source replaced")
        if (old and old["identity"] == identity(stat) and old["offset"]
                and old["offset"] < stat.st_size
                and anchor(stream, old["offset"]) == old["anchor"]):
            offset, session, rejected = old["offset"], old["session"], old["rejected"]
        stream.seek(offset)
        while stream.tell() < stat.st_size:
            line = stream.readline(min(8 * 1024 * 1024, stat.st_size - stream.tell()))
            if not line:
                raise OSError("source changed")
            if not line.endswith(b"\n") and stream.tell() < stat.st_size:
                # Skip oversized transcript records without buffering the whole line.
                while not line.endswith(b"\n") and stream.tell() < stat.st_size:
                    line = stream.readline(min(65536, stat.st_size - stream.tell()))
                    if not line:
                        raise OSError("source changed")
                rejected += 1
                continue
            if not line.strip():
                continue
            try:
                data = json.loads(line)
                if not isinstance(data, dict):
                    raise ValueError("expected object")
            except (ValueError, RecursionError):
                if not line.endswith(b"\n"):
                    stream.seek(-len(line), os.SEEK_CUR)
                    break
                rejected += 1
                continue
            if kind == "log":
                orchestration(db, source, "log", data)
            else:
                session = rollout(db, source, data, session, docker)
        offset = stream.tell()
        if os.fstat(stream.fileno()).st_size < stat.st_size:
            raise OSError("source truncated")
        return offset, anchor(stream, offset), session, rejected


def identity(stat):
    return f"{stat.st_dev}:{stat.st_ino}"


def collect_file(db, path, kind, docker=False):
    source = fingerprint(os.fsencode(path))
    now = timestamp(time.time())
    old = db.execute("SELECT * FROM sources WHERE source=?", (source,)).fetchone()
    existed = old is not None
    relocated_source = None
    with db:
        db.execute("""INSERT INTO sources(source,kind,checked) VALUES(?,?,?)
                      ON CONFLICT(source) DO UPDATE SET checked=excluded.checked""", (source, kind, now))
    if old is None:
        old = db.execute("SELECT * FROM sources WHERE source=?", (source,)).fetchone()
    try:
        stat = path.stat()
        # A path change is a verified relocation only when the archived file is
        # the same inode and its already-consumed prefix still matches the
        # durable checkpoint. Preserve the old source row as historical evidence.
        if kind == "rollout" and path.parent.name == "archived_sessions":
            candidates = []
            for prior in db.execute("SELECT * FROM sources WHERE kind='rollout' AND error='missing' AND succeeded IS NOT NULL"):
                if prior["identity"] != identity(stat) or (prior["size"] or 0) > stat.st_size:
                    continue
                try:
                    with path.open("rb") as stream:
                        if anchor(stream, prior["offset"] or 0) != prior["anchor"]:
                            continue
                except OSError:
                    continue
                candidates.append(prior)
            if len(candidates) == 1:
                prior = candidates[0]
                # Upgrade recovery: the destination may already have a newer
                # checkpoint from the old scan order. Never roll it backwards.
                if existed and ((old["offset"] or 0) < (prior["offset"] or 0) or
                                old["identity"] != prior["identity"]):
                    candidates = []
                else:
                    with db:
                        if not existed:
                            db.execute("""UPDATE sources SET succeeded=?,rejected=?,identity=?,size=?,modified=?,
                                         offset=?,anchor=?,session=? WHERE source=?""",
                                       (prior["succeeded"], prior["rejected"], prior["identity"], prior["size"],
                                        prior["modified"], prior["offset"], prior["anchor"], prior["session"], source))
                        db.execute("UPDATE sources SET error=NULL WHERE source=?", (prior["source"],))
                        db.execute("INSERT OR REPLACE INTO source_relocations VALUES(?,?,?,?,?)",
                                   (prior["source"], source, prior["identity"], prior["offset"] or 0, prior["anchor"]))
                    old = db.execute("SELECT * FROM sources WHERE source=?", (source,)).fetchone()
                    relocated_source = prior["source"]
        signature = (identity(stat), stat.st_size, stat.st_mtime_ns)
        if kind == "index":
            wal = path.with_name(path.name + "-wal")
            if wal.exists():
                info = wal.stat()
                signature = (signature[0] + "/" + identity(info) + "/" + str(info.st_mtime_ns),
                             signature[1], signature[2])
        with db:
            if signature == (old["identity"], old["size"], old["modified"]):
                db.execute("UPDATE sources SET succeeded=?,error=NULL WHERE source=?", (now, source))
                return relocated_source
            checkpoint = (None, None, None, 0)
            if kind in ("log", "rollout"):
                checkpoint = tail(db, source, path, old, stat, docker, kind)
            elif kind == "index":
                index(db, source, path, docker)
            else:
                with path.open("rb") as stream:
                    data = json.load(stream)
                if not isinstance(data, dict):
                    raise ValueError("expected object")
                if kind == "github":
                    synchronize(db, data)
                else:
                    match = re.fullmatch(r"(.+)-(\d+)\.json", path.name)
                    if match:
                        data = dict(data)
                        data.setdefault("repository", match.group(1))
                        data.setdefault("issue", int(match.group(2)))
                    orchestration(db, source, "snapshot", data, timestamp(stat.st_mtime))
            db.execute("""UPDATE sources SET succeeded=?,error=NULL,identity=?,size=?,modified=?,
                          offset=?,anchor=?,session=?,rejected=? WHERE source=?""",
                       (now, *signature, *checkpoint, source))
    except (OSError, ValueError, RecursionError, sqlite3.Error) as exc:
        with db:
            db.execute("UPDATE sources SET error=? WHERE source=?", (type(exc).__name__, source))
    return relocated_source


def discover(state, artifacts, homes, docker_homes, github):
    for root, pattern, kind in ((state, "coordinator.json", "snapshot"),
                                (state, "*-[0-9]*.json", "snapshot"),
                                (artifacts, "orchestration-*.jsonl", "log")):
        for path in root.glob(pattern):
            if not path.is_symlink() and path.is_file():
                yield path, kind, False
    for home in docker_homes + homes:
        for path in home.glob("state_*.sqlite"):
            if not path.is_symlink() and path.is_file():
                yield path, "index", home in docker_homes
        for name in ("sessions", "archived_sessions"):
            root = home / name
            if root.is_symlink():
                continue
            for path in root.rglob("*.jsonl"):
                if not path.is_symlink() and path.is_file():
                    yield path, "rollout", home in docker_homes
    for path in github:
        yield path, "github", False


def connect(database):
    db = sqlite3.connect(database)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            # Refresh derived views and links in the same upgrade transaction.
            # The event and GitHub columns below also upgrade D04-era databases.
            db.executescript("BEGIN; DROP VIEW IF EXISTS session_status; "
                             "DROP VIEW IF EXISTS task_elapsed; DROP VIEW IF EXISTS run_work; "
                             "DROP VIEW IF EXISTS event_run_sessions; "
                             + Path(__file__).with_name("schema.sql").read_text())
            for table, column, definition in (("events", "branch", "TEXT"),
                                               ("events", "queue_position", "INTEGER"),
                                               ("github", "branch", "TEXT")):
                columns = [row[1] for row in db.execute("PRAGMA table_info(" + table + ")")]
                if column not in columns:
                    db.execute("ALTER TABLE " + table + " ADD COLUMN " + column + " " + definition)
            # Earlier projection imports could interpret a missing source column as a string literal.
            db.execute("UPDATE events SET branch=NULL WHERE branch='branch'")
            db.execute("UPDATE github SET branch=NULL WHERE branch='branch'")
            reconcile_run_sessions(db)
    except Exception:
        db.close()
        raise
    return db


def reconcile(db, state, artifacts, homes=(), docker_homes=(), github=()):
    homes = [Path(p).resolve() for p in homes]
    docker_homes = [Path(p).resolve() for p in docker_homes]
    roots = [Path(state).resolve(), Path(artifacts).resolve(), *homes, *docker_homes]
    checked = timestamp(time.time())
    paths = list(discover(roots[0], roots[1], homes, docker_homes, map(Path, github)))
    fingerprints = {fingerprint(os.fsencode(path)) for path, _, _ in paths}
    missing = {row[0] for row in db.execute("SELECT source FROM sources") if row[0] not in fingerprints}
    with db:
        db.executemany("UPDATE sources SET checked=?,error='missing' WHERE source=?",
                       ((checked, key) for key in missing))
    seen = set()
    for path, kind, docker in paths:
        if path in seen:
            continue
        seen.add(path)
        missing.discard(fingerprint(os.fsencode(path)))
        relocated = collect_file(db, path, kind, docker)
        if relocated:
            missing.discard(relocated)
    with db:
        for alias in db.execute("SELECT * FROM source_relocations").fetchall():
            successor = db.execute("SELECT * FROM sources WHERE source=?", (alias["successor"],)).fetchone()
            valid = alias["successor"] in fingerprints and successor and not successor["error"]
            if valid:
                try:
                    successor_path = next(path for path, _, _ in paths
                                          if fingerprint(os.fsencode(path)) == alias["successor"])
                    with successor_path.open("rb") as stream:
                        valid = (identity(os.stat(successor_path)) == alias["identity"] and
                                 anchor(stream, alias["consumed"]) == alias["anchor"])
                except (OSError, StopIteration):
                    valid = False
            db.execute("UPDATE sources SET error=? WHERE source=?",
                       (None if valid else "missing", alias["predecessor"]))
        for root in set(roots):
            error = None if root.is_dir() and os.access(root, os.R_OK | os.X_OK) else "unavailable"
            db.execute("""INSERT INTO sources(source,kind,checked,succeeded,error) VALUES(?,'root',?,?,?)
                          ON CONFLICT(source) DO UPDATE SET checked=excluded.checked,
                          succeeded=coalesce(excluded.succeeded,succeeded),error=excluded.error""",
                       (fingerprint(os.fsencode(root)), checked, None if error else checked, error))
        reconcile_run_sessions(db)
    return db.execute("SELECT count(*) FROM sources WHERE error IS NOT NULL OR rejected>0").fetchone()[0]
