"""Read homes for sale from RentCast's API.

One fixed host, GET only, no redirects. A request says where to look and which
kinds of home, and never a price or anything else about the user's plans. Every
request is paid for from a budget first, because RentCast charges for those over
the plan's limit instead of refusing them.
"""
from __future__ import annotations

import http.client
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

from personal_assistant_agent.listings.criteria import Criteria
from personal_assistant_agent.listings.listing import Listing, parse_listing

HOST = "api.rentcast.io"
PAGE_SIZE = 500
_PATH = "/v1/listings/sale"
_TIMEOUT = 60.0
_MAX_RESPONSE_BYTES = 20_000_000


class RentCastError(Exception):
    """No listings now. Never quotes the key or a response."""


class BudgetError(RentCastError):
    """No request is left for now."""


# host, path, headers -> status, headers in lower case, body
Transport = Callable[[str, str, dict[str, str]], tuple[int, dict[str, str], bytes]]


def https(host: str, path: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    connection = http.client.HTTPSConnection(host, timeout=_TIMEOUT)
    try:
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        names = {name.lower(): value for name, value in response.getheaders()}
        return response.status, names, response.read(_MAX_RESPONSE_BYTES + 1)
    except (OSError, http.client.HTTPException) as exc:
        raise RentCastError(f"no answer from RentCast: {type(exc).__name__}") from None
    finally:
        connection.close()


@dataclass(frozen=True)
class Found:
    listings: list[Listing]
    # Records without a price, a known type or another field that scoring needs.
    unusable: int
    # Every home in the area is here, so one that isn't has left the market.
    complete: bool
    # Why the list stops early, when it does.
    problem: str | None = None


class RentCast:
    def __init__(
        self,
        key_path: Path,
        criteria: Criteria,
        spend: Callable[[], None],
        transport: Transport = https,
    ) -> None:
        self._key = _read_key(key_path)
        self._criteria = criteria
        self._spend = spend
        self._send = transport

    def new(self, days: int) -> Found:
        """Homes listed in the last ``days`` days. One request, so at most one page."""
        records, _ = self._page({"daysOld": f"*:{days}"})
        return _found(records, complete=False)

    def everything(self) -> Found:
        """Every home for sale in the area, one request for each page.

        When a later page fails, the earlier ones still count: they are paid for.
        """
        records: list[object] = []
        ids: set[object] = set()
        total: int | None = None
        while True:
            try:
                page, count = self._page({"offset": str(len(records)), "includeTotalCount": "true"})
            except RentCastError as exc:
                if not records:
                    raise
                return _found(records, complete=False, problem=str(exc))
            known = len(ids)
            ids.update(record.get("id") for record in page if isinstance(record, dict))
            records += page
            total = count if total is None else total
            if len(page) < PAGE_SIZE or (total is not None and len(records) >= total):
                break
            if len(ids) == known:
                # The same page again. Asking on would use up the month's requests.
                problem = "RentCast repeats the same homes instead of sending the rest"
                return _found(records, complete=False, problem=problem)
        # RentCast doesn't promise a fixed order between pages, so one home can
        # come twice and another not at all. An empty answer is likelier to be a
        # fault than a county with nothing for sale.
        return _found(records, complete=total is not None and len(ids) >= max(total, 1))

    def _page(self, extra: dict[str, str]) -> tuple[list[object], int | None]:
        area = self._criteria.area
        query = urlencode(
            {
                "latitude": area.latitude,
                "longitude": area.longitude,
                "radius": area.radius_miles,
                "propertyType": "|".join(t.value for t in self._criteria.property_types),
                "status": "Active",
                "limit": PAGE_SIZE,
                "suppressLogging": "true",
                **extra,
            }
        )
        self._spend()
        headers = {"X-Api-Key": self._key, "Accept": "application/json"}
        status, names, body = self._send(HOST, f"{_PATH}?{query}", headers)
        if status == 404:  # how RentCast says that nothing matched
            return [], 0
        if status in (401, 403):
            raise RentCastError("RentCast refused the key, or the plan isn't active")
        if status != 200:
            raise RentCastError(f"RentCast answered with status {status}")
        return _records(body), _count(names.get("x-total-count"))


def _read_key(path: Path) -> str:
    try:
        key = path.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError):
        raise RentCastError(f"{path.name} is missing or can't be read") from None
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise RentCastError(f"{path.name} doesn't hold one key")
    return key


def _records(body: bytes) -> list[object]:
    if len(body) > _MAX_RESPONSE_BYTES:
        raise RentCastError("RentCast's answer is too long")
    try:
        records = json.loads(body)
    except ValueError:
        records = None
    if not isinstance(records, list):
        raise RentCastError("RentCast's answer isn't a list of homes") from None
    return records


def _count(value: str | None) -> int | None:
    return int(value) if value is not None and value.isascii() and value.isdigit() else None


def _found(records: list[object], complete: bool, problem: str | None = None) -> Found:
    parsed = [parse_listing(record) for record in records]
    listings = {listing.id: listing for listing in parsed if listing is not None}
    unusable = sum(item is None for item in parsed)
    return Found(list(listings.values()), unusable, complete, problem)
