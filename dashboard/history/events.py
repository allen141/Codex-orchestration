"""Normalize orchestration snapshots, JSONL records and Codex thread evidence."""

import hashlib
import json

from .fields import first, flag, identifier, items, number, obj, percent, sha, tag, timestamp, branch_name


def project_of(data):
    return first(data, identifier, "repository", "project", "project_id")


def event_kind(data):
    explicit = first(data, tag, "event_type", "type")
    if explicit:
        return explicit
    # The legacy "event" key also carries arbitrary prose.
    value = tag(data.get("event"))
    if value in ("hold_start", "hold_started", "hold_end", "hold_ended",
                 "launch_requested", "launch_confirmed", "launch_failed", "retry",
                 "queued", "started", "completed", "failed", "verified", "capacity",
                 "dispatch", "review", "review_completed", "merge", "merged", "ci", "deployment", "deploy", "post_merge", "post_merge_verified", "blocked", "blocker", "decision", "queue", "worker_completed",
                 "implementation", "test", "independent_review", "post_merge_verification",
                 "blocker", "capacity"):
        return value
    return "observation"


def associations(data, project, issue):
    links = set()
    if issue:
        links.add((project or "", "issue", str(issue)))
    for kind in ("feature", "issue"):
        values = items(data.get(kind + "s")) + items(data.get(kind + "_ids"))
        if kind == "feature":
            values += [data.get("feature"), data.get("feature_id")]
        for value in values:
            scope = project_of(obj(value)) or project or ""
            if isinstance(value, dict):
                value = first(value, identifier, kind, "number", "id")
            if identifier(value):
                links.add((scope, kind, identifier(value)))
    return sorted(links)


def samples(data, at):
    containers = [obj(data.get(key)) for key in ("capacity", "usage", "rate_limits")]
    capacity = {}
    for container in containers:
        capacity.update(container)
    observed = next((timestamp(c.get("checked_at")) for c in containers
                     if timestamp(c.get("checked_at"))), at)
    result = []
    for window in ("primary", "secondary", "short_term", "weekly"):
        value = obj(capacity.get(window))
        if value:
            sample = (first(value, number, "window_minutes", "window_duration_mins"),
                      percent(value.get("used_percent")), percent(value.get("remaining_percent")),
                      first(value, timestamp, "resets_at", "reset_at"))
            if any(x is not None for x in sample):
                result.append((observed, window, *sample, percent(capacity.get("reserve_percent"))))
    return result


def holds(data, kind, project, issue):
    result = []
    actor = identifier(data.get("actor_id") or data.get("actor"))
    for name in ("dispatch", "merge"):
        key = name + "_hold"
        active = flag(data.get(key))
        if active is not None:
            scope = (project or "", issue or 0) if name == "merge" else ("", 0)
            result.append((name, *scope, active, tag(data.get(key + "_reason")), actor))
    if kind in ("hold_start", "hold_started", "hold_end", "hold_ended"):
        result.append((tag(data.get("hold_type")) or "dispatch", project or "", issue or 0,
                       int(kind in ("hold_start", "hold_started")), tag(data.get("cause")), actor))
    for key, reason in obj(data.get("merge_holds")).items():
        if identifier(key) and (flag(reason) is not None or isinstance(reason, str)):
            result.append(("merge", key, 0, int(bool(reason)), tag(reason), actor))
    return sorted(result, key=lambda row: row[:3])


def record(db, source, origin, data, *, kind=None, at=None, context=None):
    context = context or {}
    project = project_of(data) or context.get("project")
    issue = first(data, number, "issue", "related_issue", "issue_number") or context.get("issue")
    kind = kind or event_kind(data)
    at = first(data, timestamp, "time", "timestamp", "at", "last_reconciled_at",
               "last_checked_at", "updated_at", "ended_at", "confirmed_at", "started_at",
               "requested_at", "launched_at", "created_at") or at
    run = first(data, identifier, "run_id", "agent_run_id")
    # Coordinator logs can contain both the observer session and a child thread.
    session = first(data, identifier, "worker_session_id", "thread_id", "session_id")
    launcher = tag(data.get("launcher_type") or data.get("actor_type"))
    observer = identifier(data.get("session_id"))
    defaults = obj(data.get("defaults"))
    row = dict(
        kind=kind, at=at, origin=origin, event_id=identifier(data.get("event_id")),
        project=project, issue=issue,
        revision=first(data, number, "revision", "approved_revision") or context.get("revision"),
        pr=first(data, number, "pr", "pr_number") or context.get("pr"),
        sha=first(data, sha, "commit", "head", "local_commit", "remote_commit",
                  "observed_head", "git_sha", "merge_commit"),
        branch=first(data, branch_name, "branch", "head_ref", "branch_name"),
        queue_position=first(data, number, "queue_position", "position", "order"),
        session=(first(data, identifier, "worker_session_id", "thread_id")
                 if run and ("worker_session_id" in data or "thread_id" in data) else session),
        observer_session=observer if observer != session else None,
        run_id=run, attempt=number(data.get("attempt")),
        role=tag(data.get("role")), model=tag(data.get("model")),
        effort=first(data, tag, "reasoning_effort", "effort"),
        previous=tag(data.get("from")), state=first(data, tag, "state", "to", "status"),
        launcher_type=launcher if launcher in ("developer", "agent", "coordinator") else None,
        launcher_id=identifier(data.get("launcher_id") or data.get("actor_id")),
        parent_run_id=identifier(data.get("parent_run_id")),
        launched_at=first(data, timestamp, "launched_at", "launch_time", "started_at"),
        retry_of=first(data, identifier, "retry_of", "retry_of_run_id", "retry_origin"),
        parent_session=identifier(data.get("parent_thread_id")), channel=tag(data.get("channel")),
        tokens=number(data.get("tokens_used")), archived=flag(data.get("archived")),
        worker_limit=number(defaults.get("max_workers")), reserve=percent(defaults.get("reserve_percent")),
        active_workers=number(data.get("active_worker_count")),
    )
    links = associations(data, project, issue)
    windows = samples(data, at)
    observations = holds(data, kind, project, issue)
    # Fingerprint only the projected data. A moved or replayed file is new
    # evidence for the same event. Never hash a prompt into the event key.
    payload = json.dumps([row, links, windows, observations], sort_keys=True)
    key = hashlib.sha256(payload.encode()).hexdigest()
    columns = ",".join(row)
    values = ",".join(":" + name for name in row)
    added = db.execute(f"INSERT OR IGNORE INTO events(id,{columns}) VALUES(:id,{values})",
                       dict(row, id=key)).rowcount
    db.execute("INSERT OR IGNORE INTO evidence VALUES(?,?)", (key, source))
    if not added:
        return row
    db.executemany("INSERT INTO work VALUES(?,?,?,?)", ((key, *x) for x in links))
    db.executemany("INSERT INTO capacity VALUES(?,?,?,?,?,?,?,?)", ((key, *x) for x in windows))
    db.executemany("INSERT OR IGNORE INTO holds VALUES(?,?,?,?,?,?,?)",
                   ((key, *x) for x in observations))
    if run:
        db.execute("""
            INSERT INTO agent_runs VALUES(:run_id,:launcher_type,:launcher_id,:parent_run_id,
                                         :launched_at,:retry_of,:attempt)
            ON CONFLICT(run_id) DO UPDATE SET
                launcher_type=coalesce(launcher_type,excluded.launcher_type),
                launcher_id=coalesce(launcher_id,excluded.launcher_id),
                parent_run_id=coalesce(parent_run_id,excluded.parent_run_id),
                launched_at=coalesce(launched_at,excluded.launched_at),
                retry_of=coalesce(retry_of,excluded.retry_of),
                attempt=coalesce(attempt,excluded.attempt)
        """, row)
        if session:
            db.execute("INSERT OR IGNORE INTO run_sessions VALUES(?,?)", (run, session))
            refresh_usage(db, session)
    if session:
        db.execute("""
            INSERT INTO sessions VALUES(:session,:channel,:parent_session,:created,:at)
            ON CONFLICT(session) DO UPDATE SET
                channel=coalesce(channel,excluded.channel),
                parent_session=coalesce(parent_session,excluded.parent_session),
                created_at=coalesce(created_at,excluded.created_at),
                last_activity=CASE WHEN last_activity IS NULL OR last_activity < excluded.last_activity
                                   THEN excluded.last_activity ELSE last_activity END
        """, dict(row, created=timestamp(data.get("created_at")) or
                  (at if kind == "session_meta" else None)))
        if kind == "token_count":
            refresh_usage(db, session)
    return row


def refresh_usage(db, session):
    """Rebuild one session's deltas in event-time order, safe for replay/late records."""
    rows = db.execute("SELECT id,tokens FROM events WHERE session=? AND kind='token_count' "
                      "AND at IS NOT NULL ORDER BY at,rowid", (session,)).fetchall()
    previous = None
    mapping = db.execute("SELECT run_id FROM run_sessions WHERE session=?", (session,)).fetchall()
    run_id = mapping[0][0] if len(mapping) == 1 else None
    for event, total in rows:
        if total is None:
            delta, measurement = None, "unavailable"
        elif previous is None:
            delta, measurement = total, "estimate"
            previous = total
        elif total < previous:
            # Counter reset: the new cumulative value begins a fresh segment.
            delta, measurement, previous = total, "estimate", total
        else:
            delta, measurement, previous = total - previous, "estimate", total
        db.execute("INSERT INTO agent_usage VALUES(?,?,?,?,?,?) "
                   "ON CONFLICT(event,session) DO UPDATE SET run_id=excluded.run_id, "
                   "tokens=excluded.tokens,measurement=excluded.measurement,source_event=excluded.source_event",
                   (event, session, run_id, delta, measurement, event))


def orchestration(db, source, origin, data, fallback=None):
    worker = obj(data.get("worker"))
    parent = record(db, source, origin, data, at=fallback, context={"project": project_of(worker)})
    # A typed snapshot marker makes an empty queue distinguishable from missing evidence.
    if isinstance(data.get("queue"), list):
        record(db, source, "coordinator", {"project": project_of(data) or project_of(worker), "state": "observed"},
               kind="queue_snapshot", context=parent, at=parent["at"])
    # Preserve the persisted coordinator queue sequence as typed observations.
    for position, item in enumerate(items(data.get("queue"))):
        queued = dict(item) if isinstance(item, dict) else {"issue": item}
        queued.setdefault("queue_position", position)
        queued.setdefault("state", "queued")
        record(db, source, "coordinator", queued, kind="queue", context=parent, at=parent["at"])
    records = data.get("issue_records")
    if isinstance(records, dict):
        issue_records = []
        for key, value in records.items():
            child = dict(obj(value))
            if type(key) is int or (isinstance(key, str) and key.isdigit()): child.setdefault("issue", int(key))
            elif isinstance(key, str) and "#" in key:
                repo, number = key.rsplit("#", 1)
                if number.isdigit(): child.setdefault("project", repo); child.setdefault("issue", int(number))
            issue_records.append(child)
    else: issue_records = items(records)
    status_fields = {"blocker": "blocker", "blocked": "blocker", "decision": "decision",
                     "review": "review", "review_status": "review", "independent_review": "independent_review",
                     "ci": "ci", "ci_status": "ci", "deployment": "deployment", "deployment_status": "deployment",
                     "post_merge": "post_merge", "post_merge_verified": "post_merge_verified",
                     "worker": "worker", "worker_status": "worker", "worker_completed": "worker_completed"}
    for child_value in issue_records:
        child = obj(child_value)
        if not child: continue
        context = dict(parent)
        child_project = project_of(child) or project_of(data) or project_of(worker)
        child_issue = child.get("issue") or child.get("number")
        if child_project: context["project"] = child_project
        if type(child_issue) is int: context["issue"] = child_issue
        record(db, source, "coordinator", child, kind="snapshot", context=context, at=parent["at"])
        for field, event_kind in status_fields.items():
            value = child.get(field)
            if value is None: continue
            observation = dict(value) if isinstance(value, dict) else {"state": ("blocked" if value is True else "clear" if value is False else value)}
            observation.setdefault("project", child_project)
            observation.setdefault("issue", child_issue)
            record(db, source, "coordinator", observation, kind=event_kind, context=context, at=parent["at"])
        for name in ("worker", "active_worker", "worker_history", "new_worker_threads"):
            value = child.get(name)
            for nested in items(value) or [value]:
                if obj(nested): record(db, source, "worker", nested, context=context, at=parent["at"])
    for name in ("worker", "active_worker", "current_review", "review", "worker_history",
                 "review_history", "new_worker_threads"):
        value = data.get(name)
        for child in items(value) or [value]:
            if obj(child): record(db, source, "worker", child, kind=name, context=parent, at=parent["at"])
    for name in ("reviewer_session_id", "coordinator_session_id", "previous_session_id", "session_id"):
        session = identifier(data.get(name))
        if session and session != parent["session"]:
            record(db, source, "reference", {"session_id": session}, kind=name,
                   context=parent, at=parent["at"])


def channel(source, docker):
    if docker:
        return "docker"
    if source in ("vscode", "ide", "jetbrains"):
        return "ide"
    if source in ("cli", "exec", "codex_cli_rs"):
        return "cli"
    if isinstance(source, dict):
        return "subagent"
    return tag(source)


def rollout(db, source, data, session, docker):
    payload = obj(data.get("payload"))
    kind = data.get("type")
    at = timestamp(data.get("timestamp"))
    if kind == "session_meta":
        session = identifier(payload.get("id"))
        spawn = obj(obj(obj(payload.get("source")).get("subagent")).get("thread_spawn"))
        fields = dict(channel=channel(payload.get("source"), docker),
                      parent_thread_id=payload.get("parent_thread_id") or spawn.get("parent_thread_id"),
                      model=payload.get("model"), role=payload.get("agent_role"),
                      git_sha=obj(payload.get("git")).get("commit_hash"),
                      branch=obj(payload.get("git")).get("branch"))
        at = timestamp(payload.get("timestamp")) or at
    elif kind == "turn_context":
        fields = dict(model=payload.get("model"), effort=payload.get("effort"))
    elif kind == "event_msg" and payload.get("type") in (
            "task_started", "task_complete", "turn_aborted", "token_count"):
        kind = payload["type"]
        usage = obj(obj(payload.get("info")).get("total_token_usage"))
        fields = dict(tokens_used=usage.get("total_tokens"), rate_limits=payload.get("rate_limits"))
    else:
        return session
    if session:
        fields.update(session_id=session, event_id=payload.get("turn_id"))
        record(db, source, "rollout", fields, kind=kind, at=at)
    return session
