# personal-assistant

A personal assistant on the user's own Windows PC. Obsidian + Telegram as interfaces, Linear as issue-tracking backbone, every user-state mutation is a reviewable proposal. The live system is the Hermes harness with a local model, the `pa_mcp/` tools server, and the applier in `agent/`; see [README.md](README.md#what-runs-today). Python + TypeScript (Linear CLI).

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
    memory/, mail/, listings/, pc_jobs/, orchestrator_check/
  tests/                    pytest, mocks subprocess + model
scripts/                applier task installer, Google OAuth setup
tools/
  linear                bash wrapper around the TS CLI
  linear-pm/            TS CLI using @linear/sdk
config/                 *.yaml.example — committed; *.yaml — gitignored
docs/                   ARCHITECTURE, PROPOSAL_FORMAT, LINEAR_CONVENTIONS,
                        VAULT_ORGANIZATION, DEVOPS
.claude/
  rules/                project-specific principles (architecture, dev-patterns, testing)
  skills/               dev-time workflows (work, audit, pr, subagent-scaffold, trigger-wire)
  agents/               utility agents (code-quality, doc-alignment, expert-debugger,
                        pattern-auditor, thread-dev, product-manager)
```

## Architectural Principles (full text in [.claude/rules/architecture.md](.claude/rules/architecture.md))

1. **Proposal queue invariant** — the model never changes the vault outside `00 - Assistant/`. It proposes, the user approves, the applier applies.
2. **Linear and Obsidian have distinct purposes** — no mirror. Linear is the issue tracker; Obsidian is knowledge + working notes.
3. **Private text stays with a model on this PC** unless the user decides otherwise.
4. **Code decides what it can** — rules and schemas first, the model for the rest.
5. **Reusable with opinionated defaults** — onboarding a different user is config, not code.

Full design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Anti-patterns

| Don't | Do |
|---|---|
| A model tool that writes to the vault, calendar, email, or any user state directly | `proposal_enqueue` → the applier applies after approval |
| Applying a proposal without schema validation | Validate against typed schema; reject unknown action types |
| Hardcoded vault paths, OAuth tokens, phone numbers, API keys in source | `config/user.yaml` or `.env` |
| A write credential where the model can reach it | Keep it with the separate process that needs it |
| Silent `if not x: return` at system boundaries | Log + early return — bugs should be visible at boundaries |
| Mutable default args (`def f(xs=[])`) | `def f(xs=None): xs = xs or []` |
| Mocking the proposal-queue invariant in tests (e.g., direct vault write) | Fix the code; tests prove the invariant |
| Going around `LinearClient` with raw subprocess calls | Use `LinearClient`; add a method if missing |
| Bare `except:` / `except Exception:` swallowing | Catch specific exception types; let unexpected ones propagate |
| Magic strings for action types / states / labels | Enums (Python) / string-literal unions (TS) |
| Cross-language contracts as undocumented dicts | Pydantic on the Python side, mirrored TS type — same shape |
| Branch from main and merge later for in-flight work | Linear-issue-prefixed branches: `feature/PA-12-intake-agent`; PR per issue |

## Code Style

- **Python**: type hints throughout. `from __future__ import annotations`. `snake_case` / `PascalCase` / `SCREAMING_SNAKE_CASE`. `_prefix` for private. Pydantic models for data crossing process boundaries. Comments explain *why*; identifier names cover *what*. Write timelessly — no "new", "old", "future" in comments.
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

Types: `feat`, `fix`, `refactor`, `docs`, `chore`, `test`, `perf`. Scopes follow the project structure: `agent`, `pa-mcp`, `scripts`, `tools`, `docs`, `infra`.

## Reference Index

| Topic | Location |
|---|---|
| Architecture and components | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Proposal file schema + validation | [docs/PROPOSAL_FORMAT.md](docs/PROPOSAL_FORMAT.md) |
| Linear labels, priorities, states, templates | [docs/LINEAR_CONVENTIONS.md](docs/LINEAR_CONVENTIONS.md) |
| Frontmatter schemas + Bases view library | [docs/VAULT_ORGANIZATION.md](docs/VAULT_ORGANIZATION.md) |
| v2 dev-work spec | [docs/DEVOPS.md](docs/DEVOPS.md) |
| Project-specific architectural rules | [.claude/rules/architecture.md](.claude/rules/architecture.md) |
| Code style + common patterns | [.claude/rules/development-patterns.md](.claude/rules/development-patterns.md) |
| Testing patterns | [.claude/rules/testing.md](.claude/rules/testing.md) |
| Linear backlog (PA team) | linear.app — team Personal Assistant, prefix `PA-` |
