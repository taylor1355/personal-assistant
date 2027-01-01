"""Look for homes once.

    uv run --project agent python -m personal_assistant_agent.listings.run --data FOLDER

FOLDER is private and outside the repo. It holds the RentCast key, the user's
criteria, the record of homes and the full report. The output has public facts
only, so it may be sent to a phone.
"""
from __future__ import annotations

import argparse
import math
import os
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from personal_assistant_agent.listings.criteria import Criteria, CriteriaError, load_criteria
from personal_assistant_agent.listings.rentcast import (
    PAGE_SIZE,
    Found,
    RentCast,
    RentCastError,
    Transport,
    https,
)
from personal_assistant_agent.listings.report import Candidate, message, report
from personal_assistant_agent.listings.scoring import Tier, score
from personal_assistant_agent.listings.store import ListingStore, Look

KEY_FILE = "rentcast_key.txt"
CRITERIA_FILE = "criteria.yaml"
HOMES_FILE = "homes.sqlite"
REPORT_FILE = "report.md"
# Every home is looked at this often, which is when cuts and sales are seen.
SWEEP_EVERY = timedelta(days=7)
# After one that stopped partway. A fault that lasts would otherwise cost several
# requests a day, and keep the cheaper look for new homes from ever running.
RETRY_AFTER = timedelta(days=3)
# A daily run drifts by minutes. Without this, a sweep would slip to day 8.
_SLACK = timedelta(hours=6)
# Homes can reach RentCast a day after they are listed.
_LATE_DAYS = 2


class SetupError(Exception):
    """The data folder isn't usable."""


def run_once(data: Path, now: datetime, transport: Transport = https) -> tuple[list[str], bool]:
    """Returns the output, one line each, and whether everything worked.

    When RentCast can't be reached, the homes already known are still scored, so
    a change to the criteria shows its effect.
    """
    criteria = load_criteria(data / CRITERIA_FILE)
    with ListingStore(data / HOMES_FILE) as store:

        def spend() -> None:
            store.spend_request(criteria.max_requests, now)

        rentcast = RentCast(data / KEY_FILE, criteria, spend, transport)
        sweep = _due(store, Look.everything, SWEEP_EVERY, now) and _due(
            store, Look.partial, RETRY_AFTER, now
        )
        notes: list[str] = []
        problem: str | None = None
        try:
            found = rentcast.everything() if sweep else rentcast.new(_days_back(store, now))
        except RentCastError as exc:
            problem = str(exc)
        else:
            changes = store.save(found.listings, now, found.complete)
            problem = found.problem
            if not sweep:
                store.record_look(Look.new, now)
            else:
                store.record_look(Look.partial if problem else Look.everything, now)
            notes = _notes(found, sweep, changes.new, changes.price_changes, criteria)

        candidates = _candidates(store, criteria, now.date())
        # Close calls wait for the weekly look, so that daily messages stay rare.
        news = [
            c
            for c in candidates
            if (c.tier is Tier.today or (sweep and problem is None))
            and store.is_news(c.listing, c.tier)
        ]
        _write(data / REPORT_FILE, report(candidates, now.date()))
        store.record_alerts((c.listing, c.tier) for c in news)
        used = f"requests: {store.requests_used(now)} of {criteria.max_requests} in 31 days"
        lines = [*message(news, now.date()), *notes, used]
        return [*lines, f"problem: {problem}"] if problem else lines, problem is None


def _due(store: ListingStore, kind: Look, every: timedelta, now: datetime) -> bool:
    last = store.last_look(kind)
    return last is None or now - last >= every - _SLACK


def _days_back(store: ListingStore, now: datetime) -> int:
    """How far back new homes may have been missed. A partial look saw no more than some."""
    looks = [store.last_look(Look.new), store.last_look(Look.everything)]
    last = max((look for look in looks if look is not None), default=now - SWEEP_EVERY)
    return max(math.ceil((now - last) / timedelta(days=1)), 0) + _LATE_DAYS


def _candidates(store: ListingStore, criteria: Criteria, today: date) -> list[Candidate]:
    candidates = []
    for home in store.for_sale():
        result = score(home.listing, criteria, home.cut, today)
        if result is not None and result.tier is not None:
            candidates.append(Candidate(home.listing, result, result.tier))
    return candidates


def _notes(
    found: Found, sweep: bool, new: int, price_changes: int, criteria: Criteria
) -> list[str]:
    inside = sum(criteria.covers(listing.county) for listing in found.listings)
    kind = "for sale" if sweep else "newly listed"
    notes = [
        f"homes {kind}: {len(found.listings)}, {inside} in your counties",
        f"not seen before: {new}, price changed: {price_changes}",
    ]
    if found.unusable:
        notes.append(f"left out for missing details: {found.unusable}")
    if sweep and not found.complete:
        notes.append("the list had gaps, so sold homes may still be counted")
    if not sweep and len(found.listings) + found.unusable >= PAGE_SIZE:
        notes.append("more new homes than one request holds; the weekly look will find the rest")
    return notes


def _write(path: Path, text: str) -> None:
    """Replace the file in one step, so that a crash leaves the last report whole."""
    draft = path.with_suffix(".tmp")
    draft.write_text(text, encoding="utf-8")
    os.replace(draft, path)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Look once for homes that meet your criteria.")
    parser.add_argument("--data", required=True, type=Path, help="private folder outside the repo")
    args = parser.parse_args(argv)
    try:
        if not args.data.is_dir():
            raise SetupError("the data folder doesn't exist")
        if _in_a_repo(args.data):
            raise SetupError("the data folder must be outside any git repo")
        lines, worked = run_once(args.data, datetime.now(UTC))
    except (SetupError, CriteriaError, RentCastError) as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0 if worked else 1


def _in_a_repo(folder: Path) -> bool:
    resolved = folder.resolve()
    return any((parent / ".git").exists() for parent in (resolved, *resolved.parents))


if __name__ == "__main__":
    sys.exit(main())
