"""Check permission metadata for a specific App review turn without loading conversation items."""

def review_context(rollout, turn_id, claim, profile):
    import json
    from pathlib import Path
    if not rollout or not turn_id or turn_id != claim.get("turn_id"):
        return "unconfirmed"
    try:
        with Path(rollout).open() as stream:
            meta = json.loads(next(stream))
            if meta.get("type") != "session_meta" or meta["payload"]["id"] != claim["thread_id"]:
                return "conflict"
            results = set()
            for line in stream:
                if '"turn_context"' not in line or turn_id not in line:
                    continue
                row = json.loads(line)
                ctx = row.get("payload", {})
                if row.get("type") != "turn_context" or ctx.get("turn_id") != turn_id:
                    continue
                sandbox = ctx["sandbox_policy"]
                results.add(all((
                    ctx["model"] == claim["model"],
                    ctx["effort"] == claim["reasoning_effort"],
                    Path(ctx["cwd"]).samefile(claim["worktree"]),
                    ctx["approval_policy"] == profile["approvalPolicy"],
                    ctx["approvals_reviewer"] == profile["approvalsReviewer"],
                    sandbox["type"] == profile["sandbox"],
                    sandbox["network_access"] is False,
                    sandbox.get("writable_roots", []) == [claim["artifact_root"]],
                )))
    except (OSError, KeyError, ValueError, TypeError, StopIteration):
        return "unconfirmed"
    return "conflict" if False in results else "confirmed" if results else "unconfirmed"
