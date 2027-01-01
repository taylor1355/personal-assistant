"""Which jobs run, which don't, and what the asker hears."""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from personal_assistant_agent.pc_jobs import queue
from personal_assistant_agent.pc_jobs.kinds import KINDS
from personal_assistant_agent.pc_jobs.queue import JobFailedError, Record, work_through

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
_CLI = Path(__file__).resolve().parents[2] / "tools" / "linear-pm" / "src" / "linear-cli.ts"


def line(identifier: str, title: str, made_by: str = "me", hours_ago: float = 1) -> str:
    created = (NOW - timedelta(hours=hours_ago)).isoformat()
    return json.dumps(
        {"identifier": identifier, "title": title, "createdAt": created, "madeBy": made_by}
    )


class FakeBoard:
    def __init__(self, *lines: str) -> None:
        self.lines = list(lines)
        self.comments: dict[str, str] = {}
        self.states: dict[str, str] = {}

    def queued_jobs(self) -> str:
        return "\n".join(self.lines)

    def comment(self, identifier: str, body: str) -> str:
        self.comments[identifier] = body
        return "ok"

    def set_state(self, state: str, *identifiers: str) -> str:
        self.states.update(dict.fromkeys(identifiers, state))
        return "ok"


@pytest.fixture
def ran() -> list[str]:
    return []


@pytest.fixture
def go(tmp_path: Path, ran: list[str]) -> Callable[[FakeBoard], int]:
    def job(name: str) -> Callable[[], list[str]]:
        def work() -> list[str]:
            ran.append(name)
            if name == "restart":
                raise JobFailedError("it didn't come back")
            if name == "update":
                raise KeyError("secret-path")
            return ["708 passed", "``` @someone"]

        return work

    def start(board: FakeBoard) -> int:
        kinds = {name: job(name) for name in ("tests", "restart", "update")}
        return work_through(board, Record(tmp_path / "taken.json"), kinds, lambda: NOW)

    return start


def test_runs_the_oldest_first_and_answers(go: Callable[[FakeBoard], int], ran: list[str]):
    board = FakeBoard(line("PA-2", "restart"), line("PA-1", "tests", hours_ago=2))
    assert go(board) == 2
    assert ran == ["tests", "restart"]
    assert board.states == {"PA-1": "Done", "PA-2": "Canceled"}
    # Everything in one code block, so that nothing in it can mention or link.
    assert board.comments["PA-1"] == "```\n708 passed\n''' @someone\n```"
    assert board.comments["PA-2"] == "```\nFailed: it didn't come back.\n```"


@pytest.mark.parametrize(
    ("job", "why"),
    [
        (line("PA-1", "tests", made_by="an integration"), "made by an integration"),
        (line("PA-1", "tests", made_by="a bot"), "made by a bot"),
        (line("PA-1", "tests", made_by="someone else"), "made by someone else"),
        (line("PA-1", "delete-files"), "isn't a kind of job"),
        (line("PA-1", "tests; restart"), "isn't a kind of job"),
        (line("PA-1", "Tests"), "isn't a kind of job"),
        (line("PA-1", "tests", hours_ago=25), "more than 24 hours old"),
    ],
)
def test_refuses_and_says_why(
    go: Callable[[FakeBoard], int], ran: list[str], job: str, why: str
):
    board = FakeBoard(job)
    assert go(board) == 0
    assert ran == []
    assert why in board.comments["PA-1"]
    assert board.states == {"PA-1": "Canceled"}


def test_a_reopened_job_does_not_run_again(go: Callable[[FakeBoard], int], ran: list[str]):
    board = FakeBoard(line("PA-1", "tests"))
    assert [go(board), go(board)] == [1, 0]
    assert ran == ["tests"]


def test_too_many_in_a_day_wait(
    go: Callable[[FakeBoard], int], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(queue, "MAX_PER_DAY", 2)
    refused = [line(f"PA-{n}", "tests", made_by="a bot", hours_ago=2) for n in range(5)]
    board = FakeBoard(*refused, *(line(f"PA-{n}", "tests") for n in range(5, 8)))
    # What is refused doesn't use up the day.
    assert go(board) == 2
    assert list(board.states.values()) == ["Canceled"] * 5 + ["Done"] * 2


def test_a_fault_is_reported_without_its_words(go: Callable[[FakeBoard], int]):
    board = FakeBoard(line("PA-1", "update"))
    go(board)
    assert board.comments["PA-1"] == "```\nFailed: a fault in the job, KeyError.\n```"


@pytest.mark.parametrize("bad", ["not json", json.dumps({"identifier": "PA-1", "title": "tests"})])
def test_a_list_in_another_form_runs_nothing(
    go: Callable[[FakeBoard], int], ran: list[str], bad: str
):
    with pytest.raises(JobFailedError):
        go(FakeBoard(line("PA-2", "tests"), bad))
    assert ran == []


def test_the_docs_list_every_kind():
    docs = (Path(__file__).resolve().parents[2] / "docs" / "PC_JOBS.md").read_text("utf-8")
    table = docs.split("## Ask for a job")[0]
    assert set(re.findall(r"\| `([\w-]+)` \|", table)) == set(KINDS)


def test_the_assistants_linear_tools_cannot_choose_a_project():
    # Its create and update go through these two functions. With a project, a mail that
    # talks the local model into something could make a job.
    source = _CLI.read_text(encoding="utf-8")
    for name in ("createIssue", "updateIssue"):
        body = source.split(f"async function {name}(")[1].split("\nasync function ")[0]
        assert "project" not in body.lower(), name
    # Its life-task tool puts issues in one fixed project, and that isn't the jobs one.
    life_task = source.split("async function createLifeTask(")[1].split("\nasync function ")[0]
    assert life_task.count("findTeamProject(") == 1
    assert "findTeamProject(LIFE_TASKS_PROJECT)" in life_task
    assert 'const LIFE_TASKS_PROJECT = "Personal";' in source
    fields = source.split("interface LifeTaskInput {")[1].split("}")[0]
    assert "project" not in fields.lower()
