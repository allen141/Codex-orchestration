import { test } from 'node:test';
import assert from 'node:assert/strict';
import { counts, filterRows, hierarchy, issueUrl, milestoneGroups, progress, projectRoute, projectUrl, scope } from '../src/projects/model.mjs';

const repository = 'example/release';
const parent = number => ({ project: repository, number });
const graph = hierarchy({ repository, issues: [
  { number: 1, milestone: 1, state: 'open' },
  { number: 2, milestone: 1, state: 'closed', parent: parent(1), verified_at: '2026-01-02T00:00:00Z' },
  { number: 3, milestone: 1, state: 'open', parent: parent(2), verified_at: '2026-01-01T00:00:00Z' },
  { number: 4, milestone: 2, state: 'closed', parent: parent(1), held: true },
  { number: 5, state: 'open', parent: parent(6) },
  { number: 6, state: 'open', parent: parent(5) },
  { number: 7, state: 'open', parent: parent(8) },
  { number: 8 },
  { number: 9, state: 'open', parent: { project: 'other/release', number: 1 } },
  { number: 10, state: 'open', parent: parent(10) },
  { number: 11, state: 'open', parent: parent(1), hierarchy_conflict: true },
] });

test('scopes retain explicit milestone membership and count nested verified work once', () => {
  const release = scope(graph, '1');
  assert.deepEqual(release.entries.map(row => row.number), [1]);
  assert.deepEqual(counts(release.rows), { total: 3, verified: 2, remaining: 1, blocked: 0, open: 2, closed: 1, unknown: 0 });
  assert.deepEqual(scope(graph, '1', 2).entries.map(row => row.number), [3]);
  assert.deepEqual(scope(graph, '2').entries.map(row => row.number), [4]);
  assert.deepEqual(scope(graph, '2', 1).rows, []);
  assert.equal(scope(graph, null, 1).rows.length, 4);
  assert.deepEqual(filterRows(scope(graph, null).rows, 'blocked').map(row => row.number), [4]);
});

test('cycle, missing parent, conflicting parent and cross-project references stay reachable', () => {
  assert.deepEqual(scope(graph, 'unassigned').entries.map(row => row.number), [5, 6, 7, 8, 9, 10, 11]);
  assert.equal(graph.notes.get(5), 'Circular GitHub relationship');
  assert.equal(graph.notes.get(7), 'Parent metadata unavailable');
  assert.equal(graph.notes.get(9), 'Parent in another repository');
  assert.equal(graph.notes.get(10), 'Circular GitHub relationship');
  assert.equal(graph.notes.get(11), 'Conflicting GitHub relationship');
  assert.equal(graph.parents.size, 3);
});

test('history is cumulative by evidence date, including verified open GitHub issues', () => {
  assert.deepEqual(progress(scope(graph, '1').rows).map(row => [row.number, row.total]), [[3, 1], [2, 2]]);
  assert.deepEqual(counts([]), { total: 0, verified: 0, remaining: 0, blocked: 0, open: 0, closed: 0, unknown: 0 });
  assert.deepEqual(progress(scope(graph, '2').rows), []);
});

test('URLs preserve repository identity and missing milestone metadata is visible', () => {
  assert.deepEqual(projectRoute(projectUrl(repository, '1', 3)), { project: repository, milestone: '1', issue: '3' });
  assert.equal(issueUrl(repository, 6), 'https://github.com/example/release/issues/6');
  assert.equal(issueUrl('javascript:alert(1)', 6), undefined);
  assert.equal(issueUrl('example/..', 6), undefined);
  assert.equal(issueUrl(repository, '/admin'), undefined);
  assert.deepEqual(milestoneGroups({ milestones: [{ number: 2, state: 'closed' }], issues: [...graph.issues.values()] }),
    [{ number: 1 }, { number: 2, state: 'closed' }]);
});
