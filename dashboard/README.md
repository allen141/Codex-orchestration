# Dashboard history collector

## Private historical preview

The historical preview is a separate, temporary read-only process. Record the
original reviewed commit and the exact candidate commit separately. From a clean
checkout of the candidate, build `dashboard/ui` with Node 22 (`npm ci`,
`npm test`, `npm run build`) and install `dashboard/requirements.txt` in an
isolated Python 3.12 environment. Keep the commit, build hashes and evidence
in the assignment's private handoff.

Use only the approved four-thread allowlist, native SQLite metadata and history
files (including existing WAL/SHM sidecars), and selected historical assignment
and audit records. Mount the input and build files read-only. Prepare a private
configuration with absolute paths to those files and the matching UI build.
Use an isolated runtime without a legacy database, projection, collector,
credentials, or external network access. For an already authorized loopback
arrangement on the preview host, the process command is:

```sh
env -u GITHUB_TOKEN -u GITHUB_TOKEN_FILE -u GITHUB_REPOS \
  HISTORICAL_PREVIEW=1 LIVE_OVERVIEW=0 \
  HISTORICAL_THREAD_IDS="${HISTORICAL_THREAD_IDS:?}" \
  CODEX_STATE_DB="${CODEX_STATE_DB:?}" \
  CODEX_HISTORY_DB="${CODEX_HISTORY_DB:?}" \
  DASHBOARD_STATE="${DASHBOARD_STATE:?}" \
  HISTORICAL_ORCHESTRATION_RECORDS="${HISTORICAL_ORCHESTRATION_RECORDS:?}" \
  DASHBOARD_UI_DIST="${DASHBOARD_UI_DIST:?}" \
  DASHBOARD_DB=/nonexistent/legacy.sqlite \
  DASHBOARD_SOURCE_DB=/nonexistent/projection.sqlite \
  "${PREVIEW_PYTHON:?}" -B -m uvicorn api:app --app-dir dashboard \
  --host 127.0.0.1 --port "${PREVIEW_PORT:?}" --workers 1
```

### Automated private access verification

Use an authorized automation-controlled browser outside the preview's internal
network. An approved existing private forwarding route may be used, or create a
temporary isolated test route. For example, run the preview on a dedicated
internal container network, and a temporary authenticated HTTP forwarding
process attached to that network and a second, dedicated internal client
network. The forwarding process targets only the historical preview and
accepts only the authorized test client. Use a fresh test-only authorization
value scoped to the route, keep it out of logs and source control, and mount no
personal credentials. Attach the browser only to the client network. Do not
publish any host ports or attach either network to production. A separate
browser context on the client network without authorization must receive a
denial from the forwarding endpoint, including for direct API requests.

When using the container arrangement, bind the API inside its dedicated
network rather than to host interfaces. Keep both networks internal and remove
only the created containers and networks after the test. Record exact private
route configuration and commands in the restricted handoff. Historical mode
limits the HTTP surface to the entry page, built assets, replay API, scoped
Agents drill-down (`GET /api/direct/agents`), view mode and read-only health.
It takes precedence over an inherited live mode flag, including for the Agents
route regardless of its query parameters. It rejects live/legacy APIs and
write methods, and uses `Cache-Control: no-store`.
The private route is responsible for client authorization.

1. Record the original reviewed SHA and candidate SHA, build hashes, authorized
   client network membership, route, browser version and UTC time privately.
   Verify served HTML and assets against the exact candidate build. Check the
   historical health response, mode, and direct preview URL through the private
   route. Record unauthorized denial separately from authorized success.
2. At 1440×900 and 390×844, select each of the four presets and open and close
   available safe source details. Use keyboard on desktop and touch emulation
   on mobile. Check navigation and layout, submit an independently selected
   custom UTC cutoff within range, and return to a preset. Compare scope,
   counts, roles, operations and observations against time-bounded sources.
   Include the empty checkpoint and unavailable data where applicable.
3. Confirm out-of-range replay is rejected, live and legacy APIs and refresh
   writes return 404, and responses contain only the scoped historical data.
   Confirm read-only mounts, absence of legacy persistence or collection,
   and failure of unauthorized access. Check that the browser cannot use a
   direct backend alias and that no public listener was created.
4. Record paired reference/candidate captures, browser settings and outcomes,
   and sanitized response and route evidence privately. Verify cleanup of the
   temporary route, preview and client resources. If access fails, retain
   evidence and report the specific unmet gate.

Automated desktop and mobile-emulated checks satisfy the revision 2 client
requirement when the authorized private route and denial checks are proven.
Personal device testing and sign-off are optional. An isolated container-only
alias or screenshot is insufficient. Deployed-version access is verified
separately during the integrated release, after protected merge and rollout.

## History collector setup

Run from `dashboard/` with Python 3.8+ and SQLite 3.25+ (standard library).
Use a dedicated database on local SSD, outside the input trees. Mount the input
directories read-only. The collector has no orchestration, Docker or GitHub
client and requires no credential files.

```sh
python -m history --database /data/history.sqlite \
  --state /mnt/user/codex-storage/state \
  --artifacts /mnt/user/codex-storage/artifacts \
  --home /mnt/cache/.codex-remote/home \
  --docker-home /mnt/cache/appdata/codex/worker-home
```

The output directory must already exist. Use `--once` for one pass (nonzero on
source errors), or omit it to reconcile immediately and every 20 seconds.
Repeat home options for other Codex homes on this host. Paths are resolved
before discovery. The Docker designation identifies the configured worker home.
Only one collector should own each output. Stop with Ctrl-C and restart with
the same arguments. Run `python -m unittest tests.test_import` for the fixture suite.

## Evidence and recovery

* The collector scans `coordinator.json`, `<project>-<number>.json` and
  `orchestration-*.jsonl`. Snapshots use file modification time if no recorded
  time exists. Supply explicit event times as UTC ISO 8601 or Unix seconds or
  milliseconds. Stored times are UTC. Use `event_id` to distinguish events with
  identical structured fields. Replayed projections share one event with
  source links in `evidence`.
* Each home contributes `sessions/**/*.jsonl`, `archived_sessions/**/*.jsonl`
  and optional `state_*.sqlite` thread and spawn metadata. Preserve the WAL and
  shared-memory sidecars on read-only mounts. No title, prompt, tool output,
  free-form event description, transcript or credential field is copied.
  Session records are limited to metadata, turn context, task boundaries
  and token counters. Use opaque identifiers and machine-readable tags only.
* The first scan reads all available dates. Changed snapshots and indexes are
  reprojected, including when the WAL changes. JSONL is append-only. Each
  checkpoint commits with its records. The collector compares inode, size,
  modification time and boundary fingerprints to detect replacement or
  truncation. Replace a rewritten stream atomically, since edits confined to
  the middle of an appended file can evade boundary checks. An incomplete
  final line waits for more bytes. Malformed lines and lines over 8 MiB count
  as rejected while later records remain readable.
* `sources` tracks path hashes, checks, successes, errors, rejected lines and
  offsets. A missing file remains listed, even after an archive move. Inspect
  the new source and its evidence before interpreting a missing source as
  lost history. No expiry or compaction deletes observations. A poll success
  means the input was checked. Use event and GitHub update times for the age
  of the underlying data.
* `events` holds the full local history. `runs` combines explicit `run_id`
  records with a `session:` fallback for otherwise unassigned sessions.
  Direct `launcher_type` and `launcher_id`, `parent_run_id`, `launched_at`,
  `retry_of` and `attempt` are independent fields. First known launch details
  persist through handoffs. Parent and retry references need no existing
  target. Session edges remain separate. Use `issues` and `features` arrays
  with IDs or objects containing a project and number or ID. `run_work`
  resolves session-only links when unambiguous. Ambiguous associations
  remain on the original events in `work`.
* For a run observed by a coordinator, send `coordinator_session_id` for
  the observer and `worker_session_id` or `thread_id` for the child when
  known. The collector retains the original event identity and checkpoints.
  It repairs derived run membership and usage attribution on database open.
  The service also rebuilds those links from the combined event evidence on
  each import, including when the projector still runs the previous release.
  Legacy coordinator reviews can use the run-level launcher when the event
  itself has no launcher fields. Rows without a session ID are removed during
  migration and skipped when an older projection is merged.
* `hold_intervals` orders explicit hold start/end events and boolean
  dispatch/merge observations by evidence time. The first observed active
  state may be later than the real start. Open intervals have no end.
  Dispatch flags are global. For scoped events include the same project,
  issue and `hold_type` on both boundaries. `capacity` retains every
  observed window, including repeat readings at different times.
  `capacity_daily` aggregates observations without removing detail.

## GitHub metadata

Pass one or more `--github /input/repository.json` files to import structured
exports from a read-only synchronization process. The service and scheduled
network fetch belong to D03. Each file supplies a `project` and any of
`issues`, `milestones`, `prs` and `ci` as lists. Supply changed records,
including closed items. Omission preserves prior rows. An invalid collection
rolls back the file. The latest dated GitHub observation takes precedence
over an older export. Local state changes never update the GitHub table.

```json
{
  "project": "owner/repo",
  "issues": [{"number": 1, "state": "open", "milestone": 2, "updated_at": "2026-01-01T00:00:00Z"}],
  "milestones": [{"number": 2, "state": "open"}],
  "prs": [{"number": 3, "state": "open", "head_sha": "abcdef0", "draft": true}],
  "ci": [{"id": 4, "status": "completed", "head_sha": "abcdef0", "conclusion": "success"}]
}
```

## Example queries

```sql
SELECT project, issue, revision, state, at FROM job_state;
SELECT kind, project, issue, started_at, ended_at FROM hold_intervals;
SELECT run_id, launcher_type, parent_run_id, retry_of FROM runs;
SELECT * FROM run_work WHERE project='owner/repo' AND kind='issue' AND value='1';
SELECT day, window, observations, peak_used FROM capacity_daily ORDER BY day;
SELECT kind, checked, succeeded, error, rejected FROM sources WHERE error IS NOT NULL OR rejected>0;
SELECT project, number, state, updated_at FROM github WHERE kind='issues';
```

## D02 event producer integration

An orchestrator can record a dispatch without importing this package into its
execution path. Append structured records to the configured artifacts JSONL;
the read-only collector imports them on its next scan. A launch request is not
a start: emit `launch_requested`, then `launch_confirmed` only after the child
session is observed, or `launch_failed` with a machine-readable failure code.
Give each attempt a new `run_id`; set `retry_of`, `attempt`, direct
`launcher_type`/`launcher_id`, `parent_run_id`, role, issue and feature fields.
Never rewrite launcher evidence when a replacement coordinator takes over.

```python
from history.emit import emit_best_effort, launch_event, milestone

log = "/artifacts/orchestration-current.jsonl"
emit_best_effort(log, launch_event("launch_requested", run_id="run-17", role="implementer",
     actor_type="coordinator", actor_id="coord-2", attempt=1,
     project="owner/repo", issue=2, feature_ids=["dashboard"]))
emit_best_effort(log, launch_event("launch_confirmed", run_id="run-17", role="implementer",
     actor_type="coordinator", actor_id="coord-2", attempt=1,
     project="owner/repo", issue=2, session_id="thread-17"))
emit_best_effort(log, milestone("independent_review", state="started", run_id="review-3",
     project="owner/repo", issue=2))
```

`session_status` derives running, potentially stalled (five minutes without an
observed event), terminated and unknown states from task boundaries and latest
activity. It is observational only. `events.tokens` retains task usage and
`agent_usage` persists per-session counter deltas. A run link is set only when
exactly one run maps to the session; ambiguous and unrelated runs are never
guessed. Replayed cumulative counters do not add usage twice. Missing counters
are labeled unavailable. Hold records retain `actor_id` when supplied.
`capacity` retains short-term/weekly samples and reset timestamps when exposed.
`task_elapsed` pairs `task_started` with `task_complete` or `turn_aborted` only
when session and safe `turn_id` match. It exposes elapsed seconds, completion
state, start and end; open turns use latest session evidence and report `open`.
Turns without an ID remain explicitly unavailable instead of pairing unrelated
work. This
collector does not call workers, change holds, terminate sessions or require
dashboard availability for execution.

```sql
SELECT session, lifecycle_status, evidence_at FROM session_status;
SELECT session, turn_id, elapsed_seconds, elapsed_status FROM task_elapsed;
SELECT session, kind, at, tokens FROM events WHERE kind='token_count';
SELECT window, sampled_at, used, resets_at FROM capacity ORDER BY sampled_at;
```

## D03 service

Build with `docker compose build` and run `docker compose up -d`. Set
`DASHBOARD_BIND` to a private Unraid LAN address, `STATE_PATH` and
`ARTIFACTS_PATH` to the narrowly scoped input directories, and
`DASHBOARD_DB_DIR` to a directory on cache/SSD. The two input mounts are
read-only. Do not mount a home directory, Docker socket or worker credentials.
Provision a fine-grained GitHub token limited to repository metadata read for
only the selected repositories, as `GITHUB_TOKEN`; set `GITHUB_REPOS` to a
comma-separated allowlist. Do not put the token in source control. The API
binds without login, so firewall the selected LAN interface and restrict
network access at Unraid. No database backup integration is configured.

The service polls local sources and GitHub immediately at startup and every
five minutes. `GET /api/refresh` reports activity; `POST /api/refresh` requests
collection only and coalesces concurrent requests. `/health` is suitable for
the container health check. `docker compose stop` sends SIGTERM and Uvicorn
waits up to ten seconds for graceful shutdown. SQLite is opened read-only by
API queries; only the collector writes it. Collection errors expose source
class and exception type, never credentials or response bodies. Refresh status
is in process memory and resets on restart; source checkpoints and data remain
in SQLite on the SSD.

### Protected-main release

The repository workflow runs tests and Compose config on PRs, then publishes an
immutable SHA-tagged image to GHCR after a successful push to protected `main`.
It has no host credentials, self-hosted PR runner, or deployment access. A
host-side deployment mechanism must pull the exact image SHA, replace the
service, poll `/health`, and restore the previous image tag on failure; keep
that mechanism on Unraid with pull-only GHCR credentials and report its job
result through an operator-visible deployment record. This repository does not
have authorized Unraid credentials or a narrowly scoped host deploy endpoint,
so automatic deploy and rollback are not enabled by this increment.

No real host was available for resource measurement. The service has one
Uvicorn worker, a single 300-second collector schedule and bounded query output;
measure idle RSS and CPU on the target Unraid host before rollout. The target
remains below 256 MB RAM. Roll back by restoring the previously running image
SHA with Compose and check `/health`; keep the same SSD data directory.

### Sanitized source projection and host updater

Do not mount `/mnt/user/codex-storage/state`, artifact trees, or either Codex
home into the dashboard container. Run `deploy/project-loop.sh` as a trusted
host account with read access to the configured D01 inputs. Its root-owned JSON
configuration is passed to `project_sources.py` and names the state and
artifact paths plus both `home` and `docker_home` sources for every configured
Codex home, and GitHub snapshot inputs when present. The existing D01 collector
keeps its structured allowlist: no transcripts, prompts, tool outputs,
credentials or path text enter the projection. The bridge retains a private
checkpoint SQLite file and publishes a sanitized SQLite snapshot every
20 seconds. Errors leave the previous snapshot intact. Bind only the dedicated
projection directory read-only at `/projection`; never bind any original input
tree. Make the published snapshot readable by UID 10001 and keep the checkpoint
private to the host projector.

The projector config must include `database` (the published file path),
`state`, `artifacts`, and arrays `home`, `docker_home`, and `github`. Protect
its location and source access with host permissions. Set `SOURCE_DB_DIR` to
the directory containing the published `history.sqlite`. Set
`DASHBOARD_DB_DIR` to a pre-created directory writable by UID 10001. Set
`DASHBOARD_BIND` to the chosen private `br0` address and `DASHBOARD_PORT` to a
free host port; there are intentionally no guessed network defaults.

Install `deploy/update.sh` as a separate host service with a read-only GitHub
Actions metadata token file, GHCR pull credentials, the operator Compose
project and a private health URL. It selects the newest successful Dashboard
workflow run for a push to `main`, deploys the SHA image by digest, checks
health, and attempts to restore the prior image if deployment or health fails.
`DRY_RUN=1` prints the verified candidate without changing containers. This
host automation is code only; installation and live verification remain with
the rollout owner.

### Synthetic end-to-end operator check

Use disposable fixture directories and a private loopback bind in a test
project. Run the projector with a fixture JSON config, then start the service
with Compose and confirm `GET /health` becomes `200`, `GET /api/refresh`
reports the local/GitHub timestamps, and `POST /api/refresh` queues only the
two collection jobs. Stop with `docker compose stop dashboard`; the container
receives SIGTERM and Uvicorn performs graceful shutdown. For updater checks,
run `python -B -m unittest tests.test_deploy` from `dashboard/`; the tests mock
GitHub, Compose and health responses and cover digest selection, successful
health, rollback and first-deployment failure without starting a host service.

### Unraid startup, polling and shutdown

Unraid uses the boot-time `/boot/config/go` hook and cron, not systemd. Copy
`deploy/` to a persistent path such as
`/mnt/user/codex-storage/projects/codex-orchestrator/dashboard/deploy`, create
`/boot/config/codex-dashboard.env` with mode `0600`, and set its projector,
projection, Compose and updater variables. Give the projector account explicit
read ACLs to the D01 sources and write access to the projection directory.
Give the deploy account Docker host access and narrowly scoped read-only GitHub
Actions artifact and GHCR package access. Never grant the dashboard container
host Docker access.

Add these lines to `/boot/config/go` (adjust `DEPLOY` to the persistent path):

```sh
DEPLOY=/mnt/user/codex-storage/projects/codex-orchestrator/dashboard/deploy
CODEX_DASHBOARD_CONFIG=/boot/config/codex-dashboard.env "$DEPLOY/unraid-dashboard.sh" start
( crontab -l 2>/dev/null | grep -v 'unraid-dashboard.sh update-once' || true
  echo "*/5 * * * * CODEX_DASHBOARD_CONFIG=/boot/config/codex-dashboard.env $DEPLOY/unraid-dashboard.sh update-once" ) | crontab -
```

The Compose container uses `restart: unless-stopped` for boot recovery. The
runner starts the sanitized projector once, keeps its 20-second retry loop
alive, and the cron entry polls protected-main releases every five minutes.
Use the Unraid User Scripts plugin’s **At Stopping of Array** hook to run
`CODEX_DASHBOARD_CONFIG=/boot/config/codex-dashboard.env $DEPLOY/unraid-dashboard.sh stop`.
The `start` and `stop` commands are idempotent; stop sends TERM, waits for the
projector loop, then removes its PID file. `status` reports runner state and
`update-once` supports manual recovery. A transient projector error is logged
and retried; the prior projection remains available. The updater’s synthetic
tests cover release rollback and first-deploy cleanup.

Synthetic runner verification is `python -B -m unittest tests.test_unraid_runner`
from `dashboard/`; it checks repeat start, recovery after a projector failure,
update hook invocation, clean stop and no post-stop polling. The host hook and
Unraid plugin configuration are examples only and were not installed on a
production host.

## Isolated direct Overview

The live Overview is opt-in through `LIVE_OVERVIEW=1`. Run the API and
built UI in an isolated preview, with the native Codex state and thread-history
SQLite databases (including WAL and SHM sidecars) and orchestration state
mounted read-only. Set `CODEX_STATE_DB`, `CODEX_HISTORY_DB` and
`DASHBOARD_STATE` to those authorized sources. The historical replay is
available from the same UI when its approved `HISTORICAL_THREAD_IDS` and
optional historical evidence inputs are configured. `HISTORICAL_PREVIEW=1`
continues to provide the fixed replay alone.
For Capacity, optionally mount the current approved project registry read-only
and set `DASHBOARD_PROJECT_REGISTRY` to that file. This supplies live dispatch
policy independently of the timestamped account sample. If absent, current
policy is unknown; historical replay always uses the policy recorded with its
account observation.

Direct mode queries the existing databases on demand. It starts no collector,
initializes no dashboard database and disables legacy API routes and mutating
refresh requests. The live view includes unarchived App user and agent-created
threads, excluding Guardian reviews, and shows unresolved roles and
contradictory turn evidence as unavailable or unconfirmed. Role and issue
associations require timestamped orchestration evidence.

The UI refreshes every 10 seconds while visible, with an immediate request when
it returns to visibility. Hidden pages and closed views cancel pending requests
and stop intervals. The server retains at most one sanitized observation in
memory for five seconds and reports its original UTC observation time. An
expired observation is reread from the sources. Failed reads return unavailable;
a page with a previous successful observation labels it stale until recovery.
The selected session details and historical cutoff are retained in the page URL
across reloads. Direct mode requires no legacy volumes or GitHub token.

This preview configuration is intended for isolated verification. The existing
deployment and release configuration follows its separately approved rollout.
