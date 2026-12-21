import React, {useEffect, useRef, useState} from 'react';

const stages = ['Worker', 'Review', 'CI', 'Merge', 'Main checks', 'Verification', 'Publication', 'Hold', 'Production hold', 'Release', 'Merge decision', 'Product acceptance', 'Owner decision', 'Owner acceptance'];
const time = value => value ? new Date(value).toISOString().replace('T', ' ').replace(/\.\d+Z$/, ' UTC') : 'Unavailable';
const utcInput = value => new Date(value).toISOString().slice(0, 16);
const badge = value => value === 'Verified merge' ? 'verified' : ['Held','Rolled back','Changes requested'].includes(value) ? 'held' : 'unknown';

function Checks({data}) {
 const start = Date.parse(data.start_utc), end = Date.parse(data.cutoff_utc);
 const span = Math.max(1, end-start+1);
 const buckets = Array.from({length:7}, (_,index) => ({at:start+Math.floor(index*span/7), end:start+Math.floor((index+1)*span/7)-1, count:0}));
 const unique = new Map();
 for (const row of data.rows) {
  for (const event of row.events) {
   if (!event.run || !['CI','Main checks'].includes(event.stage)) continue;
   const previous = unique.get(event.run);
   if (!previous || Date.parse(event.observed_at)>Date.parse(previous.observed_at)) unique.set(event.run,event);
  }
 }
 for (const event of unique.values()) {
  const at = Date.parse(event.observed_at);
  if (event.outcome === 'Passed' && start <= at && at <= end) buckets[Math.min(6,Math.floor((at-start)*7/span))].count++;
 }
 const total = buckets.reduce((sum,bucket)=>sum+bucket.count,0);
 const peak = Math.max(1,...buckets.map(bucket=>bucket.count));
 const format = new Intl.DateTimeFormat('en-GB',span>86400000?{timeZone:'UTC',month:'short',day:'numeric'}:{timeZone:'UTC',hour:'2-digit',minute:'2-digit'});
 return <div className="history-checks">
  <h3>Successful workflow checks · interval end (UTC)</h3>
  {total ? <div className="history-check-bars" role="img" aria-label={`${total} recorded successful workflow runs in the selected range`}>
   {buckets.map((bucket,index) => <div key={index} title={`${time(bucket.at)} – ${time(Math.max(bucket.at,bucket.end))}`}><strong>{bucket.count}</strong><span><i style={{height:`${Math.round(bucket.count/peak*100)}%`}}/></span><small>{format.format(Math.max(bucket.at,bucket.end))}</small></div>)}
  </div> : <p className="context">No successful workflow run recorded in this range.</p>}
 </div>;
}

function Evidence({row, onClose, heading, start}) {
 return <section className="agents-panel history-evidence" aria-label="Selected delivery evidence">
  <h2 ref={heading} tabIndex={-1}>Delivery evidence</h2>
  <div className="history-evidence-heading"><h3>Issue #{row.issue} · Revision {row.revision}</h3><button type="button" className="agent-link" onClick={onClose}>Close</button></div>
  <p className="context">{row.pr ? `PR #${row.pr}` : 'PR unavailable'}</p>
  <dl className="history-stage-facts">
   <div><dt>Candidate commit</dt><dd className="history-sha">{row.sha}</dd></div>
   {stages.map(stage => <div key={stage}><dt>{stage}</dt><dd>{row.stages[stage] || 'Unknown'}</dd></div>)}

  </dl>
  <h3>Supporting records</h3>
  <p className="context">Earlier evidence for this exact candidate is included when available. Times are UTC.</p>
  <ol className="history-records">{row.events.slice().reverse().map((event, index) => <li key={event.key + '-' + index}>
   <strong>{event.stage} · {event.outcome}</strong>
   <small>{event.source}{event.run ? ` · Run ${event.run}` : ''}{event.attempt ? ` · Attempt ${event.attempt}` : ''}{event.repair_pass != null ? ` · Review/repair pass ${event.repair_pass}` : ''} · Record {event.key}</small>
   {event.worker && <small>Session {event.worker} · {event.native_turn ? `Native turn ${event.native_turn.status} · ${time(event.native_turn.at)}` : 'Native turn evidence unavailable'}</small>}
   <small>Effective {time(event.effective_at)}</small><small>Observed {time(event.observed_at)}{event.observed_at < start ? ' · Earlier evidence' : ''}</small>
   {event.merge_sha && <small className="history-sha">Merged commit {event.merge_sha}</small>}
   {event.restored_sha && <small className="history-sha">Restored baseline {event.restored_sha}{event.restored_commit_verified ? '' : ' · Baseline recorded, direct deployed commit unavailable'}</small>}
   {event.image_digest && <small className="history-sha">Verified image {event.image_digest}</small>}
  </li>)}</ol>
 </section>;
}

export default function DirectHistory({live, query, onReturn}) {
 const [days, setDays] = useState('7');
 const [from, setFrom] = useState(() => utcInput(Date.now() - 7 * 86400000));
 const [through, setThrough] = useState(() => utcInput(Date.now()));
 const [custom, setCustom] = useState(null);
 const [refresh, setRefresh] = useState(0);
 const [result, setResult] = useState(null);
 const [selected, setSelected] = useState(null);
 const heading = useRef(null);
 const opener = useRef(null);
 const refreshButton = useRef(null);
 const mountedRows = useRef(new Map());
 const focusPending = useRef(false);
 const params = new URLSearchParams(live ? '' : query);
 if (!live) params.set('historical', 'true');
 if (days === 'custom' && custom) {
  params.set('start', custom.from + ':00Z');
  if (live) params.set('end', custom.through + ':00Z');
 } else params.set('days', days === 'custom' ? '7' : days);
 const request = params.toString();
 const active = result?.request === request && result?.refresh === refresh ? result : null;
 const data = active?.data;
 const error = active?.error;
 const row = data?.rows.find(item => item.key === selected);
 useEffect(() => {
  const controller = new AbortController();
  fetch('/api/direct/history?' + request, {cache:'no-store', signal:controller.signal})
   .then(response => {if (!response.ok) throw Error(); return response.json();})
   .then(data => {if (!controller.signal.aborted) setResult({request, refresh, data});})
   .catch(() => {if (!controller.signal.aborted) setResult({request, refresh, error:true});});
  return () => controller.abort();
 }, [request, refresh]);
 useEffect(() => {
  setSelected(null);
 }, [request]);
 useEffect(() => {
  if (row) heading.current?.focus();
  else if (active && selected) {
   setSelected(null);
   refreshButton.current?.focus();
  }
 }, [row?.key, active, selected]);
 useEffect(() => {
  if (!selected && focusPending.current) {
   focusPending.current = false;
   const openerKey = opener.current;
   const target = mountedRows.current.get(openerKey) || refreshButton.current;
   target?.focus();
  }
 }, [selected]);
 function select(item, location) {
  opener.current = location + item.key;
  setSelected(item.key);
 }
 function close() {
  focusPending.current = true;
  setSelected(null);
 }
 function rowRef(key, element) {
  if (element) mountedRows.current.set(key, element);
  else mountedRows.current.delete(key);
 }
 const rows = data?.rows || [];
 const verified = rows.filter(item => item.status === 'Verified merge').length;
 const held = rows.filter(item => item.status === 'Held' || item.release === 'Held' || item.stages['Production hold'] === 'Held').length;
 const rolledBack = rows.filter(item => item.status === 'Rolled back').length;
 return <div className="direct-history">
  <div className="history-toolbar"><button type="button" className="agent-link" onClick={onReturn}>← Return to Overview</button>
  <form className="history-range" onSubmit={event => {event.preventDefault();setCustom({from,through});}}>
   <label>Time range <select value={days} onChange={event => {setDays(event.target.value);setCustom(null);}}>
    <option value="1">Last 24 hours</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option><option value="90">Last 90 days</option><option value="custom">Custom UTC range</option>
   </select></label>
   {days === 'custom' && <><label>From (UTC)<input required type="datetime-local" value={from} onChange={event => setFrom(event.target.value)}/></label>
    {live && <label>Through (UTC)<input required type="datetime-local" value={through} onChange={event => setThrough(event.target.value)}/></label>}
    <button type="submit" className="agent-link">Apply range</button></>}
   <button ref={refreshButton} type="button" className="agent-link" onClick={() => setRefresh(current => current+1)}>{live ? 'Refresh' : 'Reload checkpoint'}</button>
  </form></div>
  {!active && <p role="status" className="context">Loading delivery evidence…</p>}
  {error && <p role="alert" className="alert">History source or time range unavailable. Check the range and retry.</p>}
  {data && <>
   <p className="context" role="status">{time(data.start_utc)} through {time(data.cutoff_utc)} · {data.coverage_incomplete ? 'Partial source coverage' : 'Recorded evidence only'}</p>
   {!data.source_available ? <p role="alert" className="alert">History sources unavailable. Outcomes are unknown.</p> : <>
    <div className="history-direct-layout">
     <div className="history-direct-left">
      <section className="agents-panel history-outcomes"><h2>Recorded outcomes</h2>
       <div className="history-outcome-counts">
        <div><small>Verified merges</small><strong>{data.coverage_incomplete ? (verified ? `≥${verified}` : '—') : verified}</strong></div>
        <div><small>Held candidates / releases</small><strong>{data.coverage_incomplete ? (held ? `≥${held}` : '—') : held}</strong></div>
        <div><small>Rolled back</small><strong>{data.coverage_incomplete ? (rolledBack ? `≥${rolledBack}` : '—') : rolledBack}</strong></div>
       </div><p className="context">Recorded candidates and release holds may overlap.</p><Checks data={data}/>
      </section>
      <section className="agents-panel"><h2>Delivery history</h2>
       {rows.length ? rows.map(item => <button type="button" className="agent-row history-row" key={item.key} ref={element => rowRef('list:' + item.key, element)} aria-pressed={selected === item.key} onClick={() => select(item,'list:')}>
        <span className="agent-icon" aria-hidden="true">{item.status === 'Verified merge' ? '✓' : '◎'}</span>
        <span className="agent-row-label"><strong>Issue #{item.issue} · Revision {item.revision}</strong>
         <small>{item.pr ? `PR #${item.pr}` : 'PR unavailable'} · {item.sha.slice(0, 12)}</small>
         <small>{time(item.last_observed)} · Release {item.release.toLowerCase()}{item.stages['Production hold'] === 'Held' && item.release !== 'Held' ? ' · Production held' : ''}</small></span>
        <span className="history-outcome" data-tone={badge(item.status)}>{item.status}</span>
       </button>) : <p className="empty">No delivery evidence recorded in this range. Outcomes outside it are unknown.</p>}
      </section>
     </div>
     {row ? <Evidence row={row} onClose={close} heading={heading} start={data.start_utc}/> :
      <section className="agents-panel history-recent"><h2>Recent activity</h2>
       {rows.length ? rows.slice(0, 8).map(item => <button type="button" className="agent-row" key={item.key} ref={element => rowRef('recent:' + item.key, element)} onClick={() => select(item,'recent:')}>
        <span className="agent-icon" aria-hidden="true">›</span><span className="agent-row-label"><strong>{item.status} · Issue #{item.issue}</strong><small>{time(item.last_observed)}</small></span>
       </button>) : <p className="empty">No recorded activity.</p>}
      </section>}
    </div>
    <p className="context">Worker reports, independent review, CI, merge and release use distinct source records. Missing evidence remains unknown.</p>
   </>}
  </>}
 </div>;
}
