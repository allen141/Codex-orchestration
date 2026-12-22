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


def turn_identity(record):
    """Accept documented aliases only when they agree."""
    def one(*fields):
        values = {record.get(field) for field in fields
                  if isinstance(record.get(field), str) and record[field]}
        return next(iter(values)) if len(values) == 1 else None
    return one("thread_id", "thread", "reviewer"), one("turn_id", "turn")


def observed_time(record, fallback=None):
    times = [timestamp(record.get(field)) for field in
             ("recorded_at", "processed_at", "observed_at")]
    return max([value for value in times + [fallback] if value], default=None)


def review_heads(record):
    return {sha(record[field]) for field in ("sha", "reviewed_sha", "candidate_sha", "commit")
            if record.get(field) is not None}


def valid_observations(record, effective, fields):
    return bool(effective) and all(timestamp(record[field]) and timestamp(record[field]) >= effective
                                   for field in fields if record.get(field) is not None)


def record_pr(record):
    values = {pr_number(record.get(key)) for key in ("pr", "pr_number") if record.get(key) is not None}
    return next(iter(values)) if len(values) == 1 else None


def pass_number(value):
    return value if type(value) is int and value >= 0 else None


def image_digest(value):
    return value if isinstance(value, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", value) else None


def legacy_ci(ci):
    """Normalize the connector receipt whose outer scope binds its run/jobs."""
    run = object_at(ci, "run")
    if not run:
        return ci
    head = sha(ci.get("sha"))
    if (ci.get("source") != "GitHub connector" or ci.get("event") != "pull_request"
            or not head or ci.get("candidate_sha") != head or not record_pr(ci)
            or ci.get("required") != ["dashboard-tests"] or not timestamp(ci.get("verified_at"))
            or ci.get("passed") is not True or ci.get("status") not in (None, "passed")
            or run.get("name") != "Dashboard" or not number(run.get("id"))
            or run.get("head_sha", head) != head or run.get("event", "pull_request") != "pull_request"
            or run.get("repo", REPO) != REPO
            or run.get("path", ".github/workflows/dashboard.yml") != ".github/workflows/dashboard.yml"
            or ci.get("run_url") not in (None, f"https://github.com/{REPO}/actions/runs/{run.get('id')}")):
        return {}
    jobs = records_at(ci, "jobs")
    if any(job.get("run_id", run["id"]) != run["id"] or job.get("head_sha", head) != head for job in jobs):
        return {}
    required_jobs = [job for job in jobs if job.get("name") == "dashboard-tests"]
    if ci.get("job_url") is not None and not any(
            ci["job_url"] == f"https://github.com/{REPO}/actions/runs/{run['id']}/job/{job.get('id')}"
            for job in required_jobs):
        return {}
    return {**ci, "head_sha": head, "name": run["name"], "id": run["id"],
            "status": run.get("status"), "conclusion": run.get("conclusion"),
            "jobs": [{**job, "head_sha": head} for job in jobs],
            "receipt_only": not bool(timestamp(run.get("updated_at"))),
            "updated_at": run.get("updated_at")}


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


def claim_events(claim, issue, cutoff, artifacts, historical, session_keys, native_lookup=None, gaps=None):
    revision = number(claim.get("revision"))
    if not revision or claim.get("repository") != REPO or claim.get("issue") != issue:
        return []
    seen = {}
    worker_ids = set()
    handoff_times = defaultdict(set)
    archived_ci = []

    def gap():
        if gaps is not None:
            gaps.append(True)
    candidate = object_at(claim, "candidate")
    intent = object_at(claim, "merge_intent")
    snapshot_at = timestamp(claim.get("updated_at") or claim.get("last_reconciled_at"))

    def add(stage, outcome, head, pr, effective, observed, source, *, worker=None, turn=None,
            attempt=None, run=None, merge=None, restored=None, repair_pass=None,
            digest=None, restored_commit_verified=None):
        if not head or not effective or not observed or not effective <= observed <= cutoff:
            return
        # Private identities remain server-side. A session key can link to Agents
        # without revealing a thread/turn ID; historical scope never expands.
        marker = (worker, turn) if worker and turn else (run, attempt) if run else effective.isoformat()
        # The exact role/turn is the identity even when a later receipt supplies
        # an initially missing PR. Conflicting known values remain unknown.
        key = event_key(issue, revision, stage, marker) if worker and turn else event_key(issue, revision, pr, head, stage, marker)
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
            "native_turn": native, "repair_pass": pass_number(repair_pass), "image_digest": digest,
            "restored_commit_verified": restored_commit_verified,
        }
        previous = seen.get(key)
        if previous is None:
            seen[key] = event
            return
        conflict = (previous["sha"] != head or
                    previous["pr"] is not None and pr is not None and previous["pr"] != pr or
                    previous["outcome"] != outcome or
                    any(previous[field] is not None and event[field] is not None and previous[field] != event[field]
                        for field in ("attempt", "repair_pass")))
        if conflict:
            gap()
            seen[key] = {**max((previous, event), key=lambda item: item["observed_at"]),
                         "outcome": "Unknown", "pr": None if previous["pr"] != pr else pr}
            return
        earlier, later = sorted((previous, event), key=lambda item: item["observed_at"])
        merged = dict(earlier)
        for field in ("pr", "attempt", "repair_pass"):
            if merged[field] is None and later[field] is not None:
                merged[field] = later[field]
                merged["observed_at"] = later["observed_at"]
        seen[key] = merged

    # Normalize only explicitly bound records. Repair history's sha is the
    # input; its nested result or head_sha is the output.
    repairs = records_at(claim, "repair_history")
    repair_turns = {turn_identity(record) for record in repairs}
    records = (records_at(claim, "worker_history") + records_at(claim, "implementation_history") +
               repairs + records_at(claim, "prior_candidates"))
    for record in records + [candidate]:
        item = object_at(record, "result") or object_at(record, "candidate") or record
        if not identity(record, issue, revision) or not identity(item, issue, revision):
            continue
        worker, turn = turn_identity(item)
        parent_worker, parent_turn = turn_identity(record)
        if not worker or not turn or (parent_worker and parent_worker != worker) or (parent_turn and parent_turn != turn):
            if item.get("status") == "candidate" and (observed_time(item) is None or observed_time(item) <= cutoff):
                gap()
            continue
        if item.get("role", record.get("role")) != "implementation":
            continue
        worker_ids.add(worker)
        if item is record and record.get("head_sha"):
            head = sha(record.get("head_sha"))
        else:
            head = sha(item.get("sha") or record.get("commit") or record.get("sha"))
        if record.get("head_sha") and sha(record["head_sha"]) != head:
            gap()
            continue
        # A repair assignment with no completed candidate does not establish
        # an outcome for its input. Current candidate may corroborate the result.
        if item.get("status") != "candidate" and record.get("head_sha"):
            if turn_identity(candidate) != (worker, turn) or sha(candidate.get("sha")) != head:
                continue
            item = candidate
        if (worker, turn) in repair_turns and item is record and not record.get("head_sha") and item is not candidate:
            continue
        context = record
        if item is candidate and record is candidate and turn_identity(claim) == (worker, turn):
            context = claim
        at = timestamp(record.get("completed_at") or record.get("ended_at") or
                       item.get("observed_at") or context.get("completed_at") or context.get("candidate_at"))
        observed = observed_time(context, observed_time(item, at))
        item_pr, parent_pr = record_pr(item), record_pr(record)
        incompatible_pr = ((item_pr and parent_pr and item_pr != parent_pr) or
                           any(record_pr(part) is None and any(part.get(key) is not None for key in ("pr", "pr_number"))
                               for part in (item, record)))
        pr = item_pr or parent_pr
        if item is candidate and record is candidate and context is claim:
            pr = record_pr(item)  # a current assignment PR may be newer
        attempt = record.get("attempt", context.get("attempt"))
        repair_pass = item.get("pass_number", record.get("pass_number"))
        if item.get("status") == "candidate" or (record.get("role") == "implementation" and head and at):
            if not (head and at and observed):
                gap()
                continue
            native = native_lookup(worker, turn) if native_lookup and (not historical or worker in session_keys) else None
            native_at = timestamp(native.get("at")) if native and native.get("status") == "completed" else None
            if native_at and native_at <= observed and record.get("completed_at"):
                at = native_at
            add("Worker", "Unknown" if incompatible_pr else
                "Candidate reported" if item.get("status") == "candidate" else "Worker result recorded",
                head, None if incompatible_pr else pr, at, observed, "Worker handoff", worker=worker, turn=turn,
                attempt=attempt, repair_pass=repair_pass)
            if item.get("status") == "candidate" and not incompatible_pr and pr:
                handoff_times[(head, pr)].add(observed)
                # The output check belongs to the completed repair, never to
                # its input SHA or a later mutable top-level handoff time.
                output_ci = object_at(record, "ci_after")
                if output_ci.get("head_sha") == head:
                    archived_ci.append((output_ci, observed, pr))

    for record in repairs:
        if not identity(record, issue, revision) or record.get("role") != "implementation":
            continue
        if not all(turn_identity(record)):
            continue
        confirmed = timestamp(record.get("confirmed_at"))
        for field in ("ci", "previous_ci"):
            check = object_at(record, field)
            if check.get("head_sha") == sha(record.get("sha")) and confirmed:
                archived_ci.append((check, confirmed, record_pr(record)))

    if claim.get("role") == "implementation" and isinstance(claim.get("thread_id"), str):
        worker_ids.add(claim["thread_id"])

    def linked_pr(head, before):
        choices = {event["pr"] for event in seen.values() if event["sha"] == head and event["pr"]
                   and timestamp(event["observed_at"]) <= before}
        return next(iter(choices)) if len(choices) == 1 else None

    # Review summaries without a role are eligible only through the matching
    # independent assignment. Use its observation rather than backdating a
    # later processed receipt to the summary's reported time.
    review = object_at(claim, "review")
    assignments = records_at(claim, "prior_review_assignments") + [object_at(claim, "reviewer")]
    summaries = records_at(claim, "review_history") + [review]
    # An archived review can contain a complete check receipt for its exact
    # target. The processed review bounds when that check was known, even if
    # a subsequent repair later records the same run. Keep CI and verdict
    # independent and use original records before merging review summaries.
    for record in assignments + summaries:
        reviewer, turn = turn_identity(record)
        heads = review_heads(record)
        pr = record_pr(record)
        observed = observed_time(record)
        if (record.get("role") != "independent_review" or not identity(record, issue, revision)
                or not reviewer or not turn or reviewer in worker_ids or len(heads) != 1 or None in heads
                or not pr or not observed or record.get("status") not in ("reviewed", "review_result")):
            continue
        head = next(iter(heads))
        if not all(timestamp(record[field]) and timestamp(record[field]) <= observed
                   for field in ("reviewed_at", "at", "ended_at", "completed_at") if record.get(field) is not None):
            continue
        for field in ("ci", "ci_after"):
            check = object_at(record, field)
            effective = timestamp(check.get("updated_at"))
            if (not identity(check, issue, revision) or not effective or effective > observed
                    or not valid_observations(record, effective, ("recorded_at", "processed_at", "observed_at"))
                    or not number(check.get("run_attempt"))
                    or (any(check.get(key) is not None for key in ("pr", "pr_number")) and record_pr(check) != pr)
                    or ci_result(check, head, claim.get("branch"), pr, "pull_request") is None):
                continue
            archived_ci.append((check, observed, pr))
    # A notification binding establishes the independent role and exact turn,
    # while the archived review summary establishes the target and verdict.
    assigned_turns = {turn_identity(record) for record in assignments if all(turn_identity(record))}
    assignments += [record for record in records_at(claim, "notification_binding_history")
                    if turn_identity(record) not in assigned_turns]
    review_records = []
    bound = set()
    for assignment in assignments:
        binding = turn_identity(assignment)
        if (assignment.get("role") != "independent_review" or not all(binding)
                or not identity(assignment, issue, revision)):
            continue
        matches = [record for record in summaries if turn_identity(record) == binding
                   and identity(record, issue, revision)]
        if not matches:
            review_records.append(assignment)
            continue
        bound.add(binding)
        for summary in matches:
            merged = {**assignment, **summary, "role": "independent_review",
                      "thread_id": binding[0], "turn_id": binding[1],
                      "attempt": assignment.get("attempt", summary.get("attempt"))}
            processing = observed_time(assignment, observed_time(summary, timestamp(assignment.get("updated_at"))))
            if processing:
                merged["processed_at"] = processing.isoformat()
            summary_pr, assignment_pr = record_pr(summary), record_pr(assignment)
            merged["pr"] = summary_pr or assignment_pr
            if (len(review_heads(summary) | review_heads(assignment)) != 1
                    or None in review_heads(summary) | review_heads(assignment)
                    or (summary_pr and assignment_pr and summary_pr != assignment_pr)
                    or any(record_pr(part) is None and any(part.get(key) is not None for key in ("pr", "pr_number"))
                           for part in (assignment, summary))
                    or (type(summary.get("approved")) is bool and type(assignment.get("approved")) is bool
                        and summary["approved"] != assignment["approved"])
                    or (merged.get("verdict") in ("approve", "approved")
                        and assignment.get("evidence_complete") is False)):
                merged["verdict"] = "conflict"
            review_records.append(merged)
        # The assignment's result is independent corroboration. Contradiction
        # with its summaries must not disappear in the merge of dictionaries.
        if assignment.get("verdict"):
            review_records.append(assignment)
    review_records.extend(record for record in summaries if turn_identity(record) not in bound)
    for record in review_records:
        worker, turn = turn_identity(record)
        if record.get("role") != "independent_review" or not identity(record, issue, revision) or not worker or not turn:
            continue
        head = sha(record.get("reviewed_sha") or record.get("commit") or record.get("sha") or record.get("candidate_sha"))
        at = timestamp(record.get("reviewed_at") or record.get("at") or record.get("ended_at") or record.get("completed_at"))
        observed = observed_time(record, at)
        verdict = record.get("verdict")
        outcome = {"approve": "Approved", "approved": "Approved", "changes_requested": "Changes requested", "conflict": "Unknown"}.get(verdict)
        if not outcome:
            continue
        if not head or not at or not observed:
            gap()
            continue
        if len(review_heads(record)) != 1 or None in review_heads(record) or worker in worker_ids or (outcome == "Approved" and (record.get("approved") is False or record.get("evidence_complete") is False)) or (
                outcome == "Changes requested" and record.get("approved") is True) or record.get("status") not in (None, "reviewed", "review_result"):
            outcome = "Unknown"
        pr = record_pr(record)
        if not pr and any(record.get(key) is not None for key in ("pr", "pr_number")):
            outcome = "Unknown"
        elif not pr:
            pr = linked_pr(head, observed)
        add("Review", outcome, head, pr, at, observed, "Independent review record", worker=worker, turn=turn,
            attempt=record.get("attempt"), repair_pass=record.get("pass_number"))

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
    merge_observed = observed
    if matched_merge:
        add("Merge", "Merged", merge_head, merge_pr, effective, observed, "Protected merge receipt", merge=merge)

    # A current run's attempts supersede older results only within the same
    # run and same candidate. A later enclosing observation is never backdated.
    ci_records = [(record, None, None) for record in records_at(claim, "ci_history") +
                  [object_at(claim, "ci"), object_at(claim, "post_merge_ci")]] + archived_ci
    handoff = object_at(claim, "github_at_handoff")
    handoff_pr = object_at(handoff, "pr")
    for field in ("prci", "ci"):
        check = object_at(handoff, field)
        head = sha(check.get("head_sha"))
        pr = number(handoff_pr.get("number"))
        when = timestamp(check.get("updated_at"))
        if head and pr and handoff_pr.get("head") == head and when:
            times = handoff_times.get((head, pr), set())
            eligible = {at for at in times if at >= when}
            if len(eligible) == 1:
                ci_records.append((check, next(iter(eligible)), pr))
    for entry in records_at(claim, "ci_history"):
        binding, result = object_at(entry, "binding"), object_at(entry, "result")
        observation = observed_time(entry, timestamp(entry.get("confirmed_at")))
        if (identity(entry, issue, revision) and binding.get("sha") == result.get("head_sha")
                and binding.get("event") == result.get("event")
                and binding.get("run_id") == result.get("id")
                and binding.get("attempt") == result.get("run_attempt") and observation):
            ci_records.append((result, observation, record_pr(entry)))
    bound_checks = [check for check, at, _ in ci_records if at]
    runs = defaultdict(list)
    receipt_only_runs = set()
    for ci, bound_observation, bound_pr in ci_records:
        original = ci
        ci = legacy_ci(ci)
        if original and not ci and (timestamp(original.get("verified_at")) is None
                                    or timestamp(original.get("verified_at")) <= cutoff):
            gap()
        event = ci.get("event")
        head = sha(ci.get("head_sha"))
        when = timestamp(ci.get("updated_at") or ci.get("verified_at"))
        observation = observed_time(ci, max((at for at in (timestamp(ci.get("verified_at")), bound_observation) if at), default=None))
        if not observation and when:
            # A duplicate of an explicitly timed receipt must not acquire a
            # different observation from the mutable claim timestamp.
            if original in bound_checks:
                continue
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
        pr = merge_pr if event == "push" else record_pr(ci)
        linked = ci.get("linked")
        if not pr and isinstance(linked, list) and len(linked) == 1:
            pr = number(linked[0])
        if not pr:
            pr = bound_pr or (merge_pr if matched_merge and head == merge_head else linked_pr(head, observation))
        if bound_pr and bound_pr != pr:
            gap()
            continue
        if not pr:
            continue
        result = ci_result(ci, head, "main" if event == "push" else claim.get("branch"), pr, event)
        if result is None:
            gap()
        if not number(ci.get("id")):
            continue
        if ci.get("receipt_only"):
            receipt_only_runs.add(ci["id"])
        runs[(event, head, pr, ci["id"])].append((number(ci.get("run_attempt")) or 0, when, observation, result))
    for (event, head, pr, run), observations in runs.items():
        attempt, at = max((attempt, at) for attempt, at, _, _ in observations)
        latest = [(observed, result) for a, t, observed, result in observations if (a, t) == (attempt, at)]
        verdicts = {result for _, result in latest}
        outcome = next(iter(verdicts)) if len(verdicts) == 1 else None
        observed = min(t for t, _ in latest) if outcome else max(t for t, _ in latest)
        add("Main checks" if event == "push" else "CI", outcome or "Unknown",
            merge_head if event == "push" else head, pr, at, observed, "Dashboard check verified (workflow completion time unavailable)" if run in receipt_only_runs else "Dashboard workflow receipt",
            attempt=attempt, run=run, merge=merge if event == "push" else None)

    verification = object_at(claim, "verification")
    checkpoint = object_at(claim, "last_checkpoint")
    verification_at = timestamp(verification.get("completed_at"))
    verification_effective = timestamp(checkpoint.get("verified_at")) or verification_at
    gates = object_at(checkpoint, "gates")
    verifier_gates = object_at(verification, "gates")
    required = ("acceptance", "safety", "privacy", "runtime", "merge_identity", "image_verified")
    critical = required + ("data", "design", "mandatory_checks", "required_checks",
                           "merged_main_ci", "independent_review", "protected_merge")
    gate_pass = (checkpoint.get("evidence_complete") is True
                 and all(gates.get(name, checkpoint.get(name)) is True for name in required)
                 and not any(gates.get(name) is False or checkpoint.get(name) is False
                             or verification.get(name) is False or verifier_gates.get(name) is False for name in critical)
                 and verification.get("evidence_complete") is not False)
    verifier, verification_turn = turn_identity(verification)
    verifier_observed = observed_time(verification, verification_at)
    verification_at = observed_time(checkpoint, verifier_observed)
    observation_fields = ("recorded_at", "processed_at", "observed_at")
    verification_times_valid = (verifier_observed and
                                valid_observations(verification, verification_effective, observation_fields + ("completed_at",))
                                and valid_observations(checkpoint, verification_effective, observation_fields + ("verified_at",)))
    verification_pass = (
        matched_merge and all(record.get("repository") == REPO and record.get("issue") == issue
                              and record.get("revision") == revision for record in (verification, checkpoint))
        and verification.get("role") == checkpoint.get("role") == "verification"
        and verifier and verification_turn and (verifier, verification_turn) == turn_identity(checkpoint)
        and verifier not in worker_ids
        and verification.get("sha") == checkpoint.get("sha") == merge
        and checkpoint.get("approved_pr_sha", merge_head) == merge_head
        and record_pr(checkpoint) == merge_pr
        and (not any(verification.get(field) is not None for field in ("pr", "pr_number"))
             or record_pr(verification) == merge_pr)
        and verification_times_valid and verification_effective and verification_at and effective <= verification_effective <= verification_at <= cutoff
        and checkpoint.get("status") == "verification_result" and gate_pass
        and checkpoint.get("verdict") in (None, "pass") and verification.get("verdict") in (None, "pass")
        and verification.get("status") in (None, "verified", "verification_result")
        and (checkpoint.get("verdict") == "pass" or
             claim.get("delivery_verified") is True and verification.get("status") == "verification_result")
        and (verification.get("verdict") == "pass" or verification.get("status") in ("verified", "verification_result")))
    if verification_pass:
        verifier_assignment = object_at(claim, "verification_intent")
        attempt = verification.get("attempt")
        if not attempt and turn_identity(verifier_assignment) == (verifier, verification_turn) and verifier_assignment.get("sha") == merge:
            attempt = verifier_assignment.get("attempt")
        add("Verification", "Passed", merge_head, merge_pr, verification_effective, verification_at,
            "Merged-main verification", worker=verifier, turn=verification_turn, attempt=attempt, merge=merge)
        published = object_at(claim, "published_image")
        digest = image_digest(published.get("image_digest"))
        push = object_at(claim, "post_merge_ci")
        publication_fields = ("image_sha", "image_run_id", "image_run_attempt", "image_digest", "image_verified")
        publication_at = observed_time(published, max(verification_at, timestamp(published.get("verified_at")) or verification_at))
        if (digest and published.get("image_verified") is True and published.get("image_sha") == merge
                and publication_at <= cutoff
                and valid_observations(published, verification_effective, observation_fields + ("verified_at",))
                and number(published.get("image_run_id")) == number(push.get("id"))
                and number(published.get("image_run_id")) and number(published.get("image_run_attempt"))
                and published.get("image_run_attempt") == push.get("run_attempt")
                and ci_result(push, merge, "main", merge_pr, "push") == "Passed"
                and all(checkpoint.get(field) == published.get(field) for field in publication_fields)):
            add("Publication", "Image verified", merge_head, merge_pr, verification_effective, publication_at,
                "Verified immutable image receipt", merge=merge, digest=digest,
                run=published["image_run_id"], attempt=published["image_run_attempt"])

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
    if verification_pass and checkpoint.get("production_promotion_held") is True:
        add("Release", "Held", merge_head, merge_pr, verification_effective, verification_at, "Verified promotion hold", merge=merge)
        add("Production hold", "Held", merge_head, merge_pr, verification_effective, verification_at, "Verified promotion hold", merge=merge)
    elif matched_merge and claim.get("deployment_status") in ("held_for_38", "blocked_before_switch"):
        add("Release", "Held", merge_head, merge_pr, snapshot_at, snapshot_at, "Release status record", merge=merge)

    # The assignment explicitly prohibits promotion. Attach that dated policy
    # only to confirmed candidate identities, with the candidate's observation
    # as the earliest time the hold can be associated with its exact head.
    hold_at = timestamp(claim.get("requested_at"))
    if (hold_at and isinstance(claim.get("production_hold"), str) and claim["production_hold"]
            and claim.get("production_authorized_for_assignment") is False):
        for event in list(seen.values()):
            if event["stage"] == "Worker" and event["outcome"] != "Unknown" and event["pr"]:
                bound_at = max(hold_at, timestamp(event["observed_at"]))
                add("Production hold", "Held", event["sha"], event["pr"], hold_at, bound_at,
                    "Assignment production restriction")

    # An owner override is a recorded merge decision, never independent approval.
    decision_at = timestamp(intent.get("recorded_at"))
    if (matched_merge and intent.get("owner_override") is True and decision_at and decision_at <= merge_observed):
        add("Merge decision", "Owner override", merge_head, merge_pr, decision_at, merge_observed,
            "Protected merge decision receipt", merge=merge)
        add("Owner decision", "Override authorized", merge_head, merge_pr, decision_at, merge_observed,
            "Recorded override decision", merge=merge)
        if intent.get("acceptance_met") is False:
            add("Product acceptance", "Acceptance not met", merge_head, merge_pr, decision_at, merge_observed,
                "Recorded override acceptance evidence", merge=merge)
        handoff = object_at(claim, "handoff")
        exact_pending = (handoff.get("candidate_sha") == merge_head
                         and handoff.get("status") == "blocked_owner_decision"
                         and handoff.get("independent_turn") == intent.get("review_turn")
                         and handoff.get("owner_verdict") == "pending"
                         and handoff.get("owner_acceptance") is False and handoff.get("merge") is False)
        if intent.get("owner_verdict") == "pending" or exact_pending:
            # The pre-merge handoff is bound to the review named in this
            # dated override; the decision does not itself approve acceptance.
            add("Owner acceptance", "Pending", merge_head, merge_pr, decision_at, merge_observed,
                "Recorded pre-merge owner acceptance", merge=merge)
        elif claim.get("owner_verdict") == "pending" and snapshot_at:
            add("Owner acceptance", "Pending", merge_head, merge_pr, snapshot_at, snapshot_at,
                "Recorded owner acceptance", merge=merge)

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
        image = rollback.get("production_image")
        digest = image_digest(image.rsplit("@", 1)[-1]) if isinstance(image, str) and image.startswith("ghcr.io/allen141/codex-dashboard@") else None
        confirmed = (restored and digest and independent.get("protected_image") == image
                     and independent.get("deployed_sha") in (None, restored)
                     and operator.get("protected_image") in (None, image)
                     and operator.get("deployed_sha") in (None, restored)
                     and operator.get("head") == merge_head and independent.get("head") == merge
                     and operator.get("merge_sha") == independent.get("merge_sha") == merge
                     and independent.get("verdict") == "APPROVE"
                     and all(operator.get(gate) == independent.get(gate) == "PASS" for gate in gates))
        add("Release", "Rolled back" if confirmed else "Rollback recorded · unverified", merge_head, merge_pr,
            at, at, "Independent rollback baseline" if confirmed else "Rollback baseline", merge=merge,
            restored=restored if confirmed else None, digest=digest if confirmed else None,
            restored_commit_verified=bool(confirmed and independent.get("deployed_sha") == restored))
        # The dated baseline explicitly holds forward deployment regardless of
        # whether the restoration's image identity can be corroborated.
        add("Production hold", "Held", merge_head, merge_pr, at, at,
            "Rollback baseline forward release restriction", merge=merge)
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
            gaps = []
            events.extend(claim_events(claim, issue, cutoff, artifacts, historical, session_keys, native_lookup, gaps))
            older = {}
            for field in ("worker_history", "implementation_history", "prior_candidates", "review_history", "prior_review_assignments", "repair_history"):
                for record in records_at(claim, field):
                    revision = number(record.get("revision"))
                    if revision and revision != claim.get("revision") and identity(record, issue, revision):
                        prior = older.setdefault(revision, {"repository": REPO, "issue": issue, "revision": revision})
                        prior.setdefault(field, []).append(record)
            for prior in older.values():
                events.extend(claim_events(prior, issue, cutoff, artifacts, historical, session_keys, native_lookup, gaps))
            incomplete = incomplete or bool(gaps)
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
