"""The email sorter's setup script, as far as it can be tested without a mailbox."""
from __future__ import annotations

import inspect
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from personal_assistant_agent.mail import room, scheduled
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


def test_script_and_program_agree():
    script = _SCRIPT.read_text(encoding="ascii")
    assert f'"{SIGN_IN_FILE}"' in script
    assert f'"{scheduled.RESULTS}"' in script
    assert f'"{scheduled.__name__}"' in script


def test_windows_stops_a_run_only_after_it_had_time_to_finish():
    hours = re.search(
        r"-ExecutionTimeLimit \(New-TimeSpan -Hours (\d+)\)", _SCRIPT.read_text(encoding="ascii")
    )
    assert hours is not None
    minutes = inspect.signature(room.Room).parameters["minutes"].default
    assert int(hours.group(1)) * 60 >= minutes + 10


def _run(tmp_path: Path, *options: str) -> subprocess.CompletedProcess[str]:
    command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_SCRIPT)]
    return subprocess.run(
        [*command, *options],
        capture_output=True,
        text=True,
        timeout=300,
        env={**os.environ, "LOCALAPPDATA": str(tmp_path)},
    )


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows PowerShell")
def test_script_stops_without_ollama_and_changes_nothing(tmp_path: Path):
    # Also proves that Windows PowerShell can parse the whole file.
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("Ollama may be running here")
    result = _run(tmp_path)
    assert result.returncode == 1
    assert "Stopped: no answer from Ollama" in result.stdout
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true",
    reason="makes a real scheduled task, so only on a throwaway Windows machine",
)
def test_schedule_runs_the_sorter_and_can_be_stopped(tmp_path: Path):
    name = ["-TaskName", "PA-EmailSorter-test"]
    made = _run(tmp_path, *name, "-ScheduleOnly")
    try:
        assert made.returncode == 0, made.stdout + made.stderr
        # Written by the task, in a process without a window or a terminal.
        assert "stopped: no Gmail sign-in is saved on this PC" in made.stdout
    finally:
        stopped = _run(tmp_path, *name, "-Stop")
    assert stopped.returncode == 0
    left = subprocess.run(["schtasks", "/query", "/tn", name[1]], capture_output=True)
    assert left.returncode != 0
