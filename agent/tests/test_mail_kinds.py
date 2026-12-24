"""The second question to the model, with a made-up model."""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import pytest

from personal_assistant_agent.mail import local_model
from personal_assistant_agent.mail.kinds import Kind, ask_kind
from personal_assistant_agent.mail.local_model import LocalModel
from personal_assistant_agent.mail.message import MailMessage, UnsubscribeKind

MAIL = MailMessage(
    message_id="1",
    sender="a@x.example",
    authenticated=True,
    unsubscribe=UnsubscribeKind.none,
    subject="Hi",
    text="Hello",
)


class FakeModel(LocalModel):
    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response
        self.asked: list[Mapping[str, Any]] = []

    def chat(self, body: Mapping[str, Any]) -> dict[str, Any]:
        self.asked.append(body)
        return self.response


def test_every_kind_is_explained_and_allowed():
    model = FakeModel({"message": {"content": '{"kind": "delivery"}'}})
    assert ask_kind(model, MAIL) is Kind.delivery
    ((system, user), answer_format) = model.asked[0]["messages"], model.asked[0]["format"]
    assert all(f"- {kind.value}: " in system["content"] for kind in Kind)
    assert json.loads(user["content"]) == {"from": "a@x.example", "subject": "Hi", "text": "Hello"}
    assert answer_format["properties"]["kind"]["enum"] == [kind.value for kind in Kind]
    assert "tools" not in model.asked[0]
    # Another size would make Ollama load the model again for each question.
    assert model.asked[0]["options"]["num_ctx"] == local_model._CONTEXT_TOKENS


@pytest.mark.parametrize("content", [None, "", "delivery", '{"kind": "secret"}', '{"other": 1}'])
def test_anything_else_is_no_answer(content: str | None):
    assert ask_kind(FakeModel({"message": {"content": content}}), MAIL) is None


def test_a_response_without_a_message_is_no_answer():
    assert ask_kind(FakeModel({}), MAIL) is None
