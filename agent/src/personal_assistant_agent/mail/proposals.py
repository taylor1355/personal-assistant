"""What the daily batch puts to the user: new rules, unsubscribes, spam marks.

Nothing here acts. Each proposal waits for approval, and the applier carries it
out. The input is the sorter's record of its decisions, which holds senders and
verdicts but no subject or text.
"""
from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field

from personal_assistant_agent.mail.message import MailMessage, UnsubscribeKind
from personal_assistant_agent.mail.rules import (
    RULE_CATEGORIES,
    Category,
    Confidence,
    Rule,
    RuleBook,
    Source,
    Verdict,
)

# Same confident answer this many times before a rule is worth proposing.
MIN_FOR_RULE = 5
# One sales email may be a one-off. Three is a pattern.
MIN_MARKETING = 3

_UNWANTED = frozenset({Category.marketing, Category.cold_email})


class Decision(BaseModel):
    """One sorted message as the sorter remembers it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message_id: str
    sender: str
    authenticated: bool
    verdict: Verdict
    unsubscribe: UnsubscribeKind = UnsubscribeKind.none
    unsubscribe_url: str | None = Field(default=None, repr=False)

    @classmethod
    def of(cls, message: MailMessage, verdict: Verdict) -> Decision:
        return cls(
            message_id=message.message_id,
            sender=message.sender,
            authenticated=message.authenticated,
            verdict=verdict,
            unsubscribe=message.unsubscribe,
            unsubscribe_url=message.unsubscribe_url,
        )


@dataclass(frozen=True)
class RuleProposal:
    rule: Rule
    seen: int


@dataclass(frozen=True)
class UnsubscribeProposal:
    """Ask a real mailing list to stop. ``url`` is None when it's a step by hand."""

    sender: str
    seen: int
    url: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class SpamProposal:
    sender: str
    message_ids: tuple[str, ...]


def propose_rules(
    decisions: Iterable[Decision],
    rules: RuleBook,
    min_count: int = MIN_FOR_RULE,
    answered: Collection[str] = (),
) -> list[RuleProposal]:
    """Senders the model always sorts the same way, most mail saved first.

    One different, unsure or less confident answer rules a sender out: the cost
    of a missing rule is a few tokens, and the cost of a wrong one is lost mail.
    ``answered`` holds senders the user has already said yes or no to.
    """
    proposals = []
    for (sender, authenticated), group in _by_sender(decisions).items():
        if not authenticated or sender in answered:
            continue  # no rule matches forged mail, and an answer stands
        by_model = [d for d in group if d.verdict.source is Source.model]
        if len(by_model) < min_count or rules.category_for(sender) is not None:
            continue
        first = by_model[0].verdict
        if first.category not in RULE_CATEGORIES:
            continue
        if all(
            d.verdict.category is first.category
            and d.verdict.confidence is Confidence.high
            and not d.verdict.needs_reply
            for d in by_model
        ):
            rule = Rule(sender=sender, category=first.category)
            proposals.append(RuleProposal(rule=rule, seen=len(by_model)))
    return sorted(proposals, key=lambda p: (-p.seen, p.rule.sender or ""))


def propose_removals(
    decisions: Iterable[Decision],
    min_marketing: int = MIN_MARKETING,
    answered_unsubscribe: Collection[str] = (),
    answered_spam: Collection[str] = (),
) -> tuple[list[UnsubscribeProposal], list[SpamProposal]]:
    """What to do about unwanted senders, each in at most one of the two lists.

    Unsubscribing tells the sender that the address is live, so it is only for
    mail that Gmail tied to its sender and that offers a way out. Everything
    else unwanted can only be marked as spam, and only when that sender has
    sent nothing else. Senders the user already answered about are left out of
    that list, and an answered unsubscribe never turns into a spam mark.
    """
    unsubscribes: list[UnsubscribeProposal] = []
    spam: list[SpamProposal] = []
    for (sender, authenticated), group in _by_sender(decisions).items():
        unwanted = [d for d in group if _is_unwanted(d.verdict)]
        cold = any(d.verdict.category is Category.cold_email for d in unwanted)
        if not unwanted or (len(unwanted) < min_marketing and not cold):
            continue
        listed = _latest_unsubscribe(unwanted) if authenticated else None
        if listed is not None and sender not in answered_unsubscribe:
            unsubscribes.append(
                UnsubscribeProposal(sender=sender, seen=len(unwanted), url=listed.unsubscribe_url)
            )
        elif listed is None and sender not in answered_spam and len(unwanted) == len(group):
            spam.append(SpamProposal(sender, tuple(d.message_id for d in unwanted)))
    unsubscribes.sort(key=lambda p: (-p.seen, p.sender))
    spam.sort(key=lambda p: (-len(p.message_ids), p.sender))
    return unsubscribes, spam


def _is_unwanted(verdict: Verdict) -> bool:
    return (
        verdict.category in _UNWANTED
        and verdict.confidence is Confidence.high
        and not verdict.needs_reply
    )


def _latest_unsubscribe(unwanted: Sequence[Decision]) -> Decision | None:
    """The newest message, when every one is from a list that offers a way out.

    Cold email doesn't count even with an unsubscribe header: it comes from a
    stranger who found the address, not from a list the user joined.
    """
    if all(
        d.verdict.category is Category.marketing and d.unsubscribe is not UnsubscribeKind.none
        for d in unwanted
    ):
        return unwanted[-1]
    return None


def _by_sender(decisions: Iterable[Decision]) -> dict[tuple[str, bool], list[Decision]]:
    """Group by sender, oldest first as given, with forged mail kept apart.

    A message that only claims an address must not count for or against the
    real owner of that address. Mail without a sender is left out.
    """
    groups: dict[tuple[str, bool], list[Decision]] = {}
    for decision in decisions:
        if decision.sender:
            groups.setdefault((decision.sender, decision.authenticated), []).append(decision)
    return groups
