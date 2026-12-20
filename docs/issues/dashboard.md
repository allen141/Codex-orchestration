# Dashboard issue drafts · Revision 2

All seven issues are P0 drafts awaiting developer approval. Dependencies use local IDs pending publication. Keep monitoring read-only and optional. Use synthetic fixtures for tests. Commands below are acceptance targets to provide with implementation, run from dashboard/.

## D01 · Preserve issue and agent history in SQLite

Dependencies — none.

- Incrementally import coordinator and issue snapshots and timestamped orchestration logs. Preserve event time, source, project, issue, revision, PR, commit, session, run and attempt identifiers where available.
- Store stable agent run IDs, direct launcher type and ID, parent run ID, launch time and retry origin separately. Allow multiple feature and issue associations per run. Accept child events before parent events and retain unresolved links.
- Replaying logs across restarts creates no duplicate runs or events. Older records with missing launch evidence remain visible with unknown attribution. Keep raw transcripts and secrets out of the database.
- Retain structured events indefinitely. Roll capacity samples older than 90 days into daily summaries.

Verify with `python -m unittest tests.test_import` covering replay, legacy schemas, missing parents and rollups.

## D02 · Record launches and work milestones

Depends on [D01](#d01--preserve-issue-and-agent-history-in-sqlite).

- Record each dispatch and nested agent launch with the direct initiating actor (developer, coordinator, agent or unknown), child run ID, timestamp, role, attempt and inherited issue or feature context. Distinguish requests, confirmed starts, failed launches and terminal outcomes.
- Record retries as new attempts linked to the original run. Preserve the actual launcher even when a different coordinator later resumes monitoring.
- Emit queue, implementation, test, independent review, CI, merge, post-merge verification, blocker and capacity events. Support older readers and keep execution independent of dashboard availability.

Verify with `python -m unittest tests.test_events` including nested delegation, parallel siblings, retries and session handoff.

## D03 · Serve a read-only API on Unraid

Depends on D01.

- Package collector, FastAPI and static UI support in one Docker container. Mount sources read-only and persist SQLite separately on local SSD. Require no Docker socket, worker credentials or GitHub writes.
- Expose scoped state, history, capacity and agent relationships by project, feature and issue. Include evidence timestamps and distinguish stale or unknown values. Support ancestors outside a filter with limited context and deduplicate shared runs.
- Demonstrate restart recovery, health checks and clean shutdown without affecting orchestration. Document private access, rollback and measured idle resource use.

Verify with `python -m unittest tests.test_api` and `docker compose config`.

## D04 · Monitor agents and work from desktop and mobile

Depends on D03.

- Show active workers, queue order, blockers, decisions, review, CI and deployment status. Drill into role, model, elapsed time, last observation, revision, attempt, branch and PR.
- Refresh every 20 seconds without additional inference or GitHub requests. Surface stale data and preserve filters. Include empty and disconnected states.
- Keep all views read-only. Check narrow screens and keyboard access.

Verify with `npm run test -- overview`.

## D05 · Explore delivery history and subscription capacity

Depends on D02 and D03.

- Filter by time range, project, agent role and model. Show activity timelines, verified throughput, cycle and stage times, utilisation, retries, review outcomes, CI failures and blocked time.
- Show historical usage, reset times, worker limits, developer reserve and dispatch holds. Label aggregation and incomplete coverage. Exclude unknown durations from timing metrics and count each verified issue once across retries.
- Preserve historical runs after restart and expose issue and run details from timeline entries.

Verify with `npm run test -- history` including missing samples and duplicate attempts.

## D06 · Drill down from releases to issues

Depends on D03.

- Group projects by GitHub milestone, parent feature and sub-issue where available. Keep ungrouped issues accessible.
- Show scope and verified counts at each level, historical progress and links to issue details. Count unique issues only after project-specific post-merge checks pass.
- Handle missing hierarchy metadata and prevent circular navigation.

Verify with `npm run test -- projects`.

## D07 · Show who launched each agent for a feature or issue

Depends on D02, D04, D05 and D06.

- Open an expandable agent tree from a feature, issue, active agent or historical run. Feature scope includes all associated issues. Issue scope includes every associated run across sessions, including parallel work, nested agents, independent reviews, failed launches, retries and completed work.
- Label each edge with the actual launch relationship. Show the initiating developer or coordinator when recorded. Selecting a node reveals who launched it, its direct children, role, run ID, status, start and end times, attempt and linked issues or PRs. Separate assignment, takeover and retry links from launch relationships.
- Preserve multiple roots. Show missing evidence as “Launcher unknown”. Never infer parentage from timing, shared issues or role. Mark ancestors outside the selected scope, count shared runs once and safely flag cycles or missing parents.
- Support keyboard expansion and a mobile indented list. Keep selection and expansion stable during refresh. Historical trees remain accessible after coordinator restart.
- Acceptance fixture — a coordinator launches an implementer and independent reviewer. The implementer launches two helpers. A replacement coordinator retries one helper. Verify the original relationships, new launcher and separate retry link across two issues under one feature. Confirm an unrelated feature is excluded and a legacy orphan remains visible.

Verify with `python -m unittest tests.test_lineage` and `npm run test -- agent-tree` on desktop and mobile fixtures.
