# Convenience targets. Run `make help` to list.

.PHONY: help agent-sync lint fmt test

help:
	@echo "Targets:"
	@echo "  agent-sync     uv sync the agent package"
	@echo "  test           pytest on agent, unittest on pa_mcp"
	@echo "  lint           ruff check on agent"
	@echo "  fmt            ruff format on agent"

agent-sync:
	uv sync --project agent

test:
	uv run --project agent pytest agent/tests
	uv run --project agent python -m unittest discover -s pa_mcp/tests

lint:
	uv run --project agent ruff check agent

fmt:
	uv run --project agent ruff format agent
