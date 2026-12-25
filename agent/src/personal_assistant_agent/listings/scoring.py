"""Compare a home's asking price with the most the user could pay for it.

The highest price is the one at which a year's income, after running costs,
tax, insurance, association fees and any loan, is exactly the target return on
the cash put in. Everything here is arithmetic on the user's own estimates, so
a result is a reason to look at a home, not a valuation.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum

from personal_assistant_agent.listings.criteria import Criteria
from personal_assistant_agent.listings.listing import Listing

# How long a price cut counts as news.
FRESH_CUT = timedelta(days=14)
_LONG_LISTED = 2


class Tier(str, Enum):  # noqa: UP042 (same choice as models.Action)
    today = "today"
    weekly = "weekly"


@dataclass(frozen=True)
class PriceCut:
    on: date
    amount: float


@dataclass(frozen=True)
class Score:
    tier: Tier | None
    highest_price: float
    # A year, after every cost and the loan, at the asking price.
    left_per_year: float
    signs: tuple[str, ...]
    unchecked: tuple[str, ...]


def score(listing: Listing, criteria: Criteria, cut: PriceCut | None, today: date) -> Score | None:
    """The home's score, or None when it is ruled out or its income can't be estimated."""
    if (
        listing.property_type not in criteria.property_types
        or not criteria.covers(listing.county)
        or listing.price > criteria.max_price
        or listing.bedrooms is None
        or listing.bedrooms < criteria.min_bedrooms
    ):
        return None
    income = criteria.income_for(listing.bedrooms)
    if income is None:
        return None
    before_price = (
        income * (1 - criteria.running_cost_share)
        - criteria.insurance_per_year
        - 12 * (listing.association_fee or 0)
    )
    highest = _highest_price(before_price, criteria)
    fresh_cut = cut if cut is not None and today - cut.on <= FRESH_CUT else None
    return Score(
        tier=_tier(listing.price, highest, fresh_cut is not None, criteria),
        highest_price=highest,
        left_per_year=before_price - listing.price * _yearly_share(criteria),
        signs=_signs(listing, criteria, fresh_cut, today),
        unchecked=_unchecked(listing, criteria),
    )


def _yearly_share(criteria: Criteria) -> float:
    """Yearly costs that grow with the price, as a share of it: tax and the loan."""
    loan = criteria.loan
    borrowed = 0.0 if loan is None else (1 - loan.down_payment_share) * loan.yearly_cost_share
    return criteria.property_tax_rate + borrowed


def _highest_price(before_price: float, criteria: Criteria) -> float:
    # Solves: before_price - price * yearly_share == target * (price * cash_share + furnishing)
    down = 1.0 if criteria.loan is None else criteria.loan.down_payment_share
    cash_share = down + criteria.closing_cost_share
    wanted = criteria.target_return
    price = (before_price - wanted * criteria.furnishing_cost) / (
        _yearly_share(criteria) + wanted * cash_share
    )
    return min(max(price, 0.0), criteria.max_price)


def _tier(price: float, highest: float, just_cut: bool, criteria: Criteria) -> Tier | None:
    if price <= highest:
        return Tier.today
    # A fresh cut doubles the reach: the seller has started to move.
    reach = criteria.near_share * (2 if just_cut else 1)
    return Tier.weekly if price <= highest * (1 + reach) else None


def _signs(
    listing: Listing, criteria: Criteria, cut: PriceCut | None, today: date
) -> tuple[str, ...]:
    """Signs that the seller may take less. All of them are public facts."""
    signs = []
    if cut is not None:
        signs.append(f"price cut by ${cut.amount:,.0f}, seen {cut.on.isoformat()}")
    if listing.times_listed > 1:
        signs.append(f"listed {listing.times_listed} times")
    if listing.listed_on is not None:
        days = (today - listing.listed_on).days
        if days > _LONG_LISTED * criteria.typical_days_listed:
            signs.append(f"for sale for {days} days")
    return tuple(signs)


def _unchecked(listing: Listing, criteria: Criteria) -> tuple[str, ...]:
    """What a listing can't show but decides whether the home can be rented out."""
    unchecked = ["septic permit", "community rules"]
    if listing.association_fee is None:
        unchecked.append("association fee")
    if listing.city.casefold() in {city.casefold() for city in criteria.city_limits_to_check}:
        unchecked.append("whether it's inside the city limits")
    return tuple(unchecked)
