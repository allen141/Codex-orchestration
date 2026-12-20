import React,{useEffect,useState} from 'react';
import{createRoot}from'react-dom/client';
import './style.css';
import HistoryView from './HistoryView.jsx';

function Overview(){
  const [filter,setFilter]=useState({project:'',feature:'',issue:''}),[data,setData]=useState([]),[status,setStatus]=useState({}),[err,setErr]=useState('');
  async function load(){
    try{
      const q=new URLSearchParams(Object.fromEntries(Object.entries(filter).filter(([,v])=>v)));
      const [s,d]=await Promise.all([fetch('/api/refresh').then(x=>x.json()),fetch('/api/state?'+q).then(x=>x.json())]);
      setStatus(s);setData(d);setErr('');
    }catch{setErr('Dashboard API unavailable')}
  }
  useEffect(()=>{load();const id=setInterval(load,20000);return()=>clearInterval(id)},[filter]);
  async function refresh(){await fetch('/api/refresh',{method:'POST'});load()}
  return <main className="overview-view"><h1>Codex work</h1><p role="status">{err||`Local: ${status.local_success||'unknown'} · GitHub: ${status.github_success||'unknown'} · ${status.running?'collecting':status.error||'idle'}`}</p><button onClick={refresh}>Collect now</button><fieldset><legend>Scope</legend><label>Project <input value={filter.project} onChange={e=>setFilter({...filter,project:e.target.value})}/></label><label>Feature <input value={filter.feature} onChange={e=>setFilter({...filter,feature:e.target.value})}/></label><label>Issue <input inputMode="numeric" value={filter.issue} onChange={e=>setFilter({...filter,issue:e.target.value})}/></label></fieldset><h2>Issue state</h2>{data.length?<table><thead><tr><th>Project</th><th>Issue</th><th>State</th><th>Evidence</th></tr></thead><tbody>{data.map((x,i)=><tr key={i}><td>{x.project||'unknown'}</td><td>{x.issue??'unknown'}</td><td>{x.state||'unknown'}</td><td>{x.at||'unknown'}</td></tr>)}</tbody></table>:<p>No recorded work for this scope.</p>}</main>;
}

function App(){
  const [view,setView]=useState('overview');
  return <><header className="app-header"><div className="app-brand"><span className="brand-mark" aria-hidden="true">C</span><span>Codex dashboard</span></div><nav aria-label="Dashboard views"><button type="button" aria-pressed={view==='overview'} onClick={()=>setView('overview')}>Overview</button><button type="button" aria-pressed={view==='history'} onClick={()=>setView('history')}>History &amp; capacity</button></nav></header>{view==='overview'?<Overview/>:<HistoryView/>}</>;
}

createRoot(document.getElementById('root')).render(<App/>);
