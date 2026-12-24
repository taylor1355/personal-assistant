"""The listing watcher end to end, with RentCast replaced at the network edge."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

from personal_assistant_agent.listings import run
from personal_assistant_agent.listings.criteria import Criteria
from personal_assistant_agent.listings.rentcast import HOST, PAGE_SIZE, RentCast, RentCastError
from personal_assistant_agent.listings.report import MAX_SHOWN

NOW = datetime(2027, 1, 10, 12, tzinfo=UTC)
KEY = "made-up-key"
PRIVATE = {"max_price": 612_345, "target_return": 0.0567, "furnishing_cost": 23_456}
SETTINGS: dict[str, Any] = {
    "area": {"latitude": 34.7, "longitude": -84.5, "radius_miles": 15},
    "counties": ["Gilmer"],
    "property_types": ["Single Family", "Condo"],
    "income_by_bedrooms": {2: 28_000, 3: 40_000},
    "running_cost_share": 0.25,
    "insurance_per_year": 3_000,
    "property_tax_rate": 0.006,
    "closing_cost_share": 0.03,
    "loan": None,
    **PRIVATE,
}


def home(number: int, price: int = 250_000, **changes: Any) -> dict[str, Any]:
    return {
        "id": f"{number}-Made-Up-Rd",
        "formattedAddress": f"{number} Made Up Rd, Ellijay, GA 30540",
        "city": "Ellijay",
        "county": "Gilmer",
        "propertyType": "Single Family",
        "price": price,
        "bedrooms": 3,
        "listedDate": "2027-01-08T00:00:00.000Z",
        **changes,
    }


class FakeRentCast:
    """Answers like the documented API, from a list of homes."""

    def __init__(self, homes: list[dict[str, Any]]) -> None:
        self.homes = homes
        self.status = 200
        self.queries: list[dict[str, str]] = []

    def __call__(
        self, host: str, path: str, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        assert host == HOST
        assert headers["X-Api-Key"] == KEY
        assert KEY not in path
        query = {name: values[0] for name, values in parse_qs(urlsplit(path).query).items()}
        self.queries.append(query)
        if self.status != 200:
            return self.status, {}, b"{}"
        start = int(query.get("offset", 0))
        page = self.homes[start : start + int(query["limit"])]
        return 200, {"x-total-count": str(len(self.homes))}, json.dumps(page).encode()


@pytest.fixture
def data(tmp_path: Path) -> Path:
    (tmp_path / run.KEY_FILE).write_text(f"\ufeff{KEY}\n", encoding="utf-8")
    write_settings(tmp_path)
    return tmp_path


def write_settings(data: Path, **changes: Any) -> None:
    text = yaml.safe_dump({**SETTINGS, **changes})
    (data / run.CRITERIA_FILE).write_text(text, encoding="utf-8")


def test_first_run_lists_a_home_once_and_keeps_the_figures_private(data: Path) -> None:
    api = FakeRentCast([home(1), home(2, price=600_000)])
    lines, worked = run.run_once(data, NOW, api)
    output = "\n".join(lines)
    assert worked
    assert "- 1 Made Up Rd, Ellijay, GA 30540: $250,000, 3 bed, listed 2 days ago" in lines
    assert "2 Made Up Rd" not in output
    report = (data / run.REPORT_FILE).read_text(encoding="utf-8")
    assert "Highest price for you" in report and "1 Made Up Rd" in report
    for value in ("612,345", "612345", "0.0567", "23,456", "Highest price"):
        assert value not in output

    again, _ = run.run_once(data, NOW + timedelta(days=1), api)
    assert again[0] == "No new homes to look at."
    assert "1 Made Up Rd" in (data / run.REPORT_FILE).read_text(encoding="utf-8")


def test_requests_say_where_to_look_and_nothing_about_the_plans(data: Path) -> None:
    api = FakeRentCast([home(1)])
    run.run_once(data, NOW, api)
    run.run_once(data, NOW + timedelta(days=1), api)
    assert api.queries[0]["propertyType"] == "Single Family|Condo"
    assert api.queries[0]["suppressLogging"] == "true"
    allowed = {"latitude", "longitude", "radius", "propertyType", "status", "limit"}
    allowed |= {"suppressLogging", "offset", "includeTotalCount", "daysOld"}
    assert set().union(*api.queries) <= allowed


def test_looks_at_everything_weekly_and_at_new_homes_between(data: Path) -> None:
    api = FakeRentCast([home(1)])
    for day in (0, 1, 4, 7):
        run.run_once(data, NOW + timedelta(days=day, minutes=-day), api)
    assert [q.get("daysOld") for q in api.queries] == [None, "*:3", "*:5", None]


def test_a_month_of_daily_runs_fits_the_free_plan(data: Path) -> None:
    api = FakeRentCast([home(n, price=600_000) for n in range(PAGE_SIZE + 100)])
    results = [run.run_once(data, NOW + timedelta(days=day), api) for day in range(62)]
    assert all(worked for _, worked in results)


def test_close_homes_wait_for_the_weekly_look(data: Path) -> None:
    api = FakeRentCast([])
    api.homes = [home(1, price=600_000)]
    run.run_once(data, NOW, api)
    near = home(2, price=420_000)
    api.homes.append(near)
    daily, _ = run.run_once(data, NOW + timedelta(days=1), api)
    weekly, _ = run.run_once(data, NOW + timedelta(days=7), api)
    assert daily[0] == "No new homes to look at."
    assert weekly[0] == "Close, or just cut in price:"
    assert "2 Made Up Rd" in weekly[1]


def test_a_price_cut_is_news_again(data: Path) -> None:
    api = FakeRentCast([home(1)])
    run.run_once(data, NOW, api)
    api.homes = [home(1, price=240_000)]
    lines, _ = run.run_once(data, NOW + timedelta(days=7), api)
    assert "price cut by $10,000, seen 2027-01-17" in lines[1]


def test_a_sold_home_leaves_the_report(data: Path) -> None:
    api = FakeRentCast([home(1), home(2)])
    run.run_once(data, NOW, api)
    api.homes = [home(2)]
    run.run_once(data, NOW + timedelta(days=7), api)
    report = (data / run.REPORT_FILE).read_text(encoding="utf-8")
    assert "1 Made Up Rd" not in report and "2 Made Up Rd" in report


def test_a_failed_look_reports_keeps_the_homes_and_is_tried_again(data: Path) -> None:
    api = FakeRentCast([home(1)])
    run.run_once(data, NOW, api)
    api.status = 500
    lines, worked = run.run_once(data, NOW + timedelta(days=7), api)
    assert not worked
    assert lines[-1] == "problem: RentCast answered with status 500"
    assert "1 Made Up Rd" in (data / run.REPORT_FILE).read_text(encoding="utf-8")
    api.status = 200
    run.run_once(data, NOW + timedelta(days=8), api)
    assert "offset" in api.queries[-1]  # still the weekly look


def test_a_fault_that_lasts_costs_little_and_new_homes_are_still_found(data: Path) -> None:
    api = FakeRentCast([home(n, price=600_000) for n in range(2 * PAGE_SIZE)])
    fresh = home(9_999)

    def faulty(host: str, path: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
        status, names, body = api(host, path, headers)
        if api.queries[-1].get("offset") == str(PAGE_SIZE):
            return 500, {}, b""
        if "daysOld" in path:
            return 200, names, json.dumps([fresh]).encode()
        return status, names, body

    runs = [run.run_once(data, NOW + timedelta(days=day), faulty) for day in range(31)]
    sweeps = [q.get("daysOld") is None for q in api.queries]
    assert "9999 Made Up Rd" in runs[1][0][1]
    assert api.queries[2]["daysOld"] == "*:9"  # nothing complete was seen before it
    assert len(api.queries) <= 45
    assert sum(sweeps) == 2 * 11  # two requests, every third day
    assert not any("requests for these 31 days" in lines[-1] for lines, _ in runs)


def test_an_empty_answer_does_not_clear_the_record(data: Path) -> None:
    api = FakeRentCast([home(1)])
    run.run_once(data, NOW, api)
    api.status = 404
    lines, _ = run.run_once(data, NOW + timedelta(days=7), api)
    assert "the list had gaps, so sold homes may still be counted" in lines
    assert "1 Made Up Rd" in (data / run.REPORT_FILE).read_text(encoding="utf-8")


def test_stops_asking_when_the_requests_are_used_up(data: Path) -> None:
    write_settings(data, max_requests=2)
    api = FakeRentCast([home(1)])
    for day in range(4):
        lines, worked = run.run_once(data, NOW + timedelta(days=day), api)
    assert len(api.queries) == 2
    assert not worked
    assert lines[-1] == "problem: all 2 requests for these 31 days are used"


def test_new_criteria_apply_to_homes_already_known(data: Path) -> None:
    api = FakeRentCast([home(1, price=400_000)])
    run.run_once(data, NOW, api)
    write_settings(data, target_return=0.0)
    lines, _ = run.run_once(data, NOW + timedelta(days=1), api)
    assert "1 Made Up Rd" in lines[1]


def test_a_long_message_points_to_the_report(data: Path) -> None:
    api = FakeRentCast([home(n) for n in range(MAX_SHOWN + 3)])
    lines, _ = run.run_once(data, NOW, api)
    assert sum(line.startswith("- ") for line in lines) == MAX_SHOWN
    assert "And 3 more in the report on the PC." in lines


def test_an_address_cannot_add_lines_links_or_columns(data: Path) -> None:
    trick = "1 Rd | [x](http://bad.example)\nproblem: fake"
    api = FakeRentCast([home(1, formattedAddress=trick)])
    lines, _ = run.run_once(data, NOW, api)
    assert not any(line.startswith("problem") for line in lines)
    report = (data / run.REPORT_FILE).read_text(encoding="utf-8")
    assert "\\| \\[x\\](http" in report


def test_unusable_records_are_counted(data: Path) -> None:
    lines, _ = run.run_once(data, NOW, FakeRentCast([home(1), home(2, price=None), {}]))
    assert "left out for missing details: 2" in lines


# --- the client ---


def client(data: Path, transport: Any) -> RentCast:
    return RentCast(
        data / run.KEY_FILE, Criteria.model_validate(SETTINGS), lambda: None, transport
    )


def test_reads_every_page_and_pays_for_each(data: Path) -> None:
    api = FakeRentCast([home(n) for n in range(2 * PAGE_SIZE)])
    paid: list[int] = []
    rentcast = RentCast(
        data / run.KEY_FILE, Criteria.model_validate(SETTINGS), lambda: paid.append(1), api
    )
    found = rentcast.everything()
    assert len(found.listings) == 2 * PAGE_SIZE and found.complete
    assert [q["offset"] for q in api.queries] == ["0", "500"]
    assert len(paid) == 2


def test_a_home_repeated_between_pages_means_another_may_be_missing(data: Path) -> None:
    homes = [home(n) for n in range(PAGE_SIZE)] + [home(0)]
    assert not client(data, FakeRentCast(homes)).everything().complete


def test_a_page_that_repeats_ends_the_look(data: Path) -> None:
    api = FakeRentCast([home(n) for n in range(PAGE_SIZE)])

    def stuck(host: str, path: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
        _, _, body = api(host, path.replace(f"offset={PAGE_SIZE}", "offset=0"), headers)
        return 200, {}, body

    found = client(data, stuck).everything()
    assert len(api.queries) == 2
    assert not found.complete
    assert found.problem is not None and "repeats" in found.problem
    assert len(found.listings) == PAGE_SIZE


def test_homes_from_before_a_failed_page_are_kept_and_the_look_is_repeated(data: Path) -> None:
    write_settings(data, max_requests=3)
    api = FakeRentCast([home(n, price=600_000) for n in range(3 * PAGE_SIZE)])
    api.homes.insert(0, home(9_999))
    lines, worked = run.run_once(data, NOW, api)
    assert not worked
    assert lines[-1].startswith("problem: all 3 requests")
    assert "9999 Made Up Rd" in lines[1]
    write_settings(data, max_requests=8)
    lines, worked = run.run_once(data, NOW + timedelta(days=3), api)
    assert worked
    assert f"homes for sale: {3 * PAGE_SIZE + 1}, {3 * PAGE_SIZE + 1} in your counties" in lines


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_is_not_quoted(data: Path, status: int) -> None:
    api = FakeRentCast([])
    api.status = status
    with pytest.raises(RentCastError, match="refused the key") as caught:
        client(data, api).new(2)
    assert KEY not in str(caught.value)


@pytest.mark.parametrize("body", [b"not json", b'{"error": 1}'])
def test_an_answer_that_is_not_a_list_is_refused(data: Path, body: bytes) -> None:
    with pytest.raises(RentCastError, match="isn't a list"):
        client(data, lambda *_: (200, {}, body)).new(2)


@pytest.mark.parametrize("text", ["", "two keys", "a\nb"])
def test_a_key_file_without_one_key_is_refused(data: Path, text: str) -> None:
    (data / run.KEY_FILE).write_text(text, encoding="utf-8")
    with pytest.raises(RentCastError, match="doesn't hold one key"):
        client(data, FakeRentCast([]))


# --- the command ---


def test_command_refuses_a_folder_in_a_repo(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (data / ".git").mkdir()
    assert run.main(["--data", str(data)]) == 1
    assert "outside any git repo" in capsys.readouterr().err


def test_command_names_a_missing_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run.main(["--data", str(tmp_path)]) == 1
    assert capsys.readouterr().err == "stopped: criteria.yaml is missing or can't be opened\n"
