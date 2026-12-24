"""The record of decisions, with made-up mail."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from personal_assistant_agent.mail.message import UnsubscribeKind
from personal_assistant_agent.mail.proposals import Decision
from personal_assistant_agent.mail.rules import Category, Confidence, Source, Verdict
from personal_assistant_agent.mail.store import KEEP, DecisionStore, ProposalKind

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def decision(message_id: str, category: Category = Category.newsletter) -> Decision:
    return Decision(
        message_id=message_id,
        sender="news@shop.example",
        authenticated=True,
        verdict=Verdict(
            category=category,
            needs_reply=False,
            confidence=Confidence.high,
            source=Source.model,
        ),
        unsubscribe=UnsubscribeKind.one_click,
        unsubscribe_url="https://lists.shop.example/u/abc",
    )


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "decisions.sqlite"


@pytest.fixture
def store(path: Path) -> Iterator[DecisionStore]:
    with DecisionStore(path) as opened:
        yield opened


def test_decisions_survive_reopening_in_order(path: Path):
    with DecisionStore(path) as first:
        first.add([decision("b"), decision("a")], NOW)
        # Earlier, although its zone makes the clock time look later.
        tokyo = timezone(timedelta(hours=9))
        first.add([decision("c")], (NOW - timedelta(hours=1)).astimezone(tokyo))
    with DecisionStore(path) as second:
        assert second.decisions() == [decision("c"), decision("b"), decision("a")]


def test_waiting_mail_is_kept_in_order_until_sorted(store: DecisionStore):
    store.add([decision("done")], NOW)
    store.enqueue(["done", "a", "b", "c"], NOW)
    store.enqueue(["b", "d"], NOW)
    assert store.waiting() == ["a", "b", "c", "d"]
    store.record_failure(["a"])
    store.add([decision("b")], NOW)
    store.drop(["c"])
    assert store.waiting() == ["d", "a"]


def test_last_look_is_remembered(store: DecisionStore):
    assert store.last_look() is None
    store.record_look(NOW - timedelta(days=1))
    store.record_look(NOW)
    assert store.last_look() == NOW


def test_a_message_keeps_its_first_decision(store: DecisionStore):
    store.add([decision("a")], NOW)
    store.add([decision("a", Category.marketing)], NOW)
    assert store.decisions() == [decision("a")]


def test_old_decisions_are_forgotten_and_answers_are_not(store: DecisionStore):
    store.add([decision("old")], NOW - KEEP - timedelta(seconds=1))
    store.add([decision("new")], NOW - KEEP)
    store.record_answer(ProposalKind.spam, "x@y.example", False, NOW - KEEP * 2)
    store.enqueue(["stale"], NOW - KEEP - timedelta(seconds=1))
    store.enqueue(["fresh"], NOW)
    assert store.forget_old(NOW) == 1
    assert store.waiting() == ["fresh"]
    assert [d.message_id for d in store.decisions()] == ["new"]
    assert store.answered(ProposalKind.spam) == {"x@y.example"}


def test_answers_are_kept_per_kind_and_can_change(store: DecisionStore):
    store.record_answer(ProposalKind.rule, "a@b.example", True, NOW)
    store.record_answer(ProposalKind.rule, "a@b.example", False, NOW)
    assert store.answered(ProposalKind.rule) == {"a@b.example"}
    assert store.answered(ProposalKind.unsubscribe) == set()


def test_time_without_a_zone_is_refused(store: DecisionStore):
    with pytest.raises(ValueError, match="timezone"):
        store.add([decision("a")], datetime(2026, 12, 23))


def test_file_holds_no_column_for_subject_or_text(store: DecisionStore, path: Path):
    store.add([decision("a")], NOW)
    with sqlite3.connect(path) as raw:
        ((row,),) = raw.execute("SELECT decision FROM decisions")
    raw.close()
    assert set(Decision.model_fields) == {
        "message_id",
        "sender",
        "authenticated",
        "verdict",
        "unsubscribe",
        "unsubscribe_url",
    }
    assert "subject" not in row
