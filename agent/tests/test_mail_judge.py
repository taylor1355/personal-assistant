"""Judging made-up mail."""
from __future__ import annotations

import random
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from personal_assistant_agent.mail import judge
from personal_assistant_agent.mail.gmail import Gmail, GoneError
from personal_assistant_agent.mail.message import MailMessage, UnsubscribeKind
from personal_assistant_agent.mail.rules import (
    UNSURE,
    Category,
    Confidence,
    Source,
    Verdict,
)
from personal_assistant_agent.mail.shape import Language, Length, Shape
from personal_assistant_agent.mail.survey_store import SURVEY_FILE, Plan, Reading, SurveyStore

SHAPE = Shape(
    length=Length.short,
    language=Language.english,
    plain_part=True,
    html_part=False,
    thin_plain=False,
    in_conversation=False,
    automated=False,
    calendar_file=False,
    attachment=False,
    authenticated=True,
    one_click=False,
)


def reading(message_id: str, category: Category | None) -> Reading:
    verdict = UNSURE
    if category:
        verdict = Verdict(
            category=category, needs_reply=False, confidence=Confidence.high, source=Source.model
        )
    return Reading(
        message_id=message_id,
        sender="a@x.example",
        verdict=verdict,
        kind=None,
        seconds=1.0,
        shape=SHAPE,
        service=(),
    )


@pytest.fixture
def plan() -> Plan:
    return Plan(
        started=datetime(2026, 12, 24, tzinfo=UTC),
        model="m",
        received=100,
        all_listed=True,
        drawn=(*(f"b{n}" for n in range(40)), "c1", "c2", "d1", "not-read"),
        answered=("e1",),
        labels={},
        service={},
        service_several=0,
    )


@pytest.fixture
def store(tmp_path: Path, plan: Plan) -> Iterator[SurveyStore]:
    with SurveyStore(tmp_path / SURVEY_FILE) as store:
        store.save_plan(plan)
        _fill(store)
        yield store


def _fill(store: SurveyStore) -> None:
    for n in range(40):
        store.add_reading("m", reading(f"b{n}", Category.marketing))
    store.add_reading("m", reading("c1", Category.personal))
    store.add_reading("m", reading("c2", Category.personal))
    store.add_reading("m", reading("d1", None))
    store.add_reading("m", reading("e1", Category.personal))


class FakeGmail(Gmail):
    def __init__(self) -> None:
        self.gone: set[str] = set()

    def raw(self, message_id: str) -> bytes:
        if message_id in self.gone:
            raise GoneError("gone")
        return f"From: a@x.example\nSubject: about {message_id}\n\nHello".encode()


def test_asks_about_each_category_in_turn_and_not_too_often(store: SurveyStore, plan: Plan):
    todo = judge.to_judge(store, plan, random.Random(1))
    groups = [group for _, group in todo]
    assert len(todo) == judge.PER_CATEGORY + 3
    assert set(groups[:3]) == {Category.marketing, Category.personal, None}
    assert "e1" not in dict(todo), "answered mail isn't a random pick"


def test_goes_on_after_a_stop_without_asking_for_more(store: SurveyStore, plan: Plan):
    first = judge.to_judge(store, plan, random.Random(1))
    answers = iter(["3", "", "1r", "q"])
    screen: list[str] = []
    cleared: list[int] = []
    finished = judge.judge(
        store,
        FakeGmail(),
        first,
        ask=lambda prompt: next(answers),
        write=screen.append,
        clear=lambda: cleared.append(len(screen)),
    )
    assert not finished
    assert len(cleared) == 4, "each message is cleared away, also the last one"
    assert len(store.judgments()) == 3
    rest = judge.to_judge(store, plan, random.Random(1))
    assert {m for m, _ in rest} == {m for m, _ in first[3:]}


def test_deleted_mail_is_skipped_and_a_typo_is_asked_again(store: SurveyStore):
    gmail = FakeGmail()
    gmail.gone = {"c1"}
    answers = iter(["99", "maybe", "46d"])
    assert judge.judge(
        store,
        gmail,
        [("c1", Category.personal), ("c2", Category.personal)],
        ask=lambda prompt: next(answers),
        write=lambda text: None,
        clear=lambda: None,
    )
    assert store.gone() == {"c1"}
    ((message_id, judgment),) = store.judgments().items()
    assert (message_id, judgment.category, judgment.also) == (
        "c2",
        Category.receipt,
        Category.notification,
    )
    assert (judgment.needs_action, judgment.needs_reply) == (True, False)


@pytest.mark.parametrize(
    ("typed", "category", "also", "reply", "action"),
    [
        ("1", Category.personal, None, False, False),
        (" 1 R ", Category.personal, None, True, False),
        ("44", Category.receipt, None, False, False),
        ("83rd", Category.other, Category.marketing, True, True),
        ("", None, None, False, False),
    ],
)
def test_answers(
    typed: str, category: Category | None, also: Category | None, reply: bool, action: bool
):
    found = judge.parse_answer(typed, "1", None)
    assert found is not None
    assert (found.category, found.also) == (category, also)
    assert (found.needs_reply, found.needs_action) == (reply, action)


@pytest.mark.parametrize("typed", ["9", "0", "r", "123", "yes", "1x"])
def test_not_an_answer(typed: str):
    assert judge.parse_answer(typed, "1", None) is None


def test_mail_cannot_steer_the_window():
    message = MailMessage(
        message_id="1",
        sender="a@x.example",
        authenticated=True,
        unsubscribe=UnsubscribeKind.none,
        subject="Hi\x1b[2J\nFrom: boss@x.example",
        text="\x1b]0;title\x07One\r\nTwo\u202e\x9b31m" + "x" * 5000,
    )
    shown = judge.show(message)
    assert "\x1b" not in shown and "\x9b" not in shown and "\u202e" not in shown
    assert "\r" not in shown and "\x07" not in shown
    assert shown.splitlines()[1] == "Subject: Hi[2J From: boss@x.example"
    assert shown.endswith("[...]") and len(shown) < 1700


def test_refuses_to_run_where_another_program_reads_along(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    assert judge.main(["--data", str(tmp_path)]) == 1
    assert "only runs in a window of your own" in capsys.readouterr().err


def test_every_category_has_a_number_of_one_digit():
    assert len(Category) <= 9
    last = judge.parse_answer(str(len(Category)), "1", None)
    assert last is not None and last.category is list(Category)[-1]
