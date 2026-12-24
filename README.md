# personal-assistant

A personal assistant that runs on the user's own Windows PC, works from an Obsidian vault, Linear and Google Calendar, and turns every change to user content into a proposal the user approves.

## What runs today

| Piece | Where | What it does |
|---|---|---|
| Harness | [Hermes Agent](https://github.com/nousresearch/hermes-agent), an unmodified clone outside this repo | Runs a local model on Ollama, the Telegram chat and the scheduled briefing |
| Tools | [`pa_mcp/`](pa_mcp/README.md) | MCP server with vault, Linear, calendar and pull request tools. The model gets these and no shell or file access |
| Write path | `agent/src/personal_assistant_agent/applier.py` | Separate scheduled task that applies proposals the user approved in Obsidian |
| Gateway watchdog | `tools/hermes_gateway_supervisor.py` | Restarts the gateway if it crashes, once installed |

Being built, not running yet: an email sorter (`agent/src/personal_assistant_agent/mail/`). It reads made-up mail only. `python -m personal_assistant_agent.mail.check_model --model NAME` tries a local model on it.

Also being built, run by hand: a [listing watcher](docs/LISTING_WATCHER.md) (`agent/src/personal_assistant_agent/listings/`) that looks for homes for sale worth a visit.

The next steps are in [docs/ROADMAP.md](docs/ROADMAP.md).

**What leaves the PC:** the model is local, but chats and briefings go through Telegram, and tasks live in Linear. Neither is end-to-end encrypted.

**Left over from the first design:** the NeMo-based `wake` command in `agent/`, the Go services in `executor/` and `sync/`, `compose.yml` and `config/providers.yaml`. The live system uses none of them. `wake --reason=journal` sends journal text to Anthropic's API.

## The original design

This is the plan the project started from. Its principles still guide the work, but the components it names are mostly not built, and Hermes replaced the NeMo runtime.

- **Agentic, not scripted.** A root agent dispatches per-trigger to specialist subagents (intake, journal, calendar, email, vault organization, research, reading, PM, Linear, devops). No fixed pipeline — the wake's trigger and current value-priority pick the path.
- **Unified capture+command.** One inbox note + one SMS thread. You dump raw text, give instructions, ask questions; an `intake_agent` classifies and routes. No formatting required, no command syntax.
- **Event-driven, debounced.** A host-side dispatcher batches events with quiet/max-delay/buffer policies and wakes the agent with the batch in context. No long-running poll loops.
- **Value-prioritized wakes.** Every wake asks "what's the most valuable thing I can do right now?" Tier 1: time-sensitive obligations. Tier 2: advanceable user interests from the Linear backlog. Tier 3: long-horizon backburner. Token-budgeted; tier-3 work fills spare cycles when you're unavailable.
- **Read-only external creds + proposal queue for writes.** The agent container has read-only Gmail / Calendar / Linear-team access. User-state mutations (vault writes, calendar/email writes) go through a proposal queue you review in Obsidian. Mechanical Linear ops (status transitions, label updates) are auto-applied but still logged.
- **Linear is the issue tracker; Obsidian is knowledge + working notes.** Distinct surfaces, no mirror. Vault organization is its own first-class capability — the `vault_organizer` subagent incrementally proposes frontmatter and Obsidian Bases views over your existing notes.
- **Dev work, eventually.** v2 lets the agent pick up code-typed Linear issues and submit PRs to your repos (starting with this one). PR review is the approval gate; no special proposal needed.
- **Configurable provider routing.** Mix local models (Ollama) with cloud APIs (Anthropic, OpenRouter) per task class. Flip to all-local or all-cloud via config. Hard daily/weekly token budgets.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full design.

## Getting started

See [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) for the full setup walk-through (toolchain installs, secrets, first run, troubleshooting). The short version: install `uv`, `node`, `gh`; clone; copy `.env.example → .env` and fill in `LINEAR_API_KEY`; `uv sync --project agent`; `bash tools/linear whoami` to smoke test. To run the assistant itself, follow [pa_mcp/README.md](pa_mcp/README.md).

## Spec docs

- [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) — setup, first run, common operations
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — overall design, components, capability tiers
- [docs/PROPOSAL_FORMAT.md](docs/PROPOSAL_FORMAT.md) — proposal file schema
- [docs/BUDGET.md](docs/BUDGET.md) — token spend caps and self-throttling
- [docs/LINEAR_CONVENTIONS.md](docs/LINEAR_CONVENTIONS.md) — labels, priorities, states, issue templates
- [docs/VAULT_ORGANIZATION.md](docs/VAULT_ORGANIZATION.md) — frontmatter schemas + Bases view library
- [docs/DEVOPS.md](docs/DEVOPS.md) — v2 dev-work spec
- [docs/DEV_ATTENTION.md](docs/DEV_ATTENTION.md) — cross-repo dev attention bridge (PR digest, orchestrator handshake)

## Design philosophy

Opinionated defaults, clean configuration. Built primarily for the author, but structured so that forking and pointing it at a different vault / phone / Google account / Linear team is a config change, not a code change. Longer-term goal: a less technical user (say, a parent) could have this stood up and use it through Obsidian + SMS without touching the internals.

## License

MIT — see [LICENSE](LICENSE).
