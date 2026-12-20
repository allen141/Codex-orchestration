---
name: verify-and-merge
description: Coordinate independent review, CI, merge and post-merge recovery.
---
Read project instructions, configured gates, issue criteria and PR diff. Verify branch protection and merge owner before integration. Obtain review from an identity independent of the implementation worker. Record reviewer, findings, verdict and reviewed commit. Require all configured and repository-required CI checks to pass for the current PR head; a new commit invalidates prior evidence as applicable.
Resolve findings through the worker, respecting retry limits. Verify integration against current main and use only the protected merge path via the project merge owner. Respect deployment policies and obtain explicit authorization wherever project instructions require it.
Record merge commit and verify configured post-merge checks on that commit. Close delivery only after health checks succeed. If main regresses, pause affected project merges, open a linked repair issue with evidence and coordinate recovery under project policy; preserve independent project throughput. Escalate exhausted retries or decisions to the developer, with evidence and a recommended action.
