"""Apply a read-only GitHub metadata export. Network polling belongs to D03."""

from .fields import first, flag, identifier, number, obj, sha, tag, timestamp, branch_name


def synchronize(db, data):
    project = identifier(data.get("project"))
    if not project:
        raise ValueError("missing repository")
    for kind in ("issues", "milestones", "prs", "ci"):
        if kind not in data:
            continue
        if not isinstance(data[kind], list):
            raise ValueError("invalid collection")
        for item in data[kind]:
            row = obj(item)
            key = number(row.get("id" if kind == "ci" else "number"))
            state = first(row, tag, "state", "status")
            if not key or not state:
                raise ValueError("invalid item")
            milestone = row.get("milestone")
            if isinstance(milestone, dict):
                milestone = milestone.get("number")
            db.execute("""
                INSERT INTO github(project,kind,number,state,updated_at,milestone,parent,sha,conclusion,draft,branch)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(project,kind,number) DO UPDATE SET
                  state=excluded.state,updated_at=excluded.updated_at,milestone=excluded.milestone,
                  parent=excluded.parent,sha=excluded.sha,conclusion=excluded.conclusion,draft=excluded.draft,
                  branch=coalesce(excluded.branch,github.branch)
                WHERE github.updated_at IS NULL OR excluded.updated_at >= github.updated_at
            """, (project, kind, key, state, timestamp(row.get("updated_at")), number(milestone),
                  number(row.get("parent")), sha(row.get("head_sha")) or sha(obj(row.get("head")).get("sha")),
                  tag(row.get("conclusion")), flag(row.get("draft")),
                  branch_name(obj(row.get("head")).get("ref") or row.get("head_ref"))))
