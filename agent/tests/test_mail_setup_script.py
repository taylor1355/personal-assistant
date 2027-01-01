"""The email sorter's setup script, as far as it can be tested without a mailbox."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from personal_assistant_agent.mail.run import SIGN_IN_FILE

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _ROOT / "scripts" / "setup_email_sorter.ps1"


def test_script_is_ascii_for_windows_powershell():
    # Windows PowerShell 5.1 would read anything else in the PC's own code page.
    assert _SCRIPT.read_bytes().isascii()


def test_script_and_docs_name_the_same_model():
    default = re.search(r'\$Model = "([^"]+)"', _SCRIPT.read_text(encoding="ascii"))
    assert default is not None
    named: set[str] = set()
    for name in ("EMAIL_SORTER.md", "EMAIL_SURVEY.md"):
        named.update(re.findall(r"qwen[\w.]+:\w+", (_ROOT / "docs" / name).read_text("utf-8")))
    assert named == {default.group(1)}


def test_script_saves_the_sign_in_where_the_sorter_looks():
    assert f'"{SIGN_IN_FILE}"' in _SCRIPT.read_text(encoding="ascii")


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows PowerShell")
def test_script_refuses_any_other_account():
    # Also proves that Windows PowerShell can parse the whole file.
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_SCRIPT)]
        + ["-Account", "no-such-account"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1
    assert "Switch to 'no-such-account'" in result.stdout
