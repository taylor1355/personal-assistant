# Getting Started

Setup guide for developing in this repo on a fresh machine, or moving an existing setup. To run the assistant itself, do this first and then follow [pa_mcp/README.md](../pa_mcp/README.md).

The repo runs on Windows / macOS / Linux. Commands are shown for Windows-with-Git-Bash first (the author's environment) with notes for the others.

## Prerequisites

| Tool | Minimum | Required when |
|---|---|---|
| `git` | any modern | always |
| `uv` | 0.x (recent) | always — manages Python env |
| Python | 3.13 | always (installed via `uv python install`) |
| Node.js + npm | 18+ | always — runs the Linear TS CLI |
| `gh` (GitHub CLI) | 2.0+ | needed for `gh auth login` so push/PR works without a PAT in your URL |

## 1. Install the toolchain

### Windows (PowerShell, run as your user — UAC prompts handle elevation)

```powershell
# uv (no admin)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

# Python via uv (after uv is installed and on PATH)
uv python install 3.13

# Node.js LTS
winget install --id OpenJS.NodeJS.LTS --accept-source-agreements --accept-package-agreements

# GitHub CLI
winget install --id GitHub.cli --accept-source-agreements --accept-package-agreements
```

Open a fresh terminal so PATH picks up the new tools, then verify:

```powershell
git --version; uv --version; node --version; npm --version; gh --version
```

If `winget install` for `gh` reports an installer error, run the same command in an elevated PowerShell — the gh MSI requests admin via UAC, which doesn't propagate from a non-elevated session.

### macOS

```bash
# uv
curl -LsSf https://astral.sh/uv/install.sh | sh

# the rest, via Homebrew
brew install python@3.13 node gh

uv python install 3.13
```

### Linux (Debian/Ubuntu shown; adapt to your distro)

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
sudo apt update && sudo apt install -y nodejs npm
sudo apt install -y gh   # or follow https://cli.github.com/manual/installation
uv python install 3.13
```

## 2. Clone and authenticate

```bash
git clone https://github.com/taylor1355/personal-assistant.git
cd personal-assistant

gh auth login    # GitHub.com → HTTPS → authorize git → web browser flow
```

`gh auth login` configures git credentials for HTTPS, so subsequent `git push` Just Works.

## 3. Configure secrets and per-user settings

Two files are gitignored and need to live on each machine.

### `.env` — secrets and per-machine paths

```bash
cp .env.example .env
```

Then edit `.env`. Minimum keys to fill:

| Variable | Required for | How to obtain |
|---|---|---|
| `LINEAR_API_KEY` | everything that touches Linear | Linear → Settings → API → Personal API keys → Create |
| `LINEAR_TEAM_KEY` | everything that touches Linear | defaults to `PA`; only change if you forked into a different team |

`.env.example` documents every variable.

### `.claude/settings.local.json` — per-user Claude Code permissions (optional)

Only relevant if you use Claude Code on this repo. Contains `additionalDirectories` (paths Claude is allowed to read outside the repo) and a Bash-allowlist for the local `uv` path. Either copy from another machine of yours, or let Claude Code regenerate it via permission prompts on first use.

### `config/user.yaml` (optional)

Your name, time zone and the Linear projects that the assistant remembers. Copy it from `config/user.yaml.example`. Without it, the defaults there apply.

## 4. Install dependencies

```bash
# Python: uv reads agent/pyproject.toml and creates agent/.venv
uv sync --project agent

# TypeScript Linear CLI: deps install on first invocation via npx --prefix
bash tools/linear whoami
```

The Linear CLI install is a few seconds the first time, instant on subsequent runs.

If `bash tools/linear whoami` prints something like:

```
User:   <your name> <your email>
Team:   Personal Assistant (PA)
States: Triage, Backlog, Canceled, Todo, Done, Blocked, Duplicate, In Progress, In Review
Labels: agent, bug, devops, docs, ... track-build, track-use, urgent, vault-organization
```

…the chain is healthy: Node + npm + Linear API key + team are all wired.

## 5. Verify

```bash
# The Python tests
uv run --project agent pytest agent/tests -q

# Static analysis
uv run --project agent ruff check agent
uv run --project agent mypy agent/src

# Linear backlog
bash tools/linear status
```

If you forked into a fresh Linear team, run `bash tools/linear setup-labels` first to create the labels.

## 6. Common operations

| What you want to do | Command |
|---|---|
| Look at the backlog | `bash tools/linear status` (overview), `bash tools/linear next` (top picks), `bash tools/linear blocked` (stuck) |
| Read an issue's detail | `bash tools/linear issue PA-N` |
| Create an issue from CLI | `bash tools/linear create "Title" --priority 3 --label feature --label agent --label track-build --state Backlog` |
| Pick up an issue (start work) | `bash tools/linear pickup PA-N` |
| Mark an issue done | `bash tools/linear done PA-N` |
| Add a blocker relation | `bash tools/linear link PA-blocker PA-blocked` |
| Run a single test file | `uv run --project agent pytest agent/tests/test_<x>.py -v` |
| Find an existing helper before adding a new one | use the `pattern-auditor` agent (see `.claude/agents/`) |

## 7. Where to find what

| Topic | Document |
|---|---|
| Overall architecture | [ARCHITECTURE.md](ARCHITECTURE.md) |
| Project-specific architectural rules | [.claude/rules/architecture.md](../.claude/rules/architecture.md) |
| Code style + dev patterns | [.claude/rules/development-patterns.md](../.claude/rules/development-patterns.md) |
| Testing conventions | [.claude/rules/testing.md](../.claude/rules/testing.md) |
| Proposal file format | [PROPOSAL_FORMAT.md](PROPOSAL_FORMAT.md) |
| Linear labels, priorities, templates | [LINEAR_CONVENTIONS.md](LINEAR_CONVENTIONS.md) |
| Vault organization (frontmatter, Bases) | [VAULT_ORGANIZATION.md](VAULT_ORGANIZATION.md) |
| Dev work by the assistant (an idea, not built) | [DEVOPS.md](DEVOPS.md) |
| Single-page index | [../CLAUDE.md](../CLAUDE.md) |

## Migrating from another machine

Same as a fresh install above, with two shortcuts:

1. Copy `.env` from the old machine instead of editing `.env.example`.
2. Optionally copy `.claude/settings.local.json` for the same Claude Code permissions; the `uv.exe` path inside may need updating.

Everything else (`agent/.venv/`, `tools/linear-pm/node_modules/`, `__pycache__/`) regenerates on first sync. Don't bother transferring those — they're machine-specific and recreated by `uv sync` and the first `tools/linear` invocation.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `uv: command not found` | uv not on PATH; open a fresh terminal after install. On Windows the installer puts it in `%USERPROFILE%\.local\bin\`. |
| `LINEAR_API_KEY not found` | `.env` missing or key not set; copy `.env.example` and fill in. |
| `Error: program not found: npx` (Python wrapper) | Node not installed or not on PATH; install per step 1 and reopen the shell. |
| `pytest` "FileNotFoundError" creating dir under `tmp_path` | not seen in current main; if it returns, file an issue with `bug` label. |
| `ruff` complains after pulling latest | `uv sync --project agent` to pick up any new dev deps. |
| Linear `whoami` reports "Team … not found" | `LINEAR_TEAM_KEY` in `.env` doesn't match an existing team; check the value and team key in Linear's UI. |
| Hooks/permissions prompt floods Claude Code | re-create `.claude/settings.local.json` from another machine, or grant permissions inline once. |
