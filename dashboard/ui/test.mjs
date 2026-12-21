import {test} from 'node:test';import{strict as assert}from'node:assert';import{readFile}from'node:fs/promises';import{formatDuration}from'./src/format.js';
import {historicalWorkerSummary} from './src/format.js';

test('historical summary presents unknown worker coverage and observed zero distinctly', () => {
  assert.equal(historicalWorkerSummary({open_count:3,delegated_count:null}), 'Worker count unavailable');
  assert.equal(historicalWorkerSummary({open_count:3,delegated_count:1}), '1 worker · 2 other sessions');
  assert.equal(historicalWorkerSummary({open_count:3,delegated_count:0}), '0 worker · 3 other sessions');
  assert.equal(historicalWorkerSummary({open_count:0,delegated_count:0}), '0 worker · 0 other sessions');
});
test('D04 overview exposes agent status, scoped filters and collection refresh',async()=>{const s=await readFile(new URL('./src/main.jsx',import.meta.url),'utf8');assert.match(s,/Refresh/);assert.match(s,/setInterval\(load,20000\)/);assert.match(s,/\/api\/agents/);assert.match(s,/Active agents/);assert.match(s,/Unassigned sessions/);assert.match(s,/potentially_stalled/);assert.match(s,/formatDuration/);assert.match(s,/current_turn_id/);assert.match(s,/api\/overview/);assert.match(s,/deployment/);assert.match(s,/sessions:a.sessions/);assert.match(s,/Unassigned sessions/);assert.match(s,/Queue order/);assert.match(s,/feature/);assert.match(s,/issue/)});

test('duration formatting handles numeric elapsed seconds and unknown values',()=>{assert.equal(formatDuration(60),'1m 0s');assert.equal(formatDuration(0),'0s');assert.equal(formatDuration(undefined),'unknown');assert.equal(formatDuration('60'),'unknown');assert.equal(formatDuration(NaN),'unknown')});

import {observeLive, LIVE_REFRESH_MS} from './src/live-refresh.js';
test('live refresh pauses and cancels requests while hidden or closed, then resumes immediately', async () => {
  const document = Object.assign(new EventTarget(), {hidden:false});
  const window = new EventTarget();
  const intervals = new Map();
  let sequence = 0;
  window.setInterval = (fn, delay) => {
    assert.equal(delay, LIVE_REFRESH_MS);
    intervals.set(++sequence, fn);
    return sequence;
  };
  window.clearInterval = id => intervals.delete(id);
  window.setTimeout = () => ++sequence;
  window.clearTimeout = () => {};
  const requests = [];
  const data = [];
  const observer = observeLive({document, window,
    fetch: (url, options) => new Promise(resolve => requests.push({url, ...options, resolve})),
    onData: value => data.push(value), onError: () => assert.fail('unexpected error')});
  assert.equal(requests.length, 1);
  assert.equal(intervals.size, 1);
  await [...intervals.values()][0]();
  assert.equal(requests.length, 1);
  document.hidden = true;
  document.dispatchEvent(new Event('visibilitychange'));
  assert.equal(requests[0].signal.aborted, true);
  assert.equal(intervals.size, 0);
  document.hidden = false;
  document.dispatchEvent(new Event('visibilitychange'));
  assert.equal(requests.length, 2);
  requests[0].resolve({ok:true,json:async()=>({old:true})});
  requests[1].resolve({ok:true,json:async()=>({new:true})});
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(data,[{new:true}]);
  window.dispatchEvent(new Event('pagehide'));
  assert.equal(intervals.size, 0);
  window.dispatchEvent(new Event('pageshow'));
  assert.equal(requests.length, 3);
  observer.close();
  assert.equal(requests[2].signal.aborted, true);
  assert.equal(intervals.size, 0);
  window.dispatchEvent(new Event('pageshow'));
  assert.equal(requests.length, 3);
});
