"""Which waiting jobs run, and what the asker hears.

A job is an issue in Linear's "PC jobs" project whose title is the name of a
kind, and nothing else. There are no arguments, and the description is never
read. So whatever text an asker has seen, in mail, a journal or a web page, the
most it can lead to is one of the kinds in ``kinds``, done as written there.
"""
from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from personal_assistant_agent.tools.linear_cli import LinearError

logger = logging.getLogger(__name__)

# A job that waited longer was asked for under other circumstances.
MAX_AGE = timedelta(hours=24)
# Far more than a day's work needs. It stops a loop of jobs that ask for jobs.
MAX_PER_DAY = 24
_KEEP_RECORD = timedelta(days=90)


class JobFailedError(Exception):
    """A job didn't work out. The message goes to Linear, so it never quotes private text."""


class QueuedJob(BaseModel):
    """One line of ``linear queued-jobs``. TS mirror: linear-cli.ts :: QueuedJobLine."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    identifier: str
    title: str
    created_at: AwareDatetime = Field(alias="createdAt")
    made_by: Literal["me", "a bot", "an integration", "someone else"] = Field(alias="madeBy")


class _Taken(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    at: AwareDatetime
    ran: bool


class Board(Protocol):
    """The part of ``LinearClient`` that the queue uses."""

    def queued_jobs(self) -> str: ...

    def comment(self, identifier: str, body: str) -> str: ...

    def set_state(self, state: str, *identifiers: str) -> str: ...


class Record:
    """Which jobs were taken, and when each one that ran did, in a file on the PC.

    Linear alone can't say: moving a finished job back to "Todo" must not run it again.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        taken = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self._taken = TypeAdapter(dict[str, _Taken]).validate_python(taken)

    def __contains__(self, identifier: str) -> bool:
        return identifier in self._taken

    def ran_since(self, moment: datetime) -> int:
        return sum(job.at >= moment and job.ran for job in self._taken.values())

    def add(self, identifier: str, now: datetime, ran: bool) -> None:
        kept = {i: job for i, job in self._taken.items() if job.at >= now - _KEEP_RECORD}
        self._taken = {**kept, identifier: _Taken(at=now, ran=ran)}
        unfinished = self._path.with_suffix(".part")
        unfinished.write_text(
            json.dumps({i: job.model_dump(mode="json") for i, job in self._taken.items()}),
            encoding="utf-8",
        )
        os.replace(unfinished, self._path)


def read_queue(lines: str) -> list[QueuedJob]:
    """Oldest first. A line in another form is an error, never a job to guess at."""
    try:
        jobs = [QueuedJob.model_validate_json(line) for line in lines.splitlines() if line.strip()]
    except ValidationError:
        raise JobFailedError("Linear's list of jobs isn't in the expected form") from None
    return sorted(jobs, key=lambda job: job.created_at)


def refusal(job: QueuedJob, kinds: Iterable[str], now: datetime) -> str | None:
    """Why this job may not run, or None."""
    if job.made_by != "me":
        return f"it was made by {job.made_by}, not by the owner of this PC's Linear key"
    if job.title not in kinds:
        return f"its title isn't a kind of job. The kinds are: {', '.join(sorted(kinds))}"
    if now - job.created_at > MAX_AGE:
        return f"it is more than {MAX_AGE.total_seconds() / 3600:.0f} hours old"
    return None


def work_through(
    board: Board,
    record: Record,
    kinds: Mapping[str, Callable[[], list[str]]],
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    """Run what may run, one job after the other. Returns how many ran."""
    ran = 0
    for job in read_queue(board.queued_jobs()):
        now = clock()
        if job.identifier in record:
            continue
        reason = refusal(job, kinds, now)
        if reason:
            record.add(job.identifier, now, ran=False)
            logger.warning("%s didn't run: %s", job.identifier, reason)
            _answer(board, job, "Canceled", [f"Didn't run: {reason}."])
            continue
        if record.ran_since(now - timedelta(days=1)) >= MAX_PER_DAY:
            logger.warning("%d jobs in a day, so the rest wait", MAX_PER_DAY)
            break
        # Before it runs: a job that takes the PC down must not start again after it.
        record.add(job.identifier, now, ran=True)
        logger.info("%s: %s", job.identifier, job.title)
        ran += 1
        try:
            _answer(board, job, "Done", kinds[job.title]())
        except JobFailedError as exc:
            logger.warning("%s failed: %s", job.identifier, exc)
            _answer(board, job, "Canceled", [f"Failed: {exc}."])
        except LinearError:
            raise  # the answer didn't get through, so another one won't either
        except Exception as exc:
            # The asker has to hear of it. Its own words stay here, in the log.
            logger.exception("%s failed", job.identifier)
            _answer(board, job, "Canceled", [f"Failed: a fault in the job, {type(exc).__name__}."])
    return ran


def _answer(board: Board, job: QueuedJob, state: str, lines: list[str]) -> None:
    # As code, so that nothing in it turns into a mention, a link or formatting.
    body = "\n".join(lines).replace("```", "'''")
    board.comment(job.identifier, f"```\n{body}\n```")
    board.set_state(state, job.identifier)
