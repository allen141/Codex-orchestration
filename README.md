# Codex Orchestrator

A persistent Codex session coordinates approved GitHub work across projects. The initial implementation is a persona and skills operating on an always-on Linux node.

## Start
Register repositories in projects.json, establish project branch protection and review gates, then open this directory in Codex. Ask the agent to inspect configuration and begin a persistent goal. A separate planning chat may publish issues marked ready. The orchestrator owns delivery from that point.

The starter does not automatically start a worker or merge code until a project has been registered and its policies defined.

## Milestones
1. Register a pilot project and verify issue and PR access.
2. Deliver a ready issue through an isolated worker, independent review, CI, and protected merge.
3. Test worker interruption, duplicate issue discovery and post-merge repair.
4. Add durable process supervision and a second project; test shared capacity and mobile escalation.

## Codex App worker execution

New implementation and independent review workers launch as Codex App threads in their registered project, each in an App-managed isolated worktree. Register the App project ID and host ID in `projects.json` and validate the mapping before dispatch. The coordinator records the thread, worktree, issue, PR and verification evidence in durable state. Use [worker notifications](.agents/skills/dispatch-work/SKILL.md#worker-notification-protocol) to resume the existing coordinator through the App. Once the merge and project-specific post-merge checks pass, automatically archive the delivery's worker threads, keeping their history and IDs available. Blocked and active threads stay visible.

Keep registered repository checkouts under `/mnt/user/codex-storage/projects`, durable worker artifacts in `/mnt/user/codex-storage/artifacts` and orchestration state in `/mnt/user/codex-storage/state`. Existing Docker workers continue with their original session and worktree ownership; the legacy launcher configuration remains for their recovery. The coordinator remains responsible for ready-issue eligibility, claims, scheduling, verification, and merge ownership.

Routine independent review work is preauthorized. The coordinator must apply the [reviewer permission profile](.agents/skills/dispatch-work/SKILL.md#independent-reviewer-permissions) on creation and resume. The only additional writable location is the assigned private review folder. Sandbox exceptions use automatic review.

Within an active assignment, [bounded administrative recovery](.agents/skills/dispatch-work/SKILL.md#administrative-recovery-before-escalation) verifies App turn metadata and resolves routine handoff errors with the existing worker. Developer holds and safety gates take precedence.

## Coordinator defaults

The role-specific models, reasoning effort, notification rules, worker limits and subscription reserve live in `projects.json`. Launch the coordinator on GPT-6.3-Astra with Persistent reasoning, standard subscription service, workspace-write permissions and automatic approval review. Use the existing App server. End the coordinator turn after handoff without an active continuation goal. Begin by reconciling the durable issue records and GitHub state.

Start with one worker. The global and dashboard ceilings are two active workers, including reviewers. Use a second slot only for independent work with confirmed ownership and enough capacity to preserve 30% of both subscription windows. Respect lower project caps. Pause dispatch when headroom is unknown. Pass the configured model and effort explicitly. Reuse a worker session for repairs within the same issue; use independent sessions for review. Do not monitor other chats or wait on external CI. Workers collect their own command results and complete unaffected checks before reporting a blocker. Workers explicitly wake the coordinator on results and blockers. If a worker crashes before sending, a developer message can trigger recovery. Use the [notification contract](.agents/skills/dispatch-work/references/notifications.md) for handoffs and pending CI. Never enable paid fallback.

## Worker model trial

Use standard speed on new and resumed assignments. Keep Fast and priority service off. The trial changes the worker defaults in `projects.json` and leaves the coordinator and planner unchanged.

| Assignment | Model | Effort |
|---|---|---|
| Implementation, tests, visual work and repairs | Sol | High |
| Independent review and re-review | Sol | High |
| Simple standalone tasks | Luna | High |
| Mechanical edits with deterministic checks | Luna | Medium |
| Status reporting | Luna | Low |
| Separately justified difficult debugging | Sol | Extra High |

Compare similar deliveries on elapsed time, first-review acceptance, rework and attributable usage. Separate mixed-model issues from single-model comparisons.

## Worker autonomy

The dispatcher supplies the assignment and authorized environment. Implementers and reviewers independently troubleshoot routine failures, choose permitted tools and verify their own results. A reviewer leaves the candidate unchanged. Keep retries local and notify the coordinator only for the requested handoff or an unresolved blocker. Permission checks and dispatch records belong to the dispatcher.

## Repository skills

Each project owns its setup, run, test and troubleshooting instructions in `.agents/skills/<name>/SKILL.md`. Link them from that project's AGENTS.md. Keep scheduling, handoffs and release rules in orchestration policy. This repository also hosts an application, so its [dashboard development skill](.agents/skills/dashboard-development/SKILL.md) applies to dashboard work only. Keep machine-specific paths, credentials, sample identifiers and private evidence out of shared guides.

## Candidate handoff

The developer worker owns environment setup, implementation, testing, self-review and corrections. Hand off one candidate with the exact commit, acceptance checklist, test results and relevant browser evidence. The coordinator handles notified milestones and blockers. Run CI alongside independent review and reuse the independent reviewer for the issue when available. Each changed commit needs a fresh verdict and current checks.

Target one initial implementation and review with at most one routine repair round. Track first-review approvals, additional rounds and time to verified merge over the last five deliveries. Use the following schedule for outstanding findings.

## Review repairs

Reviewers classify each finding by impact and report evidence against the current commit.
The coordinator reads `review_repairs` in `projects.json` and asks the implementation
worker to fix all eligible findings in one pass. The current dashboard roadmap defers optional Low polish and always blocks on unmet acceptance criteria.

| Fix pass | Repair automatically | Track separately if still open |
| --- | --- | --- |
| 1 | High, Medium, Low | None |
| 2 | High, Medium | Low |
| 3 | High | Medium, Low |

Initial implementation and infrastructure recovery have separate attempt counts.
After each fix, independently [recheck the findings and affected behavior](.agents/skills/verify-and-merge/SKILL.md#targeted-repair-recheck) on the new commit and verify current CI. Project limits take precedence over this schedule. The original #28 pilot is historical. Dashboard roadmap work has a three-pass ceiling. A High finding
remaining after pass 3 pauses the affected delivery for the developer. Open or
reuse a linked issue for every other unresolved finding without granting readiness.
Required acceptance criteria, review, CI and branch protections always apply.

## Dashboard delivery

The [approved dashboard roadmap](docs/issues/dashboard-release.md) supersedes the private-only #28 pilot. Only the enumerated dashboard revisions may progress. The [session dashboard plan](docs/issues/session-dashboard-plan.md) remains the design reference. Legacy issues and other repositories are held.

The [Dashboard workflow](.github/workflows/dashboard.yml) runs on pull requests,
merge groups and pushes to `main`. Protect `main` with a pull request rule,
block deletion and force pushes, and require `dashboard-tests` on the current
commit. Use the protected merge path after independent review. A new commit
requires fresh review and checks.

Run `python -m unittest discover -s tests -v` at the repository root to check
registration and the release plan. Starting with D01, put dashboard code and
tests in `dashboard/`. CI discovers Python tests in `dashboard/tests/` and
runs the UI suite with `npm ci` and `npm test` when the package is present.
Run the issue-specific commands in the plan as well. The setup workflow has
read-only repository access. Deployment and rollback verification belong to
the authorized service rollout in D03.
