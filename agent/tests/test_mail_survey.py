"""The survey on a made-up mailbox: what it reads, what it prints, how it goes on."""
from __future__ import annotations

import random
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from personal_assistant_agent.mail import survey, survey_report
from personal_assistant_agent.mail.gmail import Gmail, GmailError, GoneError
from personal_assistant_agent.mail.kinds import Kind
from personal_assistant_agent.mail.local_model import LocalModelError, NotLocalError
from personal_assistant_agent.mail.message import MailMessage
from personal_assistant_agent.mail.rules import (
    UNSURE,
    Category,
    Confidence,
    Source,
    Verdict,
)
from personal_assistant_agent.mail.run import SetupError
from personal_assistant_agent.mail.side_by_side import LABELS_FILE
from personal_assistant_agent.mail.survey_store import (
    SURVEY_FILE,
    Judgment,
    Plan,
    SurveyStore,
)

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
MODEL = "made-up:1b"
# Words that only the made-up mailbox holds. None may ever be printed.
SECRETS = ("secret-shop", "secret-label", "secret-subject", "secret-text", "a00")


def verdict(
    category: Category, needs_reply: bool = False, confidence: Confidence = Confidence.high
) -> Verdict:
    return Verdict(
        category=category, needs_reply=needs_reply, confidence=confidence, source=Source.model
    )


class FakeMailbox(Gmail):
    """``mail`` maps an id to its category here and its labels in Gmail."""

    def __init__(self) -> None:
        self.mail: dict[str, tuple[Category, set[str]]] = {}
        self.answered: list[str] = []
        self.broken: dict[str, GmailError] = {}
        self.fetched: list[str] = []

    def add(self, count: int, category: Category, *labels: str) -> list[str]:
        ids = [f"a00{len(self.mail) + n:x}" for n in range(count)]
        self.mail.update({m: (category, set(labels)) for m in ids})
        return ids

    def labels(self) -> dict[str, str]:
        return {"Newsletter": "L1", "Receipt": "L2", "secret-label": "L3"}

    def new_ids(self, after: datetime, limit: int) -> list[str]:
        return list(self.mail)[:limit]

    def labelled_ids(self, label_id: str, after: datetime, limit: int) -> list[str]:
        return [m for m, (_, labels) in self.mail.items() if label_id in labels][:limit]

    def answered_ids(self, after: datetime, limit: int) -> list[str]:
        return self.answered[:limit]

    def raw_and_labels(self, message_id: str) -> tuple[bytes, frozenset[str]]:
        self.fetched.append(message_id)
        if message_id in self.broken:
            raise self.broken[message_id]
        category, labels = self.mail[message_id]
        raw = (
            f"From: {category.value}@secret-shop.example\nSubject: secret-subject\n\n"
            f"{category.value} secret-text"
        )
        return raw.encode(), frozenset(labels)


def read(message: MailMessage) -> Verdict:
    return verdict(Category(message.text.split()[0]))


def kind(message: MailMessage) -> Kind | None:
    return Kind.delivery if message.text.startswith("receipt") else Kind.group_mail


@pytest.fixture
def mailbox() -> FakeMailbox:
    box = FakeMailbox()
    box.add(12, Category.newsletter, "L1")
    box.add(7, Category.receipt, "L2", "INBOX")
    box.add(3, Category.receipt, "L1")
    box.add(1, Category.calendar, "L1", "L2")
    box.answered = box.add(1, Category.personal)
    return box


@pytest.fixture
def data(tmp_path: Path) -> Path:
    labels = "Newsletter: newsletter\nReceipt: receipt\nsecret-label: needs_reply\nGone: other\n"
    (tmp_path / LABELS_FILE).write_text(labels, encoding="utf-8")
    return tmp_path


@pytest.fixture
def plan(data: Path, mailbox: FakeMailbox) -> Plan:
    return survey.make_plan(data, mailbox, MODEL, NOW, random.Random(1))


@pytest.fixture
def store(data: Path, plan: Plan) -> Iterator[SurveyStore]:
    with SurveyStore(data / SURVEY_FILE) as store:
        store.save_plan(plan)
        yield store


def go(
    store: SurveyStore,
    plan: Plan,
    mailbox: FakeMailbox,
    read: Callable[[MailMessage], Verdict] = read,
    model: str = MODEL,
    has_room: Callable[[], bool] = lambda: True,
) -> str | None:
    return survey.read_mail(
        store, plan, model, mailbox, read, kind, clock=lambda: 0.0, has_room=has_room
    )


# --- the plan ----------------------------------------------------------------


def test_the_plan_counts_the_other_service_without_opening_mail(
    plan: Plan, mailbox: FakeMailbox
):
    assert mailbox.fetched == []
    assert plan.received == 24
    assert plan.service == {Category.newsletter: 15, Category.receipt: 7}
    assert plan.service_several == 1
    assert plan.labels == {"L1": Category.newsletter, "L2": Category.receipt}
    assert plan.answered == tuple(mailbox.answered)


def test_the_sample_is_a_random_part_of_the_mail(
    data: Path, mailbox: FakeMailbox, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(survey, "SAMPLE", 10)
    plans = [survey.make_plan(data, mailbox, MODEL, NOW, random.Random(n)) for n in (1, 2)]
    assert [len(set(p.drawn)) for p in plans] == [10, 10]
    assert set(plans[0].drawn) != set(plans[1].drawn)


def test_the_first_run_reads_the_labels_by_their_names(tmp_path: Path, mailbox: FakeMailbox):
    plan = survey.make_plan(tmp_path, mailbox, MODEL, NOW, random.Random(1))
    assert plan.labels == {"L1": Category.newsletter, "L2": Category.receipt}
    assert (tmp_path / LABELS_FILE).exists()


def test_goes_on_without_labels_that_say_something(
    tmp_path: Path, store: SurveyStore, mailbox: FakeMailbox
):
    mailbox.labels = lambda: {"secret-label": "L3"}  # type: ignore[method-assign]
    plan = survey.make_plan(tmp_path, mailbox, MODEL, NOW, random.Random(1))
    go(store, plan, mailbox)
    printed = survey_report.survey_lines(store, plan, MODEL)
    assert "your current service: none of its labels says what it stands for" in printed


def test_stops_reading_when_the_pc_is_busy(store: SurveyStore, plan: Plan, mailbox: FakeMailbox):
    answers = iter([True, True, False])
    assert go(store, plan, mailbox, has_room=lambda: next(answers)) is None
    assert len(mailbox.fetched) == 2


def test_an_empty_mailbox_stops(data: Path):
    with pytest.raises(SetupError, match="no mail"):
        survey.make_plan(data, FakeMailbox(), MODEL, NOW, random.Random(1))


# --- reading -----------------------------------------------------------------


def test_reads_each_message_once_and_goes_on_where_it_stopped(
    store: SurveyStore, plan: Plan, mailbox: FakeMailbox
):
    calls = 0

    def stopped_by_the_user(message: MailMessage) -> Verdict:
        nonlocal calls
        calls += 1
        if calls == 6:
            raise KeyboardInterrupt
        return read(message)

    with pytest.raises(KeyboardInterrupt):
        go(store, plan, mailbox, stopped_by_the_user)
    assert len(store.readings(MODEL)) == 5
    assert go(store, plan, mailbox) is None
    assert store.readings(MODEL).keys() == mailbox.mail.keys()
    # The one it was stopped at is fetched again. The answered one is drawn too, but read once.
    assert len(mailbox.fetched) == 25


def test_deleted_mail_is_left_out_and_one_bad_message_holds_up_nothing(
    store: SurveyStore, plan: Plan, mailbox: FakeMailbox
):
    gone, bad = plan.drawn[0], plan.drawn[1]
    mailbox.broken = {gone: GoneError("gone"), bad: GmailError("unreadable")}
    assert go(store, plan, mailbox) == "unreadable"
    assert store.readings(MODEL).keys() == mailbox.mail.keys() - {gone, bad}
    mailbox.broken = {}
    mailbox.fetched = []
    go(store, plan, mailbox)
    assert mailbox.fetched == [bad]


@pytest.mark.parametrize(
    ("error", "tries"), [(LocalModelError("down"), 3), (NotLocalError("cloud"), 1)]
)
def test_stops_when_the_model_is_down_and_at_once_when_it_is_not_here(
    store: SurveyStore, plan: Plan, mailbox: FakeMailbox, error: LocalModelError, tries: int
):
    def fail(message: MailMessage) -> Verdict:
        raise error

    assert go(store, plan, mailbox, fail) == str(error)
    assert len(mailbox.fetched) == tries


def test_another_model_reads_the_same_mail_and_is_not_asked_for_kinds(
    store: SurveyStore, plan: Plan, mailbox: FakeMailbox
):
    go(store, plan, mailbox)
    go(store, plan, mailbox, lambda message: UNSURE, model="other:1b")
    second = store.readings("other:1b")
    assert second.keys() == store.readings(MODEL).keys()
    assert {r.kind for r in second.values()} == {None}


# --- what is printed ---------------------------------------------------------


def test_prints_rounded_counts_beside_the_test(
    store: SurveyStore, plan: Plan, mailbox: FakeMailbox
):
    go(store, plan, mailbox)
    lines = survey_report.survey_lines(store, plan, MODEL)
    assert lines[1:3] == ["received: about 25 messages", "read: 24 of them, picked at random"]
    assert "  newsletter: 10 (42%) | 3" in lines  # 12
    assert "  receipt: 10 (42%) | 3" in lines
    assert "  personal: under 5 | 5" in lines
    assert "  cold_email: none | 3" in lines
    assert "  delivery: 10 (42%) | 7" in lines
    assert any(line.startswith("  in neither: ") and "bill" in line for line in lines)
    assert "it agrees with this model on 19 of 22" in lines
    assert "  in rarer ways: under 5" in lines  # 3 receipts that the service calls newsletters
    assert not any("here," in line for line in lines)
    assert not any("sorted as calendar" in line for line in lines), "none has a calendar file"
    assert "mail you answered: 1 read, 0 of them said to need a reply, 0 put aside" in lines
    assert lines[-1] == "by your judgment: nothing judged yet"


def test_prints_nothing_that_the_mailbox_alone_holds(
    store: SurveyStore, plan: Plan, mailbox: FakeMailbox
):
    go(store, plan, mailbox)
    for message_id, reading in store.readings(MODEL).items():
        store.add_judgment(
            Judgment(
                message_id=message_id,
                group=reading.verdict.category,
                category=Category.other,
                also=Category.personal,
            )
        )
    printed = "\n".join(survey_report.survey_lines(store, plan, MODEL))
    assert "wrong: 23" in printed
    assert "right over all mail" in printed
    assert not [secret for secret in SECRETS if secret in printed]


def test_frequent_disagreements_and_calendar_files_are_rounded(
    store: SurveyStore, plan: Plan, mailbox: FakeMailbox
):
    go(store, plan, mailbox, lambda message: verdict(Category.calendar))
    for reading in store.readings(MODEL).values():
        shape = reading.shape.model_copy(update={"calendar_file": True})
        store.add_reading(MODEL, reading.model_copy(update={"shape": shape}))
    lines = survey_report.survey_lines(store, plan, MODEL)
    assert "  calendar here, newsletter there: 15" in lines
    assert "  calendar here, receipt there: 5" in lines  # 7
    assert "  of the mail with a calendar file, sorted as calendar: 25" in lines  # 24


def test_nothing_read_yet(store: SurveyStore, plan: Plan):
    assert survey_report.survey_lines(store, plan, MODEL) == ["nothing has been read yet"]


@pytest.mark.parametrize(
    ("count", "text"),
    [(0, "none"), (1, "under 5"), (4, "under 5"), (5, "5"), (7, "5"), (8, "10"), (1238, "1,240")],
)
def test_about(count: int, text: str):
    assert survey_report.about(count) == text


# --- the user's judgment -----------------------------------------------------


def judged(
    store: SurveyStore, message_id: str, group: Category | None, category: Category | None, **more
) -> None:
    store.add_judgment(Judgment(message_id=message_id, group=group, category=category, **more))


def test_a_frequent_category_counts_for_more_than_a_rare_one(
    store: SurveyStore, plan: Plan, mailbox: FakeMailbox
):
    go(store, plan, mailbox)
    by_category: dict[Category | None, list[str]] = {}
    for message_id, reading in store.readings(MODEL).items():
        by_category.setdefault(reading.verdict.category, []).append(message_id)
    # Two judged of each. Newsletters (12) are right, and receipts (10) half right.
    judged(store, by_category[Category.newsletter][0], Category.newsletter, Category.newsletter)
    judged(store, by_category[Category.newsletter][1], Category.newsletter, Category.newsletter)
    judged(
        store,
        by_category[Category.receipt][0],
        Category.receipt,
        Category.notification,
        also=Category.receipt,
    )
    judged(
        store,
        by_category[Category.receipt][1],
        Category.receipt,
        Category.personal,
        needs_reply=True,
        needs_action=True,
    )
    judged(store, by_category[Category.calendar][0], Category.calendar, None)

    lines = survey_report.survey_lines(store, plan, MODEL)
    assert "by your judgment: 4 judged, 1 passed" in lines
    # (12 * 2/2 + 10 * 1/2) / 22, and not 3 of 4
    so_far = "  right over the categories judged so far: about"
    assert any(line.startswith(f"{so_far} 77%, likely") for line in lines)
    assert any(line.startswith("  sorted as receipt: 1 of 2 right, likely") for line in lines)
    assert "  not judged yet: calendar, personal" in lines
    assert "  wrong: 1, of which sure: 1" in lines
    assert "    receipt instead of personal: 1" in lines
    assert "  kinds it got wrong: delivery 1" in lines
    assert "  both fit: notification and receipt: 1" in lines
    assert "  needs a reply: 1, of which missed: 1; said so needlessly: 0" in lines
    assert "  needs something done: 1" in lines
    assert "  mail that matters, put aside: 1" in lines

    # Another model is graded on the same answers, with no new ones.
    go(store, plan, mailbox, lambda message: verdict(Category.personal), model="other:1b")
    other = survey_report.survey_lines(store, plan, "other:1b")
    assert any(line.startswith(f"{so_far} 23%") for line in other)
    assert not any("sorted as" in line or line.startswith("kind") for line in other)


def test_likely_range_is_wide_on_few():
    low, high = survey_report.likely_range(15, 15)
    assert (round(low, 2), high) == (0.80, 1.0)
    assert survey_report.likely_range(0, 15)[0] == 0.0


# --- the command -------------------------------------------------------------


def test_the_command_prints_again_without_gmail_or_the_model(
    data: Path,
    store: SurveyStore,
    plan: Plan,
    mailbox: FakeMailbox,
    capsys: pytest.CaptureFixture[str],
):
    go(store, plan, mailbox)
    # There is no sign-in in the folder and no model, so using either would fail.
    assert survey.main(["--data", str(data), "--model", MODEL]) == 0
    printed = capsys.readouterr()
    assert printed.out.startswith(f"model: {MODEL}\n")
    assert "not read yet" not in printed.out


def test_the_command_stops_on_a_missing_folder(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    assert survey.main(["--data", str(tmp_path / "none"), "--model", MODEL]) == 1
    assert "stopped: the data folder doesn't exist" in capsys.readouterr().err


def test_the_command_refuses_a_cloud_model_before_it_looks_at_mail(
    data: Path, capsys: pytest.CaptureFixture[str]
):
    assert survey.main(["--data", str(data), "--model", "big:cloud"]) == 1
    assert "cloud model" in capsys.readouterr().err
