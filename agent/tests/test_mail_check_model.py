"""The check that tries a model on made-up mail."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

from personal_assistant_agent.mail import check_model
from personal_assistant_agent.mail.kinds import Kind
from personal_assistant_agent.mail.local_model import LocalModel
from personal_assistant_agent.mail.rules import UNSURE, Category, Confidence, Source, Verdict


def test_samples_cover_every_category_but_other_with_reserved_addresses_only():
    samples = check_model.load_samples()
    counts = Counter(sample.category for sample in samples)
    assert set(counts) == set(Category) - {Category.other}
    assert min(counts.values()) >= 2
    assert all(sample.sender.endswith(".example") for sample in samples)
    assert len({sample.name for sample in samples}) == len(samples)
    assert {sample.kind for sample in samples} == set(Kind) - {Kind.other}


def test_samples_hold_the_forms_that_real_mail_takes():
    samples = check_model.load_samples()
    assert max(len(sample.text) for sample in samples) > 2000
    # One address that sends both promotions and something that matters.
    by_sender: dict[str, set[Category]] = {}
    for sample in samples:
        by_sender.setdefault(sample.sender, set()).add(sample.category)
    assert {Category.marketing, Category.notification} in by_sender.values()


def test_report_counts_right_wrong_and_unsure():
    samples = check_model.load_samples()[:3]
    receipt = Verdict(
        category=Category.receipt,
        needs_reply=True,
        confidence=Confidence.high,
        source=Source.model,
    )
    personal = receipt.model_copy(update={"category": Category.personal})
    answers = iter([personal, receipt, UNSURE])
    ticks = iter([0.0, 9.0, 10.0, 11.0, 20.0, 22.0])
    lines = check_model.report(samples, lambda _: next(answers), lambda: next(ticks))
    assert lines == [
        "category right: 1 of 3",
        "needs a reply right: 1 of 2 answers",
        "sure and wrong: 1",
        "not in the format: 1",
        "seconds per email: first 9.0, slowest after that 2.0",
        "wrong category:",
        "  aunt-says-thanks: receipt instead of personal (high confidence)",
        "wrong about a reply:",
        "  aunt-says-thanks: not needed",
    ]


def test_empty_sample_file_is_refused(tmp_path: Path):
    path = tmp_path / "samples.yaml"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValidationError):
        check_model.load_samples(path)


def test_main_reports_on_a_local_model(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.setattr(LocalModel, "check_local", lambda self: None)
    monkeypatch.setattr(LocalModel, "read", lambda self, message: UNSURE)
    assert check_model.main(["--model", "m"]) == 0
    out = capsys.readouterr().out
    assert "m runs on this PC" in out
    assert f"not in the format: {len(check_model.load_samples())}" in out


def test_main_stops_for_a_cloud_model(capsys: pytest.CaptureFixture[str]):
    assert check_model.main(["--model", "m:cloud"]) == 1
    assert "cloud model" in capsys.readouterr().err


def test_report_names_a_reply_that_would_be_missed():
    sample = next(s for s in check_model.load_samples() if s.needs_reply)
    silent = Verdict(
        category=sample.category,
        needs_reply=False,
        confidence=Confidence.high,
        source=Source.model,
    )
    assert check_model.report([sample], lambda _: silent)[-2:] == [
        "wrong about a reply:",
        f"  {sample.name}: missed",
    ]
