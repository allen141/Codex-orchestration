const repoKey = (name) => name?.toLowerCase();

export function projectUrl(project, milestone, issue) {
  const params = new URLSearchParams();
  if (project) params.set('project', project);
  if (milestone != null) params.set('milestone', milestone);
  if (issue != null) params.set('issue', issue);
  return params.size ? '#projects?' + params : '#projects';
}

export function projectRoute(hash) {
  const params = new URLSearchParams(hash.split('?')[1]);
  return { project: params.get('project'), milestone: params.get('milestone'), issue: params.get('issue') };
}

export function issueUrl(repo, number) {
  if (!/^[a-z0-9-]+\/[a-z0-9_.-]+$/i.test(repo) || /\/\.{1,2}$/.test(repo)) return undefined;
  if (!Number.isSafeInteger(number) || number <= 0) return undefined;
  return `https://github.com/${repo}/issues/${number}`;
}

export function hierarchy(project) {
  const issues = new Map(project.issues.map(row => [row.number, row]));
  const parents = new Map();
  const notes = new Map();
  for (const row of issues.values()) {
    if (row.hierarchy_conflict) {
      notes.set(row.number, 'Conflicting GitHub relationship');
    } else if (row.parent) {
      if (repoKey(row.parent.project) !== repoKey(project.repository)) {
        notes.set(row.number, 'Parent in another repository');
      } else if (!issues.get(row.parent.number)?.state) {
        notes.set(row.number, 'Parent metadata unavailable');
      } else {
        parents.set(row.number, row.parent.number);
      }
    }
  }
  const visited = new Set();
  for (const start of parents.keys()) {
    const chain = new Set();
    let next = start;
    while (parents.has(next) && !visited.has(next) && !chain.has(next)) {
      chain.add(next);
      next = parents.get(next);
    }
    // Detach every cycle member and retain its visible issue record.
    while (chain.has(next) && parents.has(next)) {
      const following = parents.get(next);
      parents.delete(next);
      notes.set(next, 'Circular GitHub relationship');
      next = following;
    }
    chain.forEach(number => visited.add(number));
  }
  return { issues, parents, notes };
}

export function milestoneGroups(project) {
  const groups = new Map(project.milestones.map(row => [row.number, row]));
  for (const row of project.issues) {
    if (row.milestone && !groups.has(row.milestone)) groups.set(row.milestone, { number: row.milestone });
  }
  return [...groups.values()].sort((a, b) => a.number - b.number);
}

export function scope(graph, milestone, feature) {
  const matches = row => !milestone || (milestone === 'unassigned'
    ? !row.milestone : String(row.milestone) === milestone);
  const byMilestone = [...graph.issues.values()].filter(matches);
  // Traverse only within this milestone. A sub-issue assigned to another
  // milestone keeps its own membership and remains a root in that scope.
  const scoped = new Set(byMilestone.map(row => row.number));
  const children = new Map();
  for (const [child, parent] of graph.parents) {
    if (!scoped.has(child) || !scoped.has(parent)) continue;
    if (!children.has(parent)) children.set(parent, []);
    children.get(parent).push(graph.issues.get(child));
  }
  function descendants(number) {
    const found = [];
    const stack = [graph.issues.get(number)];
    while (stack.length) {
      const row = stack.pop();
      found.push(row);
      for (const child of children.get(row.number) ?? []) stack.push(child);
    }
    return found;
  }
  if (feature != null && !scoped.has(feature)) return { rows: [], entries: [], children, descendants };
  const entries = feature == null ? byMilestone.filter(row => {
    const parent = graph.parents.get(row.number);
    return !scoped.has(parent);
  }) : (children.get(feature) ?? []);
  return { rows: feature == null ? byMilestone : descendants(feature), entries, children, descendants };
}

export function isBlocked(row) {
  return Boolean(row.held || row.blocked_by > 0 || row.orchestration_state === 'blocked');
}

export function counts(rows) {
  const result = { total: rows.length, verified: 0, remaining: 0, blocked: 0, open: 0, closed: 0, unknown: 0 };
  for (const row of rows) {
    result[row.verified_at ? 'verified' : 'remaining']++;
    if (isBlocked(row)) result.blocked++;
    result[row.state === 'open' || row.state === 'closed' ? row.state : 'unknown']++;
  }
  return result;
}

export function progress(rows) {
  return rows.filter(row => row.verified_at)
    .sort((a, b) => a.verified_at.localeCompare(b.verified_at) || a.number - b.number)
    .map((row, index) => ({ number: row.number, at: row.verified_at, total: index + 1 }));
}

export function filterRows(rows, filter) {
  if (filter === 'verified') return rows.filter(row => row.verified_at);
  if (filter === 'remaining') return rows.filter(row => !row.verified_at);
  if (filter === 'blocked') return rows.filter(isBlocked);
  return rows;
}
