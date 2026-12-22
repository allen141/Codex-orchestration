import React, {useEffect, useRef, useState} from 'react';
import {observeLive} from './live-refresh.js';

const stamp = value => value ? new Date(value).toLocaleString('en-GB', {timeZone: 'UTC', hour12: false}) + ' UTC' : 'Unknown';
const pct = value => value == null ? 'Unknown' : `${value}%`;
const age = seconds => seconds == null ? 'Unknown' : seconds < 60 ? `${seconds}s` : seconds < 3600 ? `${Math.floor(seconds / 60)}m` : `${Math.floor(seconds / 3600)}h ${Math.floor(seconds % 3600 / 60)}m`;
const held = row => ['Held', 'Blocked', 'Waiting for dependencies'].includes(row.status) || row.dependencies_pending?.length > 0;
const completed = row => ['Verified increment', 'Verification recorded', 'Verified release of #36'].includes(row.status);
const assigned = row => ['Assigned', 'Candidate recorded'].includes(row.status) || row.active_assignments?.length > 0;
const issueNames = {
  4: 'Agent overview', 5: 'History and capacity', 6: 'Project drill-downs', 20: 'Dashboard data repair',
  30: 'Replay time boundaries', 31: 'Replay selection', 32: 'Unavailable assignments', 33: 'Private access',
  34: 'Live Overview', 35: 'Agents', 36: 'History', 37: 'Projects and Capacity',
  38: 'Integrated dashboard release', 45: 'Recovery rehearsal'
};

function IssueRow({row}) {
  return <li className="project-issue">
    <div><strong>Issue #{row.issue}</strong><small>{issueNames[row.issue]}</small>{row.revision != null && <small>Revision {row.revision}{row.pr ? ` · PR #${row.pr}` : ''}</small>}
      {row.dependencies_pending?.length > 0 && <small>Pending {row.dependencies_pending.map(i => `#${i}`).join(', ')}</small>}
      <small>Observed {stamp(row.observed_at)}</small>
      {row.release_boundary && <small>Authorized baseline #{row.release_boundary.baseline_issue} · {stamp(row.release_boundary.authorized_at)}</small>}
      {row.active_assignments?.map((assignment, i) => <small key={i}>Active {assignment.role === 'implementation' ? 'implementation' : 'independent review'} · started {stamp(assignment.started_at)}</small>)}
      {row.assignment_coverage === 'Unknown' && <small>Historical assignment coverage unknown</small>}
      {row.assignment_coverage === 'Observed' && !row.active_assignments?.length && <small>No active assignment recorded</small>}</div>
    <span className="pill" data-state={held(row) ? 'stale' : row.status === 'Unknown' ? 'unknown' : undefined}>{row.status}</span>
  </li>;
}

function ProjectPanel({data, live}) {
  const [filter, setFilter] = useState('all');
  const matches = row => filter === 'all' || (filter === 'blocked' && held(row)) ||
    (filter === 'delivery' && completed(row)) || (filter === 'ready' && row.status === 'Readiness recorded') ||
    (filter === 'assigned' && assigned(row)) ||
    (filter === 'unknown' && row.status === 'Unknown');
  const rows = data.issues.filter(row => matches(row) && (filter !== 'all' || !completed(row)));
  const delivery = data.issues.filter(completed).sort((a, b) => Date.parse(b.observed_at) - Date.parse(a.observed_at));
  return <>
    {data.available ? <div className="project-filters">
      <label>Issue status <select value={filter} onChange={e => setFilter(e.target.value)}>
        <option value="all">All issues</option><option value="ready">Readiness recorded</option>
        <option value="assigned">Assigned / candidate</option><option value="blocked">Blocked / waiting</option>
        <option value="delivery">Verified delivery</option><option value="unknown">Unknown</option>
      </select></label>
    </div> : <p className="empty" role="status">Approved project data unavailable.</p>}
    <div className="project-capacity-layout">
      {data.available && <div className="project-column">
        <section className="agents-panel"><h2>{data.project}</h2>
          <p className="project-caption">{live ? 'Approved dashboard release · revision 1' : 'Approved replay issue scope'}</p>
          {rows.length ? <ul className="project-list">{rows.map(row => <IssueRow key={row.issue} row={row}/>)}</ul>
            : <p className="empty">No issues match this filter.</p>}
        </section>
        {filter === 'all' && <section className="agents-panel project-delivery"><h2>Current delivery</h2>
          {delivery.length ? <ul className="project-list">{delivery.map(row => <IssueRow key={row.issue} row={row}/>)}</ul>
            : <p className="empty">No dated verification record available.</p>}
          <p className="project-caption">Engineering verification and verified release deliveries apply to their recorded scope.</p>
        </section>}
      </div>}
      <div className="project-column">
        <section className="agents-panel project-attention"><h2>Needs attention</h2>
          <p className="project-caption">Production promotion <strong>{data.promotion_hold ? 'Held' : 'Unknown'}</strong></p>
          {data.holds.length ? <ul className="project-list">{data.holds.map(row => <li key={row.issue} className="project-issue">
            <div><strong>Issue #{row.issue}</strong><small>{issueNames[row.issue]}</small><small>{row.kind} · {stamp(row.observed_at)}</small></div>
            <span className="pill" data-state="stale">{row.status}</span>
          </li>)}</ul> : <p className="empty">{data.holds_available ? 'No dated hold in this scope.' : 'Hold source unavailable.'}</p>}
        </section>
        <section className="agents-panel project-queue"><h2>Ready queue</h2>
          {live ? data.available ? <><p className="project-caption">Readiness and dependencies from approved issue records.</p>
            <ul className="project-list">{data.issues.filter(row => row.status === 'Readiness recorded' || row.dependencies_pending?.length > 0).map(row => <IssueRow key={row.issue} row={row}/>)}</ul>
            <p className="project-caption">Unclaimed queue · Unknown</p><p className="project-caption">Policy observed {stamp(data.policy_observed_at)}</p></> : <p className="project-caption">Current readiness and dependencies unknown.</p>
            : <p className="project-caption">{data.queue ? `${data.queue.unclaimed} unclaimed · snapshot ${stamp(data.queue.observed_at)}` : 'Queue snapshot unavailable.'}</p>}
        </section>
      </div>
    </div>
  </>;
}

function CapacityPanel({data, stale, live}) {
  return <div className="project-capacity-layout">
    <section className="agents-panel"><h2>Subscription usage</h2>
      <p className="project-caption">Shared account windows · {data.source ? 'Native account rate-limit observation' : 'Source unavailable'}</p>
      {data.windows.map(window => <article key={window.window_minutes} className="capacity-window">
        <div className="capacity-heading"><h3>{window.window_minutes === 10080 ? 'Weekly window' : '5-hour window'}</h3>
          <span className="pill" data-state={stale || window.freshness !== 'Observed' ? 'stale' : undefined}>{stale && window.freshness !== 'Unavailable' ? 'Stale response' : window.freshness}</span></div>
        {window.freshness === 'Unavailable' ? <p className="context">Usage, remaining capacity, headroom, reset and observation unknown.</p> : <>
        <strong className="capacity-used">{window.used_percent == null ? 'Unknown' : `${window.used_percent}% used`}</strong>
        {window.used_percent != null && <meter min="0" max="100" value={window.used_percent} aria-label="Observed account usage"/>}
        <dl className="capacity-facts">
          <div><dt>Remaining</dt><dd>{pct(window.remaining_percent)}</dd></div>
          <div><dt>Headroom at observation</dt><dd>{pct(window.headroom_percent)}</dd></div>
          <div><dt>Reserve at observation</dt><dd>{pct(data.reserve_percent)}</dd></div>
          <div><dt>Reserve met at observation</dt><dd>{window.reserve_met == null ? 'Unknown' : window.reserve_met ? 'Yes' : 'No'}</dd></div>
          <div><dt>Reset</dt><dd>{stamp(window.resets_at)}</dd></div>
          <div><dt>Observation</dt><dd>{stamp(data.observed_at)}</dd></div>
          <div><dt>Age at request</dt><dd>{age(data.age_seconds)}</dd></div>
        </dl>
        </>}
      </article>)}
      <p className="project-caption">Account usage cannot identify consumption by a chat, issue or project.</p>
    </section>
    <section className="agents-panel"><h2>Dispatch policy</h2>
      <dl className="capacity-facts policy-facts">
        <div><dt>{live ? 'Current developer reserve' : 'Reserve at observation'}</dt><dd>{pct(data.dispatch_policy?.reserve_percent)}</dd></div>
        <div><dt>Paid fallback</dt><dd>{data.dispatch_policy?.paid_fallback == null ? 'Unknown' : data.dispatch_policy.paid_fallback ? 'On' : 'Off'}</dd></div>
        <div><dt>Policy source</dt><dd>{data.dispatch_policy?.source || 'Unavailable'}</dd></div>
        {data.dispatch_policy?.source === 'Recorded account observation' && <div><dt>Policy sample</dt><dd>{stamp(data.observed_at)}</dd></div>}
      </dl>
      {live && <p className="project-caption">Current dispatch headroom unknown until a fresh native account check.</p>}
      <p className="project-caption">Headroom uses reported remaining capacity less the recorded reserve. Samples older than {data.freshness_seconds / 60} minutes are stale. Dispatch needs a fresh account check.</p>
    </section>
  </div>;
}

export default function ProjectsCapacity({page, live, query}) {
  const [result, setResult] = useState(null);
  const refresh = useRef(null);
  const endpoint = `/api/direct/${page}${live ? '' : `?historical=true&${query}`}`;
  useEffect(() => {
    setResult(null);
    if (live) {
      refresh.current = observeLive({document, window, fetch: window.fetch.bind(window), endpoint,
        onData: data => setResult({endpoint, data}),
        onError: () => setResult(previous => ({endpoint, data: previous?.endpoint === endpoint ? previous.data : null, error: true}))});
      return () => {refresh.current.close(); refresh.current = null;};
    }
    const controller = new AbortController();
    fetch(endpoint, {signal: controller.signal, cache: 'no-store'}).then(response => {
      if (!response.ok) throw Error();
      return response.json();
    }).then(data => setResult({endpoint, data})).catch(() => {
      if (!controller.signal.aborted) setResult({endpoint, error: true});
    });
    return () => controller.abort();
  }, [endpoint, live]);
  const current = result?.endpoint === endpoint ? result : null;
  const data = current?.data;
  return <div className="project-capacity">
    {live && <div className="project-refresh"><button className="live-refresh" onClick={() => refresh.current?.refresh()}>Refresh</button>
      <span role="status">{data ? `Requested ${stamp(data.cutoff_utc)}` : ''}</span></div>}
    {current?.error && <p className="empty" role="alert">{data ? 'Source unavailable. Last successful response is stale.' : 'Source unavailable.'}</p>}
    {!current && <p className="context" role="status">Loading source…</p>}
    {data && (page === 'projects' ? <ProjectPanel data={data} live={live}/> : <CapacityPanel data={data} stale={current.error} live={live}/>)}
  </div>;
}
