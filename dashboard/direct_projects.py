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


def project_snapshot(coordinator, claims, cutoff, historical):
    roadmap = mapping(coordinator.get("dashboard_release"))
    roadmap_at = at(roadmap.get("updated_at"), cutoff)
    approved = (not historical and roadmap.get("repository") == REPO
                and roadmap.get("revision") == 1 and roadmap_at is not None)
    rows, holds = [], legacy_holds(coordinator, cutoff)
    verified = {}
    if approved:
        for issue, claim in claims.items():
            if issue not in ROADMAP:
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
    blocked = {hold["issue"]: hold for hold in holds}
    scope = sorted(HISTORICAL_ISSUES if historical else ROADMAP)
    active = mapping(roadmap.get("active_workers")) if approved else {}
    ready = roadmap.get("ready_verified") if approved else None
    for issue in scope:
        claim = claims.get(issue, {})
        revision = claim.get("revision") if historical else ROADMAP[issue][0]
        status, observed, pr = "Unknown", None, None
        waiting = []
        if issue in verified:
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
        elif approved:
            worker = mapping(active.get(str(issue)))
            started = at(claim.get("started_at"), cutoff)
            if (started and claim.get("state") == "in_progress" and worker.get("repository") == REPO
                    and worker.get("issue") == issue and worker.get("revision") == revision
                    and worker.get("thread_id") and worker.get("thread_id") == claim.get("thread_id")
                    and worker.get("turn_id") and worker.get("turn_id") == claim.get("turn_id")):
                status, observed = "Assigned", started
            elif isinstance(ready, list) and issue in ready and claim.get("delivery_verified") is not True:
                waiting = [dep for dep in ROADMAP[issue][1] if dep not in verified]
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
                     "status": status, "observed_at": iso(observed), "pr": pr, "dependencies_pending": waiting})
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
        value = mapping(sample.get(key))
        minutes = value.get("window_minutes")
        if type(minutes) is not int or minutes not in (300, 10080) or value.get("available") is False:
            continue
        used, remaining = percent(value.get("used_percent")), percent(value.get("remaining_percent"))
        if used is not None and remaining is not None and abs(used + remaining - 100) > 0.01:
            used = remaining = None
        reset = value.get("resets_at")
        try:
            reset = datetime.fromtimestamp(reset, timezone.utc) if type(reset) in (int, float) else None
        except (ValueError, OSError, OverflowError):
            reset = None
        window = {"used_percent": used, "remaining_percent": remaining, "resets_at": iso(reset)}
        if minutes in windows and windows[minutes] != window:
            window = {"used_percent": None, "remaining_percent": None, "resets_at": None}
        windows[minutes] = window
    return windows


def usage_samples(value):
    if isinstance(value, dict):
        if value.get("source") == USAGE_SOURCE:
            yield value
        for child in value.values():
            yield from usage_samples(child)
    elif isinstance(value, list):
        for child in value:
            yield from usage_samples(child)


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
                    yield mapping(mapping(item).get("capacity"))
        except OSError:
            continue


def capacity_snapshot(coordinator, claims, cutoff, historical, ledger_paths=()):
    # Restrict historical traversal to the old project records and account
    # observation itself, even if a live coordinator is mounted.
    issue_records = mapping(coordinator.get("issue_records"))
    allowed = HISTORICAL_ISSUES if historical else set(ROADMAP) | {5, 6}
    sources = [coordinator.get("usage")] + list(claims.values())
    sources += [issue_records.get(f"{REPO}#{i}") for i in allowed]
    if not historical:
        sources.append(coordinator.get("dashboard_release"))
    samples = (sample for source in sources for sample in usage_samples(source))
    latest_at, latest = None, None

    def consider(sample):
        nonlocal latest_at, latest
        if sample.get("source") != USAGE_SOURCE:
            return
        observed = at(sample.get("checked_at"), cutoff)
        if observed is None or (latest_at and observed < latest_at):
            return
        payload = {"windows": sample_windows(sample), "reserve_percent": percent(sample.get("reserve_percent")),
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
    return {"cutoff_utc": iso(cutoff), "observed_at": iso(latest_at), "age_seconds": age,
            "source": USAGE_SOURCE if latest_at else None, "windows": windows, "reserve_percent": latest["reserve_percent"],
            "paid_fallback": latest["paid_fallback"], "freshness_seconds": FRESH_SECONDS}
