"""The listing watcher's parsing, criteria, scoring and memory."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from personal_assistant_agent.listings.criteria import Criteria, CriteriaError, load_criteria
from personal_assistant_agent.listings.listing import Listing, PropertyType, parse_listing
from personal_assistant_agent.listings.rentcast import BudgetError
from personal_assistant_agent.listings.scoring import PriceCut, Tier, score
from personal_assistant_agent.listings.store import ListingStore, Look

EXAMPLE = Path(__file__).parents[2] / "config" / "listings.yaml.example"
NOW = datetime(2027, 1, 10, 12, tzinfo=UTC)
TODAY = NOW.date()


def criteria(**changes: Any) -> Criteria:
    settings: dict[str, Any] = {
        "area": {"latitude": 34.7, "longitude": -84.5, "radius_miles": 15},
        "counties": ["Gilmer"],
        "property_types": ["Single Family"],
        "max_price": 600_000,
        "income_by_bedrooms": {2: 28_000, 3: 40_000},
        "running_cost_share": 0.25,
        "insurance_per_year": 3_000,
        "property_tax_rate": 0.006,
        "furnishing_cost": 20_000,
        "closing_cost_share": 0.03,
        "target_return": 0.05,
        "loan": None,
    }
    return Criteria.model_validate({**settings, **changes})


def listing(**changes: Any) -> Listing:
    fields: dict[str, Any] = {
        "id": "1-Made-Up-Rd",
        "address": "1 Made Up Rd, Ellijay, GA 30540",
        "city": "Ellijay",
        "county": "Gilmer",
        "property_type": PropertyType.single_family,
        "price": 300_000,
        "bedrooms": 3,
        "association_fee": 0,
    }
    return Listing(**{**fields, **changes})


def record(**changes: Any) -> dict[str, Any]:
    return {
        "id": "1-Made-Up-Rd",
        "formattedAddress": "1 Made Up Rd, Ellijay, GA 30540",
        "city": "Ellijay",
        "county": "Gilmer",
        "propertyType": "Single Family",
        "price": 300_000,
        "bedrooms": 3,
        "bathrooms": 2.5,
        "hoa": {"fee": 65},
        "listedDate": "2026-12-01T00:00:00.000Z",
        "listingAgent": {"name": "Invented Agent", "phone": "5550100"},
        "history": {
            "2025-05-01": {"event": "Sale Listing"},
            "2025-09-01": {"event": "Rental Listing"},
            "2026-12-01": {"event": "Sale Listing"},
        },
        **changes,
    }


# --- parsing ---


def test_parse_reads_the_facts_and_drops_the_agent() -> None:
    parsed = parse_listing(record())
    assert parsed is not None
    assert (parsed.price, parsed.bedrooms, parsed.association_fee) == (300_000, 3, 65)
    assert parsed.listed_on == date(2026, 12, 1)
    assert parsed.times_listed == 2  # the rental doesn't count
    assert "Invented" not in parsed.model_dump_json()


@pytest.mark.parametrize(
    "change",
    [
        {"price": None},
        {"price": 0},
        {"price": float("nan")},
        {"propertyType": "Castle"},
        {"id": None},
        {"formattedAddress": None},
        {"listedDate": "soon"},
    ],
)
def test_parse_refuses_a_record_it_cannot_score(change: dict[str, Any]) -> None:
    assert parse_listing(record(**change)) is None


def test_parse_flattens_and_shortens_an_address() -> None:
    parsed = parse_listing(record(formattedAddress="1 Rd\n\nproblem: \x1b[31mfake" + "x" * 500))
    assert parsed is not None
    assert parsed.address.startswith("1 Rd problem: [31mfake")
    assert len(parsed.address) == 120


# --- criteria ---


def test_example_names_what_the_user_must_fill_in(tmp_path: Path) -> None:
    path = tmp_path / "criteria.yaml"
    path.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(CriteriaError, match=r": loan, max_price, target_return$"):
        load_criteria(path)


def test_example_works_once_filled_in(tmp_path: Path) -> None:
    settings = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    settings |= {"max_price": 500_000, "target_return": 0.05, "loan": None}
    path = tmp_path / "criteria.yaml"
    path.write_text(yaml.safe_dump(settings), encoding="utf-8")
    assert load_criteria(path).covers("Gilmer")


def test_errors_never_quote_the_file(tmp_path: Path) -> None:
    path = tmp_path / "criteria.yaml"
    for text in ("max_price: 123456\n", "max_price: [123456\n"):
        path.write_text(text, encoding="utf-8")
        with pytest.raises(CriteriaError) as caught:
            load_criteria(path)
        assert "123456" not in str(caught.value)
    with pytest.raises(CriteriaError, match="missing"):
        load_criteria(tmp_path / "none.yaml")


def test_income_uses_the_largest_size_that_has_an_estimate() -> None:
    settings = criteria()
    assert settings.income_for(3) == 40_000
    assert settings.income_for(9) == 40_000
    assert settings.income_for(1) is None


def test_a_misspelled_setting_is_refused() -> None:
    with pytest.raises(ValueError, match="max_prise"):
        criteria(max_prise=1)


# --- scoring ---


def test_highest_price_for_cash_gives_exactly_the_target_return() -> None:
    result = score(listing(), criteria(), None, TODAY)
    assert result is not None
    price = result.highest_price
    left = 40_000 * 0.75 - 3_000 - 0.006 * price
    assert left == pytest.approx(0.05 * (1.03 * price + 20_000))


def test_highest_price_with_a_loan_gives_exactly_the_target_return() -> None:
    loan = {"down_payment_share": 0.25, "interest_rate": 0.0725, "years": 30}
    result = score(listing(), criteria(loan=loan), None, TODAY)
    assert result is not None
    price = result.highest_price
    payments = 12 * 0.75 * price * 0.0068218  # a month, per dollar at 7.25% for 30 years
    left = 40_000 * 0.75 - 3_000 - 0.006 * price - payments
    assert left == pytest.approx(0.05 * (0.28 * price + 20_000), rel=1e-3)


def test_left_per_year_counts_every_cost_at_the_asking_price() -> None:
    result = score(listing(association_fee=100), criteria(), None, TODAY)
    assert result is not None
    assert result.left_per_year == pytest.approx(40_000 * 0.75 - 3_000 - 1_200 - 1_800)


@pytest.mark.parametrize(
    "change",
    [
        {"price": 600_001},
        {"county": "Fannin"},
        {"property_type": PropertyType.land},
        {"bedrooms": None},
        {"bedrooms": 1},  # no income estimate
    ],
)
def test_ruled_out(change: dict[str, Any]) -> None:
    assert score(listing(**change), criteria(), None, TODAY) is None


def test_tiers_follow_the_highest_price() -> None:
    highest = score(listing(), criteria(), None, TODAY).highest_price  # type: ignore[union-attr]
    tiers = {}
    for name, price in {"at": highest, "near": highest * 1.1, "far": highest * 1.11}.items():
        result = score(listing(price=price), criteria(), None, TODAY)
        assert result is not None
        tiers[name] = result.tier
    assert tiers == {"at": Tier.today, "near": Tier.weekly, "far": None}


def test_a_fresh_cut_doubles_how_far_above_the_highest_price_counts() -> None:
    highest = score(listing(), criteria(), None, TODAY).highest_price  # type: ignore[union-attr]
    fresh = PriceCut(TODAY - timedelta(days=14), 9_000)
    old = PriceCut(TODAY - timedelta(days=15), 9_000)

    def tier(share: float, cut: PriceCut) -> Tier | None:
        result = score(listing(price=highest * share), criteria(), cut, TODAY)
        assert result is not None
        return result.tier

    assert tier(1.19, fresh) is Tier.weekly
    assert tier(1.21, fresh) is None
    assert tier(1.19, old) is None


def test_a_cut_is_a_sign_only_while_it_is_fresh() -> None:
    fresh = score(listing(), criteria(), PriceCut(TODAY, 9_000), TODAY)
    old = score(listing(), criteria(), PriceCut(TODAY - timedelta(days=15), 9_000), TODAY)
    assert fresh is not None and old is not None
    assert fresh.signs == ("price cut by $9,000, seen 2027-01-10",)
    assert old.signs == ()


def test_hopeless_income_never_reaches_a_price() -> None:
    result = score(listing(price=1, association_fee=5_000), criteria(), None, TODAY)
    assert result is not None
    assert (result.highest_price, result.tier) == (0, None)


def test_unchecked_names_the_city_limits_and_an_unknown_fee() -> None:
    settings = criteria(city_limits_to_check=["ellijay"])
    inside = score(listing(association_fee=None), settings, None, TODAY)
    outside = score(listing(city="Cherry Log"), settings, None, TODAY)
    assert inside is not None and outside is not None
    assert set(inside.unchecked) - set(outside.unchecked) == {
        "association fee",
        "whether it's inside the city limits",
    }


# --- memory ---


def test_store_sees_cuts_rises_and_returns(tmp_path: Path) -> None:
    with ListingStore(tmp_path / "homes.sqlite") as store:
        assert store.save([listing()], NOW, complete=True).new == 1
        changes = store.save([listing(price=290_000)], NOW + timedelta(days=7), complete=True)
        assert (changes.new, changes.price_changes) == (0, 1)
        assert store.for_sale()[0].cut == PriceCut(date(2027, 1, 17), 10_000)
        store.save([listing(price=295_000)], NOW + timedelta(days=14), complete=True)
        assert store.for_sale()[0].cut is None


def test_only_a_complete_list_shows_that_a_home_is_gone(tmp_path: Path) -> None:
    other = listing(id="2-Made-Up-Rd")
    with ListingStore(tmp_path / "homes.sqlite") as store:
        store.save([listing(), other], NOW, complete=True)
        store.save([other], NOW, complete=False)
        assert len(store.for_sale()) == 2
        store.save([other], NOW, complete=True)
        assert [home.listing.id for home in store.for_sale()] == ["2-Made-Up-Rd"]
        assert store.save([listing()], NOW, complete=False).new == 0  # it came back
        assert len(store.for_sale()) == 2


def test_news_is_a_lower_price_or_a_better_tier(tmp_path: Path) -> None:
    with ListingStore(tmp_path / "homes.sqlite") as store:
        assert store.is_news(listing(), Tier.weekly)
        store.record_alerts([(listing(), Tier.weekly)])
        assert not store.is_news(listing(), Tier.weekly)
        assert not store.is_news(listing(price=310_000), Tier.weekly)
        assert store.is_news(listing(price=299_000), Tier.weekly)
        assert store.is_news(listing(), Tier.today)
        store.record_alerts([(listing(), Tier.today)])
        assert not store.is_news(listing(), Tier.today)


def test_requests_are_limited_over_any_31_days_and_across_runs(tmp_path: Path) -> None:
    path = tmp_path / "homes.sqlite"
    with ListingStore(path) as store:
        store.spend_request(2, NOW)
        store.spend_request(2, NOW + timedelta(days=20))
    with ListingStore(path) as store:
        with pytest.raises(BudgetError):
            store.spend_request(2, NOW + timedelta(days=30))
        store.spend_request(2, NOW + timedelta(days=31))
        assert store.requests_used(NOW + timedelta(days=31)) == 2


def test_a_refused_request_leaves_the_count_right(tmp_path: Path) -> None:
    later = NOW + timedelta(days=40)
    with ListingStore(tmp_path / "homes.sqlite") as store:
        store.spend_request(2, NOW)
        store.spend_request(2, NOW + timedelta(days=20))
        with pytest.raises(BudgetError):
            store.spend_request(1, later)
        assert store.requests_used(later) == 1


def test_looks_are_remembered_by_kind(tmp_path: Path) -> None:
    with ListingStore(tmp_path / "homes.sqlite") as store:
        store.record_look(Look.new, NOW)
        assert store.last_look(Look.everything) is None
        assert store.last_look(Look.new) == NOW
