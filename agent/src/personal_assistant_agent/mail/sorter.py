"""Sort a batch of mail: approved rules first, the model for the rest.

The model gives way to everything else on the PC. ``has_room`` is asked before
each message, so a busy PC waits for one short answer at most. It is the place
where the shared compute pool (PA-147) will plug in.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from typing import Protocol

from personal_assistant_agent.mail.local_model import LocalModelError, NotLocalError
from personal_assistant_agent.mail.message import MailMessage
from personal_assistant_agent.mail.proposals import Decision
from personal_assistant_agent.mail.rules import RuleBook, Verdict

# One failure may be that message's fault. A second in the batch means the model is down.
_MAX_FAILURES = 2


class Reader(Protocol):
    def read(self, message: MailMessage) -> Verdict: ...

    def unload(self) -> None: ...


@dataclass(frozen=True)
class SortResult:
    decisions: tuple[Decision, ...]
    # Mail the model didn't get to. It stays where it is until the next run.
    waiting: tuple[str, ...]
    # Why the model failed, if it did. Never quotes mail.
    problem: str | None = None
    # The model isn't on this PC, so a person has to look before the next run.
    not_local: bool = False


def sort_mail(
    messages: Iterable[MailMessage],
    rules: RuleBook,
    reader: Reader,
    has_room: Callable[[], bool],
) -> SortResult:
    """Decide on each message, and stop using the model once there is no room.

    Rules need no model, so they still run on a full PC or with the model down,
    and a failure never costs decisions already made. The model is unloaded when
    the sorter stops using it early, because it holds graphics memory while idle.
    """
    decisions: list[Decision] = []
    waiting: list[str] = []
    problem: str | None = None
    not_local = False
    failures = 0
    used_model = False
    stopped = False
    for message in messages:
        verdict = rules.apply(message)
        if verdict is None:
            stopped = stopped or not has_room()
            if stopped:
                waiting.append(message.message_id)
                continue
            used_model = True
            try:
                verdict = reader.read(message)
            except LocalModelError as exc:
                problem = str(exc)
                failures += 1
                not_local = isinstance(exc, NotLocalError)
                stopped = not_local or failures >= _MAX_FAILURES
                waiting.append(message.message_id)
                continue
        decisions.append(Decision.of(message, verdict))
    if stopped and used_model:
        with suppress(LocalModelError):
            reader.unload()
    return SortResult(tuple(decisions), tuple(waiting), problem=problem, not_local=not_local)
