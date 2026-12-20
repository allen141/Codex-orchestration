"""Small, optional JSONL emitter for orchestration integrations.

The emitter never controls work. Producers may write to an artifacts directory
and the independent history collector will import the records later.
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def emit(path, event, **context):
    """Append one structured event; return its stable producer event_id."""
    record = dict(context)
    record.update(event)
    record.setdefault("time", datetime.now(timezone.utc).isoformat())
    record.setdefault("event_id", os.urandom(16).hex())
    # JSONL append is the durability boundary; no dashboard dependency or callback.
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return record["event_id"]


def emit_best_effort(path, event, **context):
    """Non-blocking integration contract: evidence failure never fails orchestration."""
    try:
        return emit(path, event, **context)
    except (OSError, ValueError, TypeError):
        return None


def launch_event(kind, *, run_id, role, actor_type="unknown", actor_id=None,
                 attempt=1, parent_run_id=None, retry_of=None, **context):
    """Build launch lifecycle evidence without inferring launcher relationships."""
    if kind not in ("launch_requested", "launch_confirmed", "launch_failed", "completed", "failed"):
        raise ValueError("unsupported launch lifecycle event")
    return dict(event=kind, run_id=run_id, role=role, launched_at=context.get("launched_at") or
                datetime.now(timezone.utc).isoformat(), launcher_type=actor_type,
                launcher_id=actor_id, attempt=attempt, parent_run_id=parent_run_id,
                retry_of=retry_of, **context)


def milestone(stage, *, state="completed", actor_type="coordinator", actor_id=None, **context):
    """Build a structured queue/review/CI/merge/blocker/capacity observation."""
    allowed = {"queue", "implementation", "test", "independent_review", "ci", "merge",
               "post_merge_verification", "blocker", "capacity", "hold_start", "hold_end"}
    if stage not in allowed:
        raise ValueError("unsupported work milestone")
    return dict(event=stage, state=state, actor_type=actor_type, actor_id=actor_id, **context)


def estimated_agent_usage(tokens, sessions, *, measured=False):
    """Allocate a task usage delta across observed sessions; mark allocations as estimates."""
    if not isinstance(tokens, (int, float)) or tokens < 0:
        return [{"session_id": s, "usage": None, "measurement": "unavailable"} for s in sessions]
    count = max(len(sessions), 1)
    return [{"session_id": s, "usage": tokens / count,
             "measurement": "measured" if measured and count == 1 else "estimate"}
            for s in sessions]
