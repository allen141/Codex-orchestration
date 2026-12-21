# Autonomous development across projects

Draft 0.2 · Requirements and pilot acceptance tests

The developer owns intent, priority, and exceptions. Once the developer releases a defined feature for execution, the system owns delivery through verification on main, even after the planning chat closes. The developer can intervene at any time.

## Operating model

One coordinator allocates capacity across projects. Each project owns its repository rules, review policy, merge queue, and health checks. The 24/7 Linux host is the proposed execution location. GitHub Issues is the proposed work record. Equivalent trackers are acceptable.

| ID | Requirement | Observable acceptance condition |
|---|---|---|
| R1 | Conversational intake | From a broad goal, the agent clarifies scope, explores edge cases, and proposes independently testable tasks. The developer can revise the proposal in chat. |
| R2 | Explicit handoff | The agent publishes a versioned issue with acceptance criteria, exclusions, dependencies, priority and verification steps. A draft never dispatches. One deliberate release authorizes routine work through merge. |
| R3 | Event-driven dispatch | On a developer request or worker notification, reconcile ready work, check dependencies, claim each task once and start isolated workers. End the turn after handoff without polling or waiting. Duplicate events and restarts never create competing owners or duplicate PRs. |
| R4 | Shared capacity | A single scheduler applies project priorities, configurable shares, concurrency caps and a reserve for interactive work. It records allocation decisions and pauses new dispatch near usage limits. |
| R5 | Independent gates | Each project defines required reviews and CI jobs. Reviewers are separate from the author. Missing, stale or failing evidence prevents merge. A new commit invalidates affected checks. |
| R6 | Automated repair | Findings return to a worker with failure evidence. Repairs trigger fresh checks. Repeated failures escalate after a configured retry or spending limit. |
| R7 | Project merge owner | One merge agent per project coordinates integration against current main, obeys branch protections, and merges eligible changes without routine developer action. |
| R8 | Post-merge recovery | Check the resulting main commit and configured health signals on authorized events. On regression, hold affected merges, create a linked incident and dispatch repair. Reopen the queue only after recovery is verified. |
| R9 | Developer escalation | Send a concise decision request with impact, evidence, options and recommendation. A response resumes the affected work. Unrelated tasks keep running. |
| R10 | Phone access | From a phone, inspect priorities, status, usage, reviews and blockers, respond to decisions and pause work. Prefer the ChatGPT app. Record any actions requiring another app. |
| R11 | Traceability | From a feature, locate tasks, attempts, diffs, review verdicts, CI results, merge commit, recovery work and outstanding decisions after restart. |
| R12 | Developer ownership | Before implementation the worker verifies the toolchain and test inputs. Before review it supplies a checklist linking each criterion to evidence on the candidate commit, including browser evidence for UI work. |
| R13 | Review continuity | An independent reviewer reviews the initial candidate fully and checks each repaired head against the findings, affected behavior and remaining gates. Record the reason for any renewed full review. The coordinator records reviewer changes, repair passes and reasons for extra rounds. |
| R14 | Milestone supervision | The coordinator handles verified candidates, blockers and integration. Internal worker edits and test retries require no coordinator handoff. |
| R15 | Efficient implementation | Record the selected registry profile, effort, speed and rationale for each initial or resumed implementation, debugging, repair and independent review turn. Compare attributable usage across the whole verified delivery, including review and repairs. |

## Proposed operating defaults

- A developer-controlled Ready transition approves a specific revision. Agents can subdivide within scope. Material scope changes require a new decision.
- The scheduler uses weighted shares of available capacity. Unused capacity can be borrowed. Repairs to broken main take precedence. Reserve capacity for the developer. No automatic paid fallback.
- Merging and running configured checks are in scope. Production deployment, destructive recovery and automatic reverts require explicit project policy.
- Each project defines the post-merge checks and observation period that establish completion. A green PR alone is insufficient.

## Pilot scenarios

1. Release one feature in each of two projects, then close the planning chat and desktop client. Both must progress on Linux without another prompt.
2. Deliver the same event twice and restart the coordinator during implementation. Confirm one owner and one PR, with previous evidence preserved.
3. Fail a reviewer check and a CI job. Verify the original commit cannot merge, fixes are attempted, and the corrected commit receives fresh evidence.
4. Submit two changes that pass separately but conflict when combined. Verify the second is retested against the merged first change.
5. Simulate a regression after merge. Verify the project pauses integration, opens linked repair work and confirms recovery while the other project continues.
6. Simulate low subscription headroom. Verify dispatch slows or stops, priority and reserve rules are visible, and no paid fallback starts.
7. Force a human-only decision. Answer from the phone and confirm execution resumes exactly once. Repeat with the desktop client offline and record which mobile paths remain available.
8. Start a UI assignment without npm. Verify setup recovers in an isolated environment or records a blocker. Require desktop and mobile evidence before visual sign-off.
9. Run two independent assignments within capacity. Simulate overlapping changes or insufficient reserve and verify the second assignment waits. Serialize integration and revalidate any changed head.
10. Return multiple review findings together. Verify one developer turn addresses the batch, the same independent reviewer checks the new commit and the report distinguishes repair from integration-only review.
11. During the trial verify Sol High for routine implementation, visual work, complex changes, resumed repairs and independent review. Verify Luna for a simple task. Check standard speed on fresh and resumed threads, including a reviewer previously on Luna. Recover missing tools without changing models.

## Evaluation rule

Record each requirement as demonstrated, configurable, requires integration, or unsupported. A feature description alone does not count as a passed pilot. Prioritize unattended delivery and recovery over interface preferences.
