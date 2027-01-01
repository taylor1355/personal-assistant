"""One unattended run: what it leaves in the results, also when things go wrong."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from personal_assistant_agent.mail import scheduled
from personal_assistant_agent.mail.gmail import READONLY_SCOPE, Gmail, SignInError
from personal_assistant_agent.mail.local_model import LocalModel
from personal_assistant_agent.mail.message import MailMessage
from personal_assistant_agent.mail.room import GIB, Room
from personal_assistant_agent.mail.rules import UNSURE, Verdict

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)


class FakeGmail(Gmail):
    def __init__(self) -> None:
        pass

    def new_ids(self, after: datetime, limit: int) -> list[str]:
        return ["a1", "a2"]

    def raw(self, message_id: str) -> bytes:
        return b"From: secret-pal@x.example\r\nSubject: secret-subject\r\n\r\nsecret-text"

    def labels(self) -> dict[str, str]:
        return {"Newsletter": "L1", "secret-club": "L2"}

    def labelled_ids(self, label_id: str, after: datetime, limit: int) -> list[str]:
        return ["a1"]


class FakeModel(LocalModel):
    def __init__(self) -> None:
        self.model = "made-up"
        self.unloaded = 0

    def check_local(self) -> int:
        return 17 * GIB

    def loaded(self) -> dict[str, Any] | None:
        return {} if not self.unloaded else None

    def unload(self) -> None:
        self.unloaded += 1

    def read(self, message: MailMessage) -> Verdict:
        return UNSURE


def go(data: Path, monkeypatch: pytest.MonkeyPatch, free: int = 99) -> FakeModel:
    def broken_survey(*args: object, **kwargs: object) -> list[str]:
        raise KeyError("secret-pal@x.example")

    monkeypatch.setattr(scheduled, "survey_once", broken_survey)
    model = FakeModel()
    room = Room(model, lambda: free * GIB, lambda: free * GIB)
    scheduled.run_all(data, "made-up", FakeGmail(), model, room)
    return model


def results(data: Path) -> dict[str, str]:
    return {p.name: p.read_text("utf-8") for p in (data / scheduled.RESULTS).iterdir()}


def test_leaves_counts_only_and_frees_the_graphics_card(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model = go(tmp_path, monkeypatch)
    left = results(tmp_path)
    assert left.keys() == {"sorter.txt", "comparison.txt", "survey.txt"}
    assert "sorted: 2 (0 by rules, 2 by the model)" in left["sorter.txt"]
    # The labels were read by their names, with nothing filled in by hand.
    assert "labels stand for: newsletter" in left["comparison.txt"]
    assert "secret" not in "".join(left.values())
    assert model.unloaded == 1


def test_a_fault_names_the_place_but_not_what_it_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    go(tmp_path, monkeypatch)
    line = results(tmp_path)["survey.txt"].splitlines()[1]
    assert line.startswith("stopped by a fault in the program: KeyError at test_mail_scheduled.py:")


def test_a_busy_pc_leaves_the_mail_and_says_why(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    go(tmp_path, monkeypatch, free=0)
    text = results(tmp_path)["sorter.txt"]
    assert "left for the next run: 2" in text
    assert "stopped early: 0 GB of graphics memory free" in text


def test_check_says_what_is_wrong_with_the_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    args = ["--data", str(tmp_path), "--model", "made-up", "--check"]
    assert scheduled.main(args) == 1
    assert capsys.readouterr().out == "stopped: no Gmail sign-in is saved on this PC\n"
    monkeypatch.setattr(scheduled, "Gmail", lambda path: FakeGmail())
    assert scheduled.main(args) == 0
    # The setup script looks for these words.
    assert capsys.readouterr().out == "the Gmail sign-in works\n"


def test_check_passes_on_that_the_api_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    sign_in = {"client_id": "a", "client_secret": "b", "refresh_token": "c"}
    (tmp_path / "gmail_sign_in.json").write_text(json.dumps(sign_in), encoding="utf-8")

    def google(host: str, method: str, *rest: object) -> tuple[int, bytes]:
        key = {"access_token": "k", "scope": READONLY_SCOPE}
        return (200, json.dumps(key).encode()) if method == "POST" else (403, b"{}")

    monkeypatch.setattr(scheduled, "Gmail", lambda path: Gmail(path, google))
    assert scheduled.main(["--data", str(tmp_path), "--model", "made-up", "--check"]) == 1
    # The setup script looks for these words, and then opens the page to turn it on.
    assert "status 403" in capsys.readouterr().out


def test_a_data_folder_in_a_repo_is_refused_in_the_results(tmp_path: Path):
    (tmp_path / ".git").mkdir()
    assert scheduled.main(["--data", str(tmp_path), "--model", "made-up"]) == 1
    assert "must be outside any git repo" in results(tmp_path)["sorter.txt"]


def test_a_missing_sign_in_reaches_the_results(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def refuse(*args: object, **kwargs: object) -> list[str]:
        raise SignInError("the Gmail sign-in has expired or was withdrawn")

    monkeypatch.setattr(FakeGmail, "new_ids", refuse)
    go(tmp_path, monkeypatch)
    assert results(tmp_path)["sorter.txt"].endswith(
        "stopped: the Gmail sign-in has expired or was withdrawn\n"
    )
