"""What each kind of job does, with a stand-in for the PC."""
from __future__ import annotations

import logging
import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from personal_assistant_agent.pc_jobs import kinds, run
from personal_assistant_agent.pc_jobs.kinds import KINDS, Pc
from personal_assistant_agent.pc_jobs.queue import JobFailedError
from personal_assistant_agent.pc_jobs.run import linear_key


class FakePc(Pc):
    """``answers`` maps a part of a command to its output, or to an exit code."""

    def __init__(self, folder: Path) -> None:
        super().__init__(folder, folder)
        self.answers: dict[str, str | int] = {}
        self.ran: list[str] = []
        self.time = datetime(2027, 1, 2, 12, 0)
        self.gateways = [100, 200]  # its number before and after a restart
        self.watchdog = False
        self.launched: list[object] = []

    def run(self, *command: str, minutes: float = 2) -> subprocess.CompletedProcess[str]:
        text = " ".join(command)
        self.ran.append(text)
        found = next((v for k, v in self.answers.items() if k in text), "")
        code, out = (found, "secret-output") if isinstance(found, int) else (0, found)
        return subprocess.CompletedProcess(command, code, out, "secret-error")

    def ollama(self, path: str) -> dict[str, Any] | None:
        return {"version": "0.40.22"} if path == "/api/version" else {"models": [{"name": "m"}]}

    def now(self) -> datetime:
        return self.time

    def sleep(self, seconds: float) -> None:
        pass

    def supervisor(self) -> Any:
        def alive(record: dict[str, int] | None, process: object) -> str:
            return "alive" if record and record["pid"] else "dead"

        def read(path: str) -> dict[str, int]:
            stopped = any(command.startswith("taskkill") for command in self.ran)
            return {"pid": self.gateways[stopped]} if path == "pid" else {"pid": 7}

        config = SimpleNamespace(pid_path="pid", supervisor_lock_path="lock", gateway_cmd_path="go")
        return SimpleNamespace(
            Config=SimpleNamespace(from_env=lambda: config),
            Liveness=SimpleNamespace(ALIVE="alive"),
            read_json=read,
            find_process=lambda pid: object(),
            classify_liveness=alive,
            should_yield_to_existing=lambda lock, process: self.watchdog,
            launch_detached=self.launched.append,
        )


def test_status(tmp_path: Path):
    pc = FakePc(tmp_path)
    pc.answers = {"rev-list": "3", "rev-parse": "abc1234"}
    assert kinds.status(pc) == [
        "code: abc1234, 3 commits behind main",
        "assistant: running",
        "ollama: 0.40.22, loaded: m",
    ]


def test_tests_name_what_failed_and_nothing_more(tmp_path: Path):
    pc = FakePc(tmp_path)
    pc.answers = {
        "pytest": "..F\nsecret detail\nFAILED agent/tests/test_x.py::test_y - secret\n1 failed",
        "unittest": 1,
        "rev-parse": "abc1234",
    }
    assert kinds.tests(pc) == [
        "code: abc1234",
        "agent: 1 failed",
        "  failed: agent/tests/test_x.py::test_y",
        "tools server: failed",
    ]


@pytest.mark.parametrize(
    ("answers", "why"),
    [
        ({"--abbrev-ref": "feature/x"}, "isn't on main"),
        ({"--abbrev-ref": "main", "--porcelain": " M x.py"}, "changed by hand"),
        ({"--abbrev-ref": "main", "--ff-only": 128}, "git merge ended with code 128"),
    ],
)
def test_update_goes_no_other_way_than_forward(
    tmp_path: Path, answers: dict[str, str | int], why: str
):
    pc = FakePc(tmp_path)
    pc.answers = answers
    with pytest.raises(JobFailedError, match=why) as caught:
        kinds.update(pc)
    assert "secret" not in str(caught.value)
    assert not any("reset" in command or "checkout" in command for command in pc.ran)


def test_update_says_what_is_left_to_do(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pc = FakePc(tmp_path)
    heads = iter(["main", "a" * 40, "b" * 40])
    changed = "agent/uv.lock\nagent/src/x.py"

    def fake_git(pc: Pc, *args: str) -> str:
        if args[0] == "rev-parse":
            return next(heads)
        return changed if args[0] == "diff" else ""

    monkeypatch.setattr(kinds, "git", fake_git)
    assert kinds.update(pc) == [
        "updated: aaaaaaa to bbbbbbb",
        "packages: updated",
        "the assistant uses the new code after a restart",
    ]
    assert pc.ran == ["uv sync --project agent --locked --quiet"]


@pytest.mark.parametrize(("watchdog", "launched"), [(False, ["go"]), (True, [])])
def test_restart_starts_exactly_one(tmp_path: Path, watchdog: bool, launched: list[str]):
    pc = FakePc(tmp_path)
    pc.watchdog = watchdog
    assert kinds.restart(pc) == ["the assistant is running again"]
    assert pc.ran == ["taskkill /PID 100 /T /F"]
    assert pc.launched == launched


def test_restart_leaves_the_briefing_alone(tmp_path: Path):
    pc = FakePc(tmp_path)
    pc.time = datetime(2027, 1, 2, 7, 5)
    with pytest.raises(JobFailedError, match="briefing"):
        kinds.restart(pc)
    assert pc.ran == []


def test_restart_says_when_it_did_not_come_back(tmp_path: Path):
    pc = FakePc(tmp_path)
    pc.gateways = [100, 0]
    with pytest.raises(JobFailedError, match="didn't come back"):
        kinds.restart(pc)


def test_mail_jobs(tmp_path: Path):
    pc = FakePc(tmp_path)
    assert kinds.sort_mail(pc) == ["started. Ask for mail-counts in a while"]
    with pytest.raises(JobFailedError, match="no results yet"):
        kinds.mail_counts(pc)
    pc.mail_results.mkdir(parents=True)
    (pc.mail_results / "sorter.txt").write_text(
        "model: qwen3.8:27b\nsorted: 2 (0 by rules, 2 by the model)\n"
        "  receipt: under 5 | 3\nDinner with Zsuzsanna\npal@x.example\n",
        encoding="utf-8",
    )
    (pc.mail_results / "disagreements.part").write_text("secret", encoding="utf-8")
    assert kinds.mail_counts(pc) == [
        "== sorter",
        "model: qwen3.8:27b",
        "sorted: 2 (0 by rules, 2 by the model)",
        "  receipt: under 5 | 3",
        "held back: 2 lines",
        "",
    ]


def test_no_kind_deletes_or_asks_for_an_administrator():
    source = Path(kinds.__file__).read_text(encoding="utf-8").lower()
    for word in ("runas", "remove-item", "rmtree", "unlink(", "reg add", "--force", "reset"):
        assert word not in source, word
    assert set(KINDS) == {"status", "tests", "update", "restart", "sort-mail", "mail-counts"}


def test_a_fault_reaches_the_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(run, "linear_key", lambda env: "made-up")
    monkeypatch.setattr(run, "LinearClient", lambda **options: None)
    monkeypatch.setattr(logging.root, "handlers", [])
    (tmp_path / "pc-jobs").mkdir()
    (tmp_path / "pc-jobs" / "taken.json").write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError):
        run.main()
    for handler in logging.root.handlers:
        handler.close()
    assert "stopped by a fault" in (tmp_path / "pc-jobs" / "log.txt").read_text("utf-8")


def test_linear_key_is_read_from_the_env_file(tmp_path: Path):
    env = tmp_path / ".env"
    with pytest.raises(JobFailedError, match="no .env"):
        linear_key(env)
    env.write_text('OTHER=1\nLINEAR_API_KEY="lin_made_up"\n', encoding="utf-8")
    assert linear_key(env) == "lin_made_up"
