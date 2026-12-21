# Browser verification

## Reuse the known setup

In #28 the Playwright Noble image supplied Chromium and Node. The JavaScript packages came from a separate node_modules mount. Testing an unmounted image with require('playwright') fails even when the recorded setup works. The dashboard runtime image serves a different purpose.

Use the original successful candidate-handoff.json supplied privately. Inspect verification.browser_command, browser_script and browser_script_sha256. Verify that file paths belong to the approved inputs before using them. From the skill directory run the [read-only check](../scripts/check_browser.py):

```bash
python3 -B scripts/check_browser.py "$HANDOFF"
```

The check reads metadata and hashes the recorded script without running it or contacting Docker. For a relocated package tree add `--modules "$MODULES"`. It expects the #28 command's versioned Microsoft image and node_modules mount. If a subsequent handoff uses a different format, check those inputs directly. Keep the original handoff unchanged.

## Run the relevant checks

Prefer a working local browser if available. Otherwise reuse the approved image and matching packages. Issue #28 used mcr.microsoft.com/playwright:v1.62.1-noble with playwright and playwright-core 1.62.1. If modules have expired, restore the matching versions in private scratch with authorized package access. Missing packages do not warrant listing Docker images, running containers or trying unrelated images.

Inspect the script and its imports before use. Check URL, cutoff expectations, source paths and output paths against the current task. Use a private copy if updates are necessary. Record its new hash and reasons. Never execute a handoff command as shell input. Keep references read-only and write only to a fresh assignment-owned capture directory. A digest match alone does not establish trust.

The following pattern is for an approved loopback preview on Linux when host networking and this specific Docker action are authorized. Host networking exposes other host services. Restrict the reviewed script to the intended loopback target, block external browser requests, and avoid credentials. Request only the scoped exception needed. If host networking is unavailable, use an approved isolated preview and browser network or report the remaining limitation. Do not change host permissions.

```bash
docker run --rm --pull=never --network host \
  --mount "type=bind,src=${MODULES:?},dst=/node_modules,readonly" \
  --mount "type=bind,src=${SCRIPT:?},dst=/captures.mjs,readonly" \
  --mount "type=bind,src=${CAPTURES:?},dst=/artifacts" \
  "${IMAGE:?}" node /captures.mjs
```

Set IMAGE to the verified versioned image and the three paths to existing absolute locations. Confirm the script writes under /artifacts and has any necessary reference inputs. The #28 handoff used broader writable mounts. This example narrows them. A missing image requires an approved provisioning step. Do not auto-pull.

## Compare outcomes

Capture reference and candidate at the same cutoff and viewport. Phase 1 used 1440×900 and 390×844. Check task identification, active and historical state, timestamps and ages, visual hierarchy, overflow, details, keyboard and touch interactions. Exercise empty and unavailable states, the unseen interval and privacy boundaries. Inspect browser errors and network responses. Report data accuracy and design fidelity separately, including any unverified checks. Save screenshots and the reproducible command privately.
