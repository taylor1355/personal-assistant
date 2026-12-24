"""What the survey remembers, in one SQLite file in the sorter's private folder.

Like the record of decisions, it holds message ids, senders and verdicts, never
a subject or any text. Every message is saved as soon as it is read, so a run
that is stopped goes on where it was.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from types import TracebackType

from pydantic import AwareDatetime, BaseModel, ConfigDict

from personal_assistant_agent.mail.kinds import Kind
from personal_assistant_agent.mail.rules import Category, Verdict
from personal_assistant_agent.mail.shape import Shape

SURVEY_FILE = "survey.sqlite"


class Plan(BaseModel):
    """Which mail the survey looks at. Fixed at its start, so that it can go on later."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    started: AwareDatetime
    # The mail to judge is drawn from what this model said.
    model: str
    received: int
    all_listed: bool  # False when there was more mail than the survey lists
    drawn: tuple[str, ...]  # at random, in random order
    answered: tuple[str, ...]  # mail that the user replied to
    labels: dict[str, Category]  # what the other service's labels stand for, by label id
    service: dict[Category, int]  # its categories over all received mail
    service_several: int


class Reading(BaseModel):
    """What one model said about one message."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message_id: str
    sender: str
    verdict: Verdict
    kind: Kind | None
    seconds: float
    shape: Shape
    service: tuple[Category, ...]

    @property
    def service_category(self) -> Category | None:
        """The other service's answer, unless it gave none or several."""
        return self.service[0] if len(self.service) == 1 else None


class Judgment(BaseModel):
    """What the user said about one message. ``category`` None means that they passed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message_id: str
    # What the plan's model had said, which is how the message was picked.
    group: Category | None
    category: Category | None
    also: Category | None = None  # a second category that fits as well
    needs_reply: bool = False
    needs_action: bool = False

    def allows(self, category: Category | None) -> bool:
        return category is not None and category in (self.category, self.also)


class SurveyStore:
    def __init__(self, path: Path) -> None:
        self._db = sqlite3.connect(path)
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS plan (plan TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS readings (
                model TEXT NOT NULL, message_id TEXT NOT NULL, reading TEXT NOT NULL,
                PRIMARY KEY (model, message_id)
            );
            CREATE TABLE IF NOT EXISTS judged (message_id TEXT PRIMARY KEY, judgment TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS gone (message_id TEXT PRIMARY KEY);
            """
        )

    def __enter__(self) -> SurveyStore:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._db.close()

    def plan(self) -> Plan | None:
        row = self._db.execute("SELECT plan FROM plan").fetchone()
        return Plan.model_validate_json(row[0]) if row else None

    def save_plan(self, plan: Plan) -> None:
        with self._db:
            self._db.execute("INSERT INTO plan VALUES (?)", (plan.model_dump_json(),))

    def readings(self, model: str) -> dict[str, Reading]:
        rows = self._db.execute("SELECT reading FROM readings WHERE model = ?", (model,))
        found = (Reading.model_validate_json(row[0]) for row in rows)
        return {reading.message_id: reading for reading in found}

    def add_reading(self, model: str, reading: Reading) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO readings VALUES (?, ?, ?)",
                (model, reading.message_id, reading.model_dump_json()),
            )

    def judgments(self) -> dict[str, Judgment]:
        rows = self._db.execute("SELECT judgment FROM judged")
        found = (Judgment.model_validate_json(row[0]) for row in rows)
        return {judgment.message_id: judgment for judgment in found}

    def add_judgment(self, judgment: Judgment) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO judged VALUES (?, ?)",
                (judgment.message_id, judgment.model_dump_json()),
            )

    def gone(self) -> set[str]:
        return {row[0] for row in self._db.execute("SELECT message_id FROM gone")}

    def add_gone(self, message_id: str) -> None:
        with self._db:
            self._db.execute("INSERT OR IGNORE INTO gone VALUES (?)", (message_id,))
