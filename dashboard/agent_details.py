"""Minimal, time-bounded metadata for the direct Agents view."""
import re
from datetime import datetime, timezone

# No arbitrary native labels, titles, model strings, error content or item JSON
# cross the API boundary. Extend these enums when a new profile is approved.
MODELS = {"gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol", "gpt-6.3-astra"}
EFFORTS = {"none", "minimal", "low", "medium", "high", "xhigh", "persistent"}
ROLES = {
    "implementation": "Worker", "independent_review": "Independent reviewer",
    "coordinator": "Coordinator", "interactive": "Interactive chat",
    "verification": "Verification worker", "release_operator": "Release operator",
}
ACTIVITIES = {
    "userMessage": "User input recorded",
    "agentMessage": "Agent update recorded",
    "commandExecution": "Command operation recorded",
    "mcpToolCall": "Tool operation recorded",
}
VISIBLE_SOURCE = (
    "(thread_source IN ('user','agent_created_thread') "
    "OR (thread_source IS NULL AND source IN ('vscode','cli','exec'))) "
    "AND source NOT LIKE '%guardian%'"
)
ARCHIVE_LIMIT = 50


def utc(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat().replace("+00:00", "Z")


def safe_value(value, allowed):
    return value if isinstance(value, str) and value in allowed else None


def metadata_columns(state):
    columns = {row[1] for row in state.execute("PRAGMA table_info(threads)")}
    def optional(name):
        return name if name in columns else "NULL"
    created = "coalesce(created_at_ms,created_at*1000)" if "created_at" in columns else "created_at_ms"
    updated = ("coalesce(updated_at_ms,updated_at*1000)" if {"updated_at_ms", "updated_at"} <= columns
               else optional("updated_at_ms") if "updated_at_ms" in columns
               else "updated_at*1000" if "updated_at" in columns else "NULL")
    return (f"id,{created},{updated},{optional('model')},{optional('reasoning_effort')},"
            f"{optional('archived')}", created, updated)


def session_metadata(state, cutoff_ms, historical_ids, max_threads):
    projection, created, updated = metadata_columns(state)
    if historical_ids is not None:
        # The historical allowlist is already approved. Never consult today's
        # archive flag or expand that allowlist at an earlier cutoff.
        result = []
        missing = False
        columns = {row[1] for row in state.execute("PRAGMA table_info(threads)")}
        scope = VISIBLE_SOURCE if "thread_source" in columns else "source NOT LIKE '%guardian%'"
        for index, tid in enumerate(historical_ids):
            row = state.execute(
                f"SELECT {projection} FROM threads WHERE id=? AND {scope}", (tid,)
            ).fetchone()
            if not row or row[1] is None:
                missing = True
            elif row[1] <= cutoff_ms:
                result.append((row, f"session-{index+1}"))
        return result, missing, False

    from hashlib import sha256
    visible = state.execute(
        f"SELECT {projection} FROM threads WHERE archived=0 AND {created}<=? AND "
        f"{VISIBLE_SOURCE} ORDER BY id LIMIT ?", (cutoff_ms, max_threads + 1)
    ).fetchall()
    if len(visible) > max_threads:
        raise ValueError("Agents scope exceeds bounded read")
    archived = state.execute(
        f"SELECT {projection} FROM threads WHERE archived=1 AND {created}<=? AND "
        f"{VISIBLE_SOURCE} ORDER BY {updated} DESC,id LIMIT ?", (cutoff_ms, ARCHIVE_LIMIT + 1)
    ).fetchall()
    rows = visible + archived[:ARCHIVE_LIMIT]
    return [(row, "session-" + sha256(row[0].encode()).hexdigest()[:16]) for row in rows], False, len(archived) > ARCHIVE_LIMIT


def bound_records(records, cutoff, timestamp):
    """Index only explicit launch identities and their timestamped observations."""
    indexed = {}
    def walk(value):
        if isinstance(value, dict):
            receipt = value.get("launch_receipt")
            tid, turn = value.get("thread_id"), value.get("turn_id")
            if isinstance(receipt, dict) and isinstance(tid, str) and isinstance(turn, str):
                at = timestamp(receipt.get("at"))
                if (receipt.get("thread_id") == tid and receipt.get("turn_id") == turn
                        and receipt.get("status") == "inProgress" and at and at <= cutoff):
                    indexed.setdefault((tid, turn), []).append((value, receipt, at))
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    for record in records:
        walk(record)
    return indexed


def assignment_records(records, thread_ids):
    """Index the fields used by the shared role resolver in one bounded pass."""
    indexed = {tid: [] for tid in thread_ids}
    identity_fields = ("thread_id", "worker_session_id", "reviewer_session_id", "coordinator_session_id")
    fields = (*identity_fields, "started_at", "requested_at", "at", "role", "issue")

    def walk(value):
        if isinstance(value, dict):
            identities = {value.get(field) for field in identity_fields if isinstance(value.get(field), str)}
            for tid in identities & indexed.keys():
                indexed[tid].append({field: value.get(field) for field in fields})
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    for record in records:
        walk(record)
    return indexed


def task_titles(records, cutoff, timestamp):
    """Use only confirmed dashboard issue titles from registered dispatch metadata."""
    titles = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        issue = record.get("issue")
        if record.get("repository") != "allen141/Codex-orchestration" or type(issue) is not int:
            continue
        dispatch = record.get("github_at_dispatch")
        pre_dispatch = record.get("pre_dispatch")
        if not isinstance(dispatch, dict) or not isinstance(pre_dispatch, dict):
            continue
        observed = timestamp(pre_dispatch.get("at"))
        issue_record = dispatch.get("issue")
        if not observed or observed > cutoff or not isinstance(issue_record, dict):
            continue
        title = issue_record.get("title")
        # Exact registered issue metadata, never a thread title, user message,
        # worker-provided task text, URL, or identifier from an arbitrary source.
        if (issue_record.get("number") != issue or
                issue_record.get("html_url") != f"https://github.com/allen141/Codex-orchestration/issues/{issue}" or
                not isinstance(title, str) or title != record.get("issue_title") or
                not re.fullmatch(r"Dashboard [A-Za-z0-9 ·&()–—-]{1,110}", title)):
            continue
        previous = titles.get(issue)
        if previous is None or observed > previous[0]:
            titles[issue] = (observed, {title})
        elif observed == previous[0]:
            previous[1].add(title)
    return {issue: (next(iter(values)), utc(observed.timestamp()*1000))
            for issue, (observed, values) in titles.items() if len(values) == 1}


def terminal_gap(observations, native_status, completed, closed, cutoff, historical, timestamp):
    """Compare eligible same-turn terminal outcomes and event times."""
    for record, _, launched in observations:
        outcome = record.get("app_turn_status")
        if outcome not in ("completed", "failed", "interrupted"):
            continue
        terminal = timestamp(record.get("completed_at"))
        observed = timestamp(record.get("updated_at"))
        # A later observation cannot establish an earlier historical outcome.
        if (observed and observed > cutoff) or (terminal and terminal > cutoff):
            continue
        # Legacy receipts can carry a terminal event time without a separate
        # observation time. Do not project an entirely undated terminal marker
        # into a historical view.
        if historical and observed is None and terminal is None:
            continue
        if terminal is None or terminal < launched or (observed and observed < terminal):
            return "App terminal evidence is incomplete or inconsistent."
        if not closed or outcome != native_status or int(terminal.timestamp()) != completed:
            return "App terminal outcome or time and native turn history disagree."
    return None


def details(history, meta, key, cutoff, historical, assignment, titles, launches, bound, turn_gap, timestamp, error_column):
    tid, created, updated, native_model, native_effort, archived = meta
    cutoff_ms = int(cutoff.timestamp() * 1000)
    cutoff_s = int(cutoff.timestamp())
    turns = history.execute(
        f"SELECT turn_id,started_at,completed_at,status,rollout_ordinal,{error_column} FROM thread_turns "
        "WHERE thread_id=? AND started_at IS NOT NULL AND started_at<=? "
        "ORDER BY started_at DESC,rollout_ordinal DESC LIMIT 2", (tid, cutoff_s)
    ).fetchall()
    turn = turns[0] if turns else None
    ambiguous = len(turns) > 1 and turns[0][1:2] == turns[1][1:2] and turns[0][4] == turns[1][4] and turns[0] != turns[1]
    role, issue = assignment
    role_label = ROLES.get(role)
    issue = issue if type(issue) is int and 0 < issue <= 2147483647 else None
    task = f"{role_label} · Issue #{issue}" if role_label and issue else role_label if role in ("coordinator", "interactive") else None
    task_at = None
    if role_label and issue in titles:
        task, task_at = titles[issue]
    state_at = updated if updated is not None and created <= updated <= cutoff_ms else None
    settings = {"model": safe_value(native_model, MODELS) if state_at else None,
                "effort": safe_value(native_effort, EFFORTS) if state_at else None}
    setting_times = {field: utc(state_at) if state_at and value else None for field, value in settings.items()}
    status, evidence, status_at = "Unknown", "No eligible turn evidence.", None
    started, last_event, activity = None, None, None
    if turn:
        turn_id, started, completed, native_status, _, has_error = turn
        closed = completed is not None and started <= completed <= cutoff_s
        gap = turn_gap(history, tid, turn, launches, cutoff_s, identity_only=True)
        observations = bound.get((tid, turn_id), [])
        terminal_issue = terminal_gap(observations, native_status, completed, closed, cutoff, historical, timestamp)
        # An error attached to a terminal event after a historical cutoff is
        # mutable future evidence. An open error marker with no such timestamp
        # cannot establish healthy progress.
        eligible_error = has_error and not (historical and completed is not None and completed > cutoff_s)
        # Launch receipts are turn-specific. A receipt can recover historical
        # settings or conflict with a later mutable native snapshot.
        for field, receipt_field, allowed in (("model", "model", MODELS), ("effort", "reasoning_effort", EFFORTS)):
            eligible = [(safe_value(r.get(receipt_field), allowed), at) for _, r, at in observations
                        if safe_value(r.get(receipt_field), allowed)]
            values = {value for value, _ in eligible}
            if settings[field]:
                values.add(settings[field])
            settings[field] = next(iter(values)) if len(values) == 1 else None
            if not settings[field]:
                setting_times[field] = None
            elif eligible and not setting_times[field]:
                setting_times[field] = utc(max(at.timestamp()*1000 for _, at in eligible))
        if ambiguous:
            evidence = "Latest native turn identity is ambiguous."
        elif gap:
            evidence = gap
        elif terminal_issue:
            evidence = terminal_issue
        elif completed is not None and completed < started:
            evidence = "Native turn timestamps disagree."
        elif eligible_error:
            evidence = "Native turn error evidence is present; status is unconfirmed."
        elif not historical and state_at is None:
            evidence = "Thread state observation is incomplete or later than the cutoff."
        elif closed and native_status == "completed" and has_error == 0:
            status, evidence, status_at = "Completed", "Native turn completed; issue delivery is unverified.", utc(completed*1000)
            # Explicit same-turn idle or blocker observations can refine the
            # status only after completion and within the selected cutoff.
            refinements = []
            for record, _, _ in observations:
                observed = timestamp(record.get("updated_at"))
                terminal = timestamp(record.get("completed_at"))
                if (observed and terminal and terminal <= observed <= cutoff
                        and int(terminal.timestamp()) == completed and record.get("app_turn_status") == "completed"):
                    if record.get("status") == "blocked" and record.get("blocker_code"):
                        refinements.append((observed, "Blocked", "Recorded same-turn blocker after native completion."))
                    elif not historical and archived == 0 and record.get("thread_status") == "idle" and state_at <= observed.timestamp()*1000:
                        refinements.append((observed, "Idle", "Explicit App idle observation after native completion."))
            if refinements:
                latest = max(r[0] for r in refinements)
                states = {(s, e) for at, s, e in refinements if at == latest}
                if len(states) == 1:
                    status, evidence = next(iter(states))
                    status_at = utc(latest.timestamp()*1000)
                else:
                    status, evidence, status_at = "Unknown", "Recorded status observations disagree.", None
        elif not closed and (native_status == "inProgress" or
                             historical and completed is not None and completed > cutoff_s):
            if not historical and archived:
                evidence = "Archived thread and open native turn disagree."
            else:
                status, evidence, status_at = "Working", "Native turn open at the observation.", utc(cutoff_ms)
        else:
            evidence = "Native terminal, error or completion evidence is incomplete or unsuccessful."

        item = history.execute(
            "SELECT item_type,created_at_ms FROM thread_items WHERE thread_id=? AND turn_id=? "
            "AND created_at_ms BETWEEN ? AND ? AND item_type IN ('userMessage','agentMessage','commandExecution','mcpToolCall') "
            "ORDER BY created_at_ms DESC,item_type LIMIT 1",
            (tid, turn_id, started*1000, cutoff_ms),
        ).fetchone()
        last_ms = max(started*1000, completed*1000 if closed else 0, item[1] if item else 0)
        last_event = utc(last_ms)
        activity = ACTIVITIES[item[0]] if item else "Turn started"
        if closed and last_ms == completed*1000:
            activity = "Turn ended"
        if ambiguous or gap:
            started, last_event, activity = None, None, None
            settings = dict.fromkeys(settings)
            setting_times = dict.fromkeys(setting_times)
    elif launches:
        evidence = "Native turn history is incomplete for a recorded App launch."
        settings = dict.fromkeys(settings)
        setting_times = dict.fromkeys(setting_times)
    return {"key": key, "role": role_label, "issue": issue, "task": task, "task_at": task_at,
            "model": settings["model"], "effort": settings["effort"],
            "model_at": setting_times["model"], "effort_at": setting_times["effort"],
            "status": status, "status_evidence": evidence, "status_at": status_at,
            "started_at": utc(started*1000) if started is not None else None,
            "last_update": last_event, "activity": activity,
            "archived": None if historical or state_at is None else bool(archived)}
