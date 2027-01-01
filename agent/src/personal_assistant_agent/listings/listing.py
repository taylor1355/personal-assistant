"""One home for sale, as RentCast describes it.

Addresses and names come from strangers, so they are cleaned before anything
prints or stores them. The listing agent's name, phone and email are dropped.
"""
from __future__ import annotations

import re
from datetime import date
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

_MAX_TEXT = 120


class PropertyType(str, Enum):  # noqa: UP042 (same choice as models.Action)
    single_family = "Single Family"
    condo = "Condo"
    townhouse = "Townhouse"
    manufactured = "Manufactured"
    multi_family = "Multi-Family"
    apartment = "Apartment"
    land = "Land"


class Listing(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, max_length=300)
    address: str = Field(min_length=1)
    city: str = ""
    county: str = ""
    property_type: PropertyType
    price: float = Field(gt=0, allow_inf_nan=False)
    bedrooms: int | None = Field(default=None, ge=0)
    bathrooms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    square_feet: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    year_built: int | None = None
    # A month. None means RentCast doesn't say, which isn't the same as no fee.
    association_fee: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    listed_on: date | None = None
    times_listed: int = 1

    @field_validator("address", "city", "county")
    @classmethod
    def _clean(cls, value: str) -> str:
        printable = "".join(c if c.isprintable() else " " for c in value)
        return re.sub(r"\s+", " ", printable).strip()[:_MAX_TEXT]


def parse_listing(record: object) -> Listing | None:
    """A RentCast record as a ``Listing``, or None when it lacks what scoring needs."""
    if not isinstance(record, dict):
        return None
    hoa = record.get("hoa")
    listed = record.get("listedDate")
    fields: dict[str, Any] = {
        "id": record.get("id"),
        "address": record.get("formattedAddress"),
        "city": record.get("city") or "",
        "county": record.get("county") or "",
        "property_type": record.get("propertyType"),
        "price": record.get("price"),
        "bedrooms": record.get("bedrooms"),
        "bathrooms": record.get("bathrooms"),
        "square_feet": record.get("squareFootage"),
        "year_built": record.get("yearBuilt"),
        "association_fee": hoa.get("fee") if isinstance(hoa, dict) else None,
        "listed_on": listed[:10] if isinstance(listed, str) else None,
        "times_listed": _times_listed(record.get("history")),
    }
    try:
        return Listing.model_validate(fields)
    except ValidationError:
        return None


def _times_listed(history: object) -> int:
    if not isinstance(history, dict):
        return 1
    events = [entry.get("event") for entry in history.values() if isinstance(entry, dict)]
    return max(events.count("Sale Listing"), 1)
