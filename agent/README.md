# agent

The Python package that the live assistant shares. It holds no agent of its own: [Hermes](../README.md#what-runs-today) runs the model, and [`pa_mcp/`](../pa_mcp/README.md) gives it tools.

```bash
uv sync --project agent                      # from the repo root
uv run --project agent pytest agent/tests -q
```

## Layout

```
src/personal_assistant_agent/
  applier.py            applies approved proposals; a scheduled task on the PC
  models.py             the proposal format, as Pydantic models
  google_calendar.py    read-only calendar access
  tools/                vault_read, proposal_enqueue, linear_cli
  memory/               vault map, finished issues, continuity between days
  mail/                 the email sorter (docs/EMAIL_SORTER.md)
  listings/             the listing watcher (docs/LISTING_WATCHER.md)
  pc_jobs/              the queue of jobs for the PC (docs/PC_JOBS.md)
  orchestrator_check/   tries a model on made-up tasks with the real tool list
```
