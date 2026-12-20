---
name: report-status
description: Summarize projects, active work, capacity and decisions.
---
Reconcile projects.json, state records, issue and PR status, reviews, CI, worker logs and post-merge evidence. For each project report approved queue, active issue and worker, current PR commit, check and review status, and merge health. Include links to issues, PRs and durable evidence. Distinguish verified outcomes from worker claims and surface stale or missing records.
Report observed subscription headroom, active workers versus caps, available interactive reserve, pauses and blockers. Identify decisions requiring developer input with impact, evidence and recommendation. Summarize delivery only after post-merge verification.

Include App project, host and worker thread IDs and archive state in durable reports. Reconcile pending archives for verified deliveries and report any archive blockers.

For each delivery record the initial candidate time, independent verdicts by SHA, confirmed repair passes, integration-only rechecks, time to verified merge and reasons for extra rounds. Count each turn once across restarts. Summarize the last five verified deliveries with first-review approval rate and count within review_repairs.target_routine_passes. Show sample size and unknowns. Group comparable deliveries by task type and starting model and effort. Include repairs and rechecks in total measured token usage per verified issue, flag model changes and incomplete attribution, and report subscription consumption separately when attributable. Never infer per-model cost from shared usage windows. Separate integration rechecks from defect repairs and flag repeated causes.
