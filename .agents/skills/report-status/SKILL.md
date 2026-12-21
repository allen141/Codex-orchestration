---
name: report-status
description: Summarize projects, active work, capacity and decisions.
---
Generate detailed reports only on request through the reporting delegate. Use compact records, review verdicts, CI metadata and verification references. Never load worker logs into the coordinator. Report only transitions and decisions during execution. For each project report approved queue, active issue and worker, current PR commit, check and review status, and merge health. Include links to issues, PRs and durable evidence. Distinguish verified outcomes from worker claims and surface stale or missing records.
Report observed subscription headroom, active workers versus caps, available interactive reserve, pauses and blockers. Identify decisions requiring developer input with impact, evidence and recommendation. Summarize delivery only after post-merge verification.

Include App project, host and worker thread IDs and archive state in durable reports. Reconcile pending archives for verified deliveries and report any archive blockers.

For each delivery record the initial candidate time, independent verdicts by SHA, confirmed repair passes, integration-only rechecks, time to verified merge and reasons for extra rounds. Count each turn once across restarts. Summarize the last five verified deliveries with first-review approval rate and count within review_repairs.target_routine_passes. Show sample size and unknowns. Group comparable deliveries by task type and starting model and effort. Include repairs and rechecks in total measured token usage per verified issue, flag model changes and incomplete attribution, and report subscription consumption separately when attributable. Never infer per-model cost from shared usage windows. Separate integration rechecks from defect repairs and flag repeated causes.

On request, compare first-review acceptance against 80% and coordinator share of attributable uncached input plus output against 20% over the same window. Flag incomplete attribution. Show time to first paired UI captures, hold duration, operator task results and unchanged-state model wakeups (target zero). Treat targets as diagnostics. Never spawn work to meet a metric.
