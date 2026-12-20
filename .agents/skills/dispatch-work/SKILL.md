---
name: dispatch-work
description: Reconcile approved issues and dispatch independent Codex workers.
---
Read projects.json and project AGENTS.md. Reconcile GitHub issues, PRs, worker sessions, and durable state before each dispatch or restart. Use the configured state root and atomic file updates with exclusive claims keyed by repository and issue number. Record issue revision, branch, worker/session ID, worktree, attempts, PR and evidence links. Recover existing ownership before starting any replacement.
Select explicitly developer-approved ready issues from enabled projects with satisfied dependencies, highest priority first. Respect global and per-project concurrency, interactive reserve and subscription limits. If capacity or ownership cannot be determined, pause new dispatch. Never buy additional capacity.
Fetch current main, create an isolated branch and Git worktree under worktree_root, and invoke worker_launcher with the worktree followed by Codex CLI arguments. Pass only the approved scope, project instructions, acceptance tests, and issue reference. Capture logs and artifacts under artifact_root. Workers implement and test changes and prepare a linked PR subject to repository rules. Workers cannot approve their own changes or merge.
Record process outcomes and reconcile PR state. A successful worker exit is only implementation evidence. Route completed candidates to verify-and-merge; return actionable failures with evidence up to max_attempts, then escalate on the issue with recommendation. Keep unrelated work moving.
