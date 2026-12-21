# Dashboard implementation plan and first issue draft

The historical pilot below records the original approval boundaries. [Dashboard release revision 1](dashboard-release.md) now governs execution, including live work and rollout.

**Revision 2 · P0 · Planning only · December 2026**
No release, dispatch, queue change or production action is authorized by this document.

[Approved session replay](https://codex-flightdeck-replay-8271.decentmagnolia3.chatgpt.site) · Sites version 1 · source `a91c380425a52ca994b6c980aff955cf50b8808b`

## Product decision

Within 30 seconds on a phone or desktop, the owner should be able to identify delegated work, distinguish the coordinator and interactive chat, see the latest evidence of progress, understand what is held and why, and tell what was actually released. Every displayed fact should have a timestamp and an inspectable source. A missing source must be visible.

Use the replay for layout, visual hierarchy and navigation. Its summaries were edited for readability. Its counts and labels require independent checks against the original records. Retain the three rows at the first checkpoint and distinguish **one delegated worker** from the other two active sessions. Label the six historical completions as recorded engineering checks. Neither count represents six accepted features or three developers.

## Architecture for every phase

The dashboard reads existing Codex data directly through its API. **No additional database or ingestion service.** This applies to the historical preview, live views and release. Do not depend on the legacy dashboard database or collector, start a background importer, maintain a second event history or add scheduled synchronization. Leave existing production resources untouched during the pilot.

1. **Read on demand.** When a view opens or refreshes, the API queries the relevant threads, turns and items in the existing Codex databases. Use a small compatibility layer for the observed `state_5.sqlite` and `thread_history_1.sqlite` schemas. Open them read-only with short transactions and bounded waits. Respect concurrent Codex writes and WAL visibility. Never force a checkpoint, create indexes or change source settings.
2. **Fill specific gaps.** Read only relevant portions of existing `sessions/` and `archived_sessions/` JSONL files for delegation, progress, lifecycle or usage evidence missing from the databases. Bound reads by selected threads, time range and page size. Avoid scanning the full archive on refresh. Use existing orchestration records for ownership, holds and deployments, and read GitHub metadata only where needed for corroboration. No AI calls are required.
3. **Return a minimal view.** Allowlist display fields on the server. An optional size-limited, short-lived in-process memory cache may reuse sanitized results. Key entries by authorized scope, filters and replay cutoff. Show the original observation time. Restart must work with an empty cache. No disk cache, persisted cursor or external cache service.
4. **Respect evidence limits.** If a source is busy, inaccessible, incompatible or missing, label affected fields stale or unavailable and keep independent views usable. Show coverage gaps when records have expired or been overwritten. Any future persistence proposal requires separate developer approval and evidence of an unmet need.

## Before dispatch

1. Preserve the current pause. The checked-out `projects.json` at `f41fb73` orders automatic D01–D07 progression. The proposed lightweight rules at `f68d337` still prioritize the old recovery and reference the earlier mockup. Review the coordinator boundary from that branch, replace both stale priority instructions in the execution policy and reconcile the running goal, hold, issue ownership and queue. Verify a dry selection returns no work while paused, then only the explicitly released issue. Never inherit permission from old ready labels.
2. Confirm main, production image, last healthy backup and release hold. Last recorded production was `e4d3a35` after rollback from `f41fb73`. Keep [History #5](https://github.com/allen141/Codex-orchestration/issues/5), [availability #26](https://github.com/allen141/Codex-orchestration/issues/26), [Projects PR #23](https://github.com/allen141/Codex-orchestration/pull/23) and [hierarchy #7](https://github.com/allen141/Codex-orchestration/issues/7) held. The proposed exception covers an isolated preview only. Confirm isolation from production deploy triggers before any push.
3. The developer approves a specific revision and explicitly releases only that issue with `ready`. The coordinator checks capacity and ownership, preserves the 30% reserve and disables paid fallback. If access, isolation, reference materials or ownership cannot be established, report the specific gap before implementation.

## First issue draft · Reproduce Overview from historical Codex sessions

**P0 · Revision 2 · Depends on the dispatch steps above.** Follow-up to [Overview #4](https://github.com/allen141/Codex-orchestration/issues/4). This issue delivers a runnable private preview with real historical inputs. It can be accepted independently of deployment. No production migration, new telemetry, chat summarization service, orchestration redesign or additional feature pages.

### One path through the product

- Capture the replay at 1440×900 and 390×844. Save reference captures, version, clock and sample identifiers in a restricted evidence location accessible to the implementer and reviewer. Use the original layout and styles where practical. Keep navigation order, and clearly mark deferred destinations in preview. Preserve existing working routes.
- Run the private preview against the original host records through the direct read path with a fixed UTC cutoff. Include active and archived sessions and the paused screenshot case. For repeatable tests only, use minimal sanitized examples with event order, roles and stable pseudonymous keys. The preview must work without an export or import step. No raw chat files, full prompts, credentials, tool output, internal reasoning or machine paths in Git, the browser, screenshots or a hosted fixture.
- Reuse the existing API and UI where appropriate. Feed the same session interpretation and rendering code from a fixed clock in preview and later from live observations. Do not import the replay's precomputed rows, future end times, hand-written progress text or expected counts as runtime answers. Apply the cutoff to every source before computing status, elapsed time or counts. Ignore later completions, archive flags and present-day GitHub state when replaying earlier work. If only a later state snapshot exists, mark the earlier value unavailable.
- Render the first complete Overview and working details as soon as one checkpoint works. Show the owner the paired views before adding scope. Source details should show the role, assignment, last safe update, timestamp and associated issue or PR where established. Keep personal chat content private by default. A safe title and operation category are preferable to exposing arbitrary message text.

### Data rules

| Question | Primary evidence | Failure behavior |
|---|---|---|
| Who is this? | Codex thread ID, source, name and explicit dispatch links | Exclude Guardian reviews before counting. Keep unassigned chats separate. Never join solely by matching timestamps or title. |
| Is it active? | Latest turn by thread and event order, start, observed progress, terminal status, archive and source freshness | Prefer explicit failure or abort over a generic completion. Supersede older open turns. With stale or contradictory evidence show unconfirmed separately. Silence alone cannot prove a stall. |
| What is it doing? | Assignment or delegation input, later scope changes, latest allowed commentary or operation | Show observed time. Use an approved short label or unavailable. Never fabricate progress percentages. |
| What happened? | Final response, command result, current-commit review and CI, merge, deployment and rollback evidence | Separate worker report, engineering checks, release and product acceptance. A later rollback supersedes a deployment. |
| What is waiting? | Last recorded queue, ownership, dependencies and explicit holds | Count unclaimed eligible issues only. Keep held work separate and date the snapshot. |
| How much capacity remains? | Recorded account window, observation time and reset | Only show reported windows. Shared usage cannot establish per-issue cost. |

Treat local Codex schemas as version-dependent. Reconcile observations across sources by identity and timestamp, since separate reads can see different moments. Deduplicate by thread, turn and item identity across archive moves. Keep a last successful observation time. Missing data must never masquerade as a healthy zero.

### Acceptance checks

An independent reviewer records expected results from source events before comparing the UI. Freeze UTC at each instant, exclude events after it and open the corresponding replay selection. Check counts, identities, labels, elapsed time and the last update. One-minute rounding is acceptable for elapsed time. The following expectations cover the scoped replay sessions only.

| UTC | Expected open sessions | Evidence to check |
|---|---|---|
| Dec 20, 20:24:30 | Repair worker, coordinator, retrospective chat | One delegated worker. SQLite test update at 20:24:07. Six recorded checks, zero unclaimed, #6 held, weekly usage 14%. |
| Dec 20, 23:49:30 | Recovery worker, coordinator, interactive oversight | Backup checks reported at 23:48:19. No independent approval yet. #5 and #6 held. Weekly usage 16%. |
| Dec 20, 23:58:30 | Independent reviewer, coordinator, interactive oversight | Recovery worker ended at 23:52:30. Reviewer began at 23:52:56. No double count. Backup checks at 23:58:11. |
| Dec 21, 00:03:00 | None | Rollback approved, forward release held, History undelivered. Last interactive turn ended at 00:02:44. |

- [ ] **Direct access.** Start the isolated preview with no dashboard data volume, collector or import process and read-only source access. Open all four checkpoints. Restart with empty memory and repeat. Compare the rendered results and inspect process and file activity to confirm no dashboard store, source writes or background ingestion. Leave production running unchanged.
- [ ] **Bounded reads.** While Codex is writing, refresh Overview and inspect the read operations for scoped queries and bounded file access. Simulate an unavailable source in isolation. Verify the UI distinguishes stale data from zero active workers and recovers on refresh without reimporting anything.
- [ ] **Reference comparison.** At both sizes, open each checkpoint and compare paired captures for navigation, four metrics, agent rows, completion chart, activity, queue, usage, typography and responsive order. Record deviations explicitly. Verify every visible control by keyboard and touch, readable focus, details, close and no clipping. Source-string assertions cannot pass this check.
- [ ] **Accuracy.** Reconcile each row of the table manually to the independent record and automate the same expectations against rendered output. Replay with all later events removed. Results must stay unchanged. Verify the five-hour meter is unavailable, zero elapsed stays zero and activity ordering is correct.
- [ ] **Regression.** Replay the two Guardian threads at 00:13:21 and 00:13:25 with the historical #4 and #20 records. None adds an active worker. Check the superseded D04 open turn, an error-bearing completion, interruption, duplicate archive event, missing Codex database, unsupported schema and stale source. Verify the correct state in the UI for each.
- [ ] **Unseen evidence.** Reviewer selects a separate historical interval omitted from implementation examples. Compare against time-bounded source records. Inspect the browser payload for excluded content. Any false worker, wrong release claim, leaked private text or missing reference blocks acceptance.
- [ ] **Usefulness.** On both viewports the owner can answer the opening questions without consulting logs. Record separate data, design and owner verdicts with the candidate SHA. Stop for the owner's decision before live integration.

### Verification and handoff

Use Python 3.12, Node 22, npm and a working browser. In an isolated environment run the following existing checks once on the candidate and rerun affected checks after edits. Validate against the deployed SQLite version as well. The worker supplies a repeatable replay command and browser assertions with the candidate. The current package has no dedicated Overview script.

```sh
cd dashboard
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
cd ui
npm ci
npm test
npm run build
```

## Lightweight execution agreement

- One implementation owner in a separate worktree, using the current registry trial profile (Sol High at standard speed). Own setup, source mapping, rendering, checks and corrections. Reuse the same independent reviewer across revisions. No worker approves their own change.
- Coordinator reads scheduling, capacity, gate results and evidence links only. No transcript review, debugging, log inspection, repeated status requests or model calls when state is unchanged. Send one short update at first view, candidate, blocker or decision. Include issue, owner, SHA, result, evidence reference and next decision.
- For the pilot, aim for the first paired captures within 60 minutes of dispatch. If missed, explain the obstacle and smallest useful next step before expanding work. After one consolidated repair round, pause for an explicit decision if significant findings remain. Never waive checks to meet a target.
- At handoff record time to first view, elapsed time to acceptance, uncached input plus output by role including rework, coordinator share, first-review verdict and repair count. Flag unknown attribution. Report subscription headroom separately. Use the pilot to decide whether to continue.

## Later increments, each separately approved

1. **Private live Overview.** Use the same API with the current clock. Refresh on demand or at a documented interval while the page is visible. Stop refresh requests when the page closes. Observe a known idle → start → progress → end → archive sequence, plus a real handoff. Verify changes appear within two documented refresh intervals including cache expiry, stable selection, stale behavior, restart and no duplicates. Compare with the owner’s actual chat list.
2. **Useful drill-downs.** Add Agents and History first if the owner needs more than Overview. Reconcile one verified merge, one held candidate and one rollback to independent records. Add Projects and Capacity only against demonstrated decisions. Reassess #23 before reuse. Keep hierarchy and speculative analytics deferred.
3. **Controlled release.** Require a separate release decision resolving #5/#26 and the main/production mismatch. Verify the exact release candidate on an isolated copy with representative data, concurrent dashboard reads and normal Codex writes, health, data preservation and a rehearsed rollback. Preserve protected review and `dashboard-tests` on current SHA, repeat required checks on merged main, then verify deployed image, direct read-only access, real session accuracy, freshness and health on Unraid. Confirm the new dashboard runs independently of legacy storage and collection. Preserve the previous deployment and its data for rollback. On failure hold promotion, use the agreed rollback and record the actual outcome. Never mark delivery complete on a merge alone.
