# Research and design handoff

Discussion date: December 2026

## User's desired operating model

The developer owns product direction, feature definition, priorities and exceptional decisions. The planning agent collaborates with the developer to refine broad goals into executable specifications and persists them as issues. Once deliberately released for development, work should progress autonomously through implementation, independent review, CI, merge and post-merge health verification. The developer should be able to close the planning chat, inspect progress and answer blockers from their phone.

Multiple projects share a Codex subscription. A single orchestrator should allocate workers and usage across projects, respect priorities and leave capacity for interactive work. A project-specific merge owner coordinates integration and initiates recovery if main breaks.

The primary measure of success is the proportion of approved features reaching a verified healthy main branch without additional developer intervention.

## Architectural decision

Start with native Codex as the coordinator. Its persona, repository instructions, skills and durable state should drive project operations. Avoid building a full orchestration application until the pilot demonstrates a limitation requiring one.

The always-on TylersCastle Linux host is available over SSH as root and has Codex CLI 0.179.0 authenticated with ChatGPT. Its root home is not the desired persistence location; the orchestrator repo is on /mnt/cache/codex-orchestrator. Git and Python 3 are present; gh, tmux and systemctl were not found in initial checks. Confirm host tooling and boot process before configuring supervision.

The repo contains the requirements, initial persona, project registry and starter skills. No project is registered and no unattended development pipeline has been validated yet.

## Candidate research

| Project | Relevant findings | Decision |
|---|---|---|
| [Oh My Codex (OMX)](https://github.com/Yeachan-Heo/oh-my-codex) | Active as of Dec 18, 2026 (v0.24.14). Mission runs ordered Markdown prompts as separate Codex executions with saved summaries and an event ledger. Source marks a task passed on process exit code zero, which does not establish acceptance criteria. Ultragoal stores ordered stories and checkpoint evidence under .omx/ultragoal, using one native Codex goal by default. It requires a running agent to carry out the handoff, and does not itself schedule a dependency graph. Team provides explicit parallel coordination. Autopilot chains requirements clarification, consensus planning and Ultragoal. | Borrow useful workflow patterns. Evaluate individual skills if needed. |
| [OpenAI Symphony](https://github.com/openai/symphony) | Tracker-driven dispatch, isolated workspaces, retries and reconciliation. Latest commit and v0.0.3 release were September 15, 2026; last major cluster of orchestration changes was July 20. Upstream labels its implementation an evaluation prototype. | Retain specification as an architectural reference; avoid relying on implementation as a dependency. |
| [Agent Orchestrator](https://github.com/OrchestratorInc/agent-orchestrator) | Active as of Dec 17. Desktop and mobile management, independent agents, worktrees, PR and CI tracking. | Consider if native Codex supervision or phone visibility proves inadequate. |
| [Beads](https://github.com/gastownhall/beads) | Active as of Dec 15. Durable issue state, dependency graph and atomic task claiming across worktrees. | Consider if GitHub Issues and minimal local state are insufficient. |
| [GSD Core](https://github.com/open-gsd/gsd-core) and [Superpowers](https://github.com/obra/superpowers) | Spec-driven development, context management, phased execution and independent review patterns. The original GSD repositories have moved. | Borrow planning and verification methods. |
| [Paperclip](https://github.com/paperclipai/paperclip) | Project and agent management, budgets, approvals and mobile-ready dashboard. | Evaluate if cross-project governance grows beyond the native setup. |

Source code reviewed for OMX: [Mission runner](https://github.com/Yeachan-Heo/oh-my-codex/blob/v0.24.14/src/cli/mission.ts), [Ultragoal scheduler](https://github.com/Yeachan-Heo/oh-my-codex/blob/v0.24.14/src/ultragoal/artifacts.ts), [Autopilot skill](https://github.com/Yeachan-Heo/oh-my-codex/blob/v0.24.14/skills/autopilot/SKILL.md). Other references include [Symphony specification](https://github.com/openai/symphony/blob/main/SPEC.md), [Cursor's long-running coding experiments](https://cursor.com/blog/scaling-agents), and [Anthropic's harness research](https://www.anthropic.com/research/harness-design-long-running-apps). These were documentation and source inspections, not comparative benchmarks.

## Implementation principles

- Use GitHub Issues or an equivalent tracker for approved intent, requirements, acceptance criteria and dependencies. A deliberate Ready transition authorizes routine execution through merge.
- Use short-lived or resumable independent Codex worker sessions and isolated Git worktrees for implementation. Reserve native subagents for bounded tasks where appropriate.
- Capture worker IDs, issue IDs, PR IDs, commits, attempts and evidence in durable state. Reconcile before dispatch or recovery; duplicate events must not result in competing owners.
- Use mechanically enforced review gates and CI checks. Verify the actual commit being merged. A process exit code or agent completion claim alone is insufficient.
- A project merge owner integrates against current main, monitors post-merge checks, holds affected merges during regressions and dispatches remedial work.
- Escalate only unresolved developer decisions, missing access or exhausted recovery budgets. Continue independent work while a task is blocked.
- A model can decide priorities and interpret failures; deterministic utilities should enforce locks, concurrency and hard safety gates when needed.
- A separate lightweight watchdog may restore the orchestrator after interruption. Establish failure recovery before promising unattended operation through a reboot.
- Treat proposed allocation shares as scheduling targets until consumption and subscription headroom can be measured. No paid fallback by default.
- Keep scope and decision records persistent so the orchestrator itself is replaceable.

## Native Codex capabilities to evaluate

- [CLI reference](https://learn.chatgpt.com/docs/developer-commands?surface=cli): codex exec --json, codex exec resume SESSION_ID, codex queue --thread SESSION_ID --message ..., codex agents.
- [Persistent mode and goals](https://learn.chatgpt.com/docs/long-running-work): long-running work and waiting between checks. Test availability on the actual Linux runtime; do not infer reboot recovery from persistence mode.
- [App server](https://learn.chatgpt.com/docs/app-server): streamed events and account/rateLimits/read, account/rateLimits/updated, thread/tokenUsage/updated. Validate accessible fields and limitations for subscription scheduling.
- [Remote connections](https://learn.chatgpt.com/docs/remote-connections): use the existing TylersCastle remote connection. Test mobile access to the orchestrator thread, escalation responses and operation while desktop clients are offline.
- [Instruction files](https://learn.chatgpt.com/docs/agent-configuration/agents-md) and [custom subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents) provide durable role and repository policy.

## Next milestone

Register a small pilot repository with known verification commands and branch protections. Test one ready issue end to end while the planning chat is closed. Then introduce a failed check, worker interruption, duplicate dispatch event and post-merge regression. Confirm the developer can inspect status and resolve a blocker from mobile. Add a second project and measure scheduling under constrained subscription capacity.

See REQUIREMENTS.md for the full acceptance criteria. Record observed results and concrete failures before deciding which additional infrastructure to build.
