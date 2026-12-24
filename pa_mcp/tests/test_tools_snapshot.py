"""The model check shows a model the same tools as the server does.

``orchestrator_check/tools.json`` is a copy, so that the check never imports the
server and its ``.env``. After changing a tool, write the copy again:

    uv run --project agent python pa_mcp/tests/test_tools_snapshot.py
"""
from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = REPO_ROOT / "agent/src/personal_assistant_agent/orchestrator_check/tools.json"


def server_tools() -> list[dict]:
    with tempfile.TemporaryDirectory() as vault:
        env = {"PA_REPO_ROOT": str(REPO_ROOT), "VAULT_ROOT": vault, "LINEAR_API_KEY": "test-key"}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(sys, "path", [str(REPO_ROOT / "pa_mcp"), *sys.path]),
        ):
            sys.modules.pop("pa_tools_server", None)
            try:
                server = importlib.import_module("pa_tools_server")
                listed = asyncio.run(server.mcp.list_tools())
            finally:
                sys.modules.pop("pa_tools_server", None)
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                # Python 3.13 drops a docstring's indentation and 3.11 keeps it.
                "description": inspect.cleandoc(tool.description or ""),
                "parameters": tool.inputSchema,
            },
        }
        for tool in listed
    ]


class ToolsSnapshot(unittest.TestCase):
    def test_copy_matches_the_server(self) -> None:
        self.assertEqual(json.loads(SNAPSHOT.read_text(encoding="utf-8")), server_tools())


if __name__ == "__main__":
    text = json.dumps(server_tools(), indent=1, ensure_ascii=False) + "\n"
    SNAPSHOT.write_text(text, encoding="utf-8")
