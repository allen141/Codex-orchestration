# Issue #28 historical preview

Confirm the target checkout implements HISTORICAL_PREVIEW, the historical API route and the preview UI. The policy branch may predate these features. Stop the launch if the guard is absent. The older collector and service startup instructions in dashboard/README.md are outside this preview.

Build the UI before starting the API so it mounts the assets. Use an absolute VENV, the approved read-only Codex home, the exact comma-separated thread allowlist from the assignment, and the approved state and artifact input directories. Check the checkout's environment names in dashboard/api.py. Keep the preview process isolated from production credentials and use only an approved loopback port. Example from the candidate root, with variables scoped to the process:

```bash
env -u GITHUB_TOKEN -u GITHUB_TOKEN_FILE -u GITHUB_REPOS \
  HISTORICAL_PREVIEW=1 HISTORICAL_THREAD_IDS="${HISTORICAL_THREAD_IDS:?}" \
  CODEX_HOME="${CODEX_HOME:?}" DASHBOARD_STATE="${DASHBOARD_STATE:?}" \
  DASHBOARD_ARTIFACTS="${DASHBOARD_ARTIFACTS:?}" DASHBOARD_UI_DIST="$PWD/dashboard/ui/dist" \
  "$VENV/bin/python" -B -m uvicorn api:app --app-dir dashboard \
  --host 127.0.0.1 --port "${PREVIEW_PORT:-4173}"
```

Check any inherited CODEX_STATE_DB and CODEX_HISTORY_DB overrides point to the approved read-only sources. Verify the API at /api/historical/overview?step=0 and the UI at /?historical=1. A 404 can mean the mode is disabled. For 503 check database readability and allowlist requirements. Keep the scope fixed. Never start collection, ingest data, create a substitute database or enable live refresh. Stop only the process you launched unless the assignment requires a preview handoff.

## Verify from the source

- Independently establish the expected values at each approved UTC cutoff and at an unseen interval. Use the time-bounded coordinator audit records as well as native session metadata. Check sessions, workers, status, hold availability, checks, delivery and rollback against the relevant sources.
- For capacity use the latest eligible observation at or before the cutoff. Check the window length and source. In coordinator audit JSONL, capacity.checked_at can precede the outer event time. Compute age from the observation. Compare adjacent records and exclude future samples. Matching percentages can conceal a stale timestamp.
- Preserve unknown, unavailable and observed zero as distinct values. Check that inaccessible sources, disabled refresh, and empty results render safely. Inspect runtime responses and screenshots for private data.
- For discrepancies record a private source locator, row or line and field, selection rule, cutoff, observation time, expected and actual result. Keep raw chat content and credentials out of evidence and Git.
