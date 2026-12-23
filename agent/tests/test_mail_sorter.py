"""Sorting a batch: rules first, then the model while there is room."""
from __future__ import annotations

from collections.abc import Iterable

import pytest

from personal_assistant_agent.mail.local_model import LocalModelError, NotLocalError
from personal_assistant_agent.mail.message import MailMessage, UnsubscribeKind
from personal_assistant_agent.mail.rules import UNSURE, Category, Rule, RuleBook, Source, Verdict
from personal_assistant_agent.mail.sorter import sort_mail

KNOWN = "a@shop.example"
STRANGER = "b@x.example"


def mail(message_id: str, sender: str = STRANGER) -> MailMessage:
    return MailMessage(
        message_id=message_id,
        sender=sender,
        authenticated=True,
        unsubscribe=UnsubscribeKind.none,
        subject="s",
        text="t",
    )


@pytest.fixture
def rules() -> RuleBook:
    return RuleBook([Rule(sender=KNOWN, category=Category.marketing)])


class FakeReader:
    def __init__(self, errors: Iterable[LocalModelError | None] = ()) -> None:
        self.errors = list(errors)
        self.read_ids: list[str] = []
        self.unloaded = 0

    def read(self, message: MailMessage) -> Verdict:
        self.read_ids.append(message.message_id)
        error = self.errors.pop(0) if self.errors else None
        if error is not None:
            raise error
        return UNSURE

    def unload(self) -> None:
        self.unloaded += 1
        if self.errors:
            raise LocalModelError("still down")


def test_rules_settle_mail_without_the_model(rules: RuleBook):
    reader = FakeReader()
    result = sort_mail([mail("1", KNOWN), mail("2")], rules, reader, lambda: True)
    assert reader.read_ids == ["2"]
    assert [d.verdict.source for d in result.decisions] == [Source.rule, Source.model]
    assert (result.waiting, result.problem, reader.unloaded) == ((), None, 0)


def test_busy_pc_stops_the_model_but_not_the_rules(rules: RuleBook):
    reader = FakeReader()
    # Room for one message, then none, then room again: it stays stopped.
    room = iter([True, False, True])
    batch = [mail("1"), mail("2"), mail("3"), mail("4", KNOWN)]
    result = sort_mail(batch, rules, reader, lambda: next(room))
    assert [d.message_id for d in result.decisions] == ["1", "4"]
    assert result.waiting == ("2", "3")
    assert (result.problem, reader.unloaded) == (None, 1)


def test_model_that_was_never_used_is_not_unloaded():
    reader = FakeReader()
    assert sort_mail([mail("1")], RuleBook(), reader, lambda: False).waiting == ("1",)
    assert reader.unloaded == 0


def test_one_failing_message_does_not_hold_up_the_rest(rules: RuleBook):
    reader = FakeReader([LocalModelError("status 500")])
    result = sort_mail([mail("1"), mail("2"), mail("3")], rules, reader, lambda: True)
    assert [d.message_id for d in result.decisions] == ["2", "3"]
    assert (result.waiting, result.problem) == (("1",), "status 500")
    assert reader.unloaded == 0


def test_model_that_is_down_costs_no_decisions(rules: RuleBook):
    # Two failures, and the unload fails as well.
    reader = FakeReader([LocalModelError("down"), LocalModelError("down"), None])
    batch = [mail("1", KNOWN), mail("2"), mail("3"), mail("4"), mail("5", KNOWN)]
    result = sort_mail(batch, rules, reader, lambda: True)
    assert reader.read_ids == ["2", "3"]
    assert [d.message_id for d in result.decisions] == ["1", "5"]
    assert (result.waiting, result.problem) == (("2", "3", "4"), "down")
    assert not result.not_local
    assert reader.unloaded == 1


def test_model_that_left_this_pc_stops_at_once(rules: RuleBook):
    reader = FakeReader([NotLocalError("runs elsewhere")])
    result = sort_mail([mail("1"), mail("2")], rules, reader, lambda: True)
    assert reader.read_ids == ["1"]
    assert (result.waiting, result.problem) == (("1", "2"), "runs elsewhere")
    assert result.not_local
