import React, { useEffect, useMemo, useRef, useState } from 'react';
import { counts, filterRows, hierarchy, isBlocked, issueUrl, milestoneGroups, progress, projectRoute, projectUrl, scope } from './model.mjs';
import './projects.css';

const dateFormat = new Intl.DateTimeFormat('en', {
  month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit',
  hourCycle: 'h23', timeZone: 'UTC',
});

function DateLabel({ value }) {
  if (!value || !Number.isFinite(Date.parse(value))) return 'Unavailable';
  return <time dateTime={value}>{dateFormat.format(new Date(value))} UTC</time>;
}

function useLocalApi(url, interval) {
  const [result, setResult] = useState({ url: null, data: null, error: false });
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!url) return;
    let stopped = false;
    let current;
    async function load() {
      if (current) return;
      const request = new AbortController();
      current = request;
      const timeout = setTimeout(() => request.abort(), 10000);
      try {
        const response = await fetch(url, { signal: request.signal, cache: 'no-store' });
        if (!response.ok) throw new Error('Local API failed');
        const data = await response.json();
        if (!stopped) setResult({ url, data, error: false });
      } catch {
        if (!stopped) setResult(prior => ({ url, data: prior.url === url ? prior.data : null, error: true }));
      } finally {
        clearTimeout(timeout);
        current = null;
      }
    }
    load();
    const timer = interval ? setInterval(load, interval) : null;
    return () => {
      stopped = true;
      current?.abort();
      clearInterval(timer);
    };
  }, [url, interval, retry]);
  return { ...(result.url === url ? result : {}), retry: () => setRetry(value => value + 1) };
}

function Freshness({ project, localError, localSuccess, githubError, disconnected }) {
  const { checked, stale, last_success: lastSuccess, error } = project.freshness;
  let message = 'GitHub current';
  if (disconnected) message = 'GitHub freshness unknown while disconnected';
  else if (error) message = lastSuccess ? 'GitHub sync failed · Showing last successful data' : 'GitHub sync failed · No successful sync';
  else if (stale) message = lastSuccess ? 'GitHub data is stale' : 'GitHub sync unavailable';
  return <div className="projects-freshness">
    <div>
      <strong className={stale || disconnected ? 'projects-warning' : 'projects-good'}>{message}</strong>
      <span>GitHub last success <DateLabel value={lastSuccess} /></span>
    </div>
    <div>
      <span>Local last success <DateLabel value={localSuccess} /></span>
      {localError && <strong className="projects-warning">Local collection failed</strong>}
      {githubError && !error && <strong className="projects-warning">Overall GitHub sync incomplete</strong>}
      {project.holds?.map(kind => <strong className="projects-warning" key={kind}>
        {kind === 'merge' ? 'Merge hold active' : 'Dispatch hold active'}
      </strong>)}
    </div>
    {stale && <p>{checked && <>Last attempt <DateLabel value={checked} />. </>}
      The collector retries on its schedule. Check collection health if this persists.</p>}
  </div>;
}

function ScopeLink({ repo, milestone, row, children }) {
  return <a href={projectUrl(repo, milestone, row.number)}>{children ?? `Issue #${row.number}`}</a>;
}

function ScopeSidebar({ project, graph, selection }) {
  const groups = milestoneGroups(project);
  const links = [
    { label: 'All issues', id: null },
    ...groups.map(row => ({
      id: String(row.number), label: `Milestone #${row.number}`,
      description: row.state ? `GitHub ${row.state}` : 'Metadata unavailable',
    })),
    { label: 'Unassigned', id: 'unassigned' },
  ];
  return <aside className="projects-panel projects-sidebar">
    <nav aria-label="Project scopes">
      <h2>Milestones</h2>
      {links.map(({ id, label, description }) => {
        const total = counts(scope(graph, id).rows);
        return <a key={id ?? 'all'} className="projects-scope-link"
          aria-current={selection === id ? 'true' : undefined}
          href={projectUrl(project.repository, id)}>
          <span><strong>{label}</strong>{description && <small>{description}</small>}</span>
          <span className="projects-scope-count">{total.verified}/{total.total}<small>verified</small></span>
        </a>;
      })}
      {!groups.length && <p className="projects-muted">{project.freshness.last_success
        ? 'No GitHub milestones recorded.' : 'Milestone metadata unavailable.'}</p>}
    </nav>
  </aside>;
}

function Summary({ totals, hasGitHub }) {
  const github = [`${totals.open} open`, `${totals.closed} closed`];
  if (totals.unknown) github.push(`${totals.unknown} unavailable`);
  return <>
    <dl className="projects-metrics">
      <div><dt>Scope</dt><dd>{totals.total}</dd></div>
      <div><dt>Verified</dt><dd className="projects-good">{totals.verified}</dd></div>
      <div><dt>Remaining</dt><dd>{totals.remaining}</dd></div>
      <div><dt>Blocked</dt><dd className={totals.blocked ? 'projects-warning' : ''}>{totals.blocked}</dd></div>
    </dl>
    <div className="projects-meter-row">
      <progress max={Math.max(totals.total, 1)} value={totals.verified} aria-label="Post-merge verified issues" />
      {hasGitHub ? <span>GitHub <strong>{github.join(' · ')}</strong></span> : <span>GitHub state totals unavailable</span>}
    </div>
  </>;
}

function ProgressHistory({ rows, repo, milestone }) {
  const points = progress(rows);
  return <section className="projects-panel projects-section">
    <h2>Verification history</h2>
    <p className="projects-muted">Cumulative post-merge checks using current scope membership.</p>
    {points.length === 0 ? <p className="projects-empty">No verified checkpoints recorded.</p>
      : <ol className="projects-progress-history">
        {points.slice(-6).map(point => <li key={point.number}>
          <ScopeLink repo={repo} milestone={milestone} row={point} />
          <DateLabel value={point.at} />
          <progress max={rows.length} value={point.total} aria-label={`${point.total} of ${rows.length} verified`} />
          <strong>{point.total} / {rows.length}</strong>
        </li>)}
      </ol>}
    {points.length > 6 && <p className="projects-muted">Showing the latest 6 of {points.length} checkpoints.</p>}
  </section>;
}

const filters = { all: 'Hierarchy', verified: 'Verified', remaining: 'Remaining', blocked: 'Blocked' };

function IssueList({ selected, project, graph, milestone, filter, setFilter, feature }) {
  const entries = filter === 'all' ? selected.entries : filterRows(selected.rows.filter(row => row !== feature), filter);
  return <section className="projects-panel projects-section">
    <h2>{feature ? 'Sub-issues' : 'Features and issues'}</h2>
    <div className="projects-filters" aria-label="Filter issues" role="group">
      {Object.entries(filters).map(([value, label]) => <button key={value} type="button"
        aria-pressed={filter === value} onClick={() => setFilter(value)}>{label}</button>)}
    </div>
    {entries.length === 0 && <p className="projects-empty">{filter === 'all' && feature
      ? 'No sub-issues in this scope.' : 'No issues match this scope and filter.'}</p>}
    <ul className="projects-issue-list">
      {entries.map(row => {
        const total = counts(selected.descendants(row.number));
        const isFeature = total.total > 1 || row.sub_issue_total > 0;
        return <li key={row.number}>
          <div>
            <ScopeLink repo={project.repository} milestone={milestone} row={row}>
              {isFeature ? 'Feature' : 'Issue'} #{row.number}
            </ScopeLink>
            <small>{row.state ? `GitHub ${row.state}` : 'GitHub state unavailable'}</small>
            {graph.notes.has(row.number) && <small className="projects-warning">{graph.notes.get(row.number)}</small>}
          </div>
          <div className="projects-row-status">
            {isBlocked(row) && <span className="projects-chip projects-warning">Blocked</span>}
            {isFeature
              ? <span className="projects-chip">{total.verified}/{total.total} verified</span>
              : <span className={`projects-chip ${row.verified_at ? 'projects-good' : ''}`}>{row.verified_at ? 'Verified' : 'Remaining'}</span>}
          </div>
        </li>;
      })}
    </ul>
  </section>;
}

function IssueDetail({ row, repo, graph, milestone, scopedChildren }) {
  const detail = useLocalApi('/api/projects/issue?' + new URLSearchParams({ project: repo, issue: row.number }), 20000);
  const link = issueUrl(repo, row.number);
  const openParent = row.parent && issueUrl(row.parent.project, row.parent.number);
  const children = [...graph.parents.values()].filter(number => number === row.number).length;
  return <section className="projects-panel projects-section">
    <div className="projects-section-heading">
      <h2>Issue #{row.number} details</h2>
      {link && <a href={link}>Open in GitHub ↗</a>}
    </div>
    <dl className="projects-detail-data">
      <div><dt>GitHub state</dt><dd>{row.state ?? 'Unavailable'}</dd></div>
      <div><dt>Orchestration</dt><dd>{row.orchestration_state?.replaceAll('_', ' ') ?? 'Unavailable'}</dd></div>
      <div><dt>Verified at</dt><dd><DateLabel value={row.verified_at} /></dd></div>
      <div><dt>GitHub blockers</dt><dd>{row.blocked_by ?? 'Unavailable'}</dd></div>
      <div><dt>Local issue hold</dt><dd>{row.held ? 'Active' : 'None observed'}</dd></div>
      <div><dt>GitHub sub-issues</dt><dd>{row.sub_issue_total ?? 'Unavailable'}</dd></div>
    </dl>
    {graph.notes.has(row.number) && <p className="projects-warning">{graph.notes.get(row.number)}</p>}
    {row.sub_issue_total > children && <p className="projects-muted">Some GitHub sub-issues are outside the available repository hierarchy.</p>}
    {milestone && children > scopedChildren && <p className="projects-muted">
      <ScopeLink repo={repo} row={row}>View sub-issues outside this scope</ScopeLink>
    </p>}
    {openParent && <p><a href={openParent}>GitHub parent · {row.parent.project} #{row.parent.number} ↗</a></p>}
    <h3>Local issue history</h3>
    {detail.error && <p role="status" className="projects-warning">Issue history disconnected. <button onClick={detail.retry}>Retry history</button></p>}
    {!detail.data && !detail.error && <p role="status">Loading issue history…</p>}
    {detail.data && (detail.data.events.length ? <ol className="projects-events">
      {detail.data.events.map((event, index) => <li key={index}>
        <div><strong>{event.verified ? 'Post-merge verified' : event.kind?.replaceAll('_', ' ') ?? 'Observation'}</strong>
          <DateLabel value={event.at} /></div>
        <small>{[event.state && `State ${event.state.replaceAll('_', ' ')}`, event.attempt != null && `Attempt ${event.attempt}`,
          event.revision != null && `Revision ${event.revision}`, event.pr && `PR #${event.pr}`].filter(Boolean).join(' · ')}</small>
      </li>)}
    </ol> : <p className="projects-empty">No local history recorded for this issue.</p>)}
    {detail.data?.truncated && <p className="projects-muted">Showing the latest 100 recorded events.</p>}
  </section>;
}

function ProjectBoard({ project, route, data, disconnected }) {
  const [filter, setFilter] = useState('all');
  const graph = useMemo(() => hierarchy(project), [project]);
  const hasGitHub = Boolean(project.freshness.last_success || project.issues.some(item => item.state));
  const number = route.issue == null ? null : Number(route.issue);
  const row = graph.issues.get(number);
  const selected = scope(graph, route.milestone, number);
  const scopeHeading = useRef(null);
  const priorRoute = useRef(route);
  useEffect(() => {
    if (priorRoute.current.milestone !== route.milestone || priorRoute.current.issue !== route.issue) {
      scopeHeading.current?.focus();
    }
    priorRoute.current = route;
  }, [route]);
  const missing = (route.issue != null && (!row || selected.rows.length === 0)) ||
    (route.milestone && route.milestone !== 'unassigned' &&
      !milestoneGroups(project).some(item => String(item.number) === route.milestone));
  const milestone = milestoneGroups(project).find(item => String(item.number) === route.milestone);
  const milestoneUrl = milestone?.state && issueUrl(project.repository, milestone.number)?.replace(/\/issues\/(\d+)$/, '/milestone/$1');
  const breadcrumbs = [];
  let prior = graph.parents.get(number);
  while (prior != null) {
    breadcrumbs.unshift(graph.issues.get(prior));
    prior = graph.parents.get(prior);
  }
  const title = row
    ? `${selected.entries.length || row.sub_issue_total > 0 ? 'Feature' : 'Issue'} #${row.number}`
    : route.milestone === 'unassigned' ? 'Unassigned issues'
      : route.milestone ? `Milestone #${route.milestone}` : 'All issues';
  return <>
    <Freshness project={project} localError={data.local_error} localSuccess={data.local_success}
      githubError={data.github_error} disconnected={disconnected} />
    <div className="projects-layout">
      <ScopeSidebar project={project} graph={graph} selection={route.milestone} />
      <div className="projects-content">
        {row && <nav aria-label="Issue breadcrumbs" className="projects-breadcrumbs">
          <a href={projectUrl(project.repository, route.milestone)}>Back to scope</a>
          {breadcrumbs.map(parent => <ScopeLink key={parent.number} repo={project.repository}
            milestone={String(parent.milestone) === route.milestone || (!parent.milestone && route.milestone === 'unassigned')
              ? route.milestone : null} row={parent}>#{parent.number}</ScopeLink>)}
        </nav>}
        {missing ? <section className="projects-panel projects-section">
          <h2 ref={scopeHeading} tabIndex={-1}>Scope unavailable</h2>
          <p>The selected milestone or issue is unavailable in this scope. Its GitHub membership may have changed.</p>
          <a href={projectUrl(project.repository)}>Show all issues</a>
        </section> : <>
          <section className="projects-panel projects-section">
            <div className="projects-section-heading">
              <h2 ref={scopeHeading} tabIndex={-1}>{title}</h2>
              {!row && milestoneUrl && <a href={milestoneUrl}>Open milestone in GitHub ↗</a>}
            </div>
            <Summary totals={counts(selected.rows)} hasGitHub={hasGitHub} />
          </section>
          {(selected.entries.length > 0 || row == null || row.sub_issue_total > 0) &&
            <IssueList selected={selected} project={project} graph={graph} milestone={route.milestone}
              filter={filter} setFilter={setFilter} feature={row} />}
          {row && <IssueDetail key={row.number} row={row} repo={project.repository} graph={graph}
            milestone={route.milestone} scopedChildren={selected.entries.length} />}
          <ProgressHistory rows={selected.rows} repo={project.repository} milestone={route.milestone} />
        </>}
      </div>
    </div>
  </>;
}

export default function Projects({ hash }) {
  const { data, error, retry } = useLocalApi('/api/projects', 20000);
  const route = useMemo(() => projectRoute(hash), [hash]);
  const active = route.project == null ? data?.projects[0]
    : data?.projects.find(project => project.repository.toLowerCase() === route.project.toLowerCase());
  const heading = useRef(null);
  useEffect(() => {
    if (!route.milestone && !route.issue) heading.current?.focus();
  }, [route]);
  return <main className="projects">
    <div className="projects-header">
      <div><h1 tabIndex={-1} ref={heading}>Projects</h1>
        <p>GitHub scope and post-merge verification</p></div>
      {data?.projects.length > 0 && <label className="projects-picker">
        Repository
        <select value={active?.repository ?? ''} onChange={event => { window.location.hash = projectUrl(event.target.value); }}>
          {!active && <option value="">Select a repository</option>}
          {data.projects.map(project => <option key={project.repository}>{project.repository}</option>)}
        </select>
      </label>}
    </div>
    {error && <div className="projects-disconnected" role="status">
      <span>{data ? 'Dashboard disconnected · Showing last loaded data' : 'Dashboard disconnected'}</span>
      <button onClick={retry}>Retry connection</button>
    </div>}
    {!data && !error && <p role="status">Loading projects…</p>}
    {data && !active && <p className="projects-panel projects-section">{data.projects.length
      ? 'The selected repository is unavailable.' : 'No project evidence is available.'}</p>}
    {active && <ProjectBoard key={active.repository} project={active} route={route} data={data} disconnected={error} />}
  </main>;
}
