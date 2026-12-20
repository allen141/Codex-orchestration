import {test} from 'node:test';
import {strict as assert} from 'node:assert';
import {blockedDuration, capacityWindows, ciFailures, cycleDurations, latestCapacity, localRange, numericUsageTotal, reviewOutcomes, retryCount, stageDurations, verifiedIssues} from './src/history-model.js';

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

test('legacy and typed post-merge evidence yields four first verified deliveries only', () => {
  const events = [
    {id: 'd01', kind: 'observation', origin: 'log', project: 'allen141/Codex-orchestration', issue: 1, pr: 9, state: 'D01_verified', at: '2026-12-20T04:48:22Z'},
    {id: 'd01-repeat', kind: 'observation', origin: 'log', project: 'codex_orchestration', issue: 1, pr: 9, state: 'D01_verified', at: '2026-12-20T05:00:00Z'},
    {id: 'd02', kind: 'observation', origin: 'log', project: 'allen141/Codex-orchestration', issue: 2, pr: 10, state: 'D02_verified', at: '2026-12-20T05:21:51Z'},
    {id: 'd02-typed-repeat', kind: 'post_merge_verification', origin: 'log', project: 'allen141/Codex-orchestration', issue: 2, pr: 10, state: 'verified', at: '2026-12-20T05:30:00Z'},
    {id: 'd03', kind: 'observation', origin: 'log', project: 'allen141/Codex-orchestration', issue: 3, pr: 11, state: 'D03_verified_pending_issue_close', at: '2026-12-20T06:57:32Z'},
    {id: 'repair13', kind: 'observation', origin: 'log', project: 'allen141/Codex-orchestration', issue: 13, pr: 17, state: 'repair13_verified_pending_archive', at: '2026-12-20T08:46:57Z'},
    {id: 'setup-pr-8', kind: 'observation', origin: 'log', project: 'allen141/Codex-orchestration', issue: 1, pr: 8, state: 'verified', at: '2026-12-20T03:43:14Z'},
    {id: 'handoff', kind: 'coordinator_handoff', origin: 'log', project: 'allen141/Codex-orchestration', issue: 4, pr: 12, state: 'verified', at: '2026-12-20T09:43:48Z'},
    {id: 'stale-snapshot', kind: 'post_merge_verification', origin: 'snapshot', project: 'allen141/Codex-orchestration', issue: 14, state: 'verified', at: '2026-12-20T10:00:00Z'},
    {id: 'later-close', kind: 'observation', origin: 'log', project: 'allen141/Codex-orchestration', issue: 13, state: 'closed', at: '2026-12-20T09:00:00Z'},
  ];
  const actual = verifiedIssues(events).sort((a, b) => a.issue - b.issue);
  assert.deepEqual(actual.map(event => [event.issue, event.pr, event.at]), [
    [1, 9, '2026-12-20T04:48:22Z'],
    [2, 10, '2026-12-20T05:21:51Z'],
    [3, 11, '2026-12-20T06:57:32Z'],
    [13, 17, '2026-12-20T08:46:57Z'],
  ]);
  assert.deepEqual(cycleDurations([
    {kind: 'queue', project: 'codex_orchestration', issue: 1, state: 'queued', at: '2026-12-20T04:40:00Z'},
    ...events,
  ]), [502]);
  assert.deepEqual(cycleDurations(events), []);
});

test('review outcomes ignore preparation and duplicate snapshots; CI and stage metrics use explicit fields', () => {
  const events = [
    {id: 'review-preparing', kind: 'independent_review', origin: 'log', project: 'sample/repo', issue: 5, run_id: 'review-a', state: 'preparing'},
    {id: 'review-approved', kind: 'review_completed', origin: 'log', project: 'sample/repo', issue: 5, run_id: 'review-a', state: 'approved'},
    {id: 'review-approved-snapshot', kind: 'review_completed', origin: 'snapshot', project: 'sample/repo', issue: 5, run_id: 'review-a', state: 'approved'},
    {id: 'review-changes-legacy', kind: 'observation', origin: 'log', project: 'sample/repo', issue: 6, state: 'review_changes_requested'},
    {id: 'review-changes-duplicate', kind: 'observation', origin: 'log', project: 'sample/repo', issue: 6, state: 'review_changes_requested'},
    {id: 'ci-failed', kind: 'ci_completed', origin: 'log', project: 'sample/repo', issue: 5, run_id: 'ci-a', state: 'failure'},
    {id: 'ci-failed-snapshot', kind: 'ci', origin: 'snapshot', project: 'sample/repo', issue: 5, run_id: 'ci-a', state: 'failure'},
    {id: 'ci-retry-failed', kind: 'ci_failed', origin: 'log', project: 'sample/repo', issue: 5, run_id: 'ci-b', state: 'failed'},
    {id: 'unknown-ci', kind: 'ci', origin: 'log', project: 'sample/repo', issue: 5, run_id: 'ci-c', state: null},
    {id: 'stage-start', kind: 'implementation', project: 'sample/repo', issue: 5, run_id: 'r1', attempt: 1, state: 'started', at: '2026-12-20T10:00:00Z'},
    {id: 'stage-end-other-attempt', kind: 'implementation', project: 'sample/repo', issue: 5, run_id: 'r1', attempt: 2, state: 'completed', at: '2026-12-20T10:10:00Z'},
    {id: 'stage-end-matched', kind: 'implementation', project: 'sample/repo', issue: 5, run_id: 'r1', attempt: 1, state: 'completed', at: '2026-12-20T10:05:00Z'},
    {id: 'unpaired', kind: 'test', project: 'sample/repo', issue: 5, run_id: 'r2', state: 'completed', at: '2026-12-20T10:20:00Z'},
  ];
  assert.deepEqual(reviewOutcomes(events), [['approved', 1], ['changes_requested', 1]]);
  assert.equal(ciFailures(events), 2);
  assert.deepEqual([...stageDurations(events).get('implementation')], [300]);
  assert.equal(stageDurations(events).has('test'), false);
  assert.equal(retryCount([{run_id: 'r2', retry_of: 'r1'}], [{run_id: 'r2', retry_of: 'r1'}]), 1);
});

test('capacity uses window duration and does not revive a superseded short-term primary', () => {
  const oldShape = [
    {event: 'p300', window: 'primary', minutes: 300, used: 0, sampled_at: '2026-12-20T04:00:00Z'},
    {event: 's10080', window: 'secondary', minutes: 10080, used: 25, sampled_at: '2026-12-20T04:00:00Z'},
  ];
  const oldWindows = capacityWindows(oldShape);
  assert.equal(oldWindows.shortTerm.event, 'p300');
  assert.equal(oldWindows.weekly.event, 's10080');
  assert.equal(oldWindows.shortTerm.used, 0);
  const newShape = capacityWindows([
    ...oldShape,
    {event: 'p10080-new', window: 'primary', minutes: 10080, used: 8, sampled_at: '2026-12-20T10:00:00Z'},
  ]);
  assert.equal(newShape.shortTerm, null);
  assert.equal(newShape.shortHistory.length, 0);
  assert.equal(newShape.weekly.event, 'p10080-new');
  assert.equal(capacityWindows([{window: 'secondary', minutes: 300, used: 35, sampled_at: '2026-12-20T11:00:00Z'}]).shortTerm.used, 35);
  const unknown = capacityWindows([{window: 'primary', minutes: null, used: 0, sampled_at: '2026-12-20T10:30:00Z'}]);
  assert.equal(unknown.shortTerm, null);
  assert.equal(unknown.weekly, null);
  assert.equal(unknown.unclassified.used, 0);
  assert.equal(capacityWindows([]).shortTerm, null);
});

test('blocked time is clipped to the selected half-open range and merges overlap', () => {
  const holds = [
    {started_at: '2026-12-19T22:30:00Z', ended_at: '2026-12-20T00:15:00Z'},
    {started_at: '2026-12-20T00:10:00Z', ended_at: '2026-12-20T00:30:00Z'},
    {started_at: '2026-12-20T00:40:00Z', ended_at: null},
    {started_at: '2026-12-19T23:00:00Z', ended_at: '2026-12-20T00:00:00Z'},
    {started_at: '2026-12-20T01:00:00Z', ended_at: '2026-12-20T02:00:00Z'},
    {started_at: null, ended_at: '2026-12-20T00:20:00Z'},
  ];
  const start = '2026-12-20T00:00:00Z';
  const end = '2026-12-20T01:00:00Z';
  assert.equal(blockedDuration(holds, Date.parse('2026-12-20T00:50:00Z'), start, end), 2400);
  assert.equal(blockedDuration([{started_at: '2026-12-20T00:40:00Z', ended_at: null}], Date.parse('2026-12-21T00:00:00Z'), start, end), 1200);
  assert.equal(blockedDuration([
    {started_at: '2026-12-19T23:00:00Z', ended_at: start},
    {started_at: end, ended_at: '2026-12-20T02:00:00Z'},
  ], Date.parse('2026-12-21T00:00:00Z'), start, end), 0);
  assert.equal(blockedDuration([{started_at: null, ended_at: end}], Date.parse('2026-12-21T00:00:00Z'), start, end), null);
});

test('actual independent-review observations count four approvals and eight requests once', () => {
  const attempts = [
    [1, 1, 'changes_requested'], [1, 2, 'approved'], [2, 2, 'changes_requested'], [2, 3, 'changes_requested'],
    [2, 4, 'changes_requested'], [2, 5, 'approved'], [3, 3, 'changes_requested'], [3, 4, 'changes_requested'],
    [3, 5, 'approved'], [13, 1, 'changes_requested'], [13, 3, 'changes_requested'], [13, 4, 'approved'],
  ];
  const events = attempts.map(([issue, attempt, verdict], index) => ({
    id: `e${index}`, kind: 'observation', origin: 'log', role: 'independent_review',
    state: issue === 13 ? `repair13_${verdict}` : `D${String(issue).padStart(2, '0')}_${verdict}`,
    project: 'allen141/Codex-orchestration', issue, attempt, sha: `head-${issue}-${attempt}`,
    session: `reviewer-${issue}`, run_id: `run-${index}`,
  }));
  events.push({...events[0], id: 'repeat-status', run_id: 'coordinator-repeat'});
  events.push({...events[5], id: 'typed-d02-repeat', kind: 'review_completed', state: 'approved'});
  events.push({...events[0], id: 'snapshot', origin: 'snapshot', state: 'D01_approved'});
  events.push({...events[0], id: 'preparing', state: 'preparing'});
  assert.deepEqual(reviewOutcomes(events), [['approved', 4], ['changes_requested', 8]]);
});
