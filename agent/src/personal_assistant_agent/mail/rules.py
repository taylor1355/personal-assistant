"""Rules the user approved, which settle easy mail without the model.

A rule covers one sender, or one whole domain, and gives it a category. Rules
exist only for categories that never need a reply: anything a person might be
waiting on is read by the model every time.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from enum import Enum

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from personal_assistant_agent.mail.message import MailMessage

_DOMAIN_RE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")

# Anyone can have an address here, so one rule would cover strangers.
SHARED_DOMAINS = frozenset(
    {
        "aol.com", "fastmail.com", "gmail.com", "gmx.com", "gmx.net", "googlemail.com",
        "hey.com", "hotmail.com", "icloud.com", "live.com", "mac.com", "mail.com", "me.com",
        "msn.com", "outlook.com", "pm.me", "proton.me", "protonmail.com", "yahoo.com",
        "ymail.com", "zoho.com",
    }
)  # fmt: skip


class Category(str, Enum):  # noqa: UP042 (same choice as models.Action)
    personal = "personal"
    newsletter = "newsletter"
    marketing = "marketing"
    receipt = "receipt"
    calendar = "calendar"
    notification = "notification"
    cold_email = "cold_email"
    other = "other"


class Confidence(str, Enum):  # noqa: UP042
    high = "high"
    medium = "medium"
    low = "low"


class Source(str, Enum):  # noqa: UP042
    rule = "rule"
    model = "model"


RULE_CATEGORIES = frozenset(
    {Category.newsletter, Category.marketing, Category.receipt, Category.notification}
)


class Verdict(BaseModel):
    """What the sorter decided about one message. ``category`` None means unsure."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    category: Category | None
    needs_reply: bool
    confidence: Confidence
    source: Source


# Unsure mail is never sorted away, so it says that it may need a reply.
UNSURE = Verdict(
    category=None, needs_reply=True, confidence=Confidence.low, source=Source.model
)


class Rule(BaseModel):
    """One approved rule: exactly one of ``sender`` and ``domain``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sender: str | None = None
    domain: str | None = None
    category: Category

    @field_validator("sender", "domain")
    @classmethod
    def _normalize(cls, value: str | None) -> str | None:
        return None if value is None else value.strip().lower()

    @field_validator("category")
    @classmethod
    def _category_never_needs_reply(cls, value: Category) -> Category:
        if value not in RULE_CATEGORIES:
            raise ValueError(f"no rule may sort mail as {value.value}: the model must read it")
        return value

    @model_validator(mode="after")
    def _one_target(self) -> Rule:
        if (self.sender is None) == (self.domain is None):
            raise ValueError("a rule needs either a sender or a domain")
        if self.sender is not None:
            local, _, domain = self.sender.rpartition("@")
            if not local or re.search(r"\s", local) or not _DOMAIN_RE.match(domain):
                raise ValueError("sender must be one email address")
        if self.domain is not None:
            if not _DOMAIN_RE.match(self.domain):
                raise ValueError("domain must be a full domain name")
            if self.domain in SHARED_DOMAINS:
                raise ValueError(f"{self.domain} is shared by many people")
        return self


class RuleConflictError(ValueError):
    """Two approved rules give the same sender or domain different categories."""


class RuleBook:
    """The approved rules, looked up by sender first and domain second."""

    def __init__(self, rules: Iterable[Rule] = ()) -> None:
        self._senders: dict[str, Category] = {}
        self._domains: dict[str, Category] = {}
        for rule in rules:
            if rule.sender is not None:
                self._add(self._senders, rule.sender, rule.category)
            elif rule.domain is not None:
                self._add(self._domains, rule.domain, rule.category)

    @staticmethod
    def _add(table: dict[str, Category], key: str, category: Category) -> None:
        if table.setdefault(key, category) is not category:
            raise RuleConflictError(f"two rules disagree about {key}")

    def category_for(self, sender: str) -> Category | None:
        return self._senders.get(sender) or self._domains.get(sender.rpartition("@")[2])

    def apply(self, message: MailMessage) -> Verdict | None:
        """The verdict a rule gives, or None when the model has to read it.

        A message that Gmail couldn't tie to its From domain never matches:
        otherwise a forged sender would inherit the real one's rule.
        """
        if not message.authenticated:
            return None
        category = self.category_for(message.sender)
        if category is None:
            return None
        return Verdict(
            category=category,
            needs_reply=False,
            confidence=Confidence.high,
            source=Source.rule,
        )
