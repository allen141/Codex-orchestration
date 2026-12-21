> Historical scope only. Automatic progression is suspended. Follow the [Phase 1 release](session-dashboard-plan.md) and projects.json.

# Read-only orchestration dashboard · Revision 3

The developer approved revision 3 of D01–D07. Release each issue with `ready` after its dependencies pass post-merge verification. If an issue is blocked, continue with other eligible dashboard work. Keep the dashboard optional and independent of orchestration.

Use synthetic test fixtures and validate the integrated dashboard with real Unraid and GitHub data. Run the verification commands from `dashboard/`.

## Developer verification for dashboard UI changes

Apply these checks to the views covered by the assigned issue. Keep the approved revision and linked issue as the scope of work.

- Before editing, confirm the CI toolchain (Python 3.12, Node 22 and npm), a working browser and a runnable fixture environment. Install Python dependencies from `requirements.txt` in an isolated environment and run `npm ci` in `ui/`.
- Supply the original mockup with the assignment and record its location. Compare the implemented views with it for layout, typography, spacing, navigation, status colors and information hierarchy. If the reference is missing, record the gap and request it before claiming fidelity. Continue functional verification.
- From `dashboard/` run `python -m unittest discover -s tests -v`. From `dashboard/ui/` run `npm test`, the issue-specific UI command and `npm run build`. Exercise the built UI against representative API responses including missing fields, zero values and unassigned sessions where applicable.
- Capture desktop and phone screenshots of each changed view using synthetic data. Verify keyboard access, readable content without clipping, preserved selection during refresh, and populated, empty, stale and disconnected states. Correct discrepancies and attach the final evidence to the candidate record with its commit.

## D01 · [Preserve issue and agent history in SQLite](https://github.com/allen141/Codex-orchestration/issues/1)

No dependencies.

- Incrementally import coordinator and issue snapshots and timestamped orchestration logs. Preserve event time, source, project, issue, revision, PR, commit, session, run and attempt identifiers where available.
- Store stable agent run IDs, direct launcher type and ID, parent run ID, launch time and retry origin separately. Allow multiple feature and issue associations per run. Accept child events before parent events and retain unresolved links.
- Replaying logs across restarts creates no duplicate runs or events. Older records with missing launch evidence remain visible with unknown attribution. Keep raw transcripts and secrets out of the database.
- Retain structured events indefinitely. Preserve detailed historical capacity samples indefinitely. Daily summaries may supplement the original samples.
- Discover existing and new Codex sessions on the single Unraid host, including orchestrator workers, Docker workers, CLI and IDE sessions. Import all available historical evidence on first startup and incrementally reconcile local sources every 20 seconds. Preserve unassociated sessions. Recover missed events after restarts and track source freshness.
- SQLite is the persistent query store for local job state, historical structured activity, hold intervals and synchronized GitHub metadata. GitHub is authoritative for issues, milestones, PRs and CI. Retain structured event history indefinitely, including detailed capacity observations. Task summaries and descriptions may be stored, but raw prompts, conversations and credentials must be excluded.
- Test first-run full import, discovery across session types, all-history retention, offline recovery, incremental checkpoints, and state/hold queries using synthetic fixtures and representative live data.

Verify with `python -m unittest tests.test_import` covering replay, legacy schemas, missing parents and rollups.

## D02 · [Record launches and work milestones](https://github.com/allen141/Codex-orchestration/issues/2)

Depends on [D01](https://github.com/allen141/Codex-orchestration/issues/1).

- Record each dispatch and nested agent launch with the direct initiating actor (developer, coordinator, agent or unknown), child run ID, timestamp, role, attempt and inherited issue or feature context. Distinguish requests, confirmed starts, failed launches and terminal outcomes.
- Record retries as new attempts linked to the original run. Preserve the actual launcher even when a different coordinator later resumes monitoring.
- Emit queue, implementation, test, independent review, CI, merge, post-merge verification, blocker and capacity events. Support older readers and keep execution independent of dashboard availability.
- Collect task, model, reasoning effort, elapsed time, last activity and lifecycle evidence for all discovered sessions. Maintain running, potentially stalled (five minutes without observed activity), terminated and unknown status, with explicit evidence and no automatic termination.
- Record hold start, cause, end and actor when known. Preserve history across coordinator replacement. Capture task usage and attribute per-agent estimates where possible, marking estimates and unavailable measurements. Emit both short-term and weekly usage and reset observations where exposed.
- Verify discovery and status transitions, independent interactive sessions, hold lifecycle and estimated usage across retries and handoffs.

Verify with `python -m unittest tests.test_events` including nested delegation, parallel siblings, retries and session handoff.

## D03 · [Serve a read-only API on Unraid](https://github.com/allen141/Codex-orchestration/issues/3)

Depends on [D01](https://github.com/allen141/Codex-orchestration/issues/1).

- Package collector, FastAPI and static UI support in one Docker container. Mount sources read-only and persist SQLite separately on local SSD. Require no Docker socket, worker credentials or GitHub writes.
- Expose scoped state, history, capacity and agent relationships by project, feature and issue. Include evidence timestamps and distinguish stale or unknown values. Support ancestors outside a filter with limited context and deduplicate shared runs.
- Demonstrate restart recovery, health checks and clean shutdown without affecting orchestration. Document private access, rollback and measured idle resource use.
- Use Python, FastAPI, SQLite and a React frontend. Run continuously in a dedicated auto-start Docker container on Unraid. Bind to the local network, with no dashboard login. Persist SQLite on SSD with no backup integration. Mount data sources read-only. Provision read-only GitHub access for metadata synchronization every five minutes.
- Expose a collection-only refresh operation that immediately requests both local and GitHub collection, coalesces concurrent requests, and reports progress/errors and last successful timestamps. Automatic collection continues on its normal schedule. No worker, issue, hold or infrastructure control operations.
- Set an idle RAM target below 256 MB with minimal idle CPU. Measure and document resource use. Merge-to-main CI automatically builds, deploys, health-checks and rolls back failed deployments. Deliver usable increments after each applicable merge. Verify real Unraid Codex sessions and GitHub data, recovery and rollback.

Verify with `python -m unittest tests.test_api` and `docker compose config`.

## D04 · [Monitor agents and work from desktop and mobile](https://github.com/allen141/Codex-orchestration/issues/4)

Depends on [D03](https://github.com/allen141/Codex-orchestration/issues/3).

- Show active workers, queue order, blockers, decisions, review, CI and deployment status. Drill into role, model, elapsed time, last observation, revision, attempt, branch and PR.
- Refresh every 20 seconds without additional inference or GitHub requests during automatic UI refresh. Surface stale data and preserve filters. Include empty and disconnected states.
- Keep all views read-only. Check narrow screens and keyboard access.
- Default landing page focuses on all active agents, including interactive sessions. Show current task, reasoning effort, elapsed time, last activity, lifecycle status, role and model. Include expandable unassigned sessions, with project/work context when present.
- Use dark-mode React UI. All views fully functional on phone and desktop with keyboard navigation. Highlight potentially stalled agents, approaching usage limits, failed checks and holds in the dashboard only.
- Show local and GitHub last successful collection independently, refresh progress and failures, and provide a Refresh button requesting immediate collection of both sources. Automatic UI refresh reads the local API every 20 seconds.

Verify with `npm run test -- overview`.

## D05 · [Explore delivery history and subscription capacity](https://github.com/allen141/Codex-orchestration/issues/5)

Depends on [D02](https://github.com/allen141/Codex-orchestration/issues/2) and [D03](https://github.com/allen141/Codex-orchestration/issues/3).

- Filter by time range, project, agent role and model. Show activity timelines, verified throughput, cycle and stage times, utilisation, retries, review outcomes, CI failures and blocked time.
- Show historical usage, reset times, worker limits, developer reserve and dispatch holds. Label aggregation and incomplete coverage. Exclude unknown durations from timing metrics and count each verified issue once across retries.
- Preserve historical runs after restart and expose issue and run details from timeline entries.
- Support today, 7, 30 and 90 days plus custom date ranges. Show short-term and weekly subscription utilisation and resets, including per-agent usage estimates derived from task usage, session/project/model attribution where measurable and clear estimate or unavailable labels.
- Show hold start, cause, end, actor when known and elapsed duration. Retain historical structured data indefinitely, including capacity samples. Summaries may supplement detailed history.

Verify with `npm run test -- history` including missing samples and duplicate attempts.

## D06 · [Drill down from releases to issues](https://github.com/allen141/Codex-orchestration/issues/6)

Depends on [D03](https://github.com/allen141/Codex-orchestration/issues/3).

- Group projects by GitHub milestone, parent feature and sub-issue where available. Keep ungrouped issues accessible.
- Show scope and verified counts at each level, historical progress and links to issue details. Count unique issues only after project-specific post-merge checks pass.
- Handle missing hierarchy metadata and prevent circular navigation.
- Show GitHub milestones, features, completed and remaining issues, and blocked work, with scoped progress and links. Synchronize authoritative GitHub metadata via the collection service. Show freshness and gracefully handle GitHub outages. Verify GitHub issue states alongside independently verified completion counts.

Verify with `npm run test -- projects`.

## D07 · [Show who launched each agent for a feature or issue](https://github.com/allen141/Codex-orchestration/issues/7)

Depends on [D02](https://github.com/allen141/Codex-orchestration/issues/2), [D04](https://github.com/allen141/Codex-orchestration/issues/4), [D05](https://github.com/allen141/Codex-orchestration/issues/5) and [D06](https://github.com/allen141/Codex-orchestration/issues/6).

- Open an expandable agent tree from a feature, issue, active agent or historical run. Feature scope includes all associated issues. Issue scope includes every associated run across sessions, including parallel work, nested agents, independent reviews, failed launches, retries and completed work.
- Label each edge with the actual launch relationship. Show the initiating developer or coordinator when recorded. Selecting a node reveals who launched it, its direct children, role, run ID, status, start and end times, attempt and linked issues or PRs. Separate assignment, takeover and retry links from launch relationships.
- Preserve multiple roots. Show missing evidence as “Launcher unknown”. Never infer parentage from timing, shared issues or role. Mark ancestors outside the selected scope, count shared runs once and safely flag cycles or missing parents.
- Support keyboard expansion and a mobile indented list. Keep selection and expansion stable during refresh. Historical trees remain accessible after coordinator restart.
- Acceptance fixture — a coordinator launches an implementer and independent reviewer. The implementer launches two helpers. A replacement coordinator retries one helper. Verify the original relationships, new launcher and separate retry link across two issues under one feature. Confirm an unrelated feature is excluded and a legacy orphan remains visible.
- Provide a global tree and entry points from projects, features, issues, sessions, active agents and historical runs. Include interactive CLI and IDE sessions even without GitHub association, and group unassigned sessions accessibly.
- Agent detail includes the timeline, current task, last activity, launcher and children, model, reasoning effort, lifecycle status and linked GitHub work. Preserve evidence-backed relationships across all restarts/retries. Test unrelated interactive roots and unassigned trees as well as feature scope. All views dark-mode, mobile-functional and read-only.

Verify with `python -m unittest tests.test_lineage` and `npm run test -- agent-tree` on desktop and mobile fixtures.
