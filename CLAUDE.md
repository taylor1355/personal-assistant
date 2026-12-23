# personal-assistant

A personal assistant on the user's own Windows PC. Obsidian + Telegram as interfaces, Linear as issue-tracking backbone, every user-state mutation is a reviewable proposal. The live system is the Hermes harness with a local model, the `pa_mcp/` tools server, and the applier in `agent/`; see [README.md](README.md#what-runs-today). Python + TypeScript (Linear CLI).

The NeMo agent (`wake`, `agents/`), the Go services and the container described in ARCHITECTURE.md are the first design and don't run. Read "agent container" there and below as "the model's toolset", and "executor" as the applier.

## Commands

```bash
# Python agent
uv sync --project agent                                      # install deps (PEP 735, dev included)
uv run --project agent pytest agent/tests -v                # run all tests
uv run --project agent ruff check agent                     # lint
uv run --project agent mypy agent/src                       # type-check
uv run --project agent python -m unittest discover -s pa_mcp/tests   # MCP server tests
uv run --project agent apply-proposals --vault-root <vault>  # one applier sweep; writes to that vault

# Linear (TS CLI; see docs/LINEAR_CONVENTIONS.md)
bash tools/linear whoami                                    # smoke test
bash tools/linear status                                    # board overview
bash tools/linear setup-labels                              # idempotent label population

# Go services (when implemented)
cd executor && go test ./... -count=1
cd executor && go vet ./...
```

`make help` lists conveniences. Tests must pass before any commit.

## Project Structure

```
pa_mcp/                 Python — the live MCP tools server + Hermes skills
agent/                  Python — shared package used by pa_mcp and the applier
  src/personal_assistant_agent/
    applier.py              applies approved proposals (scheduled task on the PC)
    models.py               Pydantic models (Proposal, frontmatter, etc.)
    google_calendar.py      read-only calendar access
    tools/                  vault_read, proposal_enqueue, linear_cli
    cli.py, agents/         first design (NeMo); not used by the live system
  tests/                    pytest, mocks subprocess + LLM
scripts/                applier task installer, Google OAuth setup
executor/, sync/        Go stubs from the first design; not used
tools/
  linear                bash wrapper around the TS CLI
  linear-pm/            TS CLI using @linear/sdk
config/                 *.yaml.example — committed; *.yaml — gitignored
docs/                   ARCHITECTURE, PROPOSAL_FORMAT, BUDGET, LINEAR_CONVENTIONS,
                        VAULT_ORGANIZATION, DEVOPS
.claude/
  rules/                project-specific principles (architecture, dev-patterns, testing)
  skills/               dev-time workflows (work, audit, pr, subagent-scaffold, trigger-wire)
  agents/               utility agents (code-quality, doc-alignment, expert-debugger,
                        pattern-auditor, thread-dev, product-manager)
```

## Architectural Principles (full text in [.claude/rules/architecture.md](.claude/rules/architecture.md))

1. **Proposal queue invariant** — the agent container never mutates user state. Writes go through structured proposals, the executor applies them. Some Linear ops are auto-applied (still logged).
2. **Agentic dispatch** — root agent routes per-trigger to specialist subagents. No fixed pipeline.
3. **Event-driven, debounced** — host-side dispatcher batches events; agent wakes with batch in context, runs to completion, exits.
4. **Value-prioritized wakes** — every wake ranks tier-1 obligations / tier-2 user-interest / tier-3 backburner work, picks the most valuable thing it can do within budget.
5. **Token-budgeted** — daily/weekly hard caps; soft target; tier-3 self-throttles.
6. **Linear and Obsidian have distinct purposes** — no mirror. Linear is the issue tracker; Obsidian is knowledge + working notes.
7. **Configurable provider routing** — model selection is config; code paths are provider-agnostic except for native-feature branches.
8. **Decoupled vault** — the agent works on its own copy; sync daemon bridges to user's vault.
9. **Reusable with opinionated defaults** — onboarding a different user is config, not code.

Full design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Anti-patterns

| Don't | Do |
|---|---|
| Agent code writing to the vault, calendar, email, or any user state directly | `proposal_enqueue` → executor applies after approval |
| Executor applying a proposal without schema validation | Validate against typed schema; reject unknown action types |
| Hardcoded vault paths, OAuth tokens, phone numbers, API keys in source | `config/user.yaml`, `config/providers.yaml`, or `.env` |
| Write credentials in the agent container | Host-side services hold creds; container is read-only |
| `while True` poll loops in the agent | Event-driven wakes; agent runs once and exits |
| Silent `if not x: return` at system boundaries | Log + early return — bugs should be visible at boundaries |
| Mutable default args (`def f(xs=[])`) | `def f(xs=None): xs = xs or []` |
| Mocking the proposal-queue invariant in tests (e.g., direct vault write) | Fix the code; tests prove the invariant |
| Going around `LinearClient` with raw subprocess calls | Use `LinearClient`; add a method if missing |
| Bare `except:` / `except Exception:` swallowing | Catch specific exception types; let unexpected ones propagate |
| Magic strings for action types / states / labels | Enums (Python) / typed constants (Go) / string-literal unions (TS) |
| Cross-language contracts as undocumented dicts | Pydantic on Python side, mirrored Go struct, mirrored TS type — same shape |
| Branch from main and merge later for in-flight work | Linear-issue-prefixed branches: `feature/PA-12-intake-agent`; PR per issue |

## Code Style

- **Python**: type hints throughout. `from __future__ import annotations`. `snake_case` / `PascalCase` / `SCREAMING_SNAKE_CASE`. `_prefix` for private. Pydantic models for data crossing process boundaries. Comments explain *why*; identifier names cover *what*. Write timelessly — no "new", "old", "future" in comments.
- **Go**: `gofmt` + `go vet`. Idiomatic camelCase / PascalCase. Wrap errors with `fmt.Errorf("...: %w", err)`. No `panic` in service code; return errors. Package-level docs on every public package.
- **TypeScript**: strict mode (already on). Avoid `any` without inline justification. Explicit return types on exported functions. Prefer string-literal unions over enums for serialization-facing types.
- **Universal**: early returns, flat over nested. One responsibility per function. If a function description needs the word "and" twice, split it.

Full guidelines: [.claude/rules/development-patterns.md](.claude/rules/development-patterns.md).

## Skills (dev-time, in `.claude/skills/`)

| Skill | Purpose |
|---|---|
| `/work [issue ids]` | Development orchestrator: dispatches issues to worktree thread agents in parallel, owns delivery (PRs) + the Linear lifecycle. See [docs/DEV_WORKFLOW.md](docs/DEV_WORKFLOW.md) |
| `/audit [path]` | Adversarial review: bugs, gaps, stale docs, missing tests |
| `/pr [pr-number]` | PR pipeline: lint → test → docs → commit → create PR |
| `/subagent-scaffold` | Generate a new subagent file with consistent shape |
| `/trigger-wire` | Wire a new wake trigger end-to-end (source + handler + config + tests) |

Utility agents (used by skills): `code-quality`, `doc-alignment`, `expert-debugger`, `pattern-auditor`. `/work` dispatches `thread-dev` (worktree edit-and-verify worker) and `product-manager` (Linear survey).

Runtime capabilities of the assistant itself (not skills) live in `agent/` and `docs/PROPOSAL_FORMAT.md`.

## Process

- **Never commit without user approval.** Never push without being asked.
- **Read code before editing.** Verify signatures, check existing patterns, test assumptions.
- **Run tests before proposing commits.** Full suite must pass; flaky tests get fixed or filed as Linear issues, not skipped.
- **Focused commits** — separate fixes, refactors, docs. Reference Linear issues in commit subjects when working from one (`feat(agent): debounced inbox dispatcher (PA-12)`).
- **Pre-existing failures**: don't paper over. File a Linear issue with the `bug` label and proceed; don't let it block unrelated work.
- **Linear lifecycle** — issues auto-transition `Todo → In Progress → Done` via the `/work` orchestrator + Linear's GitHub integration (`Fixes PA-<id>` in the PR body drives done-on-merge). Don't hand-transition issues you're working on. Setup: [docs/DEV_WORKFLOW.md](docs/DEV_WORKFLOW.md).
- **Branch naming**: `<type>/PA-<id>-<slug>` where type ∈ {feature, fix, refactor, docs, chore}.

## Commit Messages

```
type(scope): short subject (PA-NN)

Body explains *why* in 1-3 short paragraphs. List affected files only
if non-obvious. Note breaking changes or migration steps.

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>
```

Types: `feat`, `fix`, `refactor`, `docs`, `chore`, `test`, `perf`. Scopes follow the project structure: `agent`, `executor`, `sync`, `tools`, `docs`, `infra`.

## Reference Index

| Topic | Location |
|---|---|
| Architecture, components, capability tiers | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Proposal file schema + validation | [docs/PROPOSAL_FORMAT.md](docs/PROPOSAL_FORMAT.md) |
| Token spend caps and self-throttling | [docs/BUDGET.md](docs/BUDGET.md) |
| Linear labels, priorities, states, templates | [docs/LINEAR_CONVENTIONS.md](docs/LINEAR_CONVENTIONS.md) |
| Frontmatter schemas + Bases view library | [docs/VAULT_ORGANIZATION.md](docs/VAULT_ORGANIZATION.md) |
| v2 dev-work spec | [docs/DEVOPS.md](docs/DEVOPS.md) |
| Project-specific architectural rules | [.claude/rules/architecture.md](.claude/rules/architecture.md) |
| Code style + common patterns | [.claude/rules/development-patterns.md](.claude/rules/development-patterns.md) |
| Testing patterns | [.claude/rules/testing.md](.claude/rules/testing.md) |
| Linear backlog (PA team) | linear.app — team Personal Assistant, prefix `PA-` |
