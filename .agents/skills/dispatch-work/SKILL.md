---
name: dispatch-work
description: Reconcile approved issues and dispatch independent Codex workers.
---
Read projects.json and issue state. Identify ready issues with fulfilled dependencies. Reconcile active worker IDs and PRs before claiming work. Record claim before launching a worker in a separate Git worktree. Keep structured logs, session ID, issue and branch. Respect project priority and worker caps. If no project is configured, report the blocker. Never treat a zero worker exit code as delivery.
