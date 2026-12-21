"""Validate an assigned GitHub Actions run and send one idempotent wake."""
from pathlib import Path
import json
import os
import re
import runpy
import sys
import urllib.request

sender = runpy.run_path(str(Path(__file__).with_name("notify.py")))
check = sender["check"]
REPO = sender["REPO"]
TOKEN = Path("/mnt/cache/appdata/codex-dashboard-secrets/github_token")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read_run(run_id):
    check(type(run_id) is int and run_id > 0, "Invalid GitHub run ID")
    url = f"https://api.github.com/repos/{REPO}/actions/runs/{run_id}"
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + TOKEN.read_text().strip(),
        "Accept": "application/vnd.github+json", "User-Agent": "dashboard-release-status"})
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=12) as response:
        return json.load(response)


def verify(binding, data):
    check(data["id"] == binding["run_id"] and data["repository"]["full_name"] == REPO
          and data["path"] == ".github/workflows/dashboard.yml"
          and data["head_sha"] == binding["sha"] and re.fullmatch("[a-f0-9]{40}", binding["sha"])
          and data["event"] == binding["event"] and data["event"] in ("push", "pull_request", "merge_group")
          and (data["event"] != "push" or data["head_branch"] == "main")
          and data["run_attempt"] == binding["attempt"] and type(data["run_attempt"]) is int,
          "Unrelated or superseded GitHub run")
    return data["status"] == "completed"


def signal(number, binding):
    target, claim = sender["load_issue"](number)
    check(claim["pending_ci"] == binding, "Superseded CI binding")
    key = f"{number}-ci-{binding['run_id']}-{binding['attempt']}"
    return sender["deliver"](target, key, f"{REPO} #{number} CI event. Verify checks and current SHA before acting")


def main():
    os.umask(0o077)
    check(len(sys.argv) == 2, "Supply the assigned dashboard issue")
    number = int(sys.argv[1])
    target, claim = sender["load_issue"](number)
    binding = claim["pending_ci"]
    if verify(binding, read_run(binding["run_id"])):
        print(json.dumps(signal(number, binding)))
    else:
        print("CI pending. No wake sent.")


if __name__ == "__main__":
    main()
