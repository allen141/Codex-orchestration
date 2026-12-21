---
name: dispatch-work
description: Reconcile approved issues and dispatch independent Codex workers.
---
Read projects.json and project AGENTS.md. Reconcile GitHub issues, PRs, worker sessions, and durable state before each dispatch or restart. Use the configured state root and atomic file updates with exclusive claims keyed by repository and issue number. Record issue revision, branch, worker/session ID, worktree, attempts, PR and evidence links. Recover existing ownership before starting any replacement.
Before selecting or resuming, enforce projects.json priority_override and durable holds even for open PRs. Select explicitly developer-approved ready issues from enabled projects with satisfied dependencies, highest priority first. Respect global and per-project concurrency, interactive reserve and subscription limits. If capacity or ownership cannot be determined, pause new dispatch. Never buy additional capacity.
For new work, use the Codex App when execution.mode is codex_app. Resolve the registered project's App project ID and host via list_projects; validate the repository path and host. Use create_thread with target.type=project, target.projectId set to that project, and target.environment.type=worktree from the project's default branch. For implementation choose a unique codex/ issue branch via the App worktree starting state or have the worker create it from current main. Use a distinct App worktree and thread for independent review of the exact PR commit. Set the configured role model and thinking effort, and give each thread a stable title containing repository, issue number, role and attempt. The developer's authorization to launch project workers applies to these thread creations and follow-up repair messages within approved scope. Pass the approved scope, project instructions, acceptance tests, issue reference and artifact location. Workers implement and test changes and prepare a linked PR subject to repository rules. Workers cannot approve their own changes or merge.

Persist the claim and intended launch identity (project ID, host, stable title, role and attempt) atomically before calling create_thread. Persist returned thread ID, actual worktree and branch as soon as observed, alongside the issue, PR and evidence links. If creation is uncertain or the coordinator restarts, reconcile App history (including archived threads) and current GitHub/worktree state using that identity before retrying; do not create competing workers. Use wait_threads or equivalent notifications and status-only metadata. Never fetch full turns or worker output. Poll intervals are fallback timers for a non-model watcher only. If notifications are unavailable, use a blocking wait with a deadline. On timeout check liveness and last transition ID only. Escalate a missed agreed checkpoint once. Silence alone never authorizes replacement. Retain worker evidence under artifact_root. Keep blocked and in-progress threads visible. Reuse the implementation thread for repairs on the same issue with send_message_to_thread, and record each independent review thread. If an App project or required App capability is unavailable, record and escalate the blocker; continue unrelated eligible work. Existing Docker workers retain their original ownership and session IDs through completion; use worker_launcher only to reconcile or resume those legacy workers. Do not recreate them merely to make them visible.
Record thread outcomes (or legacy process outcomes) and reconcile PR state. A completed thread is only implementation evidence. Route completed candidates to verify-and-merge. Use defaults.max_attempts for implementation and execution recovery. Use the separate review_repairs.fix_passes schedule for review feedback. Initial implementation, infrastructure recovery, reviewer launches and CI polling do not consume review fix passes. Keep unrelated work moving.

For each issue persist a review_fix_pass counter and repair history. Before dispatch, save the intended pass, base SHA, finding IDs and severities under the issue lock. Confirm the pass exactly once on actual worker start. Reconcile uncertain launches by thread and turn ID before retrying. Never reset passes for a new head, handoff or restart. Reuse the implementation thread. Send the pass number, eligible IDs and one link to the reviewer and CI evidence. Delegates read the details. Respect specific developer limits and existing approval, ownership, reserve and worker gates.

## Compact checkpoint

Keep repository, issue/revision, role, owner, thread/turn, transition ID, state, PR, SHA, artifact reference, gate results, blocker code and next deadline. Record usage deltas when exposed. Persist each transition once. On restart reconcile outstanding claims and changed gates only. Suppress identical observations. Retain the full evidence with its author.

Use one implementer by default. Workers send a checkpoint only at candidate, blocker, agreed deadline risk or verification result. Give delegates the issue and policy links, scope limits and evidence destination. Send changes only on resume. Require confirmation of setup, fixtures, integrated data and rollback readiness where applicable before review.

## Phase 1 release

Filter the ready queue by the exact phase_one repository, issue, approved revision and active release before any selection or retry. The narrow scope takes precedence over instructions to continue unrelated work. Start one Luna High owner. Wait for milestone changes. Keep one independent reviewer and pause on unresolved significant findings after one consolidated correction. Use the approved session replay and actual historical sources, with no collector. Preserve the stop for developer review even after passing checks.

For a remote App daemon where the project list is empty, verify the registered host, repository root, default branch SHA and existing App worktree mapping. Use the same App server thread/start and turn/start in a distinct git worktree from verified main. Record the configured project ID separately from any returned App project ID. Check model, effort, title, cwd, turn ID and thread visibility. Stop on mismatched identity or uncertain ownership.

## Assignment and handoff

Count active implementation, repair and review workers against both caps. Start with one. Admit a second only after reconciling claims, checking both usage windows can preserve the reserve for both jobs, and documenting independent scope, files, dependencies and worktrees. Queue overlapping changes. Prioritize finishing active deliveries when slots compete. Serialize integration per project.

## Implementation model selection

Limit all implementation, debugging and repair turns to the configured Luna, Terra and Sol models on standard service. Verify model and effort availability before each turn, including resumed threads. If the previous model is outside the allowed set, explicitly switch before resuming. If no suitable allowed selection can be confirmed, report the blocker.

- Default to models.simple_implementation (Luna High) for well-specified changes, tests and routine fixes. Use models.mechanical_implementation (Luna Medium) for mechanical edits with deterministic checks.
- Use models.visual_implementation (Terra High) when screenshot comparison, layout or browser interaction dominates.
- For bounded problems requiring deeper reasoning prefer models.bounded_implementation (Luna Extra High) or models.detailed_visual_implementation (Terra Extra High) for visual work. Use models.complex_implementation (Sol High) directly for complex state, concurrency, migrations or ambiguous cross-layer behavior. Reserve models.difficult_debugging (Sol Extra High) for difficult root-cause analysis.
- Reassess at an existing handoff if a reproduced defect persists despite a targeted fix. Escalate only for a demonstrated reasoning gap. Missing tools, waiting and infrastructure failures do not justify escalation. Avoid extra turns solely to try every tier. Preserve ownership and retry counters.

Record model, effort, rationale and available usage evidence per turn. Favor total subscription efficiency over speed.

## Worker instructions

Include these instructions in every implementation and repair assignment.

- Preflight the project's CI-compatible toolchain, locked dependencies, fixtures, test commands and any browser or design assets before editing. Use an isolated environment or approved container. Recover routine setup failures locally. Report unavailable prerequisites with evidence and continue independent checks.
- Own the entire candidate. Implement, run relevant suites and build, inspect the full diff against every acceptance item, correct defects and rerun affected checks within the assignment budget. Check real API shapes, missing and zero values, filtering and compatibility where applicable. Follow the dashboard verification guidance for dashboard work.
- For UI changes run the app in a browser, compare the scoped views with the supplied reference, correct discrepancies and save sanitized desktop and mobile screenshots. Exercise keyboard navigation and realistic populated, empty, stale and error states. Flag missing evidence explicitly.
- Store one detailed handoff in the artifact directory with issue revision, PR, head SHA, criterion-by-criterion results, commands, artifact paths and remaining risks. Identify checks reserved for CI or post-merge. Report a blocker if required pre-review evidence is unavailable. Self-review never grants approval.

Return only the compact checkpoint to the coordinator. Persist the handoff link against its SHA. Monitor via thread completion or status changes and scheduled safety checks. Intervene for blockers, exhausted budgets, ownership or capacity changes, candidate review and integration. Avoid routine progress prompts and redoing successful worker checks. Internal corrections before handoff consume no review fix passes.
