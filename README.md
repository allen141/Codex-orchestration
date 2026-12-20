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

## Unraid worker execution

The project resides on the HDD array at `/mnt/user/codex-storage/projects/codex-orchestrator`. Keep registered repository checkouts under `/mnt/user/codex-storage/projects` and create each independent worker's Git worktree beneath `/mnt/cache/codex-workspaces`. The SSD holds active worktrees and worker authentication. Keep durable worker artifacts in `/mnt/user/codex-storage/artifacts` and orchestration state in `/mnt/user/codex-storage/state`.

Launch workers with the configured `execution.worker_launcher` in `projects.json`, passing the absolute worktree path followed by Codex CLI arguments. The launcher starts a disposable Docker container using the existing Node image and exposes only the selected worktree, its Git metadata, a dedicated artifact directory at `/artifacts`, and the persistent worker home. Authenticate that home with the existing Codex subscription before launching live workers. The worker container has Docker's default seccomp policy, no Linux capabilities, and no Docker socket.

The coordinator remains responsible for ready-issue eligibility, claims, scheduling, verification, and merge ownership.

## Coordinator defaults

The role-specific models, reasoning effort, polling intervals, worker limits and subscription reserve live in `projects.json`. Launch the coordinator on GPT-6.3-Astra with Persistent reasoning, standard subscription service, workspace-write permissions and automatic approval review. Use the existing app-server daemon so the thread and goal survive client disconnection. Begin by reconciling the durable issue records and GitHub state.

Use one worker at a time, keep 30% of both observed subscription windows available for interactive work, and pause new dispatch if headroom is unavailable. Pass the configured model and reasoning effort explicitly to each isolated worker (for example, `exec -m gpt-6.2-sol -c 'model_reasoning_effort="medium"'`). Choose the role based on the issue complexity. Reuse a worker session for repairs within the same issue; use independent sessions for review. Poll idle queues every five minutes and active CI every minute. Never enable paid fallback.

## Dashboard delivery

The [dashboard plan](docs/issues/dashboard.md) tracks the approved GitHub issues.
Start with [D01](https://github.com/allen141/Codex-orchestration/issues/1).
Before each dispatch, match the approved scope and `ready` event to the current
issue, check that its dependencies passed post-merge verification, and reconcile
the worker slot and both subscription windows. Keep the existing production
holds and safety monitoring in place throughout dashboard delivery.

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
