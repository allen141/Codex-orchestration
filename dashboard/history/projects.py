"""Read-only project scopes and explicitly verified delivery evidence."""
import json
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .fields import tag, timestamp
from .github_collection import repository

# Exact registry aliases from structured local records.
ALIASES = {
    "codex_orchestration": "allen141/Codex-orchestration",
    "meal_tracker": "allen141/meal_tracker",
}
# These predate the explicit post_merge_verified event. Match the exact
# repository, issue, delivery PR and historical coordinator milestone.
LEGACY_DELIVERIES = {
    (1, 9, "D01_verified"), (2, 10, "D02_verified"),
    (3, 11, "D03_verified_pending_issue_close"),
    (13, 17, "repair13_verified_pending_archive"),
}
HISTORY_LIMIT = 100


def canonical(value):
    if isinstance(value, str):
        repo = repository(ALIASES.get(value.lower(), value))
        if repo:
            return repo.lower()


def verified(row, key):
    if row["origin"] != "log" or not timestamp(row["at"]):
        return False
    if row["kind"] == "post_merge_verified":
        return row["state"] in (None, "passed", "success", "verified")
    if row["kind"] == "post_merge_verification":
        return row["state"] in ("passed", "success", "verified")
    return (key == "allen141/codex-orchestration" and row["kind"] == "observation" and
            (row["issue"], row["pr"], row["state"]) in LEGACY_DELIVERIES)


@contextmanager
def read_store(path):
    file = Path(path)
    if not file.is_file():
        yield None
        return
    db = sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN")
        yield db
    finally:
        db.close()


def freshness(checked, succeeded, error):
    age = None
    if succeeded:
        age = max(0, int((datetime.now(timezone.utc) - datetime.fromisoformat(succeeded)).total_seconds()))
    return dict(checked=checked, last_success=succeeded, error=error,
                stale=bool(error) or age is None or age > 600)


def project_overview(path, configured, status):
    with read_store(path) as db:
        projects = _projects(db, configured)
    return {"projects": projects, "local_success": status.get("local_success"),
            "local_error": bool(status.get("local_error")),
            "github_error": bool(status.get("github_error"))}


def _projects(db, configured):
    names = {}
    for name in configured:
        key = canonical(name)
        if key:
            names.setdefault(key, name)
    live = {}
    cached = defaultdict(list)
    evidence = defaultdict(dict)
    holds = defaultdict(set)
    scope_holds = defaultdict(set)
    if db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='github_project_sync'").fetchone():
            live = {canonical(r["project"]): r for r in db.execute("SELECT * FROM github_project_sync")}
        for row in db.execute("""SELECT project,kind,number,state,updated_at,milestone,parent
                                 FROM github WHERE kind IN ('issues','milestones')"""):
            key = canonical(row["project"])
            if key and row["number"] > 0:
                names.setdefault(key, repository(row["project"]) or ALIASES.get(row["project"].lower()))
                cached[key].append(dict(row))
        # Retain local work pending publication and use the earliest explicit
        # verification for each repository/issue, even after retries or closure.
        for row in db.execute("""SELECT project,issue,state,at,origin,kind,pr
                                 FROM events WHERE issue > 0 AND origin IN ('log','snapshot')
                                 ORDER BY at DESC, origin='snapshot' DESC, rowid DESC"""):
            key = canonical(row["project"])
            if not key:
                continue
            names.setdefault(key, repository(row["project"]) or ALIASES.get(row["project"].lower()))
            item = evidence[key].setdefault(row["issue"], {"orchestration_state": None, "verified_at": None})
            if item["orchestration_state"] is None:
                item["orchestration_state"] = tag(row["state"]) or ("blocked" if row["kind"] == "blocked" else None)
            if verified(row, key):
                date = timestamp(row["at"])
                if item["verified_at"] is None or date < item["verified_at"]:
                    item["verified_at"] = date
        for row in db.execute("SELECT project,issue,kind FROM hold_intervals WHERE ended_at IS NULL"):
            key = canonical(row["project"])
            if row["issue"] and key:
                holds[key].add(row["issue"])
            elif not row["issue"] and (key or row["project"] is None) and row["kind"] in ("merge", "dispatch"):
                scope_holds[key].add(row["kind"])

    results = []
    parent_edges = defaultdict(dict)
    for key, name in sorted(names.items()):
        sync = live.get(key)
        if sync and sync["metadata"]:
            data = json.loads(sync["metadata"])
            milestones = data["milestones"]
            issues = {row["number"]: row for row in data["issues"]}
        else:
            milestones = []
            issues = {}
            for row in cached[key]:
                item = {field: row[field] for field in ("number", "state", "updated_at")}
                if row["kind"] == "milestones":
                    milestones.append(item)
                else:
                    item.update(milestone=row["milestone"])
                    if row["parent"]:
                        item["parent"] = {"project": name, "number": row["parent"]}
                    issues[row["number"]] = item

        for number, row in issues.items():
            for child in row.pop("children", []):
                parent_edges[(canonical(child["project"]), child["number"])][(key, number)] = {
                    "project": name, "number": number,
                }
        for number in evidence[key].keys() | holds[key]:
            issues.setdefault(number, {"number": number})
        for number, row in issues.items():
            row.update(evidence[key].get(number, {}))
            row["held"] = number in holds[key]
        results.append(dict(repository=name, holds=sorted(scope_holds[key] | scope_holds[None]), milestones=sorted(milestones, key=lambda row: row["number"]),
                            issues=sorted(issues.values(), key=lambda row: row["number"]),
                            freshness=freshness(sync["checked"], sync["succeeded"], sync["error"])
                            if sync else freshness(None, None, None)))
    for project in results:
        key = canonical(project["repository"])
        for row in project["issues"]:
            parents = parent_edges[key, row["number"]]
            explicit = row.get("parent")
            absent = row.pop("parent_absent", False)
            if explicit or absent:
                expected = (canonical(explicit["project"]), explicit["number"]) if explicit else None
                if parents.keys() - {expected}:
                    row["hierarchy_conflict"] = True
            elif len(parents) == 1:
                row["parent"] = next(iter(parents.values()))
            elif parents:
                row["hierarchy_conflict"] = True
    return results


def issue_history(path, project, issue):
    key = canonical(project)
    if not key or issue <= 0:
        return {"events": [], "truncated": False}
    aliases = [alias for alias, repo in ALIASES.items() if canonical(repo) == key]
    with read_store(path) as db:
        if not db:
            return {"events": [], "truncated": False}
        rows = db.execute("""SELECT project,issue,at,kind,state,pr,attempt,revision,origin
                             FROM events WHERE lower(project) IN (?,?) AND issue=?
                             AND origin IN ('log','snapshot','worker') AND at IS NOT NULL
                             ORDER BY at DESC,rowid DESC LIMIT ?""",
                          (key, aliases[0] if aliases else key, issue, HISTORY_LIMIT + 1)).fetchall()
    events = [{"at": timestamp(row["at"]), "kind": tag(row["kind"]), "state": tag(row["state"]),
               "pr": row["pr"], "attempt": row["attempt"], "revision": row["revision"],
               "verified": verified(row, key)} for row in rows[:HISTORY_LIMIT]]
    return {"events": events, "truncated": len(rows) > HISTORY_LIMIT}
