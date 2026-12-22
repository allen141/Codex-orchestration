import React,{useEffect,useRef,useState} from 'react';
import {observeLive} from './live-refresh.js';
import {replayView} from './historical-selection.js';
import {historicalWorkerSummary} from './format.js';
import DirectHistory from "./DirectHistory.jsx";
import AgentsView from './AgentsView.jsx';
import ProjectsCapacity from './ProjectsCapacity.jsx';

const checkpoints=[
  ['Dec 20 · 20:24:30','Repair checkpoint'],
  ['Dec 20 · 23:49:30','Recovery checkpoint'],
  ['Dec 20 · 23:58:30','Review checkpoint'],
  ['Dec 21 · 00:03:00','Rollback checkpoint'],
];
const duration=n=>{if(!Number.isFinite(n)||n<0)return 'Unavailable';if(n<60)return `${n}s`;return `${Math.floor(n/60)}m ${n%60}s`};
const stamp=v=>{if(!v)return 'Unavailable';const d=new Date(v);return new Intl.DateTimeFormat('en-GB',{timeZone:'UTC',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}).format(d)+' UTC'};
const cutoffLabel=v=>{if(!v)return 'Loading';const d=new Date(v);return new Intl.DateTimeFormat('en-GB',{timeZone:'UTC',day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}).format(d)+' UTC'};
const checkBuckets=checks=>{if(!checks?.window_start_utc||!checks?.window_end_utc)return[];const start=Date.parse(checks.window_start_utc),end=Date.parse(checks.window_end_utc),width=(end-start)/6,bins=Array.from({length:6},(_,i)=>({start:start+i*width,count:0}));for(const event of checks.events||[]){const index=Math.max(0,Math.min(5,Math.floor((Date.parse(event.at)-start)/width)));bins[index].count++}return bins};
const holdLabel=holds=>holds==null?'Unavailable':holds.length?holds.map(h=>`#${h.issue} ${h.kind}`).join(', '):'None observed at cutoff';
const holdTimeLabel=holds=>holds==null?'Unavailable':holds.length?holds.map(h=>`#${h.issue} since ${stamp(h.since)}`).join(' · '):'No active hold recorded';
const releaseLabel=release=>!release?'Unavailable':release.status==='held'?`Held · ${stamp(release.observed_at)}`:release.status==='authorized'?`Authorized · ${stamp(release.observed_at)}`:'No release hold recorded at cutoff';
const approvalLabel=approval=>!approval?'Unavailable':approval.status==='approved'?`Approved · ${stamp(approval.at)}`:'No approval recorded by cutoff';
const deliveryLabel=delivery=>!delivery?'Unavailable':delivery.status==='undelivered'?`Undelivered · ${stamp(delivery.observed_at)}`:delivery.status==='delivered'?`Delivered · ${stamp(delivery.observed_at)}`:'No delivery record by cutoff';

function initialReplay(){
 const params=new URLSearchParams(location.search);
 if(params.has('at'))return {at:params.get('at')};
 const step=Number(params.get('step'));
 return {step:Number.isInteger(step)&&step>=0&&step<checkpoints.length?step:0};
}
function updateParam(name,value){
 const url=new URL(location.href);
 if(value==null)url.searchParams.delete(name);
 else url.searchParams.set(name,value);
 history.replaceState(null,'',url);
}

export default function HistoricalPreview({live=false,agents=false,historyView=false,projectView=false,capacityView=false,navigateAgents,returnOverview}){
 const projectCapacity=projectView||capacityView;
 const [selection,setSelection]=useState(initialReplay);
 const [liveResult,setLiveResult]=useState(null);
 const [liveAgents,setLiveAgents]=useState(null);
 const [replayAgents,setReplayAgents]=useState(null);
 const [selectedSession,setSelectedSession]=useState(()=>new URLSearchParams(location.search).get('session'));
 const refresh=useRef(null);
 const [result,setResult]=useState(null);
 const [customInput,setCustomInput]=useState('');
 const replay=replayView(selection,agents?replayAgents:result);
 const {query,value,customLabel}=replay;
 const currentLive=agents?liveAgents:liveResult;
 const data=live?currentLive?.data:replay.data;
 const error=live?currentLive?.error:replay.error;
 useEffect(()=>{
  if(!live||historyView||projectCapacity)return;
  const setCurrent=agents?setLiveAgents:setLiveResult;
  setCurrent(previous=>previous?.data?{data:previous.data,error:'Refreshing · last observation is stale.'}:null);
  refresh.current=observeLive({document,window,fetch:window.fetch.bind(window),
   endpoint:agents?'/api/direct/agents':'/api/live/overview',
   onData:data=>setCurrent({data,error:''}),
   onError:()=>setCurrent(previous=>({data:previous?.data,error:previous?.data?'Live sources unavailable. Last successful observation is stale.':'Live sources unavailable. No observation yet.'}))});
  return()=>{refresh.current.close();refresh.current=null};
 },[live,agents,historyView,projectCapacity]);
 useEffect(()=>{
  if(live)return;
  updateParam('step','step' in selection?selection.step:null);
  updateParam('at','at' in selection?selection.at:null);
 },[live,selection]);
 useEffect(()=>{
  if(live||historyView||projectCapacity)return;
  let stopped=false;
  const setCurrent=agents?setReplayAgents:setResult;
  fetch(agents?`/api/direct/agents?historical=true&${query}`:`/api/historical/overview?${query}`)
   .then(r=>{if(!r.ok)throw Error();return r.json()})
   .then(data=>{if(!stopped)setCurrent({selection,data})})
   .catch(()=>{if(!stopped)setCurrent({selection,error:'Historical source or cutoff unavailable. No session content is displayed.'})});
  return()=>{stopped=true};
 },[live,selection,query,agents,historyView,projectCapacity]);
 const applyCustom=e=>{
  e.preventDefault();
  if(customInput.trim())setSelection({at:customInput.trim()});
 };
 const chooseSession=key=>{setSelectedSession(key);updateParam('session',key)};
 const openAgent=key=>{chooseSession(key);navigateAgents?.()};
 const holds=data?.context?.holds;
 const weekly=data?.context?.capacity?.weekly;
 const latestActivity=data?.activity?.length?data.activity[data.activity.length-1]:null;
 return <main className={live?'overview-view historical-view live-view':'overview-view historical-view'}>
  <header>
   <div><p className="eyebrow">{live?(projectCapacity?'PRIVATE LIVE DASHBOARD · READ ONLY':historyView?'PRIVATE LIVE HISTORY · READ ONLY':agents?'PRIVATE LIVE AGENTS · READ ONLY':'PRIVATE LIVE OVERVIEW · READ ONLY'):'PRIVATE HISTORICAL PREVIEW · READ ONLY'}</p><h1>{projectView?'Projects':capacityView?'Capacity':historyView?'History':agents?'Agents':'Overview'}</h1><p className="sub">{live?(projectView?'Approved readiness, holds and delivery':capacityView?'Observed shared subscription capacity':historyView?'Recorded delivery and release evidence':'Current Codex sessions · refresh every 10s while visible'):'Fixed UTC replay · selected Codex sessions only'}</p></div>
   <div className="historical-tools">
    {live?(historyView||projectCapacity?null:<><span className="pill" data-state={error||data?.open_count===null||data?.coverage_incomplete?'stale':undefined} role="status">{error?(data?`Stale · ${cutoffLabel(data.cutoff_utc)}`:'Source unavailable'):data?`${(data.open_count===null||data.coverage_incomplete)?'Partial coverage ·':'Observed'} ${cutoffLabel(data.cutoff_utc)}`:'Loading source'}</span><button type="button" className="live-refresh" onClick={()=>refresh.current?.refresh()}>Refresh</button></>):<>
    <span className="pill">No live refresh</span>
    <label className="checkpoint-select"><span className="sr-only">Historical checkpoint</span>
     <select value={value} onChange={e=>setSelection({step:Number(e.target.value)})}>
      {checkpoints.map(([time,label],i)=><option key={time} value={i}>{time} UTC · {label.replace(' checkpoint','')}</option>)}
      {customLabel&&<option value="custom">{(historyView||projectCapacity)?"Custom UTC cutoff":customLabel}</option>}
     </select>
    </label>
    <details className="historical-custom-cutoff">
     <summary>Open another UTC cutoff</summary>
     <form onSubmit={applyCustom}>
      <label><span>ISO UTC time · 20:00 to 00:03 only</span><input aria-label="Historical UTC cutoff" type="text" required value={customInput} onChange={e=>setCustomInput(e.target.value)} placeholder="YYYY-MM-DDTHH:MM:SSZ" /></label>
      <button type="submit">Open time</button>
     </form>
    </details></>}
   </div>
  </header>
  {projectCapacity?<ProjectsCapacity key={projectView?"projects":"capacity"} page={projectView?"projects":"capacity"} live={live} query={query}/>:historyView?<DirectHistory live={live} query={query} onReturn={returnOverview}/>:agents?<AgentsView data={data} error={error} selected={selectedSession} onSelect={chooseSession} onReturn={returnOverview} live={live}/>:<>
  {!data&&!error&&<p role="status" className="context">{live?'Loading live Overview…':'Loading historical checkpoint…'}</p>}
  <section className="historical-summary"><article><small>Active sessions</small><strong>{data?.open_count??'—'}</strong><span className="metric-note">{live&&error?(data?'Last observation · stale':'Source unavailable'):data?historicalWorkerSummary(data):error?'Source unavailable':'Loading source'}</span></article><article><small>Unclaimed · snapshot</small><strong>{data?.context?.queue?.unclaimed??(live?'—':'Unavailable')}</strong>{live&&<span className="metric-note">{data?.context?.queue?duration(data.context.queue.age_seconds)+' old':'Unavailable'}</span>}</article><article><small>Recorded checks · 2h</small><strong>{data?.context?.checks?.dashboard_tests_success??(live?'—':'Unavailable')}</strong>{live&&!data?.context?.checks&&<span className="metric-note">Unavailable</span>}</article><article><small>Held issues</small><strong>{holds==null?(live?'—':'Unavailable'):holds.length}</strong>{live&&holds==null&&<span className="metric-note">Unavailable</span>}</article></section>
  {data&&(!error||live)&&<section className="mobile-brief" aria-label={live?'Live at a glance':'Checkpoint at a glance'}><h2>{live?'Live at a glance':'Checkpoint at a glance'} · {cutoffLabel(data.cutoff_utc)}</h2><div className="mobile-brief-grid"><div className="brief-sessions"><strong>Scoped sessions</strong>{data.sessions.length?data.sessions.map(s=><div className="brief-session" key={s.key}><span>{s.label}{s.issue?` · #${s.issue}`:''}</span><small>{live&&error?`Stale · ${s.status}`:s.status}</small></div>):<span>{live?(data.open_count===null?'Session rows unavailable':'No active sessions'):'No selected sessions'}</span>}</div><dl className="brief-facts"><div><dt>Latest operation</dt><dd>{latestActivity?`${latestActivity.operation} · ${stamp(latestActivity.at)}`:'None recorded'}</dd></div><div><dt>Queue snapshot</dt><dd>{data.context?.queue?.observed_at?`${stamp(data.context.queue.observed_at)} · ${duration(data.context.queue.age_seconds)} old`:'Unavailable'}</dd></div><div><dt>Active holds</dt><dd>{holdLabel(holds)}</dd></div><div><dt>Forward release</dt><dd>{releaseLabel(data.context?.release?.forward_release)}</dd></div><div><dt>Rollback approval</dt><dd>{approvalLabel(data.context?.release?.rollback_approval)}</dd></div><div><dt>History delivery</dt><dd>{deliveryLabel(data.context?.release?.history_delivery)}</dd></div><div><dt>Weekly usage</dt><dd>{weekly?.weekly_used_percent!=null?`${weekly.weekly_used_percent}% · ${stamp(weekly.observed_at)} · ${duration(weekly.age_seconds)} old`:'Unavailable'}</dd></div><div><dt>Five-hour usage</dt><dd>{data.context?.capacity?.five_hour?.used_percent!=null?`${data.context.capacity.five_hour.used_percent}% used`:'Unavailable · not reported'}</dd></div></dl></div></section>}
  {error&&<p role="alert" className="alert">{error}</p>}
  {live&&data?.open_count===null&&!error&&<p role="status" className="alert">{data.state_coverage_incomplete?'Thread state coverage is incomplete.':'Turn evidence is incomplete.'} Active and worker counts are unavailable.</p>}
  {(!live&&!error||live&&data)&&<section><div className="sectionhead"><h2>Agents in flight</h2>{navigateAgents&&<button className="agent-link" onClick={()=>navigateAgents()}>View agents</button>}<span className="context">{data?.source}</span></div>{data?.sessions.length?<div className="cards">{data.sessions.map(s=><article className="agent" key={s.key}><div className="cardtop"><h3>{s.label} · {s.key}</h3><span className="pill" data-state={live&&(error||s.status==='Unconfirmed')?'stale':undefined}>{live&&error?`Stale · ${s.status}`:s.status}</span></div><p className="context">{s.issue?`Issue #${s.issue} · `:''}{navigateAgents?'Select a session for model and effort evidence':live?'Model and effort unavailable':'Model and effort unavailable at cutoff'}</p><dl><div><dt>Last safe update</dt><dd>{stamp(s.last_event_utc)}</dd></div><div><dt>{live?'Elapsed at observation':'Elapsed at cutoff'}</dt><dd>{duration(s.elapsed_seconds)}</dd></div><div><dt>{live?'Turns observed':'Turns before cutoff'}</dt><dd>{s.turn_count}</dd></div><div><dt>Assignment / issue</dt><dd>{s.issue?`#${s.issue}`:'Unavailable'}</dd></div></dl><details {...(live||navigateAgents?{open:selectedSession===s.key}: {})}><summary onClick={live||navigateAgents?e=>{e.preventDefault();chooseSession(selectedSession===s.key?null:s.key)}:undefined}>Inspect safe source details</summary><p>{s.delegated==null?(live?'Role evidence unavailable at observation.':'Role evidence unavailable at cutoff.'):'Role and issue links come from timestamped orchestration records.'} {live&&s.coverage?` ${s.coverage} Evidence evaluated at `:' Session state and elapsed time come from turns before '}{cutoffLabel(data?.cutoff_utc)}. Message content and machine paths are withheld.</p></details>{navigateAgents&&<button type="button" className="agent-link" onClick={()=>openAgent(s.key)}>Open agent details</button>}</article>)}</div>:<p className="empty">{live?(data.open_count===null?'No visible session rows available.':'No active sessions observed.'):'No selected session evidence before this cutoff.'}</p>}</section>}
  <section className="historical-gaps"><h2>Recorded engineering checks</h2>{data?.context?.checks?<><p className="context">Successful dashboard-tests runs · {stamp(data.context.checks.window_start_utc)}–{stamp(data.context.checks.window_end_utc)}. These are CI checks, not accepted features or releases.</p>{data.context.checks.events.length?<><div className="check-chart" role="img" aria-label={`${data.context.checks.dashboard_tests_success} successful dashboard test runs in the previous two hours`}>{checkBuckets(data.context.checks).map((bucket,i)=>{const max=Math.max(1,...checkBuckets(data.context.checks).map(x=>x.count));return <div className="check-bucket" key={i}><strong>{bucket.count}</strong><span className="check-track"><i style={{height:`${Math.max(4,Math.round(bucket.count/max*54))}px`}}/></span><small>{stamp(new Date(bucket.start).toISOString())}</small></div>})}</div><ol className="historical-activity check-events">{data.context.checks.events.map((e,i)=><li key={e.at+e.issue+i}><strong>dashboard-tests</strong><span>Issue #{e.issue}</span><span>{stamp(e.at)}</span><em>{e.result}</em></li>)}</ol></>:<p className="empty">No successful dashboard-tests run was recorded in this two-hour window.</p>}<p className="metric-note">{data.context.checks.coverage}</p></>:<p className="empty">Check history unavailable.</p>}</section>
  <section className="historical-gaps"><h2>Recent recorded operations</h2>{data?.activity?.length?<ol className="historical-activity">{data.activity.map((e,i)=><li key={e.session+e.at+i}><strong>{e.operation}</strong><span>{e.session}</span><span>{stamp(e.at)}</span><em>{e.result}</em></li>)}</ol>:<p className="empty">{live?'No safe operation event observed.':'No safe operation event in the selected range.'}</p>}</section>
  <section className="historical-gaps"><h2>Queue, holds, release and capacity</h2><div><span>Queue snapshot</span><strong>{data?.context?.queue?.observed_at?`${stamp(data.context.queue.observed_at)} · ${duration(data.context.queue.age_seconds)} before cutoff`:'Unavailable at cutoff'}</strong><span>Active holds</span><strong>{holdLabel(holds)}</strong><span>Hold evidence</span><strong>{holdTimeLabel(holds)}</strong><span>Rollback approval</span><strong>{approvalLabel(data?.context?.release?.rollback_approval)}</strong><span>Forward release</span><strong>{releaseLabel(data?.context?.release?.forward_release)}</strong><span>History delivery</span><strong>{deliveryLabel(data?.context?.release?.history_delivery)}</strong><span>Weekly usage</span><strong>{weekly?.weekly_used_percent!=null?`${weekly.weekly_used_percent}% used`:'Unavailable'}</strong><span>Weekly sample</span><strong>{weekly?.observed_at?`${stamp(weekly.observed_at)} · ${duration(weekly.age_seconds)} before cutoff`:'Unavailable at cutoff'}</strong><span>Five-hour usage</span><strong>{data?.context?.capacity?.five_hour?.used_percent!=null?`${data.context.capacity.five_hour.used_percent}% used`:'Unavailable · not reported'}</strong><span>Usage reset</span><strong>{weekly?.weekly_resets_at?stamp(weekly.weekly_resets_at):'Unavailable'}</strong></div><p className="metric-note">{live?'Usage is from timestamped native account samples. Weekly values show the latest available observation.':'Usage is from timestamped native account samples; five-hour utilization was not reported. Weekly values show the latest sample no later than the selected cutoff.'}</p></section>
  <p className="footnote">Session identities are pseudonymous. Message text, prompts, tool output and internal reasoning are excluded.</p>
 </>}
 </main>
}
