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
