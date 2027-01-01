"""Comparing with the labels in Gmail, with made-up mail."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from personal_assistant_agent.mail import side_by_side
from personal_assistant_agent.mail.gmail import Gmail
from personal_assistant_agent.mail.proposals import Decision
from personal_assistant_agent.mail.rules import (
    UNSURE,
    Category,
    Confidence,
    Source,
    Verdict,
)
from personal_assistant_agent.mail.run import DECISIONS_FILE, SetupError
from personal_assistant_agent.mail.store import DecisionStore

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


class FakeGmail(Gmail):
    def __init__(self, labelled: dict[str, list[str]]) -> None:
        self.labelled = labelled
        self.looked_after: set[datetime] = set()

    def labels(self) -> dict[str, str]:
        return {name: f"id of {name}" for name in self.labelled}

    def labelled_ids(self, label_id: str, after: datetime, limit: int) -> list[str]:
        self.looked_after.add(after)
        return self.labelled[label_id.removeprefix("id of ")][:limit]


def verdict(category: Category, needs_reply: bool = False) -> Verdict:
    return Verdict(
        category=category,
        needs_reply=needs_reply,
        confidence=Confidence.high,
        source=Source.model,
    )


@pytest.fixture
def data(tmp_path: Path) -> Path:
    ours = {
        "same": verdict(Category.newsletter),
        "differs": verdict(Category.marketing),
        "unsure": UNSURE,
        "two-labels": verdict(Category.receipt),
        "no-label": verdict(Category.receipt),
        "reply-seen": verdict(Category.personal, needs_reply=True),
        "reply-missed": verdict(Category.personal),
    }
    with DecisionStore(tmp_path / DECISIONS_FILE) as store:
        store.add(
            [
                Decision(message_id=m, sender=f"{m}@x.example", authenticated=True, verdict=v)
                for m, v in ours.items()
            ],
            NOW,
        )
    return tmp_path


@pytest.fixture
def gmail() -> FakeGmail:
    return FakeGmail(
        {
            "Newsletter": ["same", "differs", "unsure", "two-labels", "not-ours"],
            "Receipts": ["two-labels"],
            "To Reply": ["reply-seen", "reply-missed", "unsure", "not-ours"],
            "secret-club": ["same"],
        }
    )


def test_first_run_reads_the_labels_by_their_names(data: Path, gmail: FakeGmail):
    lines = side_by_side.compare_once(data, gmail)
    assert lines[:2] == [
        "labels stand for: needs_reply, newsletter, receipt",
        "given a category by both: 2",
    ]
    assert "secret" not in "".join(lines)
    assert yaml.safe_load((data / side_by_side.LABELS_FILE).read_text(encoding="utf-8")) == {
        "Newsletter": "newsletter",
        "Receipts": "receipt",
        "To Reply": "needs_reply",
        "secret-club": None,
    }


def test_compares_as_counts_and_keeps_the_senders_in_the_folder(data: Path, gmail: FakeGmail):
    assert side_by_side.compare_once(data, gmail) == [
        "labels stand for: needs_reply, newsletter, receipt",
        "given a category by both: 2",
        "agreed: 1 (50%)",
        "  marketing here, newsletter there: 1",
        "unsure here: 1",
        "no category there: 3",
        "more than one category there: 1",
        "needs a reply there: 3, of which not here: 1, unsure: 1",
    ]
    listed = (data / side_by_side.DISAGREEMENTS_FILE).read_text(encoding="utf-8").splitlines()
    link = "https://mail.google.com/mail/u/0/#all/"
    assert listed[1:] == [
        f"marketing here, newsletter there\tdiffers@x.example\t{link}differs",
        f"needs a reply there, not here\treply-missed@x.example\t{link}reply-missed",
    ]
    # Mail in the first run can be older than the run.
    assert gmail.looked_after == {NOW - timedelta(days=3)}


def test_missing_and_overfull_labels_are_reported(
    data: Path, gmail: FakeGmail, monkeypatch: pytest.MonkeyPatch
):
    side_by_side.write_labels(data / side_by_side.LABELS_FILE, gmail.labels())
    monkeypatch.setattr(side_by_side, "MAX_FOUND", 4)
    del gmail.labelled["Receipts"]
    lines = side_by_side.compare_once(data, gmail)
    assert lines[-2:] == [
        "problem: 1 labels in labels.yaml aren't in Gmail",
        "problem: 2 labels have too much mail to read it all, so counts are off",
    ]


@pytest.mark.parametrize(
    ("label", "meaning"),
    [
        ("Inbox Zero/Cold Email", Category.cold_email),
        ("notifications", Category.notification),
        ("to-reply", "needs_reply"),
        ("Awaiting Reply", None),
        ("Personal", None),
        ("s", None),
    ],
)
def test_guess_only_takes_names_that_say_it(label: str, meaning: side_by_side.Meaning):
    assert side_by_side.guess(label) == meaning


@pytest.mark.parametrize(
    "content",
    ["{secret", "secret", "secret: nonsense", ""],
    ids=["not-yaml", "not-a-map", "bad-value", "empty"],
)
def test_unusable_labels_file_is_never_quoted(tmp_path: Path, content: str):
    path = tmp_path / side_by_side.LABELS_FILE
    path.write_text(content, encoding="utf-8")
    with pytest.raises(SetupError) as caught:
        side_by_side.load_labels(path)
    assert "secret" not in str(caught.value)


def test_labels_that_say_nothing_leave_nothing_to_compare(data: Path):
    with pytest.raises(SetupError, match="doesn't say yet"):
        side_by_side.compare_once(data, FakeGmail({"secret-club": ["same"]}))


def test_nothing_sorted_yet(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    assert side_by_side.main(["--data", str(tmp_path)]) == 1
    # Looking must not leave an empty record behind.
    assert not (tmp_path / DECISIONS_FILE).exists()
    DecisionStore(tmp_path / DECISIONS_FILE).__exit__(None, None, None)
    assert side_by_side.main(["--data", str(tmp_path)]) == 1
    assert capsys.readouterr().err.count("hasn't sorted any mail yet") == 2


def test_main_prints_the_counts(
    data: Path,
    gmail: FakeGmail,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    monkeypatch.setattr(side_by_side, "Gmail", lambda path: gmail)
    side_by_side.write_labels(data / side_by_side.LABELS_FILE, gmail.labels())
    assert side_by_side.main(["--data", str(data)]) == 0
    out = capsys.readouterr().out
    assert "given a category by both: 2\n" in out
    assert "@" not in out
