import React,{useEffect,useRef} from 'react';

const time=value=>value?new Intl.DateTimeFormat('en-GB',{
 timeZone:'UTC',year:'numeric',month:'short',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false
}).format(new Date(value))+' UTC':'Unavailable';

function Status({session,stale}){
 const status=stale?'Unknown':session.status;
 return <span className="agent-status" data-status={status}>{status}</span>;
}

export default function AgentsView({data,error,selected,onSelect,onReturn,live}){
 const current=data?.sessions.find(row=>row.key===selected);
 const heading=useRef(null);
 const focused=useRef(null);
 useEffect(()=>{
  if(current&&focused.current!==current.key){
   focused.current=current.key;
   heading.current?.focus();
  }
  if(!current)focused.current=null;
 },[current?.key]);
 const stale=Boolean(error);
 const groups=[
  ['Agents in flight',row=>row.status==='Working'&&!row.archived],
  ['Needs attention',row=>['Blocked','Unknown'].includes(row.status)&&!row.archived],
  ['Recently finished and idle',row=>!['Working','Blocked','Unknown'].includes(row.status)&&!row.archived],
  ['Recently archived',row=>row.archived===true],
 ];
 return <div className="agents-page">
  <button type="button" className="agent-link" onClick={onReturn}>← Return to Overview</button>
  {error&&<p className="alert" role="alert">{error}</p>}
  {!data&&!error&&<p role="status">Loading agent metadata…</p>}
  {data&&<p className="context">{live?'Observed':'As of'} {time(data.cutoff_utc)} · {data.coverage_incomplete?'Partial evidence':'Direct Codex metadata'}{stale?' · Stale observation':''}</p>}
  <div className="agents-layout">
   <div className="agents-roster">
    {data?.sessions.length?groups.map(([label,match])=>{
     const rows=data.sessions.filter(match);
     if(!rows.length)return null;
     return <section className="agents-panel" key={label}><h2>{stale?`Last observed · ${label}`:label}</h2>
      {rows.map(row=><button className="agent-row" type="button" key={row.key} aria-pressed={selected===row.key} onClick={()=>onSelect(row.key)}>
       <span className="agent-icon" aria-hidden="true">◎</span><span className="agent-row-label"><strong>{row.task||row.role||'Task unavailable'}</strong><small>{row.key} · {row.role||'Role unavailable'}{row.issue?` · #${row.issue}`:' · Assignment link unavailable'}</small><small>{time(row.last_update)}</small></span><Status session={row} stale={stale}/>
      </button>)}
     </section>;
    }):data&&<p className="empty">{data.coverage_incomplete?'Session records unavailable.':'No sessions observed in this scope.'}</p>}
    {data?.archive_limited&&<p className="context">Showing the 50 most recently updated archived sessions.</p>}
   </div>
   <section className={'agents-panel selected-agent'+(selected?' has-selection':'')} aria-label="Selected session details">
    <h2 ref={heading} tabIndex={-1}>Session details</h2>
    {current?<><div className="cardtop"><h3>{current.task||'Task unavailable'}</h3><Status session={current} stale={stale}/></div>
      <p className="context">{current.key}{current.archived?' · Archived':current.archived===false?' · Unarchived':''}</p>
      <dl className="agent-facts">
       <div><dt>Role</dt><dd>{current.role||'Unavailable'}</dd></div>
       <div><dt>Assignment / issue</dt><dd>{current.issue?`#${current.issue}`:'Unavailable'}</dd></div>
       {current.task_at&&<div><dt>Task evidence time</dt><dd>{time(current.task_at)}</dd></div>}
       <div><dt>Model</dt><dd>{current.model||'Unavailable'}</dd></div>
       <div><dt>Reasoning effort</dt><dd>{current.effort||'Unavailable'}</dd></div>
       <div><dt>Model evidence time</dt><dd>{time(current.model_at)}</dd></div>
       <div><dt>Effort evidence time</dt><dd>{time(current.effort_at)}</dd></div>
       <div><dt>Turn start</dt><dd>{time(current.started_at)}</dd></div>
       <div><dt>Latest safe activity</dt><dd>{current.activity||'Unavailable'}</dd></div>
       <div><dt>Last update</dt><dd>{time(current.last_update)}</dd></div>
       <div><dt>Status evidence</dt><dd>{stale?'Current status unavailable. Last observation: ':''}{current.status_evidence}</dd></div>
       <div><dt>Status evidence time</dt><dd>{time(current.status_at)}</dd></div>
      </dl>
      <p className="context">Task and role use timestamped assignment links. Activity and turn times use native metadata. Message content is excluded.</p>
      <button type="button" className="agent-link" onClick={()=>onSelect(null)}>Clear selection</button>
    </>:<p className="empty">{selected?'Selected session unavailable in this observation. Selection is retained.':'Select a session to inspect its evidence.'}</p>}
   </section>
  </div>
 </div>
}
