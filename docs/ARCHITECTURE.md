# Architecture

How the assistant that runs on the PC is put together. What it does today is in the [README](../README.md#what-runs-today), and what comes next in the [roadmap](ROADMAP.md).

Linked specs:
- [PROPOSAL_FORMAT.md](PROPOSAL_FORMAT.md) — proposal file schema
- [LINEAR_CONVENTIONS.md](LINEAR_CONVENTIONS.md) — labels, priorities, states, issue templates
- [VAULT_ORGANIZATION.md](VAULT_ORGANIZATION.md) — frontmatter schemas and Bases views
- [PC_JOBS.md](PC_JOBS.md) — jobs that Claude may have done on the PC
- [DEVOPS.md](DEVOPS.md) — idea, not built: the assistant writes pull requests itself

## Design principles

1. **Changes to user content go through a proposal queue.** The model never writes to the vault outside its own folder. It proposes, the user approves, and a separate process applies.
2. **Linear and Obsidian serve distinct purposes; no mirror.** Linear is the issue tracker. The vault is knowledge and working notes.
3. **Private text stays with a model stored on this PC** unless the user decides otherwise.
4. **Code decides what it can; the model does the rest.** Rules, counts and schemas come first, so that a model's mistake is caught or harmless.
5. **Reusable with opinionated defaults.** Another vault, calendar or Linear team is configuration, not code.

## Components

```
Telegram ── Hermes gateway ── local model (Ollama)
                 │
                 │ MCP
                 ▼
            pa_mcp/  tools: vault read, Linear, calendar, PR scan, memory, propose
                 │
   ┌─────────────┼──────────────────────────┐
   ▼             ▼                          ▼
Linear     00 - Assistant/           00 - Proposals/  ── user approves in Obsidian
(via CLI)  (the model may write)            │
                                            ▼
                              applier (scheduled task) ── the rest of the vault
```

| Piece | Where | Runs as |
|---|---|---|
| Harness | Hermes Agent, an unmodified clone outside this repo | the gateway, started at sign-in |
| Tools | `pa_mcp/pa_tools_server.py`, which reuses `agent/` | started by Hermes over stdio |
| Skills | `pa_mcp/skills/` | loaded by Hermes |
| Applier | `agent/.../applier.py` | a scheduled task, every 10 minutes |
| Gateway watchdog | `tools/hermes_gateway_supervisor.py` | a task at sign-in, once installed |
| Email sorter | `agent/.../mail/` | being built ([EMAIL_SORTER.md](EMAIL_SORTER.md)) |
| Job queue | `agent/.../pc_jobs/` | a scheduled task, once installed ([PC_JOBS.md](PC_JOBS.md)) |

## The proposal queue

The central invariant for irreversible mutation. See [PROPOSAL_FORMAT.md](PROPOSAL_FORMAT.md) for the file format and validation rules.

**Shape:** the `propose` tool writes a markdown file under `00 - Proposals/YYYY-MM-DD-HHMM-<slug>.md` with frontmatter declaring `action`, `target`, and `status: pending`. The user reviews in Obsidian and approves by flipping `status` to `approved`. The applier watches the folder, validates, applies via the typed adapter, and transitions to `applied` or `failed`. Applied proposals are moved to `00 - Proposals/Applied/YYYY-MM/`.

`00 - Proposals/` sits *outside* `00 - Assistant/` on purpose: the agent's general write tool is confined to `00 - Assistant/`, so it physically cannot create or approve a proposal — the only writer of the queue is the typed `propose` tool (always `status: pending`), and the only writer of `status: approved` is the user. Were the queue inside the agent's writable area, the boundary would rest on the agent choosing not to forge an approved proposal; here it rests on access control.

**Why markdown:** the user reviews in Obsidian directly. No extra UI, no extra database. The vault is the queue.

### What needs approval

| Change | Path |
|---|---|
| Vault content outside `00 - Assistant/` | `propose` → the user approves → the applier |
| Files in `00 - Assistant/` | written directly with `assistant_write` |
| Linear: create, comment, state, priority, link | written directly through `LinearClient` |

Linear writes have no proposal file and no audit log, and `linear_set_state` accepts any state, Canceled included. [LINEAR_CONVENTIONS.md](LINEAR_CONVENTIONS.md#bulk-operations) asks for approval of changes to more than five issues, and nothing enforces it yet (PA-11).

## Linear

Conventions are in [LINEAR_CONVENTIONS.md](LINEAR_CONVENTIONS.md). Everything goes through `tools/linear` (bash and TypeScript). Python code uses `LinearClient`, which calls the same CLI.

### Issue ownership lifecycle

The lifecycle (`Todo → In Progress → Done`) is implemented by the `/work` orchestrator together with Linear's GitHub integration. `/work` runs `tools/linear pickup` on dispatch; the Linear↔GitHub integration moves an issue to In Progress when a branch/PR references it and to Done when that PR merges (via `Fixes PA-<id>` in the PR body), so hand-merged PRs close their issue too. Non-dev issues closed by a proposal move to Done when the applier applies the closing proposal. Setup: [DEV_WORKFLOW.md](DEV_WORKFLOW.md).

## Security model

- The model is meant to get only the `pa_mcp` tools, skills and memory, and no terminal or file access. Hermes' config sets that, per platform ([pa_mcp/README.md](../pa_mcp/README.md)).
- Calendar and mail keys are read-only. Linear's API key has no granular scopes, so the team key is what keeps writes in the PA team.
- Proposals are validated against typed schemas when they are written and again before they are applied. Unknown action types are rejected.
- What the assistant reads can try to give it orders. So the writes it has without approval stay small, and the applier acts only on a status the user set.
- Private text goes only to a model stored on this PC. A local address doesn't prove that: Ollama also serves cloud models through it. So code that sends mail checks that Ollama lists the model with its weights and no remote host (`mail/local_model.py`). Setting `OLLAMA_NO_CLOUD=1` on the PC is a second lock.
- The email sorter holds its own Gmail key, limited to `gmail.readonly`, in a Windows account of its own, so neither the agent nor an assistant session can open it. The text it sends to Ollama isn't covered by that ([limits](EMAIL_SORTER.md#limits)). It refuses a key that can do more (`mail/gmail.py`).

## Prior art

- **`claude_partner` pattern** (`taylor1355/npc-simulation`) — topical knowledge files, session logs, scope-based autonomy. The assistant's self-management surface (`00 - Assistant/Knowledge/`, `Sessions/`) is modeled on it.
- **`productivity_tools` proposal pattern** (`taylor1355/npc`) — `suggest_actions` → reviewable `InboxAction` → `execute_actions`. The proposal queue is the same pattern at process scope.
- **`mind` cognitive architecture** (`taylor1355/npc`) — LangGraph-over-Pydantic pipeline; per-node tokens/latency telemetry via `merge_dicts` reducer; scored memory retrieval; safe validation-failure fallback. Memory scoring and telemetry transfer; the fixed-DAG shape does not.
- **`tools/linear` + PM/work skills** (`taylor1355/npc-simulation`) — bash + TS CLI using `@linear/sdk`; two-layer agent pattern (`linear` tactical, `product-manager` strategic); auto-approved lifecycle transitions in `/work`. Lifted with adaptations.
