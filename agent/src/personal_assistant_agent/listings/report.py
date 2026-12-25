"""Say what a run found, in two forms.

The message holds public facts only, so it may go to Telegram. The report also
holds the figures behind each home, which show the user's limits, so it stays in
the data folder.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from personal_assistant_agent.listings.listing import Listing
from personal_assistant_agent.listings.scoring import Score, Tier

# A message for a phone. The report has the rest.
MAX_SHOWN = 8

_HEADINGS = {
    Tier.today: "Worth a look today:",
    Tier.weekly: "Close, or just cut in price:",
}


@dataclass(frozen=True)
class Candidate:
    listing: Listing
    score: Score
    tier: Tier


def sort_candidates(candidates: Sequence[Candidate]) -> list[Candidate]:
    """Same-day homes first, then the ones furthest below their highest price."""
    return sorted(
        candidates,
        key=lambda c: (c.tier is not Tier.today, c.listing.price - c.score.highest_price),
    )


def message(news: Sequence[Candidate], today: date) -> list[str]:
    if not news:
        return ["No new homes to look at."]
    lines: list[str] = []
    shown = sort_candidates(news)[:MAX_SHOWN]
    for tier, heading in _HEADINGS.items():
        homes = [c for c in shown if c.tier is tier]
        if homes:
            lines += [heading, *(f"- {_facts(c, today)}" for c in homes)]
    if len(news) > len(shown):
        lines.append(f"And {len(news) - len(shown)} more in the report on the PC.")
    unchecked = dict.fromkeys(item for c in shown for item in c.score.unchecked)
    lines.append(f"Still to check: {', '.join(unchecked)}.")
    return lines


def _facts(candidate: Candidate, today: date) -> str:
    listing = candidate.listing
    parts = [f"${listing.price:,.0f}", f"{listing.bedrooms} bed"]
    if listing.bathrooms is not None:
        parts.append(f"{listing.bathrooms:g} bath")
    if listing.listed_on is not None:
        parts.append(f"listed {max((today - listing.listed_on).days, 0)} days ago")
    return f"{listing.address}: {', '.join([*parts, *candidate.score.signs])}"


def report(candidates: Sequence[Candidate], today: date) -> str:
    """Every candidate now for sale, not only the new ones, as a Markdown table."""
    lines = [
        f"# Homes to look at, {today.isoformat()}",
        "",
        "Private: these figures show your limits. They rest on the estimates in your criteria "
        "file, so treat them as a reason to look, not as a valuation.",
        "",
        "| Home | Asking | Highest price for you | Left a year at asking | When | Signs | Check |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in sort_candidates(candidates):
        cells = [
            _cell(c.listing.address),
            f"${c.listing.price:,.0f}",
            f"${c.score.highest_price:,.0f}",
            _money(c.score.left_per_year),
            c.tier.value,
            _cell("; ".join(c.score.signs)),
            _cell("; ".join(c.score.unchecked)),
        ]
        lines.append(f"| {' | '.join(cells)} |")
    if not candidates:
        lines[-2:] = ["None now."]
    return "\n".join(lines) + "\n"


def _money(amount: float) -> str:
    return f"-${-amount:,.0f}" if amount < 0 else f"${amount:,.0f}"


def _cell(text: str) -> str:
    """Plain text for a table cell, so that an address can't add a link or a column."""
    return "".join(f"\\{c}" if c in "\\|[]<>`*_!" else c for c in text)
