---
name: verify-and-merge
description: Coordinate independent review, CI, merge and post-merge recovery.
---
Verify acceptance criteria and required CI on the current PR commit. Obtain independent review; return findings to the worker. Recheck on each change and integrate only through repository protection. After merge monitor main and configured health checks. On regression hold affected merges and open linked remediation. Escalate after retry limit or human-only dependency.
