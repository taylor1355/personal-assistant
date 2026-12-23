"""Rules, proposals and comparison, with made-up mail."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from personal_assistant_agent.mail.compare import compare
from personal_assistant_agent.mail.message import MailMessage, UnsubscribeKind
from personal_assistant_agent.mail.proposals import (
    MIN_FOR_RULE,
    MIN_MARKETING,
    Decision,
    SpamProposal,
    propose_removals,
    propose_rules,
)
from personal_assistant_agent.mail.rules import (
    UNSURE,
    Category,
    Confidence,
    Rule,
    RuleBook,
    Source,
    Verdict,
)

URL = "https://lists.shop.example/u/abc123"


def message(sender: str = "news@shop.example", authenticated: bool = True) -> MailMessage:
    return MailMessage(
        message_id="m1",
        sender=sender,
        authenticated=authenticated,
        unsubscribe=UnsubscribeKind.one_click,
        subject="s",
        text="t",
        unsubscribe_url=URL,
    )


def verdict(
    category: Category | None = Category.newsletter,
    confidence: Confidence = Confidence.high,
    needs_reply: bool = False,
    source: Source = Source.model,
) -> Verdict:
    return Verdict(
        category=category, confidence=confidence, needs_reply=needs_reply, source=source
    )


def decisions(
    count: int,
    sender: str = "news@shop.example",
    authenticated: bool = True,
    unsubscribe: UnsubscribeKind = UnsubscribeKind.none,
    prefix: str = "m",
    **kwargs: object,
) -> list[Decision]:
    url = URL if unsubscribe is UnsubscribeKind.one_click else None
    return [
        Decision(f"{prefix}{i}", sender, authenticated, verdict(**kwargs), unsubscribe, url)  # type: ignore[arg-type]
        for i in range(count)
    ]


# --- rules ---


def test_sender_rule_wins_over_domain_rule():
    book = RuleBook(
        [
            Rule(domain="shop.example", category=Category.marketing),
            Rule(sender=" Orders@Shop.example ", category=Category.receipt),
        ]
    )
    order = book.apply(message("orders@shop.example"))
    assert order == verdict(Category.receipt, source=Source.rule)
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
    with pytest.raises(ValueError, match="disagree"):
        RuleBook([rule, Rule(sender="a@b.example", category=Category.receipt)])


def test_unsure_mail_is_kept_in_view():
    assert UNSURE.category is None
    assert UNSURE.needs_reply


# --- rule proposals ---


def test_rule_proposed_after_enough_equal_answers():
    history = decisions(MIN_FOR_RULE) + decisions(MIN_FOR_RULE + 1, sender="b@list.example")
    proposals = propose_rules(history, RuleBook())
    assert [(p.rule.sender, p.seen) for p in proposals] == [
        ("b@list.example", MIN_FOR_RULE + 1),
        ("news@shop.example", MIN_FOR_RULE),
    ]
    assert propose_rules(decisions(MIN_FOR_RULE - 1), RuleBook()) == []


@pytest.mark.parametrize(
    "odd_one_out",
    [
        {"category": Category.receipt},
        {"category": None},
        {"confidence": Confidence.medium},
        {"needs_reply": True},
    ],
)
def test_one_different_answer_rules_a_sender_out(odd_one_out: dict[str, object]):
    history = decisions(MIN_FOR_RULE + 3) + decisions(1, prefix="x", **odd_one_out)  # type: ignore[arg-type]
    assert propose_rules(history, RuleBook()) == []


def test_no_rule_for_personal_mail_covered_senders_or_a_rules_own_answers():
    personal = decisions(MIN_FOR_RULE, category=Category.personal)
    assert propose_rules(personal, RuleBook()) == []
    book = RuleBook([Rule(domain="shop.example", category=Category.newsletter)])
    assert propose_rules(decisions(MIN_FOR_RULE), book) == []
    assert propose_rules(decisions(MIN_FOR_RULE, source=Source.rule), RuleBook()) == []


def test_forged_mail_counts_neither_for_nor_against_a_rule():
    forged = decisions(MIN_FOR_RULE, authenticated=False, prefix="f")
    assert propose_rules(forged, RuleBook()) == []
    odd = decisions(1, authenticated=False, prefix="f", category=Category.cold_email)
    assert len(propose_rules(decisions(MIN_FOR_RULE) + odd, RuleBook())) == 1


# --- unsubscribe and spam ---


def test_marketing_with_one_click_is_an_unsubscribe():
    unsubscribes, spam = propose_removals(
        decisions(
            MIN_MARKETING, category=Category.marketing, unsubscribe=UnsubscribeKind.one_click
        )
    )
    assert [(u.sender, u.seen, u.url) for u in unsubscribes] == [
        ("news@shop.example", MIN_MARKETING, URL)
    ]
    assert spam == []
    assert "abc123" not in repr(unsubscribes)


def test_marketing_without_one_click_is_a_step_by_hand():
    (proposal,), spam = propose_removals(
        decisions(MIN_MARKETING, category=Category.marketing, unsubscribe=UnsubscribeKind.by_hand)
    )
    assert proposal.url is None
    assert spam == []


@pytest.mark.parametrize(
    ("category", "authenticated", "unsubscribe"),
    [
        (Category.marketing, True, UnsubscribeKind.none),
        # Forged: answering would confirm the address to a stranger.
        (Category.marketing, False, UnsubscribeKind.one_click),
        (Category.cold_email, True, UnsubscribeKind.one_click),
    ],
)
def test_unwanted_mail_that_fails_a_test_is_only_ever_spam(
    category: Category, authenticated: bool, unsubscribe: UnsubscribeKind
):
    result = propose_removals(
        decisions(
            MIN_MARKETING,
            category=category,
            authenticated=authenticated,
            unsubscribe=unsubscribe,
        )
    )
    assert result == ([], [SpamProposal("news@shop.example", ("m0", "m1", "m2"))])


def test_one_cold_email_is_enough_and_a_few_offers_are_not():
    assert propose_removals(decisions(1, category=Category.cold_email))[1]
    few = decisions(MIN_MARKETING - 1, category=Category.marketing)
    assert propose_removals(few) == ([], [])


def test_sender_with_other_mail_is_never_marked_as_spam():
    history = decisions(MIN_MARKETING, category=Category.marketing)
    history += decisions(1, prefix="r", category=Category.receipt)
    assert propose_removals(history) == ([], [])


def test_real_senders_mail_does_not_shield_forged_mail():
    history = decisions(2, prefix="real", category=Category.receipt)
    history += decisions(1, prefix="fake", category=Category.cold_email, authenticated=False)
    assert propose_removals(history) == ([], [SpamProposal("news@shop.example", ("fake0",))])


@pytest.mark.parametrize(
    "fields",
    [
        {"confidence": Confidence.medium},
        {"needs_reply": True},
        {"sender": ""},
        {"category": Category.newsletter},
    ],
)
def test_doubtful_or_wanted_mail_gets_no_proposal(fields: dict[str, object]):
    args = {"category": Category.marketing, **fields}
    assert propose_removals(decisions(MIN_MARKETING, **args)) == ([], [])  # type: ignore[arg-type]


def test_decision_keeps_no_subject_or_text():
    decision = Decision.of(message(), verdict())
    assert (decision.sender, decision.unsubscribe_url) == ("news@shop.example", URL)
    assert not hasattr(decision, "subject")
    assert not hasattr(decision, "text")
    assert "abc123" not in repr(decision)


# --- comparison ---


def test_compare_reports_counts_without_ids():
    ours = {
        "a": verdict(Category.newsletter),
        "b": verdict(Category.marketing),
        "c": verdict(Category.marketing),
        "d": UNSURE,
        "only-ours": verdict(),
    }
    theirs = {
        "a": Category.newsletter,
        "b": Category.newsletter,
        "c": Category.newsletter,
        "d": Category.receipt,
        "only-theirs": Category.other,
    }
    result = compare(ours, theirs)
    assert (result.agreed, result.unsure, result.not_compared) == (1, 1, 2)
    assert [d.model_dump(mode="json") for d in result.disagreements] == [
        {"ours": "marketing", "theirs": "newsletter", "count": 2}
    ]
    # The part that may leave the PC names no message.
    assert "only-" not in result.model_dump_json()
    assert result.agreement == pytest.approx(1 / 3)


def test_compare_nothing_in_common_has_no_agreement():
    assert compare({}, {"a": Category.other}).agreement is None
