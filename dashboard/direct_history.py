"""Bounded, read-only delivery evidence from the original orchestration records.

Only explicit record schemas are interpreted. Worker outcomes never promote
a review, check, merge or release state. Times are UTC; the range is inclusive.
"""
import hashlib
import json
import os
import re
import stat
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

REPO = "allen141/Codex-orchestration"
HISTORICAL_ISSUES = {4, 5, 6, 20}
MAX_FILE = 1024 * 1024
MAX_CLAIMS = 128
SHA = re.compile(r"[0-9a-f]{40}")
PR_URL = re.compile(r"https://github.com/allen141/Codex-orchestration/pull/([1-9][0-9]*)")
RECORD_NAME = re.compile(r"codex_orchestration-([1-9][0-9]*)\.json")


def timestamp(value):
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return at.astimezone(timezone.utc) if at.tzinfo else None
    except (AttributeError, ValueError, OverflowError):
        return None


def number(value):
    return value if type(value) is int and value > 0 else None


def pr_number(value):
    match = PR_URL.fullmatch(value) if isinstance(value, str) else None
    return int(match.group(1)) if match else number(value)


def sha(value):
    return value if isinstance(value, str) and SHA.fullmatch(value) else None


def object_at(record, key):
    value = record.get(key)
    return value if isinstance(value, dict) else {}


def records_at(record, key):
    value = record.get(key)
    return [item for item in value if isinstance(item, dict)][:256] if isinstance(value, list) else []


def read_json(path):
    # No symlink, FIFO or unbounded read, even when a writer replaces a file.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
            raise ValueError("Evidence unavailable")
        data = handle.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise ValueError("Evidence unavailable")
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("Evidence unavailable")
    return value


def receipt(root, reference, kind):
    """Resolve only known legacy receipt types inside the configured artifact root."""
    if not isinstance(reference, str):
        return {}
    parts = Path(reference).parts
    try:
        offset = parts.index("artifacts")
        relative = parts[offset + 1:]
        if not relative or not re.fullmatch(r"controlled-delivery-[A-Za-z0-9-]+", relative[0]):
            return {}
        if ".." in relative or (kind == "merge" and not re.fullmatch(r"merge-[0-9]+-[0-9a-f]+\.json", relative[-1])):
            return {}
        if kind == "rollback" and relative[-1] != "gates.json":
            return {}
        if kind == "release" and not re.fullmatch(r"release-[0-9]+-[0-9a-f]+\.json", relative[-1]):
            return {}
        if kind == "verification" and not re.fullmatch(r"verified-[0-9]+-[0-9a-f]+\.json", relative[-1]):
            return {}
        path = root.joinpath(*relative)
        if path.resolve() != root.resolve().joinpath(*relative):
            return {}
        return read_json(path)
    except (OSError, ValueError, IndexError):
        return {}


def identity(record, issue, revision):
    return (record.get("repository", REPO) == REPO and record.get("issue", issue) == issue
            and record.get("revision", revision) == revision)


def event_key(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:20]


def ci_result(ci, head, branch, pr, event):
    """Validate exact modern workflow and job identities or the explicit legacy receipt."""
    if (ci.get("name") != "Dashboard" or ci.get("event") != event
            or ci.get("head_sha") != head or not number(ci.get("id"))):
        return None
    modern = "run_attempt" in ci or "identity" in ci
    attempt = number(ci.get("run_attempt")) if modern else None
    if modern and (not attempt or ci.get("identity") is not True or ci.get("repo") != REPO
                   or ci.get("path") != ".github/workflows/dashboard.yml"
                   or ci.get("head_branch") != branch
                   or (event == "pull_request" and ci.get("linked") is not None
                       and (not isinstance(ci["linked"], list) or pr not in ci["linked"]))):
        return None
    required = ["dashboard-tests"] if event == "pull_request" else ["dashboard-tests", "dashboard-image"]
    jobs = records_at(ci, "jobs")
    for name in required:
        matches = [job for job in jobs if job.get("name") == name and job.get("head_sha") == head
                   and number(job.get("id")) and (not modern or
                   (job.get("run_id") == ci["id"] and job.get("run_attempt") == attempt))]
        if len({job["id"] for job in matches}) != 1 or not matches:
            return None
        if any(job.get("status") != "completed" or job.get("conclusion") != "success" for job in matches):
            return "Failed" if all(job.get("status") == "completed" and job.get("conclusion") == "failure" for job in matches) else None
    if ci.get("status") == "completed" and ci.get("conclusion") == "success" and (not modern or ci.get("pass") is True):
        return "Passed"
    return None


def claim_events(claim, issue, cutoff, artifacts, historical, session_keys, native_lookup=None):
    revision = number(claim.get("revision"))
    if not revision or claim.get("repository") != REPO or claim.get("issue") != issue:
        return []
    seen = {}
    turn_scopes = defaultdict(set)
    worker_ids = set()
    candidate = object_at(claim, "candidate")
    intent = object_at(claim, "merge_intent")
    snapshot_at = timestamp(claim.get("updated_at") or claim.get("last_reconciled_at"))

    def add(stage, outcome, head, pr, effective, observed, source, *, worker=None, turn=None,
            attempt=None, run=None, merge=None, restored=None):
        if not head or not effective or not observed or not effective <= observed <= cutoff:
            return
        # Private identities remain server-side. A session key can link to Agents
        # without revealing a thread/turn ID; historical scope never expands.
        marker = (worker, turn) if worker and turn else (run, attempt) if run else effective.isoformat()
        key = event_key(issue, revision, pr, head, stage, marker)
        if worker and turn:
            turn_scopes[(stage, worker, turn)].add(key)
        native = None
        if native_lookup and isinstance(worker, str) and isinstance(turn, str) and (not historical or worker in session_keys):
            native = native_lookup(worker, turn)
        event = {
            "key": key, "issue": issue, "revision": revision, "pr": pr, "sha": head,
            "stage": stage, "outcome": outcome, "effective_at": effective.isoformat(),
            "observed_at": observed.isoformat(), "source": source,
            "worker": session_keys.get(worker) if historical else
                ("session-" + hashlib.sha256(worker.encode()).hexdigest()[:16] if isinstance(worker, str) else None),
            "attempt": number(attempt), "run": number(run), "merge_sha": merge, "restored_sha": restored,
            "native_turn": native,
        }
        previous = seen.get(key)
        if previous is None:
            seen[key] = event
        elif previous["outcome"] != outcome:
            seen[key] = {**max((previous, event), key=lambda item: item["observed_at"]), "outcome": "Unknown"}
        elif event["observed_at"] < previous["observed_at"]:
            seen[key] = event

    # Native worker/turn assignment records, including previous revisions only
    # when explicitly linked to this revision. Same turn duplicates collapse.
    for record in (records_at(claim, "worker_history") + records_at(claim, "implementation_history") +
                   records_at(claim, "prior_candidates") + [candidate]):
        item = object_at(record, "candidate") or record
        if not identity(record, issue, revision) or not identity(item, issue, revision):
            continue
        worker = item.get("thread_id") or record.get("thread_id")
        turn = item.get("turn_id") or record.get("turn_id")
        if not isinstance(worker, str) or not isinstance(turn, str):
            continue
        head = sha(item.get("sha") or record.get("commit") or record.get("sha"))
        at = timestamp(item.get("observed_at") or record.get("completed_at") or record.get("ended_at"))
        if item is candidate and at is None:
            at = timestamp(claim.get("completed_at"))
        observed = timestamp(item.get("recorded_at")) or at
        if at and observed and at <= observed <= cutoff:
            worker_ids.add(worker)
        pr = pr_number(item.get("pr_number") or item.get("pr") or record.get("pr"))
        # Older worker attempts can be recovery activity rather than candidates.
        if item.get("status") == "candidate" or (record.get("role") == "implementation" and head):
            add("Worker", "Candidate reported" if item.get("status") == "candidate" else "Worker result recorded",
                head, pr, at, observed, "Worker handoff", worker=worker, turn=turn, attempt=record.get("attempt"))

    started = timestamp(claim.get("started_at") or claim.get("requested_at"))
    if isinstance(claim.get("thread_id"), str) and started and started <= cutoff:
        worker_ids.add(claim["thread_id"])

    def linked_pr(head, before):
        choices = {event["pr"] for event in seen.values() if event["sha"] == head and event["pr"]
                   and timestamp(event["observed_at"]) <= before}
        return next(iter(choices)) if len(choices) == 1 else None

    # Separate review role/turn records, including explicit older independent
    # handoffs. Current reviewed summary must match the independently assigned role.
    review = object_at(claim, "review")
    reviewer = object_at(claim, "reviewer")
    review_records = records_at(claim, "review_history") + records_at(claim, "prior_review_assignments")
    if review.get("role") == "independent_review":
        review_records.append(review)
    elif (reviewer.get("role") == "independent_review" and
          reviewer.get("thread_id") == review.get("reviewer") and reviewer.get("turn_id") == review.get("turn_id")):
        review_records.append({**review, "role": "independent_review", "thread_id": reviewer.get("thread_id"),
                               "pr": reviewer.get("pr")})
    for record in review_records:
        worker, turn = record.get("thread_id") or record.get("reviewer"), record.get("turn_id")
        if (record.get("role") != "independent_review" or not identity(record, issue, revision)
                or not isinstance(worker, str) or worker in worker_ids or not isinstance(turn, str)):
            continue
        head = sha(record.get("reviewed_sha") or record.get("commit"))
        at = timestamp(record.get("reviewed_at") or record.get("at") or record.get("ended_at") or record.get("completed_at"))
        verdict = record.get("verdict")
        outcome = {"approve": "Approved", "approved": "Approved", "changes_requested": "Changes requested"}.get(verdict)
        if outcome:
            add("Review", outcome, head, pr_number(record.get("pr")) or (linked_pr(head, at) if at else None),
                at, at, "Independent review record", worker=worker, turn=turn, attempt=record.get("attempt"))

    # Only an explicitly linked merge receipt can establish a merged commit.
    merge_head = sha(intent.get("head"))
    merge_pr = pr_number(intent.get("number") or intent.get("pr"))
    merge = sha(claim.get("merge_commit"))
    merge_record = object_at(claim, "merge_evidence")
    legacy_merge = receipt(artifacts, claim.get("merge_evidence"), "merge") if not merge_record else {}
    merge_info = object_at(merge_record or legacy_merge, "pr")
    effective = timestamp(merge_info.get("merged_at") or legacy_merge.get("merged_at"))
    observed = (timestamp(legacy_merge.get("at") or intent.get("verified_at")) or
                timestamp(object_at(claim, "verification_intent").get("at")) or snapshot_at)
    matched_merge = (
        merge and merge_head and merge_pr and identity(intent, issue, revision)
        and merge_info.get("merged") is True and merge_info.get("number") == merge_pr
        and merge_info.get("head") == merge_head
        and (merge_info.get("target") == "main" or merge_info.get("base") == "main")
        and (merge_info.get("repo", merge_info.get("source_repo", REPO)) == REPO)
        and (merge_record.get("match") is True and merge_info.get("merge_commit_sha") == merge
             and object_at(merge_record, "main").get("sha") == merge
             or legacy_merge.get("merge") == merge and legacy_merge.get("protected") is True)
        and effective and observed and effective <= observed <= cutoff)
    if matched_merge:
        add("Merge", "Merged", merge_head, merge_pr, effective, observed, "Protected merge receipt", merge=merge)

    # A current run's attempts supersede older results only within the same
    # run and same candidate. A later enclosing observation is never backdated.
    ci_records = records_at(claim, "ci_history") + [object_at(claim, "ci"), object_at(claim, "post_merge_ci")]
    runs = defaultdict(list)
    for ci in ci_records:
        event = ci.get("event")
        head = sha(ci.get("head_sha"))
        when = timestamp(ci.get("updated_at") or ci.get("verified_at"))
        observation = timestamp(ci.get("verified_at"))
        if not observation and when:
            handoff = object_at(object_at(claim, "github_at_handoff"), "prci")
            if event == "pull_request" and all(handoff.get(key) == ci.get(key) for key in
                                               ("id", "run_attempt", "head_sha", "updated_at", "conclusion")):
                observation = timestamp(claim.get("completed_at") or candidate.get("recorded_at"))
            if not observation and event == "push":
                for entry in records_at(claim, "ci_history"):
                    binding = object_at(entry, "binding")
                    if (binding.get("run_id") == ci.get("id") and binding.get("sha") == head
                            and binding.get("attempt") == ci.get("run_attempt")):
                        observation = timestamp(entry.get("confirmed_at"))
            observation = observation or snapshot_at
        if (event not in ("pull_request", "push") or not head or not when or not observation
                or not when <= observation <= cutoff):
            continue
        if event == "push" and not (matched_merge and head == merge):
            continue
        pr = merge_pr if event == "push" else pr_number(ci.get("pr"))
        linked = ci.get("linked")
        if not pr and isinstance(linked, list) and len(linked) == 1:
            pr = number(linked[0])
        if not pr:
            pr = merge_pr if matched_merge and head == merge_head else linked_pr(head, observation)
        if not pr:
            continue
        result = ci_result(ci, head, "main" if event == "push" else claim.get("branch"), pr, event)
        if not number(ci.get("id")):
            continue
        runs[(event, head, pr, ci["id"])].append((number(ci.get("run_attempt")) or 0, when, observation, result))
    for (event, head, pr, run), observations in runs.items():
        attempt, at = max((attempt, at) for attempt, at, _, _ in observations)
        latest = [(observed, result) for a, t, observed, result in observations if (a, t) == (attempt, at)]
        verdicts = {result for _, result in latest}
        outcome = next(iter(verdicts)) if len(verdicts) == 1 else None
        observed = min(t for t, _ in latest) if outcome else max(t for t, _ in latest)
        add("Main checks" if event == "push" else "CI", outcome or "Unknown",
            merge_head if event == "push" else head, pr, at, observed, "Dashboard workflow receipt",
            attempt=attempt, run=run, merge=merge if event == "push" else None)

    verification = object_at(claim, "verification")
    checkpoint = object_at(claim, "last_checkpoint")
    verification_at = timestamp(verification.get("completed_at"))
    verification_effective = timestamp(checkpoint.get("verified_at")) or verification_at
    gates = object_at(checkpoint, "gates")
    gate_pass = (checkpoint.get("evidence_complete") is True and all(gates.get(name) is True for name in
                 ("acceptance", "safety", "privacy", "runtime", "merge_identity", "image_verified")))
    verification_pass = (checkpoint.get("verdict") == "pass" or gate_pass)
    if (matched_merge and identity(verification, issue, revision) and identity(checkpoint, issue, revision)
            and verification.get("role") == checkpoint.get("role") == "verification"
            and verification.get("thread_id") == checkpoint.get("thread_id")
            and verification.get("turn_id") == checkpoint.get("turn_id")
            and verification.get("thread_id") not in worker_ids
            and verification.get("sha") == checkpoint.get("sha") == merge
            and verification_pass and verification.get("verdict") in (None, "pass")
            and (verification.get("verdict") == "pass" or verification.get("status") == "verified"
                 or gate_pass and claim.get("delivery_verified") is True)
            and checkpoint.get("status") == "verification_result"):
        add("Verification", "Passed", merge_head, merge_pr, verification_effective, verification_at,
            "Merged-main verification", worker=verification.get("thread_id"), turn=verification.get("turn_id"), merge=merge)

    # Older protected deliveries have a separate structured verification
    # receipt rather than the current worker/checkpoint pair. Require the
    # exact merge, approved review and CI receipts identified by the claim.
    legacy_verified = receipt(artifacts, claim.get("post_merge_evidence"), "verification")
    legacy_time = timestamp(legacy_verified.get("verified_at"))
    review_ref = claim.get("review_evidence")
    if (matched_merge and legacy_verified.get("issue") == issue and legacy_verified.get("pr") == merge_pr
            and legacy_verified.get("head") == merge_head and legacy_verified.get("commit") == merge
            and legacy_verified.get("protected") is True
            and isinstance(claim.get("merge_evidence"), str)
            and legacy_verified.get("merge") == claim.get("merge_evidence")
            and isinstance(review_ref, str) and legacy_verified.get("independent_review") == review_ref
            and object_at(legacy_verified, "ci").get("head_sha") == merge
            and ci_result(object_at(legacy_verified, "ci"), merge, "main", merge_pr, "push") == "Passed"):
        add("Verification", "Passed", merge_head, merge_pr, legacy_time, legacy_time,
            "Protected delivery verification receipt", merge=merge)

    hold = object_at(claim, "integration_hold")
    at, ended = timestamp(hold.get("at")), timestamp(hold.get("ended_at"))
    if at:
        head = sha(hold.get("current_head"))
        # Legacy current PR must be corroborated by a worker/review record on
        # that head; a changed PR must not be attached to an older held head.
        linked = {event["pr"] for event in seen.values() if event["sha"] == head and event["pr"]
                  and timestamp(event["observed_at"]) <= at}
        pr = next(iter(linked)) if len(linked) == 1 else None
        add("Hold", "Held", head, pr, at, at, "Integration hold record")
        if ended and at <= ended <= cutoff:
            add("Hold", "Cleared", head, pr, ended, ended, "Integration hold record")
    blocked = timestamp(claim.get("blocked_at"))
    candidate_head = sha(candidate.get("sha"))
    if blocked and candidate_head and review.get("reviewed_sha") == candidate_head and review.get("verdict") == "changes_requested":
        add("Hold", "Held", candidate_head, linked_pr(candidate_head, blocked), blocked, blocked, "Recorded candidate blocker")
    if matched_merge and checkpoint.get("production_promotion_held") is True and verification_pass:
        add("Release", "Held", merge_head, merge_pr, verification_effective, verification_at, "Verified promotion hold", merge=merge)
    elif matched_merge and claim.get("deployment_status") in ("held_for_38", "blocked_before_switch"):
        add("Release", "Held", merge_head, merge_pr, snapshot_at, snapshot_at, "Release status record", merge=merge)

    # Legacy operator receipts contain independent container/health samples.
    # They establish a deployment observation, or an earlier reported rollback,
    # even when the independent rollback verification happened much later.
    rollout = receipt(artifacts, claim.get("rollout_evidence"), "release")
    if matched_merge and rollout.get("issue") == issue and rollout.get("sha") == merge:
        observed = timestamp(rollout.get("updated_at"))
        deployed_at = timestamp(rollout.get("verified_at"))
        image = rollout.get("image")
        image_valid = (isinstance(image, str) and
                       re.fullmatch(r"ghcr.io/allen141/codex-dashboard@sha256:[0-9a-f]{64}", image))
        if rollout.get("phase") == "rolled_back" and image_valid:
            add("Release", "Rollback reported", merge_head, merge_pr, observed, observed,
                "Operator rollout receipt", merge=merge)
        elif rollout.get("phase") == "deployed" and image_valid and deployed_at and observed:
            samples = records_at(rollout, "samples")
            healthy = []
            for sample in samples:
                health = object_at(sample, "/health")
                checked = timestamp(health.get("at"))
                if (checked and checked <= deployed_at and health.get("status") == "ok"
                        and health.get("database_present") is True and health.get("error") is None
                        and isinstance(sample.get("container"), str) and image in sample["container"]):
                    healthy.append(checked)
            if len(set(healthy)) >= 2:
                add("Release", "Deployment verified", merge_head, merge_pr, deployed_at, observed,
                    "Operator deployment health receipt", merge=merge)

    # The rollback baseline records independent approval of the restored image.
    # Its referenced operator and independent gate receipts must agree on the
    # failed merge; the baseline carries the restored commit (not a new release).
    rollback = object_at(claim, "rollback_baseline")
    at = timestamp(rollback.get("at"))
    if (matched_merge and identity(rollback, issue, revision) and pr_number(rollback.get("pr")) == merge_pr
            and rollback.get("protected_main") == merge and rollback.get("status") == "independently_verified_rollback"
            and rollback.get("release_held") is True and rollback.get("forward_deployment_authorized") is False
            and at and at <= cutoff):
        restored = sha(rollback.get("production_commit"))
        operator = receipt(artifacts, rollback.get("operator_gates"), "rollback")
        independent = receipt(artifacts, rollback.get("independent_gates"), "rollback")
        gates = ("previous_image", "rollback_restored", "health", "freshness", "controller_hold", "complete")
        confirmed = (restored and operator.get("head") == merge_head and independent.get("head") == merge
                     and operator.get("merge_sha") == independent.get("merge_sha") == merge
                     and independent.get("verdict") == "APPROVE"
                     and all(operator.get(gate) == independent.get(gate) == "PASS" for gate in gates))
        add("Release", "Rolled back" if confirmed else "Rollback recorded · unverified", merge_head, merge_pr,
            at, at, "Independent rollback baseline" if confirmed else "Rollback baseline", merge=merge,
            restored=restored if confirmed else None)
    for keys in turn_scopes.values():
        if len(keys) > 1:
            for key in keys:
                seen[key]["outcome"] = "Unknown"
    return list(seen.values())


def history(state_root, artifact_root, start, cutoff, historical=False, historical_ids=(), native_lookup=None):
    """Return a bounded, sanitized range. No claim or receipt is ever written."""
    root, artifacts = Path(state_root), Path(artifact_root)
    session_keys = {tid: f"session-{i+1}" for i, tid in enumerate(historical_ids)}
    events = []
    incomplete = False
    read_count = 0
    if historical:
        paths = [root / f"codex_orchestration-{issue}.json" for issue in sorted(HISTORICAL_ISSUES)]
    else:
        paths = []
        with os.scandir(root) as entries:
            for index, entry in enumerate(entries):
                if index >= 4096:
                    incomplete = True
                    break
                if RECORD_NAME.fullmatch(entry.name):
                    paths.append(Path(entry.path))
                    if len(paths) > MAX_CLAIMS:
                        incomplete = True
                        break
    for path in sorted(paths)[:MAX_CLAIMS]:
        match = RECORD_NAME.fullmatch(path.name)
        if not match:
            continue
        try:
            claim = read_json(path)
            issue = int(match.group(1))
            if claim.get("repository") != REPO or claim.get("issue") != issue or not number(claim.get("revision")):
                incomplete = True
                continue
            events.extend(claim_events(claim, issue, cutoff, artifacts, historical, session_keys, native_lookup))
            older = {}
            for field in ("worker_history", "implementation_history", "prior_candidates", "review_history", "prior_review_assignments"):
                for record in records_at(claim, field):
                    revision = number(record.get("revision"))
                    if revision and revision != claim.get("revision") and identity(record, issue, revision):
                        prior = older.setdefault(revision, {"repository": REPO, "issue": issue, "revision": revision})
                        prior.setdefault(field, []).append(record)
            for prior in older.values():
                events.extend(claim_events(prior, issue, cutoff, artifacts, historical, session_keys, native_lookup))
            read_count += 1
        except (OSError, ValueError, TypeError, AttributeError, OverflowError):
            incomplete = True
    grouped = defaultdict(list)
    for event in events:
        grouped[(event["issue"], event["revision"], event["pr"], event["sha"])].append(event)
    rows = []
    for (issue, revision, pr, head), evidence in grouped.items():
        evidence.sort(key=lambda event: (event["observed_at"], event["key"]))
        if not any(start <= timestamp(event["observed_at"]) <= cutoff for event in evidence):
            continue
        latest = {}
        for event in evidence:
            stage = event["stage"]
            if stage not in latest or event["observed_at"] > latest[stage]["observed_at"]:
                latest[stage] = event
            elif event["observed_at"] == latest[stage]["observed_at"] and event["outcome"] != latest[stage]["outcome"]:
                latest[stage] = {**event, "outcome": "Unknown"}
        status = "Outcome unknown"
        if latest.get("Review", {}).get("outcome") == "Changes requested":
            status = "Changes requested"
        if latest.get("Hold", {}).get("outcome") == "Held":
            status = "Held"
        if latest.get("Merge", {}).get("outcome") == "Merged":
            status = "Merged"
            if all(latest.get(stage, {}).get("outcome") == outcome for stage, outcome in
                   (("Review", "Approved"), ("CI", "Passed"), ("Main checks", "Passed"), ("Verification", "Passed"))):
                status = "Verified merge"
        release = latest.get("Release", {}).get("outcome", "Unknown")
        if release.startswith("Rollback") or release == "Rolled back":
            status = release
        rows.append({"key": event_key(issue, revision, pr, head), "issue": issue, "revision": revision,
                     "pr": pr, "sha": head, "status": status, "release": release,
                     "last_observed": evidence[-1]["observed_at"], "stages": {k: v["outcome"] for k, v in latest.items()},
                     "events": evidence})
    rows.sort(key=lambda row: (row["last_observed"], row["key"]), reverse=True)
    bounded = []
    budget = 2000
    for row in rows[:200]:
        if len(row["events"]) > budget:
            incomplete = True
            break
        bounded.append(row)
        budget -= len(row["events"])
    return {"start_utc": start.isoformat(), "cutoff_utc": cutoff.isoformat(),
            "coverage_incomplete": incomplete or len(bounded) < len(rows), "source_available": read_count > 0,
            "rows": bounded}
