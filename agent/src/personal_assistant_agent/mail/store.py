"""What the sorter remembers, in one SQLite file on this PC.

It holds senders, verdicts and unsubscribe links, never a subject or any text.
That is still private, so the file lives outside the repo and nothing here logs
or prints a row. It has three uses: mail that couldn't be sorted yet must not be
lost, proposals need to see how a sender was sorted before, and a proposal the
user already answered must not come back.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Collection, Iterable
from datetime import UTC, datetime, timedelta
from enum import Enum
from pathlib import Path
from types import TracebackType

from personal_assistant_agent.mail.proposals import Decision

# Long enough to see a monthly sender three times.
KEEP = timedelta(days=100)


class ProposalKind(str, Enum):  # noqa: UP042 (same choice as models.Action)
    rule = "rule"
    unsubscribe = "unsubscribe"
    spam = "spam"


class DecisionStore:
    """Open with ``with``; closing commits nothing that wasn't already saved."""

    def __init__(self, path: Path) -> None:
        self._db = sqlite3.connect(path)
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS decisions (
                message_id TEXT PRIMARY KEY, sorted_at TEXT NOT NULL, decision TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS waiting (
                position INTEGER PRIMARY KEY, message_id TEXT UNIQUE NOT NULL,
                found_at TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS looked (at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS answers (
                kind TEXT NOT NULL, sender TEXT NOT NULL, answered_at TEXT NOT NULL,
                approved INTEGER NOT NULL, PRIMARY KEY (kind, sender)
            );
            """
        )

    def __enter__(self) -> DecisionStore:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._db.close()

    def enqueue(self, message_ids: Iterable[str], now: datetime) -> None:
        """Remember mail to sort, in the order given. Mail already sorted or waiting is skipped."""
        with self._db:
            self._db.executemany(
                "INSERT OR IGNORE INTO waiting (message_id, found_at) SELECT ?, ?"
                " WHERE NOT EXISTS (SELECT 1 FROM decisions WHERE message_id = ?)",
                [(m, _utc(now), m) for m in message_ids],
            )

    def waiting(self) -> list[str]:
        """Mail to sort. What failed before comes last, so that it can't hold up the rest."""
        rows = self._db.execute("SELECT message_id FROM waiting ORDER BY tries, position")
        return [row[0] for row in rows]

    def last_look(self) -> datetime | None:
        """When mail was last looked for, or None the first time."""
        row = self._db.execute("SELECT at FROM looked").fetchone()
        return datetime.fromisoformat(row[0]) if row else None

    def record_look(self, now: datetime) -> None:
        with self._db:
            self._db.execute("DELETE FROM looked")
            self._db.execute("INSERT INTO looked VALUES (?)", (_utc(now),))

    def add(self, decisions: Iterable[Decision], now: datetime) -> None:
        """Save decisions in the order given. A message already there keeps its first one."""
        rows = [(d.message_id, _utc(now), d.model_dump_json()) for d in decisions]
        with self._db:
            self._db.executemany("INSERT OR IGNORE INTO decisions VALUES (?, ?, ?)", rows)
            self._db.executemany("DELETE FROM waiting WHERE message_id = ?", [r[:1] for r in rows])

    def drop(self, message_ids: Iterable[str]) -> None:
        """Stop waiting for mail that no longer exists."""
        with self._db:
            self._db.executemany(
                "DELETE FROM waiting WHERE message_id = ?", [(m,) for m in message_ids]
            )

    def record_failure(self, message_ids: Iterable[str]) -> None:
        with self._db:
            self._db.executemany(
                "UPDATE waiting SET tries = tries + 1 WHERE message_id = ?",
                [(m,) for m in message_ids],
            )

    def decisions(self) -> list[Decision]:
        """Everything remembered, oldest first."""
        rows = self._db.execute("SELECT decision FROM decisions ORDER BY sorted_at, rowid")
        return [Decision.model_validate_json(row[0]) for row in rows]

    def first_sorted(self) -> datetime | None:
        """When the oldest remembered decision was made, or None with none."""
        row = self._db.execute("SELECT MIN(sorted_at) FROM decisions").fetchone()
        return datetime.fromisoformat(row[0]) if row[0] else None

    def forget_old(self, now: datetime) -> int:
        """Returns how much mail was given up on, so that the run can say so."""
        limit = (_utc(now - KEEP),)
        with self._db:
            self._db.execute("DELETE FROM decisions WHERE sorted_at < ?", limit)
            return self._db.execute("DELETE FROM waiting WHERE found_at < ?", limit).rowcount

    def record_answer(
        self, kind: ProposalKind, sender: str, approved: bool, now: datetime
    ) -> None:
        """Remember what the user said to a proposal. A later answer replaces it."""
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?)",
                (kind.value, sender, _utc(now), approved),
            )

    def answered(self, kind: ProposalKind) -> Collection[str]:
        """Senders whose proposal of this kind the user has answered, either way."""
        rows = self._db.execute("SELECT sender FROM answers WHERE kind = ?", (kind.value,))
        return {row[0] for row in rows}


def _utc(moment: datetime) -> str:
    """One fixed-width form, so that text order is time order."""
    if moment.tzinfo is None:
        raise ValueError("the time needs a timezone")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
