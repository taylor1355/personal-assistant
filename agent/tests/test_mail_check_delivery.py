"""The check that finds out why delivery mail is sorted wrong."""
from __future__ import annotations

import pytest

from personal_assistant_agent.mail import check_delivery
from personal_assistant_agent.mail.check_model import load_samples
from personal_assistant_agent.mail.local_model import CATEGORY_MEANINGS, LocalModel
from personal_assistant_agent.mail.message import MailMessage
from personal_assistant_agent.mail.rules import UNSURE, Category, Confidence, Source, Verdict

NOTICE = Verdict(
    category=Category.notification,
    needs_reply=False,
    confidence=Confidence.high,
    source=Source.model,
)


def test_delivery_samples_are_invented_and_hold_look_alikes():
    samples = load_samples(check_delivery.DELIVERY_PATH)
    assert all(sample.sender.endswith(".example") for sample in samples)
    assert {s.category for s in samples} == {
        Category.receipt, Category.notification, Category.marketing
    }
    assert not {s.name for s in samples} & {s.name for s in load_samples()}


def test_only_the_two_categories_in_question_are_reworded():
    changed = {
        c for c in Category
        if check_delivery.EXPLICIT_MEANINGS[c] != CATEGORY_MEANINGS[c]
    }
    assert changed == {Category.receipt, Category.notification}


def test_answers_name_what_went_wrong():
    samples = load_samples(check_delivery.DELIVERY_PATH)[5:7]
    assert check_delivery.answers(samples, lambda _: NOTICE) == [
        "1 of 2",
        "    missed-delivery: notification instead of receipt (high confidence)",
    ]
    assert check_delivery.answers(samples[:1], lambda _: UNSURE)[1].startswith(
        "    missed-delivery: unsure"
    )


def test_main_tries_both_wordings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    prompts: set[str] = set()

    def read(self: LocalModel, message: MailMessage) -> Verdict:
        prompts.add(self._system)
        return NOTICE

    monkeypatch.setattr(LocalModel, "read", read)
    assert check_delivery.main(["--model", "m"]) == 0
    out = capsys.readouterr().out
    assert out.count("delivery mail: 2 of 9") == 2
    assert out.count("the usual samples: 3 of 24") == 2
    assert len(prompts) == 2


def test_main_stops_for_a_cloud_model(capsys: pytest.CaptureFixture[str]):
    assert check_delivery.main(["--model", "m:cloud"]) == 1
    assert "cloud model" in capsys.readouterr().err
