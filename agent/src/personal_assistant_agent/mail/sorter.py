"""Sort a batch of mail: approved rules first, the model for the rest.

The model gives way to everything else on the PC. ``has_room`` is asked before
each message, so a busy PC waits for one short answer at most. It is the place
where the shared compute pool (PA-147) will plug in.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Protocol

from personal_assistant_agent.mail.message import MailMessage
from personal_assistant_agent.mail.proposals import Decision
from personal_assistant_agent.mail.rules import RuleBook, Verdict


class Reader(Protocol):
    def read(self, message: MailMessage) -> Verdict: ...

    def unload(self) -> None: ...


@dataclass(frozen=True)
class SortResult:
    decisions: tuple[Decision, ...]
    # Mail the model didn't get to. It stays where it is until the next run.
    waiting: tuple[str, ...]


def sort_mail(
    messages: Iterable[MailMessage],
    rules: RuleBook,
    reader: Reader,
    has_room: Callable[[], bool],
) -> SortResult:
    """Decide on each message, and stop using the model once there is no room.

    Rules need no model, so they still run on a full PC. The model is unloaded
    when the sorter gives way, because it holds its graphics memory while idle.
    """
    decisions: list[Decision] = []
    waiting: list[str] = []
    used_model = False
    for message in messages:
        verdict = rules.apply(message)
        if verdict is None:
            if waiting or not has_room():
                waiting.append(message.message_id)
                continue
            used_model = True
            verdict = reader.read(message)
        decisions.append(Decision.of(message, verdict))
    if waiting and used_model:
        reader.unload()
    return SortResult(tuple(decisions), tuple(waiting))
