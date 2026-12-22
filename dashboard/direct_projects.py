"""Read the approved project scope and native account observations on demand."""
from datetime import datetime, timezone
from pathlib import Path
import json
import math

from direct_history import REPO, HISTORICAL_ISSUES, number, pr_number, read_json, sha, timestamp

# Approved release revision 1. Legacy issues remain read-only hold/replay evidence.
ROADMAP = {30: (1, ()), 31: (1, ()), 32: (1, ()), 33: (2, ()),
           34: (1, (30, 31, 32)), 35: (1, (34,)), 36: (1, (35,)),
           37: (1, (36,)), 38: (1, (33, 37)), 45: (1, (30, 31, 32))}
USAGE_SOURCE = "native app-server account/rateLimits/read"
FRESH_SECONDS = 600


def mapping(value):
    return value if isinstance(value, dict) else {}


def at(value, cutoff):
    t = timestamp(value)
    return t if t is not None and t <= cutoff else None


def iso(value):
    return value.isoformat() if value is not None else None


def load(path):
    try:
        return read_json(path)
    except (OSError, ValueError):
        return {}


def inputs(root, historical):
    root = Path(root)
    coordinator = load(root / "coordinator.json")
    claims = {}
    numbers = HISTORICAL_ISSUES if historical else set(ROADMAP) | {5, 6}
    for issue in sorted(numbers):
        claim = load(root / f"codex_orchestration-{issue}.json")
        if claim.get("repository") == REPO and claim.get("issue") == issue and (
                issue not in ROADMAP or claim.get("revision") == ROADMAP[issue][0]):
            claims[issue] = claim
    return coordinator, claims


def legacy_holds(coordinator, cutoff):
    issues = mapping(coordinator.get("issue_records"))
    holds = []
    for issue, key, field, kind in ((5, "release_intervention", "started_at", "Release hold"),
                                    (6, "integration_hold", "at", "Integration hold")):
        record = mapping(mapping(issues.get(f"{REPO}#{issue}")).get(key))
        started = at(record.get(field), cutoff)
        ended = at(record.get("ended_at"), cutoff)
        if started and not ended:
            holds.append({"issue": issue, "status": "Held", "kind": kind, "observed_at": iso(started)})
    return holds


def record_identity(record, issue, revision):
    return (record.get("repository") == REPO and record.get("issue") == issue
            and type(record.get("revision")) is int and record["revision"] == revision)


def assignment_records(claim, issue, revision):
    """Only coordinator-owned worker/reviewer history and named role records."""
    if not number(revision):
        return
    for field, role in (("worker_history", "implementation"), ("review_history", "independent_review"),
                        ("worker", "implementation"), ("reviewer", "independent_review"),
                        ("review", "independent_review"), ("current_review", "independent_review")):
        value = claim.get(field)
        records = value if isinstance(value, list) and field.endswith("_history") else [value]
        for record in records:
            if (isinstance(record, dict) and record_identity(record, issue, revision)
                    and record.get("role") == role and isinstance(record.get("thread_id"), str)
                    and record["thread_id"] and isinstance(record.get("turn_id"), str) and record["turn_id"]):
                yield record


def historical_assignments(coordinator, claims, cutoff, thread_ids, native_lookup):
    """Bind the approved issue and role to an exact native turn at the cutoff."""
    if not native_lookup or len(set(thread_ids)) != 4:
        return {}, set()
    indexed = {}
    known, incomplete = set(), set()
    for issue in HISTORICAL_ISSUES:
        claim = claims.get(issue, {})
        summary = mapping(mapping(coordinator.get("issue_records")).get(f"{REPO}#{issue}"))
        revision = claim.get("revision") if claim else summary.get("revision")
        sources = [summary] if summary.get("revision") == revision else []
        if record_identity(claim, issue, revision):
            sources.append(claim)
        for record in (record for source in sources for record in assignment_records(source, issue, revision)):
            thread, turn = record["thread_id"], record["turn_id"]
            if thread not in thread_ids:
                continue
            started = at(record.get("started_at"), cutoff)
            if started is None:
                if timestamp(record.get("started_at")) is None:
                    incomplete.add(issue)
                continue
            known.add(issue)
            ended = at(record.get("ended_at"), cutoff)
            indexed.setdefault((thread, turn), set()).add((issue, record["role"], started, ended))
    active = {}
    for (thread, turn), bindings in indexed.items():
        if len(bindings) != 1:
            incomplete.update(item[0] for item in bindings)
            continue
        issue, role, started, ended = next(iter(bindings))
        evidence = native_lookup(thread, turn)
        if not evidence:
            incomplete.add(issue)
            continue
        native_start, native_end = evidence
        if (not native_start or native_start > cutoff or (native_end and native_end < native_start)
                or (ended and ended < started)):
            incomplete.add(issue)
            continue
        if native_end and native_end <= cutoff:
            continue
        if ended and ended <= cutoff:
            # The claim records an end, but native metadata does not corroborate it.
            incomplete.add(issue)
            continue
        active.setdefault(issue, []).append({"role": role, "started_at": iso(native_start)})
    for rows in active.values():
        rows.sort(key=lambda row: (row["started_at"], row["role"]))
    return active, known - incomplete


def release_boundary(roadmap, claims, verified, cutoff):
    """Recognize the authorized #36 release-only scope and its separate delivery receipt."""
    boundary = mapping(roadmap.get("release_boundary"))
    authorized = at(boundary.get("authorized_at"), cutoff)
    target = sha(boundary.get("target_sha"))
    claim = mapping(claims.get(38))
    # The approved exception is specific to the verified #36 baseline. Never
    # interpret an arbitrary excluded dependency as authorization.
    if (not authorized or not target or boundary.get("issue") != 38
            or boundary.get("repository", REPO) != REPO
            or boundary.get("scope") != "release_verified_36_baseline_without_37"
            or boundary.get("excluded_issue") != 37 or boundary.get("dependency_37") is not False
            or 36 not in verified or verified[36][0] > authorized
            or claims[36].get("merge_commit") != target
            or (claim and not record_identity(claim, 38, ROADMAP[38][0]))):
        return None, None

    # A bound claim may repeat the authorization. Conflicting copies cannot
    # establish the exception, while a missing claim leaves delivery unknown.
    if "release_authorization" in claim:
        recorded = mapping(claim["release_authorization"])
        if (any(recorded.get(key) != boundary[key] for key in
                ("issue", "scope", "target_sha", "excluded_issue", "dependency_37"))
                or recorded.get("dependency_37") is not False
                or at(recorded.get("authorized_at"), cutoff) != authorized):
            return None, None

    receipt = mapping(mapping(roadmap.get("verified_increments")).get("38"))
    completed = at(receipt.get("verified_at"), cutoff)
    if (not completed or completed < authorized
            or receipt.get("repository", REPO) != REPO
            or receipt.get("issue") != 38 or type(receipt.get("revision")) is not int
            or receipt["revision"] != ROADMAP[38][0]
            or receipt.get("sha") != target or boundary.get("actual_deployed_sha") != target
            or claim.get("merge_commit") != target or at(claim.get("verified_at"), cutoff) != completed
            or receipt.get("pr") is not None or claim.get("pr") is not None
            or claim.get("state") != "verified" or claim.get("delivery_verified") is not True
            or claim.get("production_deployed") is not True
            or any(record.get(flag) is not True for record in (boundary, receipt, claim)
                   for flag in ("production_verified", "retirement_verified"))):
        return authorized, None
    return authorized, completed


def project_snapshot(coordinator, claims, cutoff, historical, thread_ids=(), native_lookup=None):
    roadmap = mapping(coordinator.get("dashboard_release"))
    roadmap_at = at(roadmap.get("updated_at"), cutoff)
    approved = (not historical and roadmap.get("repository") == REPO
                and roadmap.get("revision") == 1 and roadmap_at is not None)
    rows, holds = [], legacy_holds(coordinator, cutoff)
    historical_active, assignment_known = historical_assignments(coordinator, claims, cutoff, thread_ids, native_lookup) if historical else ({}, set())
    verified = {}
    if approved:
        for issue, claim in claims.items():
            if issue not in ROADMAP or issue == 38 or not record_identity(claim, issue, ROADMAP[issue][0]):
                continue
            receipt = mapping(mapping(roadmap.get("verified_increments")).get(str(issue)))
            t = at(receipt.get("verified_at"), cutoff)
            if (t and receipt.get("issue") == issue and receipt.get("revision") == claim.get("revision")
                    and claim.get("delivery_verified") is True
                    and at(claim.get("verified_at") or claim.get("verification_at"), cutoff) == t
                    and sha(receipt.get("sha")) and receipt["sha"] == claim.get("merge_commit")
                    and pr_number(receipt.get("pr")) is not None
                    and pr_number(receipt.get("pr")) == pr_number(claim.get("pr"))):
                verified[issue] = (t, pr_number(receipt["pr"]))
        for key in mapping(roadmap.get("blockers")):
            if key in {str(i) for i in ROADMAP}:
                holds.append({"issue": int(key), "status": "Blocked", "kind": "Recorded blocker",
                              "observed_at": iso(roadmap_at)})
    release_authorized, release_verified = release_boundary(roadmap, claims, verified, cutoff) if approved else (None, None)
    blocked = {hold["issue"]: hold for hold in holds}
    scope = sorted(HISTORICAL_ISSUES if historical else ROADMAP)
    active = mapping(roadmap.get("active_workers")) if approved else {}
    ready = roadmap.get("ready_verified") if approved else None
    for issue in scope:
        claim = claims.get(issue, {})
        revision = claim.get("revision") if historical else ROADMAP[issue][0]
        status, observed, pr = "Unknown", None, None
        waiting = [dep for dep in ROADMAP[issue][1] if dep not in verified] if approved and issue not in verified else []
        if issue == 38 and release_authorized:
            waiting = [dep for dep in waiting if dep != 37]
        if issue == 38 and release_verified:
            status, observed, waiting = "Verified release of #36", release_verified, []
        elif issue in verified:
            observed, pr = verified[issue]
            status = "Verified increment"
        elif historical:
            # Historical claim fields are usable only with their own dated evidence.
            event = mapping(claim.get("ready_event"))
            observed = at(event.get("at"), cutoff) if event.get("ready") is True else None
            if observed:
                status = "Readiness recorded"
            t = at(claim.get("verified_at"), cutoff)
            if t and claim.get("post_merge_status") == "verified":
                status, observed, pr = "Verification recorded", t, pr_number(claim.get("pr"))
            if historical_active.get(issue):
                status, observed = "Assigned", timestamp(historical_active[issue][-1]["started_at"])
        elif approved:
            worker = mapping(active.get(str(issue)))
            started = at(claim.get("started_at"), cutoff)
            if (started and claim.get("state") == "in_progress" and worker.get("repository") == REPO
                    and worker.get("issue") == issue and worker.get("revision") == revision
                    and worker.get("thread_id") and worker.get("thread_id") == claim.get("thread_id")
                    and worker.get("turn_id") and worker.get("turn_id") == claim.get("turn_id")):
                status, observed = "Assigned", started
            elif isinstance(ready, list) and issue in ready and claim.get("delivery_verified") is not True:
                status, observed = ("Waiting for dependencies" if waiting else "Readiness recorded"), roadmap_at
            # Report a dated candidate independently of readiness. No stage is
            # promoted from an undated status string.
            candidate = at(claim.get("candidate_at"), cutoff)
            candidate_record = mapping(claim.get("candidate"))
            candidate_pr = pr_number(candidate_record.get("pr"))
            if (candidate and candidate_pr and candidate_record.get("repository") == REPO
                    and candidate_record.get("issue") == issue and candidate_record.get("revision") == revision
                    and candidate_record.get("role") == "implementation" and candidate_record.get("status") == "candidate"
                    and candidate_pr == pr_number(claim.get("pr")) and sha(candidate_record.get("sha"))
                    and candidate_record["sha"] == claim.get("sha")
                    and (observed is None or candidate >= observed)):
                status, observed, pr = "Candidate recorded", candidate, candidate_pr
        if issue in blocked:
            status, observed = blocked[issue]["status"], timestamp(blocked[issue]["observed_at"])
        rows.append({"issue": issue, "revision": revision if number(revision) and (not historical or observed) else None,
                     "status": status, "observed_at": iso(observed), "pr": pr, "dependencies_pending": waiting,
                     **({"release_boundary": {"baseline_issue": 36, "authorized_at": iso(release_authorized)}} if issue == 38 and release_authorized else {}),
                     **({"active_assignments": historical_active.get(issue, []),
                         "assignment_coverage": "Observed" if issue in assignment_known else "Unknown"} if historical else {})})
    # Historical queue is an original dated snapshot. Never present the old
    # queue as the current release's ready-to-dispatch list.
    queue = None
    if historical:
        t = at(coordinator.get("last_queue_poll_at"), cutoff)
        unclaimed = mapping(mapping(coordinator.get("queue")).get("dashboard")).get("unclaimed")
        if t and isinstance(unclaimed, list):
            queue = {"unclaimed": len(unclaimed), "observed_at": iso(t)}
    return {"cutoff_utc": iso(cutoff), "project": "Codex Orchestration", "repository": REPO,
            "available": bool(coordinator or claims) if historical else approved,
            "policy_observed_at": iso(roadmap_at) if approved else None,
            "promotion_hold": True if approved and roadmap.get("promotion_hold") else
                (True if historical and any(h["issue"] == 5 for h in holds) else None),
            "holds_available": isinstance(coordinator.get("issue_records"), dict), "holds": holds, "queue": queue, "issues": rows}


def percent(value):
    return value if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 100 else None


def sample_windows(sample):
    windows = {}
    for key in ("primary", "secondary"):
        if key not in sample:
            continue
        value = mapping(sample.get(key))
        if value.get("available") is False:
            continue
        minutes = value.get("window_minutes")
        if type(minutes) is not int or minutes not in (300, 10080):
            return None
        used, remaining = percent(value.get("used_percent")), percent(value.get("remaining_percent"))
        if ((value.get("used_percent") is not None and used is None)
                or (value.get("remaining_percent") is not None and remaining is None)
                or (used is not None and remaining is not None and abs(used + remaining - 100) > 0.01)):
            return None
        reset = value.get("resets_at")
        if reset is not None and type(reset) not in (int, float):
            return None
        try:
            reset = datetime.fromtimestamp(reset, timezone.utc) if reset is not None else None
        except (ValueError, OSError, OverflowError):
            return None
        # Window duration identifies a window, but does not measure it.
        # Reject an incomplete receipt rather than replacing dated evidence.
        if used is None and remaining is None and reset is None:
            return None
        window = {"used_percent": used, "remaining_percent": remaining, "resets_at": iso(reset)}
        if minutes in windows and windows[minutes] != window:
            return None
        windows[minutes] = window
    return windows


def usage_samples(coordinator, claims, historical):
    """Use only the native account receipt and bound coordinator history slots.

    Worker candidate/checkpoint payloads may echo native observations and must
    never become a new observation merely because they carry a source label.
    """
    yield mapping(coordinator.get("usage"))
    issue_records = mapping(coordinator.get("issue_records"))
    allowed = HISTORICAL_ISSUES if historical else set(ROADMAP) | {5, 6}
    for issue in sorted(allowed):
        claim = mapping(claims.get(issue))
        record = mapping(issue_records.get(f"{REPO}#{issue}"))
        revision = claim.get("revision") if claim else record.get("revision")
        if issue in ROADMAP and revision != ROADMAP[issue][0]:
            continue
        sources = [record] if record.get("revision") == revision else []
        if record_identity(claim, issue, revision):
            sources.append(claim)
        for source in sources:
            for assignment in assignment_records(source, issue, revision):
                started = timestamp(assignment.get("started_at"))
                if started is None:
                    continue
                ended = timestamp(assignment.get("ended_at"))
                for field in ("usage_before", "usage_after"):
                    sample = mapping(assignment.get(field))
                    checked = timestamp(sample.get("checked_at"))
                    if checked and ((field == "usage_before" and checked <= started)
                                    or (field == "usage_after" and ended is not None and ended >= started and checked >= ended)):
                        yield sample


def dispatch_policy(registry):
    release = mapping(registry.get("dashboard_release"))
    if release.get("repository") != REPO or release.get("revision") != 1:
        return {"source": None, "reserve_percent": None, "paid_fallback": None}
    defaults = mapping(registry.get("defaults"))
    reserve = percent(defaults.get("reserve_percent"))
    fallback = defaults.get("paid_fallback")
    return {"source": "Approved project registry" if reserve is not None or type(fallback) is bool else None,
            "reserve_percent": reserve, "paid_fallback": fallback if type(fallback) is bool else None}


def ledger_samples(paths):
    # Existing replay-only ledger, supplied by the isolated preview. Bound the
    # read and never inspect arbitrary session files or expose ledger content.
    for path in paths:
        try:
            with open(path, "rb") as handle:
                for _ in range(10000):
                    line = handle.readline(256 * 1024 + 1)
                    if not line or len(line) > 256 * 1024:
                        break
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    item = mapping(item)
                    sample = mapping(item.get("capacity"))
                    checked = timestamp(sample.get("checked_at"))
                    observed = timestamp(item.get("time"))
                    if (item.get("repository") == REPO and (item.get("issue") is None or (type(item.get("issue")) is int and item["issue"] in HISTORICAL_ISSUES))
                            and checked and observed and checked <= observed):
                        yield sample
        except OSError:
            continue


def capacity_snapshot(coordinator, claims, cutoff, historical, ledger_paths=(), registry=None):
    samples = usage_samples(coordinator, claims, historical)
    latest_at, latest = None, None

    def consider(sample):
        nonlocal latest_at, latest
        if sample.get("source") != USAGE_SOURCE:
            return
        observed = at(sample.get("checked_at"), cutoff)
        if observed is None or (latest_at and observed < latest_at):
            return
        windows = sample_windows(sample)
        # A source label and timestamp alone do not establish a native observation.
        # Accept explicitly unavailable windows, or a recognized window with a usable field.
        unavailable = any(mapping(sample.get(key)).get("available") is False for key in ("primary", "secondary"))
        if windows is None or (not windows and not unavailable):
            return
        payload = {"windows": windows, "reserve_percent": percent(sample.get("reserve_percent")),
                   "paid_fallback": sample.get("paid_fallback") if type(sample.get("paid_fallback")) is bool else None}
        if observed == latest_at and latest != payload:
            # Conflicting same-time observations cannot establish capacity.
            latest = {"windows": {}, "reserve_percent": None, "paid_fallback": None}
        else:
            latest_at, latest = observed, payload

    for sample in samples:
        consider(sample)
    if historical:
        for sample in ledger_samples(ledger_paths):
            consider(sample)
    latest = latest or {"windows": {}, "reserve_percent": None, "paid_fallback": None}
    age = int((cutoff - latest_at).total_seconds()) if latest_at is not None else None
    windows = []
    for minutes in (10080, 300):
        window = latest["windows"].get(minutes, {})
        remaining = window.get("remaining_percent")
        reserve = latest["reserve_percent"]
        reset = timestamp(window.get("resets_at"))
        state = ("Unavailable" if not window or all(v is None for v in window.values()) else "Reset elapsed" if reset and reset <= cutoff
                 else "Stale" if age > FRESH_SECONDS else "Observed")
        windows.append({"window_minutes": minutes, "used_percent": window.get("used_percent"),
                        "remaining_percent": remaining, "resets_at": window.get("resets_at"),
                        "headroom_percent": max(0, remaining - reserve) if remaining is not None and reserve is not None else None,
                        "reserve_met": remaining >= reserve if remaining is not None and reserve is not None else None,
                        "freshness": state})
    policy = ({"source": "Recorded account observation" if latest_at else None,
               "reserve_percent": latest["reserve_percent"], "paid_fallback": latest["paid_fallback"]}
              if historical else dispatch_policy(registry or {}))
    return {"cutoff_utc": iso(cutoff), "observed_at": iso(latest_at), "age_seconds": age,
            "source": USAGE_SOURCE if latest_at else None, "windows": windows, "reserve_percent": latest["reserve_percent"],
            "paid_fallback": latest["paid_fallback"], "freshness_seconds": FRESH_SECONDS,
            "dispatch_policy": policy}
