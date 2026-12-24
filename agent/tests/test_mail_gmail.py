"""The read-only Gmail client, against a stand-in for Google."""
from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from personal_assistant_agent.mail import gmail as gmail_module
from personal_assistant_agent.mail.gmail import (
    READONLY_SCOPE,
    Gmail,
    GmailError,
    GoneError,
    SignInError,
)

SIGN_IN = {
    "client_id": "made-up-id",
    "client_secret": "made-up-secret",
    "refresh_token": "made-up-refresh",
    "scopes": [READONLY_SCOPE],
}
AFTER = datetime(2026, 12, 21, tzinfo=UTC)


class FakeGoogle:
    """Answers each request and keeps it. ``answers`` maps a path to (status, body)."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, str]] = []
        self.keys = 0
        self.token: tuple[int, Any] = (200, {"access_token": "key", "scope": READONLY_SCOPE})
        self.answers: dict[str, list[tuple[int, Any]]] = {}

    def __call__(
        self, host: str, method: str, path: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        self.requests.append((host, method, path))
        if host == "oauth2.googleapis.com":
            self.keys += 1
            assert body is not None
            assert parse_qs(body.decode())["refresh_token"] == ["made-up-refresh"]
            status, answer = self.token
        else:
            assert headers["Authorization"] == "Bearer key"
            queue = self.answers[urlsplit(path).path.removeprefix("/gmail/v1/users/me")]
            status, answer = queue.pop(0) if len(queue) > 1 else queue[0]
        return status, answer if isinstance(answer, bytes) else json.dumps(answer).encode()


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle()


@pytest.fixture
def gmail(tmp_path: Path, google: FakeGoogle) -> Gmail:
    path = tmp_path / "sign_in.json"
    path.write_text(json.dumps(SIGN_IN), encoding="utf-8")
    return Gmail(path, google)


def test_new_ids_follows_pages_up_to_the_limit(gmail: Gmail, google: FakeGoogle):
    google.answers["/messages"] = [
        (200, {"messages": [{"id": "a1"}, {"id": "a2"}], "nextPageToken": "p2"}),
        (200, {"messages": [{"id": "a3"}, {"id": "a4"}], "nextPageToken": "p3"}),
    ]
    assert gmail.new_ids(AFTER, limit=3) == ["a1", "a2", "a3"]
    first, second = (parse_qs(urlsplit(path).query) for _, _, path in google.requests[1:])
    assert first["q"] == [f"-in:sent -in:drafts -in:chats after:{int(AFTER.timestamp())}"]
    assert first["maxResults"] == ["3"]
    assert (second["pageToken"], second["maxResults"]) == (["p2"], ["1"])


def test_no_new_mail_is_an_empty_list(gmail: Gmail, google: FakeGoogle):
    google.answers["/messages"] = [(200, {"resultSizeEstimate": 0})]
    assert gmail.new_ids(AFTER, limit=10) == []


def test_labels_are_the_users_own(gmail: Gmail, google: FakeGoogle):
    google.answers["/labels"] = [
        (
            200,
            {
                "labels": [
                    {"id": "INBOX", "name": "INBOX", "type": "system"},
                    {"id": "Label_1", "name": "Newsletter", "type": "user"},
                ]
            },
        )
    ]
    assert gmail.labels() == {"Newsletter": "Label_1"}
    google.answers["/labels"] = [(200, {"labels": [{"name": "secret", "type": "user"}]})]
    with pytest.raises(GmailError) as caught:
        gmail.labels()
    assert "secret" not in str(caught.value)


def test_labelled_ids_asks_for_one_label(gmail: Gmail, google: FakeGoogle):
    google.answers["/messages"] = [(200, {"messages": [{"id": "a1"}]})]
    assert gmail.labelled_ids("Label_1", AFTER, limit=5) == ["a1"]
    asked = parse_qs(urlsplit(google.requests[-1][2]).query)
    assert asked["labelIds"] == ["Label_1"]
    assert asked["q"] == [f"-in:sent -in:drafts -in:chats after:{int(AFTER.timestamp())}"]


def test_raw_decodes_gmails_unpadded_base64(gmail: Gmail, google: FakeGoogle):
    raw = b"Subject: \xff\xfe?>\r\n\r\nx"
    encoded = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    google.answers["/messages/a1"] = [(200, {"raw": encoded})]
    assert gmail.raw("a1") == raw
    assert google.requests[-1] == (
        "gmail.googleapis.com",
        "GET",
        "/gmail/v1/users/me/messages/a1?format=raw",
    )


def test_mailbox_only_ever_gets_get_requests(gmail: Gmail, google: FakeGoogle):
    google.answers = {"/messages": [(200, {})], "/messages/a1": [(200, {"raw": ""})]}
    gmail.new_ids(AFTER, 1)
    gmail.raw("a1")
    assert {method for host, method, _ in google.requests if host.startswith("gmail")} == {"GET"}
    assert google.keys == 1


@pytest.mark.parametrize(
    "scope",
    [
        "https://www.googleapis.com/auth/gmail.modify",
        f"{READONLY_SCOPE} https://www.googleapis.com/auth/gmail.send",
        "https://mail.google.com/",
        None,
    ],
)
def test_key_that_can_do_more_than_read_is_refused(
    gmail: Gmail, google: FakeGoogle, scope: str | None
):
    google.token = (200, {"access_token": "key", "scope": scope})
    with pytest.raises(SignInError, match="limited to reading"):
        gmail.new_ids(AFTER, 1)
    assert [host for host, _, _ in google.requests] == ["oauth2.googleapis.com"]


def test_expired_key_is_renewed_once(gmail: Gmail, google: FakeGoogle):
    google.answers["/messages"] = [(401, {}), (200, {"messages": [{"id": "a1"}]})]
    assert gmail.new_ids(AFTER, 1) == ["a1"]
    assert google.keys == 2
    google.answers["/messages"] = [(401, {})]
    with pytest.raises(GmailError, match="401"):
        gmail.new_ids(AFTER, 1)
    assert google.keys == 3


@pytest.mark.parametrize(
    ("status", "error", "text"),
    [(400, SignInError, "expired"), (401, SignInError, "expired"), (503, GmailError, "503")],
)
def test_failed_sign_in_says_whether_to_sign_in_again(
    gmail: Gmail, google: FakeGoogle, status: int, error: type[GmailError], text: str
):
    google.token = (status, {"error": "invalid_grant", "note": "secret"})
    with pytest.raises(GmailError, match=text) as caught:
        gmail.new_ids(AFTER, 1)
    assert type(caught.value) is error
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize("content", [None, "made-up-secret", '{"client_secret": "made-up-secret"}'])
def test_missing_or_broken_sign_in_file_is_never_quoted(
    tmp_path: Path, google: FakeGoogle, content: str | None
):
    path = tmp_path / "sign_in.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(SignInError) as caught:
        Gmail(path, google).new_ids(AFTER, 1)
    assert "made-up" not in str(caught.value)
    assert google.requests == []


@pytest.mark.parametrize(
    "answer",
    [
        (500, {"error": "secret"}),
        (200, b"secret"),
        (200, []),
        (200, {"messages": [{"id": "../../secret"}]}),
        (200, {"messages": ["secret"]}),
    ],
    ids=["error", "not-json", "not-an-object", "odd-id", "odd-entry"],
)
def test_odd_answers_are_errors_that_quote_nothing(
    gmail: Gmail, google: FakeGoogle, answer: tuple[int, Any]
):
    google.answers["/messages"] = [answer]
    with pytest.raises(GmailError) as caught:
        gmail.new_ids(AFTER, 1)
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize("answer", [{}, {"raw": 5}, {"raw": "a"}])
def test_unreadable_message_is_an_error(gmail: Gmail, google: FakeGoogle, answer: dict[str, Any]):
    google.answers["/messages/a1"] = [(200, answer)]
    with pytest.raises(GmailError, match="can't read"):
        gmail.raw("a1")


def test_deleted_message_is_told_apart(gmail: Gmail, google: FakeGoogle):
    google.answers["/messages/a1"] = [(404, {})]
    google.answers["/messages"] = [(404, {})]
    with pytest.raises(GoneError):
        gmail.raw("a1")
    with pytest.raises(GmailError, match="404"):
        gmail.new_ids(AFTER, 1)


def test_answer_without_a_key_or_too_long_is_an_error(
    gmail: Gmail, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
):
    google.token = (200, {"scope": READONLY_SCOPE})
    with pytest.raises(GmailError, match="no key"):
        gmail.raw("a1")
    monkeypatch.setattr(gmail_module, "_MAX_RESPONSE_BYTES", 5)
    with pytest.raises(GmailError, match="too long"):
        gmail.raw("a1")


def test_no_connection_is_a_clear_error():
    with pytest.raises(GmailError, match=r"no answer from nowhere\.invalid"):
        gmail_module.https("nowhere.invalid", "GET", "/", {}, None)


def _thread(*messages: tuple[str, int, list[str]]) -> tuple[int, Any]:
    start = int(AFTER.timestamp())
    entries = [
        {"id": m, "internalDate": str((start + hours * 3600) * 1000), "labelIds": labels}
        for m, hours, labels in messages
    ]
    return 200, {"messages": entries}


def test_answered_is_the_last_mail_before_each_reply(gmail: Gmail, google: FakeGoogle):
    google.answers["/messages"] = [
        (200, {"messages": [{"id": "5", "threadId": "a"}, {"id": "6", "threadId": "a"}]})
    ]
    google.answers["/threads/a"] = [
        _thread(  # out of order on purpose
            ("5", 3, ["SENT"]),
            ("1", 1, ["INBOX"]),
            ("2", 2, []),
            ("6", 5, ["SENT", "INBOX"]),  # a second one in a row answers nothing more
            ("7", 6, ["INBOX"]),  # not answered yet
        )
    ]
    assert gmail.answered_ids(AFTER, limit=10) == ["2"]
    paths = [path for _, _, path in google.requests[1:]]
    assert len(paths) == 2, "each conversation is asked for once"
    # Without this, Google would send the start of each message's text along.
    assert parse_qs(urlsplit(paths[1]).query)["fields"] == [
        "messages(id,internalDate,labelIds)"
    ]


def test_mail_the_user_started_or_answered_long_ago_does_not_count(
    gmail: Gmail, google: FakeGoogle
):
    google.answers["/messages"] = [
        (200, {"messages": [{"id": "1", "threadId": t} for t in ("a", "b", "c", "d")]})
    ]
    google.answers["/threads/a"] = [_thread(("1", 1, ["SENT"]), ("2", 2, ["INBOX"]))]
    google.answers["/threads/b"] = [_thread(("3", -1, ["INBOX"]), ("4", 2, ["SENT"]))]
    google.answers["/threads/c"] = [_thread(("5", 1, ["TRASH"]), ("6", 2, ["SENT"]))]
    google.answers["/threads/d"] = [(404, {})]
    assert gmail.answered_ids(AFTER, limit=10) == []


def test_answered_stops_at_the_limit(gmail: Gmail, google: FakeGoogle):
    google.answers["/messages"] = [
        (200, {"messages": [{"id": "1", "threadId": "a"}, {"id": "2", "threadId": "b"}]})
    ]
    google.answers["/threads/a"] = [_thread(("3", 1, []), ("1", 2, ["SENT"]))]
    assert gmail.answered_ids(AFTER, limit=1) == ["3"]


@pytest.mark.parametrize(
    "entry",
    [
        "secret",
        {"id": "1", "internalDate": "1", "labelIds": "secret"},
        {"id": "1", "internalDate": "secret"},
        {"id": "1"},
    ],
)
def test_a_strange_conversation_stops_without_quoting_it(
    gmail: Gmail, google: FakeGoogle, entry: object
):
    google.answers["/messages"] = [(200, {"messages": [{"id": "1", "threadId": "a"}]})]
    google.answers["/threads/a"] = [(200, {"messages": [entry]})]
    with pytest.raises(GmailError) as caught:
        gmail.answered_ids(AFTER, limit=1)
    assert "secret" not in str(caught.value)


def test_raw_comes_with_its_labels(gmail: Gmail, google: FakeGoogle):
    google.answers["/messages/a1"] = [(200, {"raw": "SGk", "labelIds": ["INBOX", "Label_1"]})]
    google.answers["/messages/a2"] = [(200, {"raw": "SGk"})]
    assert gmail.raw_and_labels("a1") == (b"Hi", frozenset({"INBOX", "Label_1"}))
    assert gmail.raw_and_labels("a2") == (b"Hi", frozenset())
