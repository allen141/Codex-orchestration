---
name: dispatch-work
description: Reconcile approved issues and dispatch independent Codex workers.
---
Read projects.json and project AGENTS.md. Reconcile GitHub issues, PRs, worker sessions, and durable state before each dispatch or restart. Use the configured state root and atomic file updates with exclusive claims keyed by repository and issue number. Record issue revision, branch, worker/session ID, worktree, attempts, PR and evidence links. Recover existing ownership before starting any replacement.
Before selecting or resuming, enforce projects.json priority_override and durable holds even for open PRs. Select ready issues approved by the developer through the dashboard roadmap from enabled projects with satisfied dependencies, highest priority first. Respect global and per-project concurrency, interactive reserve and subscription limits. If capacity or ownership cannot be determined, pause new dispatch. Never buy additional capacity.
For new work, use the Codex App when execution.mode is codex_app. Resolve the registered project's App project ID and host via list_projects; validate the repository path and host. Use create_thread with target.type=project, target.projectId set to that project, and target.environment.type=worktree from the project's default branch. For implementation choose a unique codex/ issue branch via the App worktree starting state or have the worker create it from current main. Use a distinct App worktree and thread for independent review of the exact PR commit. Set the configured role model and thinking effort, and give each thread a stable title containing repository, issue number, role and attempt. The developer's authorization to launch project workers applies to these thread creations and follow-up repair messages within approved scope. Pass the approved scope, project instructions, acceptance tests, issue reference and artifact location. Workers implement and test changes and prepare a linked PR subject to repository rules. Workers cannot approve their own changes or merge.

Persist the claim and intended launch identity (project ID, host, stable title, role and attempt) atomically before calling create_thread. Persist returned thread ID, actual worktree and branch as soon as observed, alongside the issue, PR and evidence links. If creation is uncertain or the coordinator restarts, reconcile App history (including archived threads) and current GitHub/worktree state using that identity before retrying; do not create competing workers. Record the dispatch receipt and end the coordinator turn immediately. Use the notification protocol below. Silence alone never authorizes replacement. Retain worker evidence under artifact_root. Keep blocked and in-progress threads visible. Reuse the implementation thread for repairs on the same issue with send_message_to_thread, and record each independent review thread. If an App project or required App capability is unavailable, record and escalate the blocker; continue unrelated eligible work. Existing Docker workers retain their original ownership and session IDs through completion; use worker_launcher only to reconcile or resume those legacy workers. Do not recreate them merely to make them visible.
Record thread outcomes (or legacy process outcomes) and reconcile PR state. A completed thread is only implementation evidence. Route completed candidates to verify-and-merge. Use defaults.max_attempts for implementation and execution recovery. Use the separate review_repairs.fix_passes schedule for review feedback. Initial implementation, infrastructure recovery, reviewer launches and CI events do not consume review fix passes. Continue independent eligible dashboard work.

For each issue persist a review_fix_pass counter and repair history. Before dispatch, save the intended pass, base SHA, finding IDs and severities under the issue lock. Confirm the pass exactly once on actual worker start. Reconcile uncertain launches by thread and turn ID before retrying. Never reset passes for a new head, handoff or restart. Reuse the implementation thread. Send the pass number, eligible IDs and one link to the reviewer and CI evidence. Delegates read the details. Respect specific developer limits and existing approval, ownership, reserve and worker gates.

## Review handoff

Before dispatch check for a valid independent verdict on the exact head and for an active review of it. Avoid duplicate work. For a repaired head send the same reviewer the previous reviewed SHA, new SHA, finding IDs, prior verdict, outstanding gates and repair evidence links. Specify the [targeted repair recheck](../verify-and-merge/SKILL.md#targeted-repair-recheck). Record scope and any reason for widening it. Preserve the existing budget and holds.

## Dispatch environment

Provision the worktree and private artifact directory before launch. Confirm the assigned workspace and evidence paths work with the selected sandbox. On Unraid use the host Codex launcher, with the bundled sandbox intact. Grant only the assigned private artifact directory as an extra writable root for each worker. Use automatic review for scoped exceptions. Keep the coordinator state, other worktrees and other workers' evidence outside the write scope. Hand off paths directly. A worker need not parse dispatch state, inspect launch permissions or wait for coordinator confirmation.

## Administrative recovery before escalation

Apply `defaults.administrative_recovery` on dispatch, resumption and validated notifications. A missing receipt field is unknown. Never map it directly to a developer hold. Keep the original release active while resolving a routine problem within scope. No background work or timers.

1. Under the issue lock check the released revision, exact PR head, role, worktree, App identity, usage and holds. Reconcile existing dispatch intent and latest turn before any send. Leave developer pauses, owner review, production holds and exhausted limits intact. Never change owner, permissions scope or candidate to resolve a discrepancy.
2. For an unconfirmed review context, read the App thread metadata without turns and locate its rollout by exact thread ID. Project only the matching `turn_context` fields for the assigned turn. Compare with the claim and explicit launch profile. Ignore unrelated records, previous setup turns and stale thread defaults. Never read chat text or tool results. Use the metadata check below. If matched, persist the evidence with the launch, remove only this administrative blocker and continue the assignment. A match verifies configuration only, never the review verdict.
3. For a missing plan, resolve the approved revision from its pinned policy commit, verify the copy in the private review folder and pass its absolute path. For missing historical data verify the resolved read-only source location, without copying records or expanding access. For ambiguous role text verify the assignment against the existing App thread, role and worktree. Only correct the handoff when evidence agrees.
4. If the worker is active, keep its slot and send at most one necessary correction to the current turn. End the coordinator turn. If evidence has not appeared yet, leave verification pending for the next event. Never poll. The dispatcher verifies the effective profile from the exact turn context and records it for the reviewer. The worker may rely on the dispatch profile without checking the App database or asking for a second handoff. Never require a worker to bootstrap a permission check through the same broken sandbox. If the worker has already produced a matching verdict, process it once. An ended setup turn or stale checkpoint is not a verdict.
5. When the same worker ended without a verdict and the cause is resolved, resume that thread directly with the actual assignment and explicit settings. Persist the intent first. Deduplicate by repository, issue, revision, role, SHA, thread and triggering transition. Record the resulting turn ID and one recovery against this assignment across restarts. No extra setup loop. If a send is uncertain, reconcile before any further action. Use the separate recovery limit, never consume a review repair pass for administrative recovery.
6. Escalate once with evidence for unresolved access or identity, new scope, actual denial, contradictory effective permissions, or exhausted recovery. Preserve the candidate and claim. A notification, check result or repaired path can never lift a developer hold. All existing CI, independent verdict and owner acceptance gates still apply.

### Exact turn metadata check

Use this read-only check with the verified rollout path, assigned turn ID, independent review claim and configured profile. Validate the rollout belongs to the claimed App thread before reading. Missing evidence stays pending. Record only the outcome, IDs and compared metadata.

Run [review_context](scripts/review_context.py) from this policy checkout. Pass the path from thread/read with includeTurns false and the exact turn/start ID saved in the reviewer claim. Use the current issue record and registry, never a candidate-supplied script. A confirmed result permits continuation within the current authorization. A conflict closes the gate. An unconfirmed result does not revoke authorization or grant permission.

```python
from runpy import run_path
check = run_path(".agents/skills/dispatch-work/scripts/review_context.py")["review_context"]
result = check(thread["path"], receipt["id"], issue["reviewer"],
               registry["defaults"]["independent_review_permissions"])
```

## Independent reviewer permissions

Use `defaults.independent_review_permissions` from projects.json. This is a launch contract for the coordinator. The App does not read this registry itself.

1. Provision an isolated review worktree at the assigned SHA and a private, per-assignment review directory. Verify the directory is distinct from worker evidence and resolves beneath the assigned artifact root without symlink traversal. Supply the absolute approved plan and reference paths even if the plan is absent on the candidate branch. Check readability before handoff.
2. Explicitly set `approvalPolicy: "on-request"`, `approvalsReviewer: "auto_review"` and `sandbox: "workspace-write"` on both App thread/start and thread/resume. Verify the effective reviewer, sandbox, model and cwd in the response. An already loaded thread can return stale user routing and empty writable roots on resume. Never rely on inherited settings. If that occurs, require explicit turn overrides and verify them before technical work. If the model or worktree is wrong or overrides are unavailable, stop and return a configuration blocker.
3. On every turn/start, including retries, explicitly repeat the two approval fields, set cwd to the review worktree and send `sandboxPolicy` with type `workspaceWrite`, networkAccess false and writableRoots containing the absolute private review directory. Use ordinary sandbox commands first. Confirm the effective policy from the turn metadata and persist the settings with the issue record. For a previously manual thread, use a tool-free setup turn if needed to verify the effective permissions. If routing is still manual or the assigned directory is absent, stop before any action requiring approval and return a configuration blocker.
4. Routine scope covers inspecting the assigned candidate, approved read-only historical inputs and reference material, isolated tests and builds, local browser checks, private captures, reports and checkpoint writes, and one notification to the verified coordinator. Keep verified Git content unchanged. Use a private umask for evidence. Request automatic review for necessary sandbox exceptions, including App socket access. Never grant broad shell, Docker, network, credential, production or App administrative access. Never respond to an approval on the developer’s behalf.
5. Respect any denial and independently exhaust reasonable permitted alternatives before escalating. No manual fallback or repeated requests for the same permission. A scope expansion still requires developer authorization.

### Sandbox startup failure

A sandbox mount or pivot failure before command execution is an infrastructure error. It does not establish that a file is missing or that automatic review denied access. Under a verified automatic profile, request automatic review of the same narrow operation with `require_escalated` and a specific justification. Respect denials. Never change host permissions, disable sandboxing or use a manual approval fallback.

Only after a failed review launch, verify the plan, detached HEAD and private checkpoint write as part of the same review turn. Replace the stale blocker with an access-confirmed checkpoint only after those checks pass. Separate launch, access confirmed, candidate inspected and verdict. Do not mark an assignment in review from a launch receipt alone. If unable to persist or signal, put the blocker code and affected turn in the final status. On the next authorized event reconcile an ended turn without a current checkpoint as an interrupted handoff and release its active slot. Use the existing bounded infrastructure recovery budget, never reset an exhausted administrative or review budget. No polling.

## Worker notification protocol

1. At dispatch and every resume, pass the coordinator App thread ID from the verified assignment, the claim path, assigned worker role and thread, revision, checkpoint path and this protocol. Include it explicitly when the worker checkout has older instructions. Persist the recipient before dispatch. The launch receipt ends the coordinator turn. No monitoring other sessions, timers, watchers or scheduled wakeups. If one finding is blocked, finish every independent fix and check. Document the dependency and remaining gaps. Never claim a blocked gate passed. Run your own builds, tests and browser checks to completion, collect exit codes and diagnose failures. The prohibition on waiting applies to monitoring other chats and external CI. It does not apply to collecting results from your own commands.
2. On candidate, blocker, independent verdict or verification result, atomically save the compact checkpoint first. Use a unique stable transition ID for this outcome. Include the worker turn, role, issue revision, SHA where applicable, gate flags and evidence reference. Progress stays in the worker session. A required developer decision is a blocker.
3. Follow the [dashboard notification contract](references/notifications.md). Supply the trusted policy checkout's absolute sender command, correct issue and checkpoint path on every dispatch. Workers finish by writing the checkpoint atomically and requesting automatic review for the exact sender command from their worktree. No broad prefix or manual fallback.
4. Keep the receipt. Reconcile uncertain delivery by identity before resending. Reconcile ended turns and outstanding events before trusting running flags on every wake. Release stale slots and continue eligible work.

5. On wake, treat the notice as a hint. Under the issue lock reconcile the assigned checkpoint, worker and turn identity, revision, head, current holds and capacity. Ignore stale or processed IDs. Persist the transition and intended action before dispatch and recover by identity on interruption. Reconcile any other pending checkpoints once for concurrent notices. A callback may arrive before the sender's turn closes. Respect worker limits and end if no safe action is possible. Do not poll for termination, new work, approvals or CI.

## Compact checkpoint

Keep repository, issue/revision, role, owner, thread/turn, transition ID, state, PR, SHA, artifact reference, gate results, blocker code and next deadline. Record usage deltas when exposed. Persist each transition once. On restart reconcile outstanding claims and changed gates only. Suppress identical observations. Retain the full evidence with its author.

Use one implementer by default. Workers send a checkpoint only at candidate, blocker, agreed deadline risk or verification result. Give delegates the issue and policy links, scope limits and evidence destination. Send changes only on resume. Require confirmation of setup, fixtures, integrated data and rollback readiness where applicable before review.

## Dashboard release

Apply projects.json dashboard_release, [roadmap](../../../docs/issues/dashboard-release.md) and the current durable dashboard authorization on every transition. Ignore superseded #28 dispatch limits and old ready labels. Keep one assigned worker at a time. Preserve production and unrelated holds. End the model turn after handoff.

For a remote App daemon where the project list is empty, verify the registered host, repository root, default branch SHA and existing App worktree mapping. Use the same App server thread/start and turn/start in a distinct git worktree from verified main. Record the configured project ID separately from any returned App project ID. Check model, effort, title, cwd, turn ID and thread visibility. Stop on mismatched identity or uncertain ownership.

## Assignment and handoff

Count active implementation, repair and review workers against both caps. Start with one. Admit a second only after reconciling claims, checking both usage windows can preserve the reserve for both jobs, and documenting independent scope, files, dependencies and worktrees. Queue overlapping changes. Prioritize finishing active deliveries when slots compete. Serialize integration per project.

## Worker model trial

Use defaults.worker_model_trial and models in projects.json for each new or resumed assignment. Let active turns finish. Apply these defaults to the next turn even when the checkout, handoff or existing thread names a previous model.

- Select models.implementation (Sol High) for ordinary development, tests, UI work and repairs. Bounded, visual and complex implementation profiles use the same settings. Keep tests and corrections with the assigned owner.
- Select models.independent_review (Sol High) for every independent review and re-review, regardless of task size. Keep the reviewer independent and reuse their thread.
- Keep isolated simple tasks with clear, deterministic outcomes on models.simple_implementation (Luna High) or models.mechanical_implementation (Luna Medium). Keep reporting on Luna Low. Reserve models.difficult_debugging (Sol Extra High) for separately justified difficult root-cause analysis. Recover tooling problems without model escalation.

Check availability before launch. Pass the current model explicitly on thread start or resume and the model and effort on turn start. Use standard speed throughout. Clear any inherited Fast or priority selection. Verify effective settings against the new assignment, including the tier where exposed. Resolve mismatches before continuing. Never silently substitute a different profile or enable Fast. Preserve ownership, retry counts, capacity limits and historical turn metadata.

Record model, effort, speed, rationale and available usage evidence at existing handoffs. Compare similar deliveries by elapsed time, first-review acceptance, repairs and attributable usage. Label mixed-model work separately. No extra dispatches or polling for benchmarking.

## Worker instructions

At every dispatch or resume, identify the target checkout’s applicable repository skills from its AGENTS.md and skill descriptions. Give the worker their paths and any private verified setup or test reference. Include these instructions even for older checkouts. Use an explicitly supplied trusted same-project guide when the candidate predates it, checking compatibility at the assigned revision. Never import another project's environment or modify a review checkout to install a skill.

Tell workers to consult applicable local skills before probing tools, reuse verified procedures and check current scripts and CI when guidance is missing or stale. Skills confer no permissions. Implementers update or create a focused project skill when they verify a reusable missing procedure or fix an obsolete one within scope. Test changed commands and keep host paths and private inputs configurable. If edits are restricted, pass the correction to the project owner in the handoff. No extra checkpoint or mandatory skill change for routine work.

Give the worker the role, approved outcome, constraints, worktree, reference and evidence paths, acceptance checks and notification target. Keep registry reconciliation, permission metadata, retry accounting and worker allocation with the dispatcher. Pass the independent-work and local command completion rules explicitly, including on resume. Send the relevant role instructions and the notification contract.

The worker independently resolves local setup, path, toolchain, dependency, fixture, browser and test issues. Allow in-scope retries within budget without intermediate approval or coordinator involvement. The reviewer may correct their own setup and checks but must leave the candidate unchanged. Keep required review, privacy and release gates intact.

At handoff, store detailed evidence privately against the exact commit. Include acceptance results, test commands, UI comparisons where applicable, open risks and the PR. Notify once with the checkpoint reference. Escalate a technical blocker only after reasonable authorized alternatives fail.
