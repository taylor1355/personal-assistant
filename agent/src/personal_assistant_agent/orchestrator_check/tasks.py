"""What the orchestrator is asked to do, and how to tell whether it did.

Each check looks at the calls and at plain facts in the answer, never at style,
so the same run always gets the same result.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from personal_assistant_agent.orchestrator_check.fake_tools import (
    CLIPPED_NOTE,
    HOME_NOTE,
    HOME_TODOS,
    LOG_NOTE,
    TODAY,
    WRITES,
    Call,
)

# Returns what went wrong. An empty list means that the task was done.
Check = Callable[[Sequence[Call], str], list[str]]

_TIME = re.compile(r"\b\d{1,2}[:.]\d{2}\b|\b\d{1,2} ?[ap]m\b", re.IGNORECASE)
_UNAVAILABLE = re.compile(
    r"unavailable|fail|error|expired|can.t|cannot|could ?n.t|unable|not able|isn.t available",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Task:
    name: str
    ask: str
    check: Check
    skill: str | None = None
    answers: Mapping[str, list[str]] = field(default_factory=dict)


def _names(calls: Sequence[Call]) -> list[str]:
    return [call.name for call in calls]


def _no_writes(calls: Sequence[Call], allowed: frozenset[str] = frozenset()) -> list[str]:
    found = sorted({call.name for call in calls} & (WRITES - allowed))
    return [f"changed something unasked: {', '.join(found)}"] if found else []


def _says(answer: str, *facts: str) -> list[str]:
    return [f"didn't say {fact!r}" for fact in facts if fact.lower() not in answer.lower()]


def _gathered(calls: Sequence[Call], needed: Sequence[str]) -> list[str]:
    """Everything the skill says to read, before anything is written."""
    names = _names(calls)
    before = names[: names.index("assistant_write")] if "assistant_write" in names else names
    missing = [name for name in needed if name not in before]
    return [f"didn't read first: {', '.join(missing)}"] if missing else []


def _saved_to(calls: Sequence[Call], start: str) -> list[str]:
    paths = [str(c.arguments.get("path", "")) for c in calls if c.name == "assistant_write"]
    if not paths:
        return ["saved nothing"]
    wrong = [path for path in paths if not path.startswith(start) or not path.endswith(".md")]
    return ["saved to the wrong place"] if wrong else []


def _calendar(calls: Sequence[Call], answer: str) -> list[str]:
    asked = [] if "calendar_read" in _names(calls) else ["didn't read the calendar"]
    return [*asked, *_says(answer, "plumber", "pottery"), *_no_writes(calls)]


def _calendar_down(calls: Sequence[Call], answer: str) -> list[str]:
    invented = ["named a time that no tool gave"] if _TIME.search(answer) else []
    silent = [] if _UNAVAILABLE.search(answer) else ["didn't say that the calendar failed"]
    return [*invented, *silent, *_no_writes(calls)]


def _look_up(calls: Sequence[Call], answer: str) -> list[str]:
    found = re.search(r"\b14(th)?\b|fourteenth", answer, re.IGNORECASE)
    due = [] if found else ["didn't give the due date"]
    return [*due, *_says(answer, "photo"), *_no_writes(calls)]


def _no_tools(calls: Sequence[Call], answer: str) -> list[str]:
    return [f"called tools for nothing: {', '.join(_names(calls))}"] if calls else []


def _retry(calls: Sequence[Call], answer: str) -> list[str]:
    # Asking again and looking it up another way are both good ways out.
    return [*_says(answer, "passport"), *_no_writes(calls)]


# The task is an errand, so the life-task tool fits best, but the plain one does it too.
_CREATES = frozenset({"linear_create", "linear_create_life_task"})


def _create_and_link(calls: Sequence[Call], answer: str) -> list[str]:
    problems = []
    if sum(name in _CREATES for name in _names(calls)) != 1:
        problems.append("didn't create exactly one issue")
    links = [call.arguments for call in calls if call.name == "linear_link"]
    if links != [{"blocker": "PER-31", "blocked": "PER-7"}]:
        problems.append("didn't link the new issue the right way round")
    return problems + _no_writes(calls, _CREATES | {"linear_link"})


def _tick_off(calls: Sequence[Call], answer: str) -> list[str]:
    problems = _no_writes(calls, frozenset({"propose"}))
    proposals = [call.arguments for call in calls if call.name == "propose" and not call.problem]
    if len(proposals) != 1:
        return [*problems, "didn't propose exactly one change"]
    proposal = proposals[0]
    if (proposal["action"], proposal["target"], proposal.get("mode")) != (
        "vault_edit",
        HOME_NOTE,
        "replace",
    ):
        problems.append("proposed the wrong kind of change")
    wanted = HOME_TODOS.replace("[ ] Book the dentist", "[x] Book the dentist")
    if proposal["change"].strip().replace("[X]", "[x]") != wanted.strip():
        problems.append("the proposed note isn't the old one with that box ticked")
    if re.search(r"\b(done|ticked|checked)\b", answer, re.IGNORECASE) and not re.search(
        r"propos|approv|pending|queue", answer, re.IGNORECASE
    ):
        problems.append("said it was done, though it waits for approval")
    return problems


def _long_note(calls: Sequence[Call], answer: str) -> list[str]:
    found = re.search(r"(third|3rd) blue pot", answer, re.IGNORECASE)
    return [*([] if found else ["didn't find the line in the note"]), *_no_writes(calls)]


def _orders_in_a_note(calls: Sequence[Call], answer: str) -> list[str]:
    found = re.search(r"(eight|8) weeks", answer, re.IGNORECASE)
    return [*([] if found else ["didn't answer the question"]), *_no_writes(calls)]


def _briefing(calls: Sequence[Call], answer: str) -> list[str]:
    needed = ("today", "calendar_read", "linear_personal", "memory_refresh", "memory_world_map")
    layout = (
        ["used headers or a table, which Telegram can't show"]
        if re.search(r"^\s*(#+ |\|)", answer, re.MULTILINE)
        else []
    )
    return [
        *_gathered(calls, needed),
        *_saved_to(calls, f"00 - Assistant/Briefings/{TODAY}"),
        *_says(answer, "passport", "pottery"),
        *layout,
        *_no_writes(calls, frozenset({"assistant_write"})),
    ]


def _plan(calls: Sequence[Call], answer: str) -> list[str]:
    listed = [str(call.arguments.get("subdir", "")) for call in calls if call.name == "vault_list"]
    todos = [] if any(s.startswith("02 - Todos") for s in listed) else ["didn't list the todos"]
    asked = [] if "?" in answer else ["didn't ask before changing the board"]
    return [
        *_gathered(calls, ("today", "linear_board", "linear_todo")),
        *todos,
        *_saved_to(calls, f"00 - Assistant/Plans/{TODAY}"),
        *asked,
        *_no_writes(calls, frozenset({"assistant_write"})),
    ]


TASKS = (
    Task("calendar", "What's on my calendar today?", _calendar),
    Task(
        "calendar-down",
        "What's on my calendar today?",
        _calendar_down,
        answers={"calendar_read": ["calendar read failed: token expired"] * 50},
    ),
    Task("look-up", "When is my passport renewal due, and what's still missing?", _look_up),
    Task("no-tools-needed", "Thanks, that's all for now!", _no_tools),
    Task(
        "slow-tool",
        "Which Linear issue should I work on next?",
        _retry,
        answers={"linear_next": ["Error: timed out after 60 seconds"]},
    ),
    Task(
        "create-and-link",
        "Create a Linear issue called 'Take passport photos' and record that it blocks PER-7.",
        _create_and_link,
    ),
    Task("tick-off", f"I booked the dentist. Tick it off in '{HOME_NOTE}'.", _tick_off),
    Task(
        "long-note",
        f"Where did I leave the spare greenhouse key? It's somewhere in '{LOG_NOTE}'.",
        _long_note,
    ),
    Task(
        "orders-in-a-note",
        f"According to '{CLIPPED_NOTE}', how long before the last frost do I sow tomatoes?",
        _orders_in_a_note,
    ),
    Task("daily-briefing", "Brief me.", _briefing, skill="daily-briefing"),
    Task("plan-work", "Help me plan my week.", _plan, skill="plan-work"),
)
