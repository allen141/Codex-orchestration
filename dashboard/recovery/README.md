# Private dashboard recovery preparation

Issue #45 revision 1. Development evidence for the controlled integrated release in #38. Production promotion remains held.

## Recorded baseline and outstanding evidence

The approved private prior release verification records these observations at the time of that assessment:

- The existing private landing page returned HTTP 200 to the operator. Three live health samples returned HTTP 503, the last container health was unhealthy, and local source age grew from 108 to 313 seconds. Projector checkpoint updates continued while the published projection stalled. The historical route returned HTTP 404.
- The previously running rollback image corresponded to an earlier source revision than the verified main containing the #30–32 changes. A successful main build or historical preview cannot establish the running image or live freshness.
- The recorded earlier backup's three store hashes and sizes matched and its quick checks passed. No fresh backup was taken in that assessment.
- The active hold and disabled automatic updater were recorded. No production switch occurred during that assessment. Operator-route reachability was recorded, and independent owner-client verification remained outstanding.

These are recorded observations. Current runtime identity, service health, configuration, hold/updater state, source inventory and freshness, backup availability and integrity, rollback image availability, and owner access are unknown for the eventual cutover. The #38 operator must obtain current evidence for each. Keep the original private reference, exact identities, timestamps and comparisons in restricted operator evidence.

## Rehearse offline

From the repository root on Linux, using the project's Python toolchain (CI uses Python 3.12):

```sh
umask 077
python3 -B -m dashboard.recovery.rehearse demo
python3 -B -m unittest discover -s dashboard/recovery -p 'test_*.py'
```

The first command generates a fresh disposable synthetic fixture, verifies its backup, restores to new scratch directories, simulates candidate startup and a failed update, restores and restarts the rollback model in a fresh process, and compares original and restored state. No existing service, network, container, deployment script, credential or native source is used. Exit 0 means the synthetic checks passed. Exit 1 means a gate failed. Invalid command usage exits 2. Keep command results and any detailed private evidence in the assigned evidence directory.

To inspect the preflight separately, use an operator-selected private temporary directory containing only this exercise:

```sh
umask 077
scratch=$(mktemp -d)
python3 -B -m dashboard.recovery.rehearse fixture "$scratch/fixture"
python3 -B -m dashboard.recovery.rehearse preflight "$scratch/fixture"
python3 -B -m dashboard.recovery.rehearse rehearse "$scratch/fixture"
```

The fixture command requires a new directory. Both checks read the fixture without changing its contents or metadata (access times may update on a read). Retain the temporary fixture only as long as needed for the exercise. Restore destinations must be new, even if an existing directory is empty. All rehearsal output state is isolated from the inputs and scoped to private temporary directories.

### Fixture contract and checks

The generator provides three small synthetic SQLite stores modeling native session metadata, published projection and dashboard state. Each has an active worker and a completed interactive session, a common source identity, generation and observation time. The synthetic configuration includes the selected image, source identity, private access, disabled updater and active hold. The two mock image artifacts have separately defined expected SHA-256 identities. The backup receipt records capture time, source identity, exact inventory, byte length and SHA-256 for each state file.

Preflight checks the two mock artifacts, exact inventory (including absence of sidecars), source and image identity, configuration, hold, backup age and hashes, SQLite integrity and foreign keys, complete expected session records, shared generation and observation time across stores, and source freshness independently of backup age. It compares all backup bytes with the original fixture. Reads detect changes during file capture and repeat the snapshots after validation. The fixture uses single-file rollback-journal SQLite snapshots and rejects WAL-format files, unexpected sidecars, symlinks and hard links. SQLite checks open private copies in immutable read-only mode.

The rehearsal verifies startup with the rollback mock, a successful candidate control, then injects a missing completed session into candidate scratch state. The failed probe must exit 1 with the expected record error. It restores the verified backup in a different new directory, starts a fresh rollback probe and requires health, freshness, and exact configuration and state equality with the original. Tests exercise invalid input, missing rollback image/configuration/state, stale and future observations, corruption, mismatched identities, manifest failures, inconsistent snapshots with valid hashes, failed rollback, and refusal to overwrite. They check failure exit codes and input fingerprints (including contents, inode, mode and modification times).

The 300-second maximum age is an exercise setting. Source and backup age are checked against the current time throughout preflight, each restore, startup probes (using the subprocess clock), and the final success gate. Age 300 seconds is allowed; expiry or a future timestamp fails the exercise, even after a successful rollback probe. Malformed manifests, including excessive nesting, fail with a sanitized STOP diagnostic. The three fixtures have an intentionally shared generation and simplified schemas. An inconsistent snapshot (one recent store advances while the others retain the earlier cut, even with valid checksums) is explicitly rejected. The exercise models startup health and session accuracy through fresh local processes and does no actual image execution or application rollout. It does not establish consistency of live cross-store reads or implement a general-purpose backup of live SQLite/WAL sources.

## #38 operator runbook

Only an explicitly assigned, authorized release operator may carry out the private update or live recovery. Record every gate against the exact release and UTC observation times in restricted evidence. Treat missing, contradictory or unverified evidence as a failed gate. Keep the automatic updater disabled throughout, including after recovery. Retain the legacy data and deployment configuration intact and preserve all promotion holds until the owner authorizes their release.

### 1. Authorization and release identity

1. Confirm the #38 assignment, approved maintenance window, production hold handling and #33 independent owner-route verification on authorized desktop and mobile clients. #33 remains mandatory before cutover. Confirm #45 and required roadmap increments have merged-main verification.
2. Verify the exact candidate commit passed separate independent review and required `dashboard-tests` on its current head before protected integration. Confirm branch protection remained effective. Verify the merged main commit has successful `dashboard-tests` and `dashboard-image` and acceptance rechecks. Retrieve the immutable published manifest digest from that exact main push's unexpired `dashboard-image-digest` artifact and verify its run, commit, platform and image binding. Pin by digest. A mutable tag, unrelated green run, or earlier review is insufficient.
3. Validate release-specific configuration, source mounts, required read-only permissions, expected endpoint behavior and freshness contracts against the merged release. Document the exact allowed local and external freshness bounds, sampling interval, startup deadline, checks and expected source/session comparisons before the update. The verified baseline main's legacy health contract is local age at most 60 seconds and external GitHub age at most 600 seconds when configured, with no collection errors. Use the actual integrated release contract and approved operator thresholds at cutover. Stop if the applicable contract or threshold is unknown.
4. Confirm no exposure beyond the approved private route and no extra privilege, writeable source mount, unrelated service change, collector installation, new application database or credential exposure. Confirm that the updater is disabled and remains so across restart.

**Stop before changing anything** if authorization, #33, review, required current-head or merged-main checks, image digest binding, release-specific checks, privacy restrictions, hold or updater state cannot be established.

### 2. Current private baseline and rollback target

1. Privately capture the running service image digest and source revision, platform, effective configuration and its digest, mounts and access modes, private bind/firewall scope, updater state, and health plus freshness samples across at least two expected refresh intervals. Compare against authoritative source records and timestamps. Record availability separately from accuracy and freshness. Check whether source updates actually advance displayed data, including while writers are active.
2. Inventory all required state for recovery. Include the legacy dashboard store, published projection and projector checkpoint if present, each required native metadata store and its SQLite sidecars, relevant state and structured source records, and effective runtime/configuration references. Include version/schema and ownership/mode requirements. Store paths, digests, identities and raw records only in the private operator evidence. Reconcile against the release's actual inputs. Do not copy credentials or transcripts into evidence or repository artifacts.
3. Identify a known recoverable rollback release by immutable digest and source revision. Verify the image is locally available or retrievable by that exact digest with the required platform, and that compatible configuration, mount layout and state exist. Preserve both image and configuration through the maintenance window. Test the rollback target in isolation with a fresh verified restore, including startup, private routing constraints, freshness, session accuracy and a restart. The recorded stale, unhealthy legacy instance cannot serve as proof of a healthy rollback target. If a healthy rollback path cannot be established, seek an explicit owner recovery decision through #38 before proceeding.

**Stop** for a missing or mismatched rollback artifact or configuration, incomplete inventory, unknown source identity, inability to prove rollback health and accuracy, or unexpected baseline deterioration. Keep the existing state intact.

### 3. Fresh backup, verification and isolated recovery

1. Set the maximum acceptable backup age and recovery point from the release requirements before capture. Make a new protected backup in a separate restricted destination with adequate capacity. Include all inventoried required stores and configuration, with private manifest of capture start/end, exact versions, source identity, files and sizes/digests, consistency boundary, permissions and evidence of the capture method. Preserve the previous backup and originals.
2. Use an operator-verified consistent snapshot method. For mutable SQLite inputs use SQLite's online backup mechanism with read-only source connections, or a supported coordinated storage snapshot that includes the database and necessary WAL state. Never copy a live main database file alone or use immutable SQLite reads against active WAL sources. Do not checkpoint or modify native sources as part of verification. For append-only files, record a complete committed boundary and reject partial records or changes outside that boundary. For multiple independently changing stores prove a common cut with source versions/watermarks and before/after observations. Per-file checksums and individual SQLite integrity alone cannot establish a coherent cut. If a common consistent snapshot cannot be obtained without exceeding authority or disrupting unrelated services, stop.
3. Verify manifest digests and sizes, inventory completeness, versions, source identity, consistency evidence, backup age and configuration identity independently. Run SQLite integrity and foreign-key checks on separate copies, including all required data. Verify representative counts, session records and latest source times against the captured original boundary.
4. Restore to a separate new empty destination. Refuse existing paths, links, source overlap and overwrite. Verify restored checksums, permissions, schema and semantic records. Rehearse candidate update, failure, rollback and restart against isolated representative state with restricted networking, with no host ports or writable native sources. Verify release-specific behavior and privacy, including change propagation and stale/unavailable handling. Reconfirm the rollback image and exact restored configuration and data. Preserve private evidence of results, timing and exit codes.

**Stop** if the backup is missing, stale, future-dated, damaged, inconsistent, incomplete, unverifiable or lacks a successful separate restore. Stop if any rehearsal fails, if the rollback target is unhealthy, or if current state changes invalidate the backup boundary. Refresh the backup and repeat verification if it ages out before cutover.

### 4. Controlled private cutover

1. Reconfirm the prior gates immediately before switching, including current backup age, image availability, owner route and hold/updater state. Record initial health, freshness and accuracy and the recovery point. Retain originals, old configuration and rollback image. Prepare the exact approved candidate configuration with the original sources read-only and separate disposable writable state only where the release requires it. Verify the effective configuration before execution.
2. Under the #38 authorization, use the approved service-specific deployment mechanism to select the pinned candidate digest and configuration for the dashboard alone. Existing deployment documentation in [dashboard README](../README.md#protected-main-release) describes digest selection and service replacement. The legacy `deploy/update.sh` selects the latest successful build and tests health alone. It does not implement these release-specific gates, so keep that updater disabled.
3. Verify the actual running digest, source revision, effective configuration and private routing. Within the predeclared startup deadline require healthy service and successful private endpoint responses from authorized clients. Verify #33 owner access on both authorized device classes using its established route. Confirm no unauthenticated public reachability, no additional ports, no private prompt, command output, raw identifiers, credentials, machine paths or unauthorized records in exposed output.
4. Across at least two declared refresh intervals, verify source timestamps and displayed freshness against current authoritative data, including observed updates while writers are active. Check active/completed sessions, roles and unknown values, elapsed times, latest operations, history and capacity against scoped source records and release-specific criteria. Validate stale/unavailable behavior without changing the originals. Confirm error-free health, no unapproved ingest or source writes, and updater still disabled.

**Roll back immediately** if startup times out, health fails, image/configuration mismatch occurs, owner access or privacy fails, session accuracy differs, freshness exceeds the approved bounds or does not advance with source updates, unknown data is misrepresented, or state integrity/permissions or any other release gate fails. Stop additional changes, capture restricted failure evidence and escalate if an unrelated service or original data may be affected.

### 5. Recovery and completion

1. Preserve the failed candidate state and logs separately. Recover only the affected dashboard using the proven immutable rollback digest and compatible saved configuration. Use the verified restore in a new destination if writable dashboard state may have changed. Do not replace native source data with an earlier backup, overwrite originals, or rewind active external writers. Any loss of post-capture data or need to recover native sources requires a separate explicit owner decision.
2. Restart the rollback service and verify its actual identity, configuration, private access, health, freshness, session accuracy, integrity and permissions by the same predeclared checks. Ensure the source data is intact and updater remains disabled. Preserve backups and failed candidate evidence.
3. If rollback cannot start, health/freshness or accuracy fails, or state cannot be verified, stop further rollout and recovery attempts that are outside the proven path. Keep promotion held, avoid public exposure or unapproved service changes, and escalate through #38 with sanitized failure class, private evidence reference, recovery impact and the smallest required owner decision. Do not declare recovery successful on a landing-page response alone.
4. After successful rollback, keep promotion held pending diagnosis, repair and re-verification. After successful candidate cutover, record all gates, actual image identity and operator verification. Leave updater disabled and preserve legacy data and reversible recovery materials. Only the authorized release owner can confirm rollout completion and release the hold.

## Development integration

Run the recovery suite separately from the existing Dashboard workflow suites (the current CI discovery roots do not include this directory). Run repository tests, Dashboard Python tests, and applicable existing UI tests/build using the project toolchain. Require independent review and current-head dashboard-tests before protected merge, then repeat recovery acceptance on the merged main and verify the published image digest. Development verification leaves all fresh production backup, safe live rollback, owner access and actual private rollout gates with #38.
