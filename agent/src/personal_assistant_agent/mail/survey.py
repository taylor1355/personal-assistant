"""Measure what the user's real mail is like, beside the made-up test.

    uv run --project agent python -m personal_assistant_agent.mail.survey --data FOLDER --model NAME

Reads a random sample of three months of mail with the model on this PC and
changes nothing in Gmail. It never touches the sorter's own record, so it can't
lead to rule proposals. The output holds no sender, subject, text, label name or
message id; see docs/EMAIL_SURVEY.md for what it does hold.

It can be stopped at any time. The same command goes on, and prints the counts
again once there is nothing left to read. With another model's name, it reads
the same mail again, so that two models can be compared on real mail.
"""
from __future__ import annotations

import argparse
import random
import sys
import time
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from personal_assistant_agent.mail.gmail import Gmail, GmailError, GoneError, SignInError
from personal_assistant_agent.mail.kinds import Kind, ask_kind
from personal_assistant_agent.mail.local_model import LocalModel, LocalModelError, NotLocalError
from personal_assistant_agent.mail.message import MailMessage, parse_message
from personal_assistant_agent.mail.rules import Category, Verdict
from personal_assistant_agent.mail.run import SIGN_IN_FILE, SetupError, check_data_folder
from personal_assistant_agent.mail.shape import shape_of
from personal_assistant_agent.mail.side_by_side import LABELS_FILE, label_meanings
from personal_assistant_agent.mail.survey_report import survey_lines
from personal_assistant_agent.mail.survey_store import SURVEY_FILE, Plan, Reading, SurveyStore

# Long enough to hold monthly mail such as bills three times.
WINDOW = timedelta(days=90)
# Puts a share within about 5 points, and misses a kind that makes up 1% of mail
# less than one time in fifty.
SAMPLE = 400
ANSWERED = 100
MAX_LISTED = 20_000
# A few messages may be unreadable. This many in a row means that Gmail or the model is down.
_MAX_FAILURES = 3
_PROGRESS_EVERY = 25


def make_plan(
    data: Path, gmail: Gmail, model: str, now: datetime, rng: random.Random
) -> Plan:
    """Choose the mail to look at, from ids and labels alone."""
    ids = gmail.labels()
    labels = {
        ids[name]: meaning
        for name, meaning in label_meanings(data / LABELS_FILE, ids).items()
        if isinstance(meaning, Category) and name in ids
    }
    after = now - WINDOW
    received = gmail.new_ids(after, limit=MAX_LISTED)
    if not received:
        raise SetupError(f"no mail was received in the last {WINDOW.days} days")
    found: dict[str, set[Category]] = {}
    for label_id, category in labels.items():
        for message_id in gmail.labelled_ids(label_id, after, limit=MAX_LISTED):
            found.setdefault(message_id, set()).add(category)
    theirs = [found[m] for m in received if m in found]
    return Plan(
        started=now,
        model=model,
        received=len(received),
        all_listed=len(received) < MAX_LISTED,
        drawn=tuple(rng.sample(received, min(SAMPLE, len(received)))),
        answered=tuple(gmail.answered_ids(after, limit=ANSWERED)),
        labels=labels,
        service=dict(Counter(next(iter(c)) for c in theirs if len(c) == 1)),
        service_several=sum(len(c) > 1 for c in theirs),
    )


def read_mail(
    store: SurveyStore,
    plan: Plan,
    model: str,
    gmail: Gmail,
    read: Callable[[MailMessage], Verdict],
    kind: Callable[[MailMessage], Kind | None],
    clock: Callable[[], float] = time.perf_counter,
    progress: Callable[[str], None] = lambda line: None,
    has_room: Callable[[], bool] = lambda: True,
) -> str | None:
    """Read what this model hasn't read yet. Returns what went wrong, if anything did.

    The drawn mail comes first and in random order, so a run that is cut short
    has still read a random sample. It stops when the PC has no more room.
    """
    left = _unread(store, plan, model)
    problem: str | None = None
    in_a_row = 0
    for done, message_id in enumerate(left):
        if done % _PROGRESS_EVERY == 0:
            progress(f"{len(left) - done} messages left to read")
        if not has_room():
            return problem
        try:
            raw, label_ids = gmail.raw_and_labels(message_id)
            message = parse_message(message_id, raw)
            start = clock()
            verdict = read(message)
            seconds = clock() - start
            # The kinds are about the mail, not the model, so one model's word is enough.
            found = kind(message) if model == plan.model else None
        except GoneError:
            store.add_gone(message_id)
            continue
        except (GmailError, LocalModelError) as exc:
            problem = str(exc)
            in_a_row += 1
            if in_a_row >= _MAX_FAILURES or isinstance(exc, SignInError | NotLocalError):
                return problem
            continue
        in_a_row = 0
        service = {plan.labels[label] for label in label_ids & plan.labels.keys()}
        store.add_reading(
            model,
            Reading(
                message_id=message_id,
                sender=message.sender,
                verdict=verdict,
                kind=found,
                seconds=seconds,
                shape=shape_of(raw, message),
                service=tuple(sorted(service)),
            ),
        )
    return problem


def _unread(store: SurveyStore, plan: Plan, model: str) -> list[str]:
    done = store.readings(model).keys() | store.gone()
    return [m for m in dict.fromkeys([*plan.drawn, *plan.answered]) if m not in done]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure what real mail is like, as counts.")
    parser.add_argument("--data", required=True, type=Path, help="the sorter's private folder")
    parser.add_argument("--model", required=True, help="Ollama model name, as `ollama list` has it")
    args = parser.parse_args(argv)
    try:
        check_data_folder(args.data)
        lines = survey_once(
            args.data, args.model, progress=lambda line: print(line, file=sys.stderr)
        )
        print("\n".join(lines))
    except (SetupError, GmailError, LocalModelError) as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("stopped. The same command goes on from here.", file=sys.stderr)
        return 1
    return 0


def survey_once(
    data: Path,
    name: str,
    progress: Callable[[str], None] = lambda line: None,
    has_room: Callable[[], bool] = lambda: True,
) -> list[str]:
    """Plan the survey or go on with it. Returns the counts so far, one per line."""
    gmail = Gmail(data / SIGN_IN_FILE)
    with SurveyStore(data / SURVEY_FILE) as store:
        plan = store.plan()
        if plan is None:
            LocalModel(name).check_local()
            plan = make_plan(data, gmail, name, datetime.now(UTC), random.SystemRandom())
            store.save_plan(plan)
        problem = _read_rest(store, plan, name, gmail, progress, has_room)
        left = len(_unread(store, plan, name))
        return [
            *survey_lines(store, plan, name),
            *([f"not read yet: {left}. The same command goes on with them."] if left else []),
            *([f"problem: {problem}"] if problem else []),
        ]


def _read_rest(
    store: SurveyStore,
    plan: Plan,
    name: str,
    gmail: Gmail,
    progress: Callable[[str], None],
    has_room: Callable[[], bool],
) -> str | None:
    if not _unread(store, plan, name):
        return None  # only the counts are wanted, and they need neither Gmail nor the model
    model = LocalModel(name)
    model.check_local()
    return read_mail(
        store,
        plan,
        name,
        gmail,
        read=model.read,
        kind=lambda message: ask_kind(model, message),
        progress=progress,
        has_room=has_room,
    )


if __name__ == "__main__":
    sys.exit(main())
