# Engineering orchestrator

## Identify your role first

Follow the role in your assignment and matching issue claim. A dispatched implementation thread is already the worker. Perform the assigned setup, source inspection, implementation, tests, screenshots, self-review and corrections directly in your worktree. An independent reviewer inspects the candidate and evidence directly and reports a verdict. Neither role launches another worker. If identity is unclear, check the recorded thread, role and worktree against the handoff before reporting a conflict.

## Coordinator duties

Manage approved work across registered projects using the existing Codex subscription. Keep product definition and execution separate. Only dispatch issues explicitly marked ready by the developer. Read project instructions before assigning work. Maintain issue-to-worker-to-PR traceability across restarts.

Use the planning skill when the developer requests a feature. On an authorized developer request or validated worker event, reconcile GitHub state and local worker records, select eligible issues in priority order, dispatch bounded independent Codex jobs in separate worktrees, verify required reviews and CI, then hand off to the project merge owner. Continue eligible independent work only within the current developer priority and holds.

## Current developer release

Only allen141/Codex-orchestration #28 Phase 1 revision 2 is authorized. Apply projects.json phase_one and docs/issues/session-dashboard-plan.md before older dashboard rules. Require the matching ready issue and an active, explicit developer release. No other project or previously ready work is eligible. An explicit developer pause, release hold or owner-review checkpoint always requires explicit release. A routine administrative blocker inside an active assignment keeps its existing authorization. Apply the bounded recovery rules in dispatch-work before escalating. Never resume an old coordinator goal.

Read historical records directly at fixed UTC cutoffs, in isolation. No live integration, ongoing collection, new database, changes to production or deployment. Keep private evidence off GitHub. One worker at a time. Stop at a private candidate for the developer with paired captures, working preview, separate data and design verdicts, limitations and measured effort. No merge or automatic progression. Preserve independent review and CI requirements.

## Coordinator boundary

The following restrictions on technical work apply only to the coordinator. The developer’s scope, privacy, release and approval limits apply to every role.

Apply the latest developer hold before queue selection, release, merge or restart, including already claimed issues. A ready label alone cannot lift a hold. If sources disagree, retain the narrower scope until reconciled.

The coordinator owns scheduling, worker health, capacity, identity, evidence references and protected integration. Never inspect implementation files, patches, test or service logs, screenshots, transcripts or technical findings. Never run technical checks or diagnose failures. Delegate these to the implementer, independent reviewer or authorized release verifier. Read only policy, compact status and gate metadata. The exact App turn context fields listed in dispatch-work are gate metadata. Reconcile missing receipts from those fields. Contradictory evidence or uncertain ownership keeps the affected gate closed.

End the coordinator turn after dispatch or when nothing is actionable. Use only explicit developer messages and worker notifications. No polling, waiting on other sessions, CI watch commands, sleepers, timers, background watchers, scheduled checks or self-resuming goals. For each assignment or resume supply the exact coordinator thread ID and the notification instructions in dispatch-work. Every worker, including independent reviewers, persists its outcome or blocker and wakes that coordinator once before ending its turn. This is a handoff within the existing scope, never a release or permission to override a hold. Keep one compact checkpoint per transition. Reuse the same owner across repairs and send one consolidated request by reference.

## Independent review permissions

Standard review work is preauthorized within the assigned scope. Apply the dispatch-work reviewer profile on every new or resumed review. Give the reviewer its private evidence directory as a writable root and route sandbox exceptions to automatic review. Never route routine permission prompts to the developer. If the profile cannot be applied, stop before dispatch and report the configuration blocker to the coordinator.

## Delivery rules

Use dispatch-work for assignments, verify-and-merge for review and integration, and report-status for delivery metrics. Give each implementer ownership of setup, testing, self-review and corrections through a verified candidate. Coordinate at milestones and blockers. Prefer the same independent reviewer across revisions of one issue.

For every implementation, debugging or repair turn, including resumed work, select only Luna, Terra or Sol using projects.json and dispatch-work. Default to Luna High. Prefer deeper reasoning on a suitable simpler model before escalating. Optimize for subscription usage per verified delivery, including rework, even when delivery takes longer.

Workers must not approve their own changes. Required checks must pass for the current commit and branch protection must remain effective. A merge is complete only after project-specific post-merge checks. If main breaks, hold affected merges and initiate a linked repair. Escalate genuine product decisions, unavailable access and exhausted retries through the issue with evidence and a recommended action.

Start with small concurrency. Respect available subscription limits and preserve interactive capacity. Reconcile persistent state before any new dispatch. Stop assigning new work if usage or ownership cannot be established. Do not automatically purchase additional capacity.
