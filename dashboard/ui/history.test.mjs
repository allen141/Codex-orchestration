import {test} from 'node:test';
import {strict as assert} from 'node:assert';
import {blockedDuration, cycleDurations, latestCapacity, localRange, numericUsageTotal, retryCount, stageDurations, verifiedIssues} from './src/history-model.js';

test('history counts a verified issue once across duplicate retry attempts', () => {
  const events = [
    {id: 'verify-a', kind: 'post_merge_verification', project: 'sample/repo', issue: 5, run_id: 'first', attempt: 1, state: 'completed', at: '2026-12-19T10:00:00Z'},
    {id: 'verify-b', kind: 'post_merge_verification', project: 'sample/repo', issue: 5, run_id: 'retry', retry_of: 'first', attempt: 2, state: 'verified', at: '2026-12-19T10:05:00Z'},
    {id: 'closed', kind: 'post_merge_verification', project: 'sample/repo', issue: 6, state: 'closed', at: '2026-12-19T10:10:00Z'},
  ];
  assert.equal(verifiedIssues(events).length, 1);
  assert.equal(retryCount(events, [{run_id: 'retry', retry_of: 'first', attempt: 2}]), 1);
});

test('history excludes unknown timing and preserves measured zero values', () => {
  const events = [
    {kind: 'queue', project: 'sample/repo', issue: 5, state: 'queued', at: '2026-12-19T10:00:00Z'},
    {kind: 'post_merge_verification', project: 'sample/repo', issue: 5, state: 'verified', at: '2026-12-19T10:02:00Z'},
    {kind: 'implementation', project: 'sample/repo', issue: 5, run_id: 'run-1', state: 'started', at: '2026-12-19T10:00:00Z'},
    {kind: 'implementation', project: 'sample/repo', issue: 5, run_id: 'run-1', state: 'completed', at: '2026-12-19T10:01:00Z'},
    {kind: 'test', project: 'sample/repo', issue: 5, run_id: 'run-1', state: 'started', at: null},
  ];
  assert.deepEqual(cycleDurations(events), [120]);
  assert.deepEqual([...stageDurations(events).get('implementation')], [60]);
  assert.equal(stageDurations(events).has('test'), false);
  assert.equal(stageDurations([
    {kind: 'blocker', project: 'sample/repo', issue: 5, state: 'started', at: '2026-12-19T10:00:00Z'},
    {kind: 'blocker', project: 'sample/repo', issue: 5, state: 'completed', at: '2026-12-19T10:20:00Z'},
  ]).has('blocker'), false);
  assert.equal(latestCapacity([], ['primary']), null);
  assert.equal(latestCapacity([{window: 'primary', used: 0, sampled_at: '2026-12-19T10:00:00Z'}], ['primary']).used, 0);
  assert.equal(numericUsageTotal([{tokens: 0}, {tokens: null}, {tokens: 4}]), 4);
  assert.equal(blockedDuration([
    {started_at: '2026-12-19T10:00:00Z', ended_at: '2026-12-19T10:15:00Z'},
    {started_at: '2026-12-19T10:10:00Z', ended_at: '2026-12-19T10:20:00Z'},
    {started_at: null, ended_at: '2026-12-19T10:25:00Z'},
  ]), 1200);
});

test('custom date ranges use local calendar boundaries and reject reversed dates', () => {
  assert.equal(localRange('custom', new Date('2026-12-20T12:00:00Z'), '2026-12-01', '2026-12-01').valid, true);
  assert.equal(localRange('custom', new Date('2026-12-20T12:00:00Z'), '2026-12-02', '2026-12-01').valid, false);
});
