import {test} from 'node:test';
import {strict as assert} from 'node:assert';
import {replayView} from './src/historical-selection.js';

test('custom replay replaces the preset selection and returns to the same preset', () => {
  const preset = {step:3};
  const presetResult = {selection:preset,data:{checkpoint:3,cutoff_utc:'2026-12-21T00:03:00Z'}};
  assert.equal(replayView(preset,presetResult).value,'3');

  const custom = {at:'2026-12-20T21:37:15+00:00'};
  const pending = replayView(custom,presetResult);
  assert.equal(pending.query,'at=2026-12-20T21%3A37%3A15%2B00%3A00');
  assert.equal(pending.value,'custom');
  assert.equal(pending.customLabel,'Custom · Loading…');
  assert.equal(pending.data,null);

  const customResult = {selection:custom,data:{checkpoint:null,cutoff_utc:'2026-12-20T21:37:15Z'}};
  const loaded = replayView(custom,customResult);
  assert.equal(loaded.customLabel,'Custom · 2026-12-20 21:37:15 UTC');
  assert.equal(loaded.data,customResult.data);

  const returned = replayView({step:3},customResult);
  assert.equal(returned.value,'3');
  assert.equal(returned.query,'step=3');
  assert.equal(returned.customLabel,'');
  assert.equal(returned.data,null);
});

test('new requests cannot display previous results or errors, including the same cutoff', () => {
  const first = {at:'2026-12-20T20:24:30.123456Z'};
  const result = {selection:first,data:{checkpoint:null,cutoff_utc:first.at}};
  assert.equal(replayView(first,result).customLabel,'Custom · 2026-12-20 20:24:30.123456 UTC');
  const retry = {...first};
  assert.equal(replayView(retry,result).data,null);
  const failed = {selection:retry,error:'Unavailable'};
  assert.equal(replayView(retry,failed).customLabel,'Custom · Unavailable');
  assert.equal(replayView({step:0},failed).error,'');
});
