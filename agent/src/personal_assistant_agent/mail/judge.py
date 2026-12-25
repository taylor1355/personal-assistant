"""Let the user say what their mail really is, so that the survey can grade the sorter.

    uv run --project agent python -m personal_assistant_agent.mail.judge --data FOLDER

This is the one part that shows mail, and it shows it only in the window it runs
in: it refuses to run where its output is read by another program. It saves the
answers, not the mail, and clears the window after each message. It prints no
result. The survey command does that, so nothing in this window needs copying.

It doesn't show what the sorter said, because that would sway the answer.
"""
from __future__ import annotations

import argparse
import os
import random
import re
import sys
import unicodedata
from collections.abc import Callable, Sequence
from pathlib import Path

from personal_assistant_agent.mail.gmail import Gmail, GmailError, GoneError
from personal_assistant_agent.mail.message import MailMessage, parse_message
from personal_assistant_agent.mail.rules import Category
from personal_assistant_agent.mail.run import SIGN_IN_FILE, SetupError, check_data_folder
from personal_assistant_agent.mail.survey_store import SURVEY_FILE, Judgment, Plan, SurveyStore

# Enough to show up a category that is often wrong: one that is right 7 times in
# 10 gets all 15 right less than once in 200 tries. It can't prove one good.
PER_CATEGORY = 15
_SHOWN_CHARS = 1500

_CHOICES = tuple(Category)
_ANSWER = re.compile(rf"([1-{len(_CHOICES)}])([1-{len(_CHOICES)}])?([rd]*)")
_HELP = (
    "  ".join(f"{n} {category.value}" for n, category in enumerate(_CHOICES, start=1))
    + "\nA receipt records an order, payment or booking. News of a delivery is a notification."
    "\nTwo numbers if both fit, the better one first. Add r if someone waits for your reply,"
    "\nd if you have to do something else about it. Examples: 4   46   1r   6d"
    "\nEnter alone passes, q stops. You can go on later."
)


def to_judge(
    store: SurveyStore, plan: Plan, rng: random.Random
) -> list[tuple[str, Category | None]]:
    """What to ask about next: a few of each category in turn, picked at random.

    In turn, so that stopping early still leaves something of each.
    """
    readings, judged = store.readings(plan.model), store.judgments()
    gone = store.gone()
    groups: dict[Category | None, list[str]] = {}
    for message_id in plan.drawn:
        if message_id in readings and message_id not in gone:
            groups.setdefault(readings[message_id].verdict.category, []).append(message_id)
    turns: list[tuple[int, float, str, Category | None]] = []
    for group, members in groups.items():
        done = sum(m in judged for m in members)
        left = [m for m in members if m not in judged]
        # Drawn mail is in random order already, so the first ones are a random pick.
        for turn, message_id in enumerate(left[: max(PER_CATEGORY - done, 0)], start=done):
            turns.append((turn, rng.random(), message_id, group))
    return [(message_id, group) for _, _, message_id, group in sorted(turns, key=lambda t: t[:2])]


def parse_answer(answer: str, message_id: str, group: Category | None) -> Judgment | None:
    """What the user typed, or None when it isn't an answer."""
    typed = "".join(answer.lower().split())
    if not typed:
        return Judgment(message_id=message_id, group=group, category=None)
    match = _ANSWER.fullmatch(typed)
    if match is None:
        return None
    first, second, needs = match.groups()
    return Judgment(
        message_id=message_id,
        group=group,
        category=_CHOICES[int(first) - 1],
        also=_CHOICES[int(second) - 1] if second and second != first else None,
        needs_reply="r" in needs,
        needs_action="d" in needs,
    )


def printable(text: str) -> str:
    """Mail without the characters that could steer the window it is shown in."""
    return "".join(c for c in text if c == "\n" or unicodedata.category(c)[0] != "C")


def show(message: MailMessage) -> str:
    text = printable(message.text)
    body = text[:_SHOWN_CHARS] or "[no text]"
    more = "\n[...]" if len(text) > _SHOWN_CHARS else ""
    # On one line each, so that a subject can't pass for the text or the menu.
    sender, subject = (" ".join(printable(v).split()) for v in (message.sender, message.subject))
    return f"From: {sender or '?'}\nSubject: {subject}\n\n{body}{more}"


def judge(
    store: SurveyStore,
    gmail: Gmail,
    todo: Sequence[tuple[str, Category | None]],
    ask: Callable[[str], str],
    write: Callable[[str], None],
    clear: Callable[[], None],
) -> bool:
    """Ask about each message in turn. Returns False when the user stopped early."""
    for done, (message_id, group) in enumerate(todo):
        try:
            message = parse_message(message_id, gmail.raw(message_id))
        except GoneError:
            store.add_gone(message_id)
            continue
        try:
            write(f"{len(todo) - done} left\n\n{show(message)}\n\n{'-' * 60}\n{_HELP}")
            while True:
                answer = ask("> ")
                if answer.strip().lower() == "q":
                    return False
                if judgment := parse_answer(answer, message_id, group):
                    break
                write("That isn't an answer I know.")
        finally:
            clear()
        store.add_judgment(judgment)
    return True


def _clear() -> None:
    os.system("cls" if os.name == "nt" else "clear")
    print("\033[3J", end="", flush=True)  # what has scrolled out of view, too


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Say what your mail really is. Shows mail.")
    parser.add_argument("--data", required=True, type=Path, help="the sorter's private folder")
    args = parser.parse_args(argv)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("stopped: this shows mail, so it only runs in a window of your own", file=sys.stderr)
        return 1
    try:
        check_data_folder(args.data)
        if not (args.data / SURVEY_FILE).exists():
            raise SetupError("run the survey first")
        with SurveyStore(args.data / SURVEY_FILE) as store:
            plan = store.plan()
            if plan is None:
                raise SetupError("run the survey first")
            todo = to_judge(store, plan, random.SystemRandom())
            finished = judge(
                store, Gmail(args.data / SIGN_IN_FILE), todo, ask=input, write=print, clear=_clear
            )
    except (SetupError, GmailError) as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        finished = False
    print("All judged." if finished else "Saved. The same command goes on from here.")
    print("Run the survey command again for the counts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
