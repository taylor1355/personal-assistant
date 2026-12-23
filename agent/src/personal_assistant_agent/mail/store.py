"""What the sorter remembers, in one SQLite file on this PC.

It holds senders, verdicts and unsubscribe links, never a subject or any text.
That is still private, so the file lives outside the repo and nothing here logs
or prints a row. It has two uses: proposals need to see how a sender was sorted
before, and a proposal the user already answered must not come back.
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

    def add(self, decisions: Iterable[Decision], now: datetime) -> None:
        """Save decisions in the order given. A message already there keeps its first one."""
        rows = [(d.message_id, _utc(now), d.model_dump_json()) for d in decisions]
        with self._db:
            self._db.executemany("INSERT OR IGNORE INTO decisions VALUES (?, ?, ?)", rows)

    def known(self, message_ids: Iterable[str]) -> set[str]:
        """Which of these messages were sorted before."""
        query = "SELECT 1 FROM decisions WHERE message_id = ?"
        return {m for m in message_ids if self._db.execute(query, (m,)).fetchone()}

    def decisions(self) -> list[Decision]:
        """Everything remembered, oldest first."""
        rows = self._db.execute("SELECT decision FROM decisions ORDER BY sorted_at, rowid")
        return [Decision.model_validate_json(row[0]) for row in rows]

    def forget_old(self, now: datetime) -> None:
        with self._db:
            self._db.execute("DELETE FROM decisions WHERE sorted_at < ?", (_utc(now - KEEP),))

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
