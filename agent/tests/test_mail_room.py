"""When the sorter may load or keep its model."""
from __future__ import annotations

from typing import Any

import pytest

from personal_assistant_agent.mail.local_model import LocalModel, LocalModelError
from personal_assistant_agent.mail.room import GIB, Room

WEIGHTS = 17 * GIB


class FakeModel(LocalModel):
    def __init__(self, loaded: bool = False, down: bool = False) -> None:
        self.is_loaded = loaded
        self.down = down

    def check_local(self) -> int:
        if self.down:
            raise LocalModelError("no answer from Ollama: ConnectionRefusedError")
        return WEIGHTS

    def loaded(self) -> dict[str, Any] | None:
        return {"name": "made-up"} if self.is_loaded else None


@pytest.mark.parametrize(
    ("loaded", "graphics", "memory", "has_room", "short"),
    [
        (False, 21, 30, True, None),
        (False, 14, 30, False, "graphics memory"),  # a game is running
        (False, 21, 12, False, "memory"),  # many test runs at once
        (True, 3, 8, True, None),
        (True, 0, 8, False, "graphics memory"),
        (True, 3, 2, False, "memory"),
    ],
)
def test_gives_way_to_what_else_runs(
    loaded: bool, graphics: int, memory: int, has_room: bool, short: str | None
):
    room = Room(FakeModel(loaded), lambda: graphics * GIB, lambda: memory * GIB)
    assert room() is has_room
    if short is None:
        assert room.why_not is None
    else:
        assert f"GB of {short} free" in (room.why_not or "")


def test_a_failed_reading_is_not_room():
    room = Room(FakeModel(), lambda: None, lambda: 99 * GIB)
    assert not room()
    assert room.why_not == "can't tell how much graphics memory is free"


def test_time_runs_out():
    now = [0.0]
    plenty = lambda: 99 * GIB  # noqa: E731
    room = Room(FakeModel(), plenty, plenty, minutes=45, clock=lambda: now[0])
    assert room()
    now[0] = 45 * 60
    assert not room()
    assert "time is up" in (room.why_not or "")


def test_ollama_being_down_is_not_room():
    room = Room(FakeModel(down=True), lambda: 99 * GIB, lambda: 99 * GIB)
    assert not room()
    assert "no answer from Ollama" in (room.why_not or "")
