"""One run of the sorter from mailbox to record, with made-up mail."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from personal_assistant_agent.mail import run
from personal_assistant_agent.mail.gmail import Gmail, GmailError, SignInError
from personal_assistant_agent.mail.local_model import LocalModel
from personal_assistant_agent.mail.message import MailMessage
from personal_assistant_agent.mail.rules import UNSURE, Verdict
from personal_assistant_agent.mail.store import DecisionStore

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
RULES = "- {sender: secret-shop@shop.example, category: marketing}\n"


def raw(sender: str) -> bytes:
    domain = sender.rpartition("@")[2]
    return (
        f"Authentication-Results: mx.google.com; dmarc=pass header.from={domain}\r\n"
        f"From: {sender}\r\nSubject: secret-subject\r\n\r\nsecret-text"
    ).encode()


class FakeGmail(Gmail):
    def __init__(self, mail: dict[str, bytes | GmailError]) -> None:
        self.mail = mail  # oldest first
        self.fetched: list[str] = []

    def new_ids(self, after: datetime, limit: int) -> list[str]:
        assert after == NOW - run.LOOK_BACK
        return list(reversed(self.mail))

    def raw(self, message_id: str) -> bytes:
        self.fetched.append(message_id)
        content = self.mail[message_id]
        if isinstance(content, GmailError):
            raise content
        return content


class FakeReader:
    def read(self, message: MailMessage) -> Verdict:
        return UNSURE

    def unload(self) -> None:
        pass


def recorded(data: Path) -> list[str]:
    with DecisionStore(data / run.DECISIONS_FILE) as store:
        return [d.message_id for d in store.decisions()]


def test_run_sorts_new_mail_and_prints_counts_only(tmp_path: Path):
    (tmp_path / run.RULES_FILE).write_text(RULES, encoding="utf-8")
    gmail = FakeGmail({"a1": raw("secret-shop@shop.example"), "a2": raw("secret-pal@x.example")})
    lines = run.run_once(tmp_path, gmail, FakeReader(), NOW)
    assert lines == [
        "sorted: 2 (1 by rules, 1 by the model)",
        "  marketing: 1",
        "  unsure: 1",
        "from a sender Gmail confirmed: 2",
        "left for the next run: 0",
    ]
    assert recorded(tmp_path) == ["a1", "a2"]


def test_second_run_fetches_only_what_is_new(tmp_path: Path):
    gmail = FakeGmail({"a1": raw("a@x.example")})
    run.run_once(tmp_path, gmail, FakeReader(), NOW)
    gmail.mail["a2"] = raw("a@x.example")
    run.run_once(tmp_path, gmail, FakeReader(), NOW)
    assert gmail.fetched == ["a1", "a2"]


def test_long_backlog_is_split_oldest_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(run, "MAX_PER_RUN", 2)
    gmail = FakeGmail({f"a{i}": raw("a@x.example") for i in range(3)})
    assert "left for the next run: 1" in run.run_once(tmp_path, gmail, FakeReader(), NOW)
    assert recorded(tmp_path) == ["a0", "a1"]


@pytest.mark.parametrize(
    ("errors", "fetched", "kept"),
    [
        ([GmailError("status 500")], ["a0", "b0", "a1"], ["a0", "a1"]),
        ([GmailError("status 500")] * 2, ["a0", "b0", "b1"], ["a0"]),
        ([SignInError("expired")], ["a0", "b0"], ["a0"]),
    ],
    ids=["one-bad-message", "gmail-down", "sign-in-expired"],
)
def test_failed_fetch_keeps_what_was_sorted(
    tmp_path: Path, errors: Sequence[GmailError], fetched: list[str], kept: list[str]
):
    mail: dict[str, bytes | GmailError] = {"a0": raw("a@x.example")}
    mail |= {f"b{i}": error for i, error in enumerate(errors)}
    mail["a1"] = raw("a@x.example")
    gmail = FakeGmail(mail)
    lines = run.run_once(tmp_path, gmail, FakeReader(), NOW)
    assert gmail.fetched == fetched
    assert recorded(tmp_path) == kept
    assert lines[-2:] == [
        f"left for the next run: {len(mail) - len(kept)}",
        f"problem: {errors[0]}",
    ]


def test_full_pc_leaves_mail_for_the_next_run(tmp_path: Path):
    gmail = FakeGmail({"a1": raw("a@x.example")})
    lines = run.run_once(tmp_path, gmail, FakeReader(), NOW, has_room=lambda: False)
    assert "left for the next run: 1" in lines
    assert recorded(tmp_path) == []


@pytest.mark.parametrize(
    "content",
    [
        "{secret",
        "secret",
        "- {sender: secret@x.example}",
        RULES + RULES.replace("marketing", "receipt"),
    ],
    ids=["not-yaml", "not-a-list", "no-category", "conflict"],
)
def test_broken_rules_file_is_never_quoted(tmp_path: Path, content: str):
    path = tmp_path / run.RULES_FILE
    path.write_text(content, encoding="utf-8")
    with pytest.raises(run.SetupError) as caught:
        run.load_rules(path)
    assert "secret" not in str(caught.value)
    assert run.load_rules(tmp_path / "missing.yaml").category_for("a@x.example") is None


def test_main_refuses_a_folder_that_is_missing_or_in_a_repo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    assert run.main(["--data", str(tmp_path / "none"), "--model", "m"]) == 1
    (tmp_path / ".git").mkdir()
    (tmp_path / "data").mkdir()
    assert run.main(["--data", str(tmp_path / "data"), "--model", "m"]) == 1
    err = capsys.readouterr().err
    assert "doesn't exist" in err
    assert "outside any git repo" in err


def test_main_checks_the_model_before_it_touches_gmail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    assert run.main(["--data", str(tmp_path), "--model", "m:cloud"]) == 1
    assert "cloud model" in capsys.readouterr().err
    monkeypatch.setattr(LocalModel, "check_local", lambda self: None)
    assert run.main(["--data", str(tmp_path), "--model", "m"]) == 1
    assert "no Gmail sign-in" in capsys.readouterr().err
