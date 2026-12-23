"""Regression test for PA-102 round-3: pa_tools_server must survive Linear failures.

The round-2 fix narrowed substrate.refresh's `except` to `LinearError`, but
pa_tools_server loaded linear_cli via _load_module under a second module name
(pa_linear_cli), creating a second LinearError class object. The narrowed
except never fired in production: one failing project escaped refresh() and
the MCP call errored out instead of returning a note.

The fix imports LinearClient from the package directly (single class
identity). This test makes _linear.project_states raise and asserts
memory_refresh returns a note instead of raising.
"""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]


class MemoryRefreshSurvivesLinearFailure(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name) / "vault"
        self.vault.mkdir()

        # The server reads its environment at import. Override rather than
        # default it: on the live machine VAULT_ROOT is the real vault. The
        # dummy key also wins over a key in the checkout's own .env.
        env = {
            "PA_REPO_ROOT": str(REPO_ROOT),
            "VAULT_ROOT": str(self.vault),
            "LINEAR_API_KEY": "test-key",
        }
        for patch in (
            mock.patch.dict(os.environ, env),
            mock.patch.object(sys, "path", [str(REPO_ROOT / "pa_mcp"), *sys.path]),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        sys.modules.pop("pa_tools_server", None)
        self.addCleanup(sys.modules.pop, "pa_tools_server", None)
        self.server = importlib.import_module("pa_tools_server")

    def test_refresh_returns_note_when_project_states_raises(self) -> None:
        # Raise the class the client really raises; a second copy of it is
        # exactly the regression. Read it off the class, because a client loaded
        # as a standalone file isn't in sys.modules.
        error = type(self.server._linear).__init__.__globals__["LinearError"]
        with mock.patch.object(
            self.server._linear, "project_states", side_effect=error(1, "", "boom", [])
        ):
            result = self.server.memory_refresh()

        self.assertIn("note:", result)
        self.assertIn("snapshot failed", result)
        self.assertTrue((self.vault / "00 - Assistant" / "Memory").is_dir())


if __name__ == "__main__":
    unittest.main()
