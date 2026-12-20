import React, {useEffect, useMemo, useState} from 'react';
import './history.css';
import {blockedDuration, ciFailures, cycleDurations, elapsedSeconds, latestCapacity, localDateValue, localRange, median, numericUsageTotal, retryCount, reviewOutcomes, stageDurations, verifiedIssues} from './history-model.js';

const STAGES = [
  ['queue', 'Queue'], ['implementation', 'Implementation'], ['test', 'Test'], ['blocker', 'Blocker'],
  ['independent_review', 'Independent review'], ['ci', 'CI'],
  ['post_merge_verification', 'Post merge verification'],
];

function dateLabel(value, dateOnly = false) {
  if (!value) return 'Unavailable';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.valueOf())) return 'Unavailable';
  return new Intl.DateTimeFormat(undefined, dateOnly
    ? {year: 'numeric', month: 'short', day: 'numeric'}
    : {year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'}).format(parsed);
}

function durationLabel(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return 'Unavailable';
  if (seconds < 60) return `${Math.round(seconds)} sec`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  const hours = seconds / 3600;
  if (hours < 48) return `${hours.toFixed(hours < 10 ? 1 : 0)} hr`;
  return `${(hours / 24).toFixed(1)} days`;
}

function shortId(value) {
  if (!value) return 'Unavailable';
  return value.length > 18 ? `${value.slice(0, 8)}…${value.slice(-5)}` : value;
}

function sourceState(sources) {
  if (!sources?.length) return {label: 'Source freshness unavailable', tone: 'muted'};
  const recent = sources.filter(source => source.checked).sort((a, b) => Date.parse(b.checked) - Date.parse(a.checked))[0];
  if (!recent) return {label: 'No successful source check recorded', tone: 'warn'};
  const age = Date.now() - Date.parse(recent.checked);
  if (sources.some(source => source.error)) return {label: 'Partial coverage · a source reported an error', tone: 'warn'};
  if (!Number.isFinite(age) || age > 5 * 60 * 1000) return {label: `Source observations stale · checked ${dateLabel(recent.checked)}`, tone: 'warn'};
  return {label: `Source observations current · checked ${dateLabel(recent.checked)}`, tone: 'good'};
}

function TimelineItem({event, onIssue, onRun}) {
  const issueReady = Boolean(event.project) && event.issue !== null && event.issue !== undefined;
  const runId = event.run_id || (event.session ? `session:${event.session}` : null);
  const title = String(event.kind || 'observation').replaceAll('_', ' ');
  return <li className="history-timeline-item">
    <span className="timeline-marker" aria-hidden="true" />
    <article className="timeline-entry">
      <div className="timeline-entry-heading">
        <div>
          <h3>{title}</h3>
          <p className="timeline-meta">{dateLabel(event.at)} · {event.state || 'outcome unavailable'}</p>
        </div>
        {event.origin && <span className="origin-tag">{event.origin}</span>}
      </div>
      <div className="timeline-context">
        <span>{event.project || 'Project unavailable'}</span>
        <span>{event.role || (event.session && !event.run_id ? 'Unassigned session' : 'Role unavailable')}</span>
        <span>{event.model || 'Model unavailable'}</span>
        {event.attempt !== null && event.attempt !== undefined && <span>Attempt {event.attempt}</span>}
      </div>
      <div className="timeline-links">
        {issueReady
          ? <button className="text-link" type="button" onClick={() => onIssue(event.project, event.issue)}>Issue #{event.issue}</button>
          : <span className="link-unavailable">Issue unavailable</span>}
        {runId
          ? <button className="text-link" type="button" onClick={() => onRun(runId)}>Run {shortId(runId)}</button>
          : <span className="link-unavailable">Run unavailable</span>}
      </div>
    </article>
  </li>;
}

function CoverageNote({data}) {
  const incomplete = Object.entries(data?.coverage || {}).filter(([key, value]) => key !== 'capacity_history_retained' && value && value.complete === false);
  if (!incomplete.length) return <p className="coverage-note">Aggregation uses structured observations in the selected range. Unknown durations are excluded; each verified project and issue is counted once.</p>;
  return <p className="coverage-note warning-note">Incomplete coverage: {incomplete.map(([key, value]) => `${key} ${value.returned} of ${value.total}`).join(' · ')}. Metrics describe returned observations only.</p>;
}

function CapacityCard({title, sample}) {
  if (!sample) return <article className="capacity-card capacity-empty"><p className="eyebrow">{title}</p><strong>No sample</strong><span>Historical capacity sample unavailable in this range.</span></article>;
  const used = typeof sample.used === 'number' ? sample.used : (typeof sample.remaining === 'number' ? 100 - sample.remaining : null);
  return <article className="capacity-card">
    <p className="eyebrow">{title} utilisation</p>
    <strong>{used === null ? 'Unavailable' : `${used.toFixed(used % 1 ? 1 : 0)}%`}</strong>
    <span>{sample.used === null && typeof sample.remaining === 'number' ? 'Derived from remaining capacity' : 'Latest recorded capacity sample'}</span>
    <div className="capacity-track" role="img" aria-label={used === null ? `${title} utilisation unavailable` : `${title} utilisation ${used}%`}>
      <span style={{width: `${Math.max(0, Math.min(100, used ?? 0))}%`}} />
    </div>
    <dl><div><dt>Resets</dt><dd>{dateLabel(sample.resets_at)}</dd></div>
      {typeof sample.remaining === 'number' && <div><dt>Remaining</dt><dd>{sample.remaining}%</dd></div>}
    </dl>
  </article>;
}

function CapacityChart({samples}) {
  const short = samples.filter(item => ['primary', 'short_term'].includes(item.window) && typeof item.used === 'number').slice().sort((a, b) => Date.parse(a.sampled_at) - Date.parse(b.sampled_at)).slice(-30);
  const weekly = samples.filter(item => ['secondary', 'weekly'].includes(item.window) && typeof item.used === 'number').slice().sort((a, b) => Date.parse(a.sampled_at) - Date.parse(b.sampled_at)).slice(-30);
  if (!short.length && !weekly.length) return <div className="chart-empty">No recorded utilisation samples in this range.</div>;
  const points = rows => rows.map((sample, index) => {
    const x = rows.length === 1 ? 320 : 32 + index * (576 / (rows.length - 1));
    const y = 138 - Math.max(0, Math.min(100, sample.used)) * 1.2;
    return `${x},${y}`;
  }).join(' ');
  return <div className="capacity-chart-wrap">
    <svg className="capacity-chart" viewBox="0 0 640 160" role="img" aria-label="Historical short term and weekly utilisation samples">
      {[0, 25, 50, 75, 100].map(mark => <g key={mark}><line x1="28" x2="620" y1={138 - mark * 1.2} y2={138 - mark * 1.2} className="chart-grid"/><text x="0" y={142 - mark * 1.2} className="chart-label">{mark}%</text></g>)}
      {short.length > 1 && <polyline points={points(short)} className="chart-short" />}
      {weekly.length > 1 && <polyline points={points(weekly)} className="chart-weekly" />}
      {short.map((sample, i) => { const [x, y] = points(short).split(' ')[i].split(','); return <circle key={`s-${sample.event}-${sample.window}`} cx={x} cy={y} r="3.5" className="chart-short-dot"><title>{`Short term ${sample.used}% · ${dateLabel(sample.sampled_at)}`}</title></circle>; })}
      {weekly.map((sample, i) => { const [x, y] = points(weekly).split(' ')[i].split(','); return <circle key={`w-${sample.event}-${sample.window}`} cx={x} cy={y} r="3.5" className="chart-weekly-dot"><title>{`Weekly ${sample.used}% · ${dateLabel(sample.sampled_at)}`}</title></circle>; })}
    </svg>
    <div className="chart-legend"><span><i className="legend-short" /> Short term</span><span><i className="legend-weekly" /> Weekly</span><span>Service-wide samples · no agent allocation</span></div>
  </div>;
}

function DetailPanel({selected, detail, loading, error, onClose}) {
  if (!selected) return null;
  return <aside className="history-detail" aria-label="Selected history details" aria-live="polite">
    <div className="detail-heading"><div><p className="eyebrow">Local history detail</p><h2>{selected.kind === 'issue' ? `${selected.project} · issue #${selected.issue}` : `Run · ${selected.id}`}</h2></div><button className="quiet-button" onClick={onClose}>Close</button></div>
    {loading ? <p>Loading recorded detail…</p> : error ? <p className="warning-note">Detail unavailable: {error}</p> : detail && <>
      {selected.kind === 'issue' && <div className="detail-summary">
        <div><span>Recorded state</span><strong>{detail.state?.state || 'Unavailable'}</strong></div>
        <div><span>GitHub state</span><strong>{detail.github?.state || 'Unavailable'}</strong></div>
        <div><span>Last GitHub observation</span><strong>{dateLabel(detail.github?.updated_at)}</strong></div>
      </div>}
      {selected.kind === 'run' && <div className="detail-summary">
        <div><span>Direct launcher</span><strong>{detail.run?.launcher_type || 'Unknown'}</strong></div>
        <div><span>Launcher ID</span><strong>{detail.run?.launcher_id || 'Unavailable'}</strong></div>
        <div><span>Attempt / retry origin</span><strong>{detail.run?.attempt ?? 'Unavailable'}{detail.run?.retry_of ? ` · retry of ${shortId(detail.run.retry_of)}` : ''}</strong></div>
        <div><span>Parent run</span><strong>{detail.run?.parent_run_id ? shortId(detail.run.parent_run_id) : 'Unavailable'}</strong></div>
      </div>}
      <h3>Recorded events <span className="count-tag">{detail.events?.length || 0}</span></h3>
      {detail.events?.length ? <ol className="detail-events">{detail.events.map(event => <li key={event.id}><time>{dateLabel(event.at)}</time><span>{String(event.kind).replaceAll('_', ' ')}</span><span>{event.state || 'Outcome unavailable'}</span></li>)}</ol> : <p>No linked structured events were recorded.</p>}
      {detail.coverage?.complete === false && <p className="warning-note">Detail is limited to the first 1,000 linked events.</p>}
    </>}
  </aside>;
}

export default function HistoryView() {
  const [preset, setPreset] = useState('7');
  const [customFrom, setCustomFrom] = useState(localDateValue());
  const [customTo, setCustomTo] = useState(localDateValue());
  const [filters, setFilters] = useState({project: '', role: '', model: ''});
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [apiError, setApiError] = useState('');
  const [selected, setSelected] = useState(null);
  const [detail, setDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const range = useMemo(() => localRange(preset, new Date(), customFrom, customTo), [preset, customFrom, customTo]);
  const query = useMemo(() => {
    if (!range.valid) return '';
    const params = new URLSearchParams({start: range.start, end: range.end});
    for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value);
    return params.toString();
  }, [range, filters]);

  useEffect(() => {
    if (!query) { setLoading(false); return undefined; }
    let active = true;
    const load = async () => {
      try {
        const response = await fetch(`/api/history/delivery?${query}`, {cache: 'no-store'});
        if (!response.ok) throw new Error(`History request returned ${response.status}`);
        const result = await response.json();
        if (active) { setData(result); setApiError(''); setLoading(false); }
      } catch {
        if (active) { setApiError('History API unavailable. Check the local dashboard connection and retry.'); setLoading(false); }
      }
    };
    setLoading(true);
    load();
    const interval = setInterval(load, 20000);
    return () => { active = false; clearInterval(interval); };
  }, [query]);

  const source = sourceState(data?.sources);
  const events = data?.events || [];
  const runs = data?.runs || [];
  const samples = data?.capacity?.samples || [];
  const configuration = data?.configuration?.samples || [];
  const usage = data?.usage || [];
  const holds = data?.holds || [];
  const verified = verifiedIssues(events);
  const cycles = cycleDurations(events);
  const stages = stageDurations(events);
  const shortTerm = latestCapacity(samples, ['primary', 'short_term']);
  const weekly = latestCapacity(samples, ['secondary', 'weekly']);
  const workerLimit = configuration.find(event => event.worker_limit !== null && event.worker_limit !== undefined)?.worker_limit;
  const reserve = configuration.find(event => event.reserve !== null && event.reserve !== undefined)?.reserve ?? shortTerm?.reserve ?? weekly?.reserve;
  const holdTimes = holds.map(hold => elapsedSeconds(hold)).filter(value => value !== null);
  const totalHold = blockedDuration(holds);
  const knownUsage = usage.filter(item => typeof item.tokens === 'number' && Number.isFinite(item.tokens) && item.tokens >= 0);
  const issuesInRange = data?.coverage?.events?.total ?? events.length;
  const stageEntries = STAGES.map(([key, label]) => [key, label, stages.get(key) || []]).filter(([, , values]) => values.length);

  async function openDetail(next) {
    setSelected(next); setDetail(null); setDetailError(''); setDetailLoading(true);
    const params = new URLSearchParams(next.kind === 'issue'
      ? {project: next.project, issue: String(next.issue)}
      : {run_id: next.id});
    try {
      const response = await fetch(`/api/history/detail?${params}`, {cache: 'no-store'});
      if (!response.ok) throw new Error(`Request returned ${response.status}`);
      setDetail(await response.json());
    } catch {
      setDetailError('Local detail request failed.');
    } finally { setDetailLoading(false); }
  }

  return <section className="history-view" aria-labelledby="history-title">
    <div className="history-intro">
      <div><p className="eyebrow">Delivery history · read only</p><h1 id="history-title">History &amp; capacity</h1><p className="history-subtitle">Verified work, timing, subscription samples and holds from structured local records.</p></div>
      <p className={`source-badge ${apiError ? 'source-error' : `source-${source.tone}`}`} role="status">{apiError || source.label}</p>
    </div>

    <section className="history-filters" aria-label="History filters">
      <label>Time range<select value={preset} onChange={event => setPreset(event.target.value)}>
        <option value="today">Today</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option><option value="90">Last 90 days</option><option value="custom">Custom dates</option>
      </select></label>
      {preset === 'custom' && <>
        <label>From<input type="date" value={customFrom} onChange={event => setCustomFrom(event.target.value)} /></label>
        <label>Through<input type="date" value={customTo} onChange={event => setCustomTo(event.target.value)} /></label>
      </>}
      <label>Project<select value={filters.project} onChange={event => setFilters(current => ({...current, project: event.target.value}))}>
        <option value="">All projects</option>{(data?.facets?.projects || []).map(value => <option key={value} value={value}>{value}</option>)}
      </select></label>
      <label>Agent role<select value={filters.role} onChange={event => setFilters(current => ({...current, role: event.target.value}))}>
        <option value="">All roles</option>{(data?.facets?.roles || []).map(value => <option key={value} value={value}>{value}</option>)}
      </select></label>
      <label>Model<select value={filters.model} onChange={event => setFilters(current => ({...current, model: event.target.value}))}>
        <option value="">All models</option>{(data?.facets?.models || []).map(value => <option key={value} value={value}>{value}</option>)}
      </select></label>
    </section>
    {!range.valid && <p className="warning-note" role="alert">{range.error}</p>}
    <p className="range-caption">Dates use your local time zone ({Intl.DateTimeFormat().resolvedOptions().timeZone || 'local'}). {range.valid && `${dateLabel(range.start, true)} through ${dateLabel(new Date(Date.parse(range.end) - 1).toISOString(), true)}.`}</p>

    {apiError ? <div className="history-state-panel error-panel"><span className="state-icon" aria-hidden="true">!</span><div><h2>History could not be loaded</h2><p>{apiError}</p><button className="quiet-button" onClick={() => { setApiError(''); setLoading(true); setData(null); }}>Retry on next refresh</button></div></div>
      : loading && !data ? <div className="history-state-panel"><span className="state-spinner" aria-hidden="true"/><p>Loading structured history…</p></div>
        : !events.length && !samples.length && !holds.length && !usage.length ? <div className="history-state-panel"><span className="state-icon" aria-hidden="true">—</span><div><h2>No recorded history for these filters</h2><p>Try a wider date range or clear a project, role or model filter. Missing observations remain unavailable rather than being estimated.</p></div></div>
          : <>
            <CoverageNote data={data} />
            <div className="history-metrics" aria-label="Delivery summary">
              <article className="metric-card metric-primary"><span>Verified issues</span><strong>{verified.length}</strong><small>Unique project and issue pairs</small></article>
              <article className="metric-card"><span>Median cycle</span><strong>{durationLabel(median(cycles))}</strong><small>{cycles.length} measured · unknown excluded</small></article>
              <article className="metric-card"><span>Retries</span><strong>{retryCount(events, runs)}</strong><small>Explicit retry links in range</small></article>
              <article className="metric-card"><span>Review outcomes</span><strong>{reviewOutcomes(events).reduce((sum, [, count]) => sum + count, 0)}</strong><small>{reviewOutcomes(events).length ? reviewOutcomes(events).map(([state, count]) => `${state.replaceAll('_', ' ')} ${count}`).join(' · ') : 'No review outcomes recorded'}</small></article>
              <article className="metric-card"><span>CI failures</span><strong>{ciFailures(events)}</strong><small>Explicit failed, error or cancelled</small></article>
            </div>

            <div className="history-columns">
              <section className="history-section stage-section" aria-labelledby="stage-title">
                <div className="section-heading"><div><p className="eyebrow">Measured intervals only</p><h2 id="stage-title">Cycle &amp; stage times</h2></div><span className="subtle-count">{cycles.length} cycles</span></div>
                {stageEntries.length ? <div className="stage-grid">{stageEntries.map(([key, label, values]) => <article className="stage-card" key={key}><span>{label}</span><strong>{durationLabel(median(values))}</strong><small>{values.length} timed interval{values.length === 1 ? '' : 's'}</small></article>)}</div> : <p className="empty-inline">No paired stage start and end observations in this range.</p>}
                <div className="hold-summary"><div><span>Blocked time</span><strong>{durationLabel(totalHold)}</strong></div><div><span>Timed intervals</span><strong>{holdTimes.length}</strong></div><p>Calculated from observed hold starts and ends. Overlapping intervals are merged once; missing boundaries are excluded.</p></div>
              </section>

              <section className="history-section capacity-section" aria-labelledby="capacity-title">
                <div className="section-heading"><div><p className="eyebrow">Historical samples</p><h2 id="capacity-title">Subscription capacity</h2></div><span className="subtle-count">{data?.coverage?.capacity?.total ?? 0} samples</span></div>
                <div className="capacity-cards"><CapacityCard title="Short term" sample={shortTerm} /><CapacityCard title="Weekly" sample={weekly} /></div>
                <CapacityChart samples={samples} />
                <div className="capacity-meta"><span>Worker limit <strong>{workerLimit ?? 'Unavailable'}</strong></span><span>Developer reserve <strong>{typeof reserve === 'number' ? `${reserve}%` : 'Unavailable'}</strong></span></div>
                <p className="data-limit-note">Capacity is shared service evidence. It is not allocated to projects or agents. Resets are localised from recorded timestamps.</p>
              </section>
            </div>

            <section className="history-section usage-section" aria-labelledby="usage-title">
              <div className="section-heading"><div><p className="eyebrow">Task usage attribution</p><h2 id="usage-title">Agent usage estimates</h2></div><span className="usage-total">{knownUsage.length ? `${numericUsageTotal(usage).toLocaleString()} known tokens` : 'Usage unavailable'}</span></div>
              <p className="data-limit-note">Per-session task counter deltas where recorded. Project and model attribution comes from the direct event, a unique run context or the exact turn context; missing attribution stays unavailable. Estimated task usage is not direct subscription usage.</p>
              {usage.length ? <>
                <div className="table-scroll usage-table-desktop"><table className="usage-table"><thead><tr><th scope="col">Observed</th><th scope="col">Session</th><th scope="col">Project</th><th scope="col">Role</th><th scope="col">Model</th><th scope="col">Task usage</th><th scope="col">Evidence</th></tr></thead><tbody>{usage.map((item, index) => <tr key={`${item.event}-${item.session}-${index}`}><td>{dateLabel(item.at)}</td><td>{item.session ? shortId(item.session) : 'Unavailable'}{item.channel && <small>{item.channel}</small>}</td><td>{item.project || 'Unassigned'}<small>{item.project_attribution || 'unavailable'}</small></td><td>{item.role || 'Unavailable'}<small>{item.role_attribution || 'unavailable'}</small></td><td>{item.model || 'Unavailable'}<small>{item.model_attribution || 'unavailable'}</small></td><td>{typeof item.tokens === 'number' ? `${item.tokens.toLocaleString()} tokens` : 'Unavailable'}</td><td><span className={`evidence-tag evidence-${item.measurement || 'unavailable'}`}>{item.measurement || 'unavailable'}</span></td></tr>)}</tbody></table></div>
                <div className="usage-cards">{usage.map((item, index) => <article className="usage-card" key={`mobile-${item.event}-${item.session}-${index}`}>
                  <div className="usage-card-top"><strong>{item.session ? shortId(item.session) : 'Session unavailable'}</strong><span className={`evidence-tag evidence-${item.measurement || 'unavailable'}`}>{item.measurement || 'unavailable'}</span></div>
                  <p className="usage-card-time">{dateLabel(item.at)}{item.channel ? ` · ${item.channel}` : ''}</p>
                  <dl><div><dt>Task usage</dt><dd>{typeof item.tokens === 'number' ? `${item.tokens.toLocaleString()} tokens` : 'Unavailable'}</dd></div>
                    <div><dt>Project</dt><dd>{item.project || 'Unassigned'} <small>{item.project_attribution || 'unavailable'}</small></dd></div>
                    <div><dt>Role</dt><dd>{item.role || 'Unavailable'} <small>{item.role_attribution || 'unavailable'}</small></dd></div>
                    <div><dt>Model</dt><dd>{item.model || 'Unavailable'} <small>{item.model_attribution || 'unavailable'}</small></dd></div></dl>
                </article>)}</div>
              </> : <p className="empty-inline">No task usage counters are available in this range.</p>}
            </section>

            <section className="history-section holds-section" aria-labelledby="holds-title">
              <div className="section-heading"><div><p className="eyebrow">Observed lifecycle</p><h2 id="holds-title">Dispatch &amp; merge holds</h2></div><span className="subtle-count">{holds.length} intervals</span></div>
              <p className="data-limit-note">Hold records are global or project scoped. Role and model attribution is unavailable, so those filters do not narrow hold history.</p>
              {holds.length ? <>
                <div className="table-scroll holds-table-desktop"><table className="holds-table"><thead><tr><th scope="col">Hold</th><th scope="col">Started</th><th scope="col">Cause</th><th scope="col">Ended</th><th scope="col">Actor</th><th scope="col">Elapsed</th></tr></thead><tbody>{holds.map((hold, index) => <tr key={`${hold.event}-${hold.kind}-${index}`}><td><span className="hold-kind">{hold.kind || 'Hold'}</span>{hold.project && <small>{hold.project}{hold.issue ? ` · #${hold.issue}` : ''}</small>}</td><td>{dateLabel(hold.started_at)}</td><td>{hold.cause || 'Cause unavailable'}</td><td>{hold.ended_at ? dateLabel(hold.ended_at) : <span className="open-tag">Open</span>}</td><td>{hold.actor || 'Unknown'}</td><td>{durationLabel(elapsedSeconds(hold))}</td></tr>)}</tbody></table></div>
                <div className="hold-cards">{holds.map((hold, index) => <article className="hold-card" key={`mobile-${hold.event}-${hold.kind}-${index}`}>
                  <div className="hold-card-top"><span className="hold-kind">{hold.kind || 'Hold'}</span><strong>{durationLabel(elapsedSeconds(hold))}</strong></div>
                  {hold.project && <p className="hold-card-project">{hold.project}{hold.issue ? ` · #${hold.issue}` : ''}</p>}
                  <dl><div><dt>Started</dt><dd>{dateLabel(hold.started_at)}</dd></div><div><dt>Ended</dt><dd>{hold.ended_at ? dateLabel(hold.ended_at) : <span className="open-tag">Open</span>}</dd></div><div><dt>Cause</dt><dd>{hold.cause || 'Cause unavailable'}</dd></div><div><dt>Actor</dt><dd>{hold.actor || 'Unknown'}</dd></div></dl>
                </article>)}</div>
              </> : <p className="empty-inline">No hold intervals were recorded in this range. An absent interval is not evidence that dispatch was available.</p>}
            </section>

            <section className="history-section timeline-section" aria-labelledby="timeline-title">
              <div className="section-heading"><div><p className="eyebrow">{issuesInRange.toLocaleString()} matching observations</p><h2 id="timeline-title">Activity timeline</h2></div><span className="subtle-count">Newest first</span></div>
              {events.length ? <ol className="history-timeline">{events.map(event => <TimelineItem key={event.id} event={event} onIssue={(project, issue) => openDetail({kind: 'issue', project, issue})} onRun={id => openDetail({kind: 'run', id})} />)}</ol> : <p className="empty-inline">No activity events match the current scope. Capacity and hold records remain visible above where available.</p>}
            </section>
            <DetailPanel selected={selected} detail={detail} loading={detailLoading} error={detailError} onClose={() => { setSelected(null); setDetail(null); }} />
          </>}
  </section>;
}
