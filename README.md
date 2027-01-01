# personal-assistant

A personal assistant that runs on the user's own Windows PC, works from an Obsidian vault, Linear and Google Calendar, and turns every change to user content into a proposal the user approves.

## What runs today

| Piece | Where | What it does |
|---|---|---|
| Harness | [Hermes Agent](https://github.com/nousresearch/hermes-agent), an unmodified clone outside this repo | Runs a local model on Ollama, the Telegram chat and the scheduled briefing |
| Tools | [`pa_mcp/`](pa_mcp/README.md) | MCP server with vault, Linear, calendar and pull request tools. The model gets these and no shell or file access |
| Write path | `agent/src/personal_assistant_agent/applier.py` | Separate scheduled task that applies proposals the user approved in Obsidian |
| Gateway watchdog | `tools/hermes_gateway_supervisor.py` | Restarts the gateway if it crashes, once installed |

Being built, not running yet: an [email sorter](docs/EMAIL_SORTER.md) (`agent/src/personal_assistant_agent/mail/`) that reads Gmail and sorts it with a model on this PC.

Also being built, run by hand: a [listing watcher](docs/LISTING_WATCHER.md) (`agent/src/personal_assistant_agent/listings/`) that looks for homes for sale worth a visit.

The next steps are in [docs/ROADMAP.md](docs/ROADMAP.md).

**What leaves the PC:** the model is local, but chats and briefings go through Telegram, and tasks live in Linear. Neither is end-to-end encrypted.

## Getting started

See [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) for the full setup walk-through (toolchain installs, secrets, first run, troubleshooting). The short version: install `uv`, `node`, `gh`; clone; copy `.env.example → .env` and fill in `LINEAR_API_KEY`; `uv sync --project agent`; `bash tools/linear whoami` to smoke test. To run the assistant itself, follow [pa_mcp/README.md](pa_mcp/README.md).

## Spec docs

- [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) — setup, first run, common operations
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — overall design, components, capability tiers
- [docs/PROPOSAL_FORMAT.md](docs/PROPOSAL_FORMAT.md) — proposal file schema
- [docs/LINEAR_CONVENTIONS.md](docs/LINEAR_CONVENTIONS.md) — labels, priorities, states, issue templates
- [docs/VAULT_ORGANIZATION.md](docs/VAULT_ORGANIZATION.md) — frontmatter schemas + Bases view library
- [docs/DEVOPS.md](docs/DEVOPS.md) — v2 dev-work spec
- [docs/DEV_ATTENTION.md](docs/DEV_ATTENTION.md) — cross-repo dev attention bridge (PR digest, orchestrator handshake)

## Design philosophy

Opinionated defaults, clean configuration. Built primarily for the author, but structured so that forking and pointing it at a different vault / phone / Google account / Linear team is a config change, not a code change. Longer-term goal: a less technical user (say, a parent) could have this stood up and use it through Obsidian + SMS without touching the internals.

## License

MIT — see [LICENSE](LICENSE).
