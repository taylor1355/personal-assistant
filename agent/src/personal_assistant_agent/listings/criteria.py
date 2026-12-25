"""What the user is looking for, read from a private file on this PC.

The file holds the price limit, the target return and the loan, so its values
never go in an error, in the run's output or in a request.
"""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from personal_assistant_agent.listings.listing import PropertyType


class CriteriaError(Exception):
    """The file can't be used. Names the setting at fault, never its value."""


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Area(_Closed):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    radius_miles: float = Field(gt=0, le=100)


class Loan(_Closed):
    down_payment_share: float = Field(gt=0, lt=1)
    interest_rate: float = Field(gt=0, lt=1)
    years: int = Field(gt=0, le=40)

    @property
    def yearly_cost_share(self) -> float:
        """A year of payments, as a share of the amount borrowed."""
        monthly = self.interest_rate / 12
        return 12 * monthly / (1 - (1 + monthly) ** (-12 * self.years))


class Criteria(_Closed):
    area: Area
    counties: tuple[str, ...] = Field(min_length=1)
    property_types: tuple[PropertyType, ...] = Field(min_length=1)
    # Postal cities whose homes may lie inside or outside the city's own limits.
    city_limits_to_check: tuple[str, ...] = ()

    max_price: float = Field(gt=0)
    min_bedrooms: int = Field(default=0, ge=0)

    income_by_bedrooms: dict[int, float] = Field(min_length=1)
    running_cost_share: float = Field(ge=0, lt=1)
    insurance_per_year: float = Field(ge=0)
    property_tax_rate: float = Field(gt=0, lt=0.1)
    furnishing_cost: float = Field(ge=0)
    closing_cost_share: float = Field(ge=0, lt=0.2)
    target_return: float = Field(ge=0, lt=1)
    loan: Loan | None

    near_share: float = Field(default=0.10, ge=0, lt=1)
    typical_days_listed: int = Field(default=49, gt=0)
    # In any 31 days. RentCast charges for requests over the plan's limit and
    # doesn't stop at it.
    max_requests: int = Field(default=45, gt=0)

    @field_validator("income_by_bedrooms")
    @classmethod
    def _sensible_income(cls, value: dict[int, float]) -> dict[int, float]:
        if any(bedrooms < 0 or income <= 0 for bedrooms, income in value.items()):
            raise ValueError("needs bedrooms of 0 or more and incomes above 0")
        return value

    def income_for(self, bedrooms: int) -> float | None:
        """The estimate for that size, or for the largest smaller size that has one."""
        sizes = [size for size in self.income_by_bedrooms if size <= bedrooms]
        return self.income_by_bedrooms[max(sizes)] if sizes else None

    def covers(self, county: str) -> bool:
        return _county(county) in {_county(name) for name in self.counties}


def _county(name: str) -> str:
    return name.strip().casefold().removesuffix(" county")


def load_criteria(path: Path) -> Criteria:
    try:
        return Criteria.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except OSError:
        raise CriteriaError(f"{path.name} is missing or can't be opened") from None
    except (UnicodeDecodeError, yaml.YAMLError):  # a YAML error quotes the file
        raise CriteriaError(f"{path.name} isn't valid YAML") from None
    except ValidationError as exc:
        settings = sorted({".".join(str(p) for p in e["loc"]) or "the file" for e in exc.errors()})
        raise CriteriaError(f"check these in {path.name}: {', '.join(settings)}") from None
