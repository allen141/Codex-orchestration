const VERIFIED = new Set(['verified', 'success', 'passed', 'complete', 'completed']);
const STARTED = new Set(['start', 'started', 'queued', 'in_progress', 'running']);
const FINISHED = new Set(['complete', 'completed', 'done', 'success', 'passed', 'verified', 'approved', 'merged', 'failed', 'error', 'cancelled', 'blocked', 'cleared', 'resolved']);
const REVIEW_KINDS = new Set(['review', 'review_completed', 'review_outcome', 'review_result', 'review_approved', 'review_changes_requested', 'independent_review']);

const PROJECT_ALIASES = new Map([
  ['codex_orchestration', 'allen141/Codex-orchestration'],
  ['allen141/Codex-orchestration', 'allen141/Codex-orchestration'],
  ['meal_tracker', 'allen141/meal_tracker'],
  ['allen141/meal_tracker', 'allen141/meal_tracker'],
]);

export function canonicalProject(project) {
  return PROJECT_ALIASES.get(project) || project;
}

export function localDateValue(date = new Date()) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

export function localRange(preset, now = new Date(), fromDate = '', toDate = '') {
  const end = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  let start;
  if (preset === 'custom') {
    const from = /^\d{4}-\d{2}-\d{2}$/.test(fromDate) ? fromDate.split('-').map(Number) : null;
    const to = /^\d{4}-\d{2}-\d{2}$/.test(toDate) ? toDate.split('-').map(Number) : null;
    if (!from || !to) return {valid: false, error: 'Choose both dates.'};
    start = new Date(from[0], from[1] - 1, from[2]);
    const customEnd = new Date(to[0], to[1] - 1, to[2] + 1);
    if (Number.isNaN(start.valueOf()) || Number.isNaN(customEnd.valueOf()) || start >= customEnd) {
      return {valid: false, error: 'The end date must be on or after the start date.'};
    }
    return {valid: true, start: start.toISOString(), end: customEnd.toISOString()};
  }
  const days = preset === 'today' ? 1 : Number(preset);
  if (![1, 7, 30, 90].includes(days)) return {valid: false, error: 'Choose a supported time range.'};
  start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - days + 1);
  return {valid: true, start: start.toISOString(), end: end.toISOString()};
}

function validTime(value) {
  if (typeof value !== 'string' || !value) return null;
  const time = Date.parse(value);
  return Number.isFinite(time) ? time : null;
}

function normalizedState(value) {
  return typeof value === 'string' ? value.trim().toLowerCase().replace(/[ -]+/g, '_') : '';
}

function explicitLegacyVerification(state) {
  return /^(?:d\d+|repair\d+)_verified(?:_pending_(?:issue_close|archive))?$/.test(normalizedState(state));
}

export function isVerifiedDelivery(event) {
  if (!event || event.origin === 'snapshot') return false;
  const kind = normalizedState(event.kind);
  const state = normalizedState(event.state);
  if (kind === 'post_merge_verification' && (VERIFIED.has(state) || explicitLegacyVerification(state))) return true;
  if (kind === 'post_merge' && VERIFIED.has(state)) return true;
  return kind === 'observation' && event.origin === 'log' && explicitLegacyVerification(state);
}

export function verifiedIssues(events = []) {
  const verified = new Map();
  for (const event of events) {
    if (!isVerifiedDelivery(event)) continue;
    if (!event.project || event.issue === null || event.issue === undefined) continue;
    const key = `${canonicalProject(event.project)}\u0000${event.issue}`;
    const existing = verified.get(key);
    const at = validTime(event.at);
    if (!existing || (at !== null && (validTime(existing.at) === null || at < validTime(existing.at)))) {
      verified.set(key, event);
    }
  }
  return [...verified.values()];
}

export function cycleDurations(events = []) {
  const grouped = new Map();
  for (const event of events) {
    if (!event?.project || event.issue === null || event.issue === undefined) continue;
    const at = validTime(event.at);
    if (at === null) continue;
    const key = `${canonicalProject(event.project)}\u0000${event.issue}`;
    const entry = grouped.get(key) || {queued: [], verified: []};
    if (['queue', 'queued'].includes(event.kind) && ['queued', 'started', 'complete', 'completed'].includes(normalizedState(event.state))) entry.queued.push(at);
    if (isVerifiedDelivery(event)) entry.verified.push(at);
    grouped.set(key, entry);
  }
  const values = [];
  for (const entry of grouped.values()) {
    if (!entry.queued.length || !entry.verified.length) continue;
    const started = Math.min(...entry.queued);
    const finished = Math.min(...entry.verified.filter(at => at >= started));
    if (Number.isFinite(finished) && finished >= started) values.push((finished - started) / 1000);
  }
  return values;
}

export function stageDurations(events = []) {
  const groups = new Map();
  for (const event of events) {
    if (!event?.kind) continue;
    const state = normalizedState(event.state);
    const at = validTime(event.at);
    if (at === null || (!STARTED.has(state) && !FINISHED.has(state))) continue;
    const identity = event.run_id || event.session;
    if (!identity) continue;
    const key = [event.project || '', event.issue ?? '', identity, event.attempt ?? '', event.kind].join('\u0000');
    const group = groups.get(key) || {starts: [], ends: []};
    (STARTED.has(state) ? group.starts : group.ends).push(at);
    groups.set(key, group);
  }
  const byStage = new Map();
  for (const [key, group] of groups) {
    const kind = key.split('\u0000').at(-1);
    group.starts.sort((a, b) => a - b);
    group.ends.sort((a, b) => a - b);
    let endIndex = 0;
    for (const start of group.starts) {
      while (endIndex < group.ends.length && group.ends[endIndex] < start) endIndex += 1;
      if (endIndex >= group.ends.length) break;
      const end = group.ends[endIndex++];
      const values = byStage.get(kind) || [];
      values.push((end - start) / 1000);
      byStage.set(kind, values);
    }
  }
  return byStage;
}

export function retryCount(events = [], runs = []) {
  const attempts = new Set();
  for (const item of [...events, ...runs]) {
    if (!item?.retry_of) continue;
    attempts.add(item.run_id || item.id || `${item.retry_of}:${item.attempt ?? ''}`);
  }
  return attempts.size;
}

export function reviewOutcomes(events = []) {
  const counts = new Map();
  const seen = new Set();
  for (const event of events) {
    if (!event || event.origin === 'snapshot') continue;
    const kind = normalizedState(event.kind);
    const state = normalizedState(event.state);
    const role = normalizedState(event.role);
    const legacyState = /^review_(?:completed_)?(?:approved|changes_requested|change_requested|request_changes)$/.test(state);
    const reviewEvidence = REVIEW_KINDS.has(kind) || (kind === 'observation' &&
      (legacyState || ['reviewer', 'independent_reviewer', 'independent_review', 'review'].includes(role)));
    if (!reviewEvidence) continue;
    const outcome = ['approved', 'approve', 'accepted'].includes(state) || /(?:^|_)approved$/.test(state)
      ? 'approved'
      : ['changes_requested', 'change_requested', 'request_changes'].includes(state) || /(?:^|_)(?:changes_requested|change_requested|request_changes)$/.test(state)
        ? 'changes_requested' : null;
    if (!outcome) continue;
    const scope = `${canonicalProject(event.project || '')}\u0000${event.issue ?? ''}`;
    const identity = event.session || event.observer_session || event.run_id || 'unidentified-review';
    const attempt = event.attempt ?? '';
    const changedHead = event.sha || event.revision || '';
    const key = `${scope}\u0000${identity}\u0000${attempt}\u0000${changedHead}\u0000${outcome}`;
    if (seen.has(key)) continue;
    seen.add(key);
    counts.set(outcome, (counts.get(outcome) || 0) + 1);
  }
  return [...counts.entries()].sort(([a], [b]) => a.localeCompare(b));
}

export function ciFailures(events = []) {
  const seen = new Set();
  for (const event of events) {
    if (!['ci', 'ci_completed', 'ci_failed', 'check_run'].includes(normalizedState(event?.kind))) continue;
    if (!['failed', 'failure', 'error', 'cancelled'].includes(normalizedState(event?.state))) continue;
    seen.add(event.run_id || event.event_id || event.id || `${canonicalProject(event.project || '')}:${event.issue ?? ''}:${event.at}`);
  }
  return seen.size;
}

export function latestCapacity(samples = [], aliases = []) {
  const accepted = new Set(aliases);
  return samples.filter(sample => accepted.has(sample.window))
    .sort((a, b) => (validTime(b.sampled_at) ?? -Infinity) - (validTime(a.sampled_at) ?? -Infinity))[0] || null;
}

export function capacityWindow(sample) {
  const window = normalizedState(sample?.window);
  const minutes = typeof sample?.minutes === 'number' && Number.isFinite(sample.minutes) && sample.minutes > 0 ? sample.minutes : null;
  if (minutes !== null) return minutes >= 10080 ? 'weekly' : 'short';
  if (window === 'short_term') return 'short';
  if (window === 'secondary' || window === 'weekly') return 'weekly';
  return null;
}

function newest(samples) {
  return samples.slice().sort((a, b) => (validTime(b.sampled_at) ?? -Infinity) - (validTime(a.sampled_at) ?? -Infinity))[0] || null;
}

export function capacityWindows(samples = []) {
  const primaries = samples.filter(sample => normalizedState(sample?.window) === 'primary');
  const latestPrimary = newest(primaries);
  const primarySwitchedToWeekly = latestPrimary && capacityWindow(latestPrimary) === 'weekly';
  const shortHistory = samples.filter(sample => capacityWindow(sample) === 'short' &&
    !(primarySwitchedToWeekly && normalizedState(sample.window) === 'primary'));
  const weeklyHistory = samples.filter(sample => capacityWindow(sample) === 'weekly');
  return {
    shortTerm: newest(shortHistory),
    weekly: newest(weeklyHistory),
    shortHistory: shortHistory.sort((a, b) => (validTime(a.sampled_at) ?? 0) - (validTime(b.sampled_at) ?? 0)).slice(-30),
    weeklyHistory: weeklyHistory.sort((a, b) => (validTime(a.sampled_at) ?? 0) - (validTime(b.sampled_at) ?? 0)).slice(-30),
    unclassified: newest(samples.filter(sample => !capacityWindow(sample))),
  };
}

export function numericUsageTotal(rows = []) {
  return rows.reduce((sum, row) => sum + (typeof row.tokens === 'number' && Number.isFinite(row.tokens) && row.tokens >= 0 ? row.tokens : 0), 0);
}

export function elapsedSeconds(hold, now = Date.now()) {
  const start = validTime(hold?.started_at);
  if (start === null) return null;
  const end = hold.ended_at ? validTime(hold.ended_at) : now;
  if (end === null || end < start) return null;
  return Math.floor((end - start) / 1000);
}

export function blockedDuration(holds = [], now = Date.now(), rangeStart = null, rangeEnd = null) {
  const startBound = rangeStart === null ? -Infinity : validTime(rangeStart);
  const endBound = rangeEnd === null ? Infinity : validTime(rangeEnd);
  if (startBound === null || endBound === null || endBound < startBound) return null;
  let knownIntervals = 0;
  const intervals = holds.map(hold => {
    const start = validTime(hold?.started_at);
    const end = hold?.ended_at ? validTime(hold.ended_at) : now;
    if (start === null || end === null || end < start) return null;
    knownIntervals += 1;
    const clippedStart = Math.max(start, startBound);
    const clippedEnd = Math.min(end, endBound);
    return clippedEnd > clippedStart ? [clippedStart, clippedEnd] : null;
  }).filter(Boolean).sort((a, b) => a[0] - b[0]);
  if (!knownIntervals) return null;
  if (!intervals.length) return 0;
  let total = 0;
  let [start, end] = intervals[0];
  for (const [nextStart, nextEnd] of intervals.slice(1)) {
    if (nextStart <= end) end = Math.max(end, nextEnd);
    else { total += end - start; [start, end] = [nextStart, nextEnd]; }
  }
  return Math.floor((total + end - start) / 1000);
}

export function median(values = []) {
  const ordered = values.filter(value => typeof value === 'number' && Number.isFinite(value) && value >= 0).sort((a, b) => a - b);
  if (!ordered.length) return null;
  const middle = Math.floor(ordered.length / 2);
  return ordered.length % 2 ? ordered[middle] : (ordered[middle - 1] + ordered[middle]) / 2;
}
