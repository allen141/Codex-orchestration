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
