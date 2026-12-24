"""The local model client, against a stand-in Ollama on this machine."""
from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from typing import Any

import pytest

from personal_assistant_agent.mail.local_model import LocalModel, LocalModelError, NotLocalError
from personal_assistant_agent.mail.message import MailMessage, UnsubscribeKind
from personal_assistant_agent.mail.rules import (
    UNSURE,
    Category,
    Confidence,
    Source,
    Verdict,
)

GOOD = {"category": "receipt", "needs_reply": False, "confidence": "high"}


class FakeOllama:
    """Answers from ``replies`` and keeps every request it gets."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.entry: dict[str, Any] = {"name": "m", "size": 17_000_000_000}
        self.status = 200
        self.headers: dict[str, str] = {}
        self.raw: bytes | None = None
        self.chat: dict[str, Any] = {}
        self.answer(json.dumps(GOOD))
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                fake.requests.append((self.path, {}))
                self.reply({"models": [{"name": "other:7b", "size": 5}, fake.entry]})

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append((self.path, body))
                self.reply(fake.chat)

            def reply(self, reply: dict[str, Any]) -> None:
                data = fake.raw if fake.raw is not None else json.dumps(reply).encode()
                self.send_response(fake.status)
                for name, value in fake.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: object) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def answer(self, content: object, done_reason: str = "stop") -> None:
        self.chat = {"message": {"content": content}, "done_reason": done_reason}

    @property
    def paths(self) -> list[str]:
        return [path for path, _ in self.requests]


@pytest.fixture
def ollama() -> Iterator[FakeOllama]:
    fake = FakeOllama()
    thread = Thread(target=fake.server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    yield fake
    fake.server.shutdown()
    thread.join()
    fake.server.server_close()


def mail() -> MailMessage:
    return MailMessage(
        message_id="m1",
        sender="a@shop.example",
        authenticated=True,
        unsubscribe=UnsubscribeKind.none,
        subject="secret-subject",
        text="secret-text",
    )


# --- staying on this PC ---


@pytest.mark.parametrize(
    "url",
    [
        "http://192.168.1.20:11434",
        "http://ollama.com",
        "https://127.0.0.1:11434",
        "http://127.0.0.1.evil.example:11434",
        "http://localhost.evil.example",
        "http://0.0.0.0:11434",
        "http://127.0.0.1@evil.example",
        "http://127.0.0.1:notaport",
        "127.0.0.1:11434",
        "",
    ],
)
def test_address_off_this_pc_is_refused(url: str):
    with pytest.raises(NotLocalError):
        LocalModel("m", url)


def test_localhost_and_ipv6_loopback_are_accepted():
    LocalModel("m", "http://localhost:11434")
    LocalModel("m", "http://[::1]:11434")


@pytest.mark.parametrize(
    "model", ["big:cloud", "big:120b-cloud", "big:Cloud", "big:120b:CLOUD ", "big:cloud:local"]
)
def test_cloud_model_name_is_refused_before_any_request(ollama: FakeOllama, model: str):
    with pytest.raises(NotLocalError):
        LocalModel(model, ollama.url).read(mail())
    assert ollama.requests == []


@pytest.mark.parametrize(
    "entry",
    [
        {"size": 17_000_000_000, "remote_host": "https://ollama.com:443"},
        {"size": 17_000_000_000, "remote_model": "big"},
        # No mention of a remote host, but no weights here either.
        {"size": 384},
        {"size": None},
        {},
    ],
)
def test_model_that_is_not_stored_here_never_gets_mail(ollama: FakeOllama, entry: dict[str, Any]):
    ollama.entry = {"name": "renamed:latest", **entry}
    with pytest.raises(NotLocalError):
        LocalModel("renamed", ollama.url).read(mail())
    assert ollama.paths == ["/api/tags"]


def test_model_that_is_not_installed_is_a_clear_error(ollama: FakeOllama):
    with pytest.raises(LocalModelError, match="no model called missing"):
        LocalModel("missing", ollama.url).read(mail())
    assert ollama.paths == ["/api/tags"]


def test_model_replaced_between_messages_gets_no_more_mail(ollama: FakeOllama):
    model = LocalModel("m", ollama.url)
    model.read(mail())
    ollama.entry["remote_host"] = "https://ollama.com:443"
    with pytest.raises(NotLocalError):
        model.read(mail())
    assert ollama.paths == ["/api/tags", "/api/chat", "/api/tags"]


def test_answer_from_another_machine_is_refused(ollama: FakeOllama):
    ollama.chat["remote_host"] = "https://ollama.com:443"
    with pytest.raises(NotLocalError):
        LocalModel("m", ollama.url).read(mail())


def test_proxy_settings_are_ignored(ollama: FakeOllama, monkeypatch: pytest.MonkeyPatch):
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    assert LocalModel("m", ollama.url).read(mail()).category is Category.receipt


def test_redirect_is_not_followed(ollama: FakeOllama):
    ollama.status = 307
    ollama.headers = {"Location": f"{ollama.url}/elsewhere"}
    with pytest.raises(LocalModelError, match="307"):
        LocalModel("m", ollama.url).check_local()
    assert ollama.paths == ["/api/tags"]


# --- asking and answering ---


def test_read_returns_the_verdict_and_offers_no_tools(ollama: FakeOllama):
    verdict = LocalModel("m", ollama.url).read(mail())
    assert verdict == Verdict(
        category=Category.receipt,
        needs_reply=False,
        confidence=Confidence.high,
        source=Source.model,
    )
    path, body = ollama.requests[-1]
    assert path == "/api/chat"
    assert "tools" not in body
    assert body["format"]["additionalProperties"] is False
    # Mail stays in the user turn, as one JSON value.
    assert "secret" not in body["messages"][0]["content"]
    assert json.loads(body["messages"][1]["content"]) == {
        "from": "a@shop.example",
        "subject": "secret-subject",
        "text": "secret-text",
    }


@pytest.mark.parametrize(
    ("content", "done_reason"),
    [
        ("secret-text is a receipt", "stop"),
        (json.dumps({**GOOD, "category": "secret-text"}), "stop"),
        (json.dumps({**GOOD, "confidence": "total"}), "stop"),
        (json.dumps({**GOOD, "needs_reply": "false"}), "stop"),
        (json.dumps({**GOOD, "note": "secret-text"}), "stop"),
        (json.dumps({"category": "receipt"}), "stop"),
        (json.dumps(GOOD), "length"),
        (None, "stop"),
    ],
)
def test_answer_outside_the_format_is_unsure_and_not_logged(
    ollama: FakeOllama, caplog: pytest.LogCaptureFixture, content: object, done_reason: str
):
    caplog.set_level(logging.DEBUG)
    ollama.answer(content, done_reason)
    assert LocalModel("m", ollama.url).read(mail()) == UNSURE
    assert "unsure" in caplog.text
    assert "secret" not in caplog.text


@pytest.mark.parametrize(
    ("status", "raw"),
    [
        (500, b'{"error": "secret-text"}'),
        (200, b"secret-text"),
        (200, b"[]"),
        (200, b"1" * 1_000_002),
    ],
    # Named, because pytest puts the name in the environment and Windows caps that.
    ids=["error", "not-json", "not-an-object", "too-long"],
)
def test_broken_server_is_an_error_that_quotes_nothing(
    ollama: FakeOllama, status: int, raw: bytes
):
    ollama.status, ollama.raw = status, raw
    with pytest.raises(LocalModelError) as caught:
        LocalModel("m", ollama.url).read(mail())
    assert "secret" not in str(caught.value)
    assert not isinstance(caught.value, NotLocalError)


def test_ollama_not_running_is_a_clear_error(ollama: FakeOllama):
    with pytest.raises(LocalModelError, match="no answer from Ollama"):
        LocalModel("m", "http://127.0.0.1:9", timeout=2).check_local()


def test_unload_asks_ollama_to_free_the_memory(ollama: FakeOllama):
    LocalModel("m", ollama.url).unload()
    assert ollama.requests == [
        ("/api/generate", {"model": "m", "keep_alive": 0, "stream": False})
    ]


def test_loaded_describes_this_model_only(ollama: FakeOllama):
    assert LocalModel("m", ollama.url).loaded() == ollama.entry
    assert LocalModel("missing", ollama.url).loaded() is None
    assert ollama.paths == ["/api/ps", "/api/ps"]
