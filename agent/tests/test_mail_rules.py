"""Approved rules, with made-up mail."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from personal_assistant_agent.mail.message import MailMessage, UnsubscribeKind
from personal_assistant_agent.mail.rules import (
    UNSURE,
    Category,
    Confidence,
    Rule,
    RuleBook,
    RuleConflictError,
    Source,
    Verdict,
)


def message(sender: str = "news@shop.example", authenticated: bool = True) -> MailMessage:
    return MailMessage(
        message_id="m1",
        sender=sender,
        authenticated=authenticated,
        unsubscribe=UnsubscribeKind.one_click,
        subject="s",
        text="t",
        unsubscribe_url="https://lists.shop.example/u/abc123",
    )


def test_sender_rule_wins_over_domain_rule():
    book = RuleBook(
        [
            Rule(domain="shop.example", category=Category.marketing),
            Rule(sender=" Orders@Shop.example ", category=Category.receipt),
        ]
    )
    order = book.apply(message("orders@shop.example"))
    assert order == Verdict(
        category=Category.receipt,
        needs_reply=False,
        confidence=Confidence.high,
        source=Source.rule,
    )
    assert book.category_for("news@shop.example") is Category.marketing


def test_rule_never_matches_unauthenticated_mail_or_a_lookalike():
    book = RuleBook([Rule(domain="shop.example", category=Category.marketing)])
    assert book.apply(message(authenticated=False)) is None
    assert book.apply(message("a@workshop.example")) is None
    assert book.apply(message("a@mail.shop.example")) is None


@pytest.mark.parametrize(
    "fields",
    [
        {"category": "newsletter"},
        {"sender": "a@b.example", "domain": "b.example", "category": "newsletter"},
        {"sender": "b.example", "category": "newsletter"},
        {"sender": "a b@c.example", "category": "newsletter"},
        {"domain": "example", "category": "newsletter"},
        {"domain": "gmail.com", "category": "newsletter"},
        {"sender": "a@b.example", "category": "personal"},
        {"sender": "a@b.example", "category": "calendar"},
        {"sender": "a@b.example", "category": "newsletter", "action": "delete"},
    ],
)
def test_rule_rejects_unsafe_or_unclear_targets(fields: dict[str, str]):
    with pytest.raises(ValidationError):
        Rule.model_validate(fields)


def test_two_rules_that_disagree_are_an_error():
    rule = Rule(sender="a@b.example", category=Category.newsletter)
    RuleBook([rule, rule])
    with pytest.raises(RuleConflictError, match="b.example"):
        RuleBook([rule, Rule(sender="a@b.example", category=Category.receipt)])


def test_unsure_mail_is_kept_in_view():
    assert UNSURE.category is None
    assert UNSURE.needs_reply


def test_verdict_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        Verdict.model_validate({**UNSURE.model_dump(), "reason": "x"})
