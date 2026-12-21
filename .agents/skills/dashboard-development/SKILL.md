---
name: dashboard-development
description: Set up, run, test and review the Codex dashboard in this repository. Use for dashboard API, UI, historical preview, Playwright evidence and environment troubleshooting. Skip for coordination-only work.
---

# Dashboard development

Start at the assigned repository root. Check the revision, applicable AGENTS.md and assignment. Use the branch's [.github/workflows/dashboard.yml](../../../.github/workflows/dashboard.yml), [Python dependencies](../../../dashboard/requirements.txt) and [UI package scripts](../../../dashboard/ui/package.json) for exact versions and suites. Follow the release scope. The #28 procedure covers historical replay. Use the [dashboard release](../../../docs/issues/dashboard-release.md) for subsequent live work and controlled rollout. Test live operation separately from historical mode using actual authorized session metadata and the documented transition checks.

## Reuse before setup

Find the last successful candidate handoff supplied with the assignment. A repair handoff may describe only partial work. Read its verification section and reuse compatible tools after checking paths and versions. Keep all inputs and output directories specific to this assignment. For browser work use the [browser guide](references/browser.md) before requesting Docker access. A missing npm, rg or browser on PATH does not establish that the recorded tools are missing.

## Local tests and build

Use Python 3.12 and Node 22 for CI parity. Check the selected interpreter and Node first. Keep virtual environments in private scratch space. For fresh installs with authorized dependency access, set VENV to an unused path and run from the repository root.

```bash
python3.12 -m venv "${VENV:?set a private venv path}"
"$VENV/bin/python" -m pip install -r dashboard/requirements.txt
(cd dashboard/ui && npm ci)
```

Reuse an existing matching environment when available. Run the relevant checks and collect each exit status. For an unchanged review checkout, build and install in an isolated copy of the exact commit. The repository and dashboard Python suites have different working directories.

```bash
"$VENV/bin/python" -B -m unittest discover -s tests -v
(cd dashboard && "$VENV/bin/python" -B -m unittest discover -s tests -v)
(cd dashboard/ui && npm test && npm run build)
```

Use an absolute VENV path. For focused backend checks run from dashboard, for example `python -B -m unittest discover -s tests -p test_api.py -v` with the selected interpreter. If npm is missing but the locked modules and Node 22 are available, inspect package.json and run the corresponding Node test files and Vite CLI directly. Report which steps ran. A focused pass leaves full regression pending. When the host Python differs, reuse a verified Python 3.12 test image if authorized, with a read-only source mount, private scratch and networking disabled. Avoid enumerating host containers.

## Historical preview and acceptance

Use [historical replay](references/historical.md) for #28 setup, source selection and privacy checks. Use [browser verification](references/browser.md) for rendered comparisons, interactions and captures. Record the revision, working directories, tool versions, commands, results and sanitized evidence references in the private handoff. Keep reusable corrections here and host-specific paths in the handoff.
