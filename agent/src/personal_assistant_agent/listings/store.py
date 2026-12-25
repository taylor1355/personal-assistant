"""What the watcher remembers, in one SQLite file on this PC.

RentCast shows today's price. Seeing a price cut, a home that came back, or an
alert already given needs a memory of earlier runs. The file also counts
requests, so that a run can't spend more than the plan allows.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from pathlib import Path
from types import TracebackType

from personal_assistant_agent.listings.listing import Listing
from personal_assistant_agent.listings.rentcast import BudgetError
from personal_assistant_agent.listings.scoring import PriceCut, Tier

# RentCast's billing month starts on the day of sign-up. A limit that holds over
# any 31 days holds over that month too, whenever it starts.
BILLING_WINDOW = timedelta(days=31)


class Look(str, Enum):  # noqa: UP042 (same choice as models.Action)
    new = "new"
    everything = "everything"
    # A look at everything that stopped partway.
    partial = "partial"


@dataclass(frozen=True)
class Changes:
    new: int
    price_changes: int


@dataclass(frozen=True)
class Home:
    listing: Listing
    cut: PriceCut | None


class ListingStore:
    """Open with ``with``; closing commits nothing that wasn't already saved."""

    def __init__(self, path: Path) -> None:
        self._db = sqlite3.connect(path)
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS homes (
                id TEXT PRIMARY KEY, listing TEXT NOT NULL, gone INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS prices (
                position INTEGER PRIMARY KEY, id TEXT NOT NULL, seen_at TEXT NOT NULL,
                price REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS prices_by_home ON prices (id, position);
            CREATE TABLE IF NOT EXISTS alerts (
                id TEXT PRIMARY KEY, tier TEXT NOT NULL, price REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS looks (kind TEXT PRIMARY KEY, at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS requests (at TEXT NOT NULL);
            """
        )

    def __enter__(self) -> ListingStore:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._db.close()

    def save(self, listings: Iterable[Listing], now: datetime, complete: bool) -> Changes:
        """Remember homes as they are now. ``complete`` means that any other home is gone."""
        new = changed = 0
        with self._db:
            if complete:
                self._db.execute("UPDATE homes SET gone = 1")
            for listing in listings:
                last = self._db.execute(
                    "SELECT price FROM prices WHERE id = ? ORDER BY position DESC", (listing.id,)
                ).fetchone()
                new += last is None
                changed += last is not None and last[0] != listing.price
                if last is None or last[0] != listing.price:
                    self._db.execute(
                        "INSERT INTO prices (id, seen_at, price) VALUES (?, ?, ?)",
                        (listing.id, _utc(now), listing.price),
                    )
                self._db.execute(
                    "INSERT OR REPLACE INTO homes (id, listing, gone) VALUES (?, ?, 0)",
                    (listing.id, listing.model_dump_json()),
                )
        return Changes(new, changed)

    def for_sale(self) -> list[Home]:
        """Every home not known to be gone, with its latest price change if that was a cut."""
        rows = self._db.execute("SELECT id, listing FROM homes WHERE gone = 0 ORDER BY id")
        return [Home(Listing.model_validate_json(row[1]), self._cut(row[0])) for row in rows]

    def _cut(self, home_id: str) -> PriceCut | None:
        prices = self._db.execute(
            "SELECT seen_at, price FROM prices WHERE id = ? ORDER BY position DESC LIMIT 2",
            (home_id,),
        ).fetchall()
        if len(prices) < 2 or prices[0][1] >= prices[1][1]:
            return None
        seen = datetime.fromisoformat(prices[0][0]).date()
        return PriceCut(on=seen, amount=prices[1][1] - prices[0][1])

    def is_news(self, listing: Listing, tier: Tier) -> bool:
        """Whether an alert would say something the last one for this home didn't."""
        row = self._db.execute(
            "SELECT tier, price FROM alerts WHERE id = ?", (listing.id,)
        ).fetchone()
        if row is None or listing.price < row[1]:
            return True
        return tier is Tier.today and row[0] != Tier.today.value

    def record_alerts(self, alerts: Iterable[tuple[Listing, Tier]]) -> None:
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO alerts VALUES (?, ?, ?)",
                [(listing.id, tier.value, listing.price) for listing, tier in alerts],
            )

    def last_look(self, kind: Look) -> datetime | None:
        row = self._db.execute("SELECT at FROM looks WHERE kind = ?", (kind.value,)).fetchone()
        return datetime.fromisoformat(row[0]) if row else None

    def record_look(self, kind: Look, now: datetime) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO looks VALUES (?, ?)", (kind.value, _utc(now)))

    def spend_request(self, limit: int, now: datetime) -> None:
        """Count one request before it is sent, or refuse it.

        Counted first so that a run that dies while waiting still paid for it.
        """
        with self._db:
            # The write lock comes before the count, so that two runs at once
            # can't both take the last request.
            self._db.execute(
                "DELETE FROM requests WHERE at <= ?", (_utc(now - BILLING_WINDOW),)
            )
            if self.requests_used(now) >= limit:
                raise BudgetError(f"all {limit} requests for these 31 days are used")
            self._db.execute("INSERT INTO requests VALUES (?)", (_utc(now),))

    def requests_used(self, now: datetime) -> int:
        cutoff = (_utc(now - BILLING_WINDOW),)
        row = self._db.execute("SELECT count(*) FROM requests WHERE at > ?", cutoff).fetchone()
        return int(row[0])


def _utc(moment: datetime) -> str:
    """One fixed-width form, so that text order is time order."""
    if moment.tzinfo is None:
        raise ValueError("the time needs a timezone")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
