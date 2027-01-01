"""Sort, compare and survey without anyone there, and leave the counts in files.

    python -m personal_assistant_agent.mail.scheduled --data FOLDER --model NAME

``scripts/setup_email_sorter.ps1`` makes this a scheduled task. Each part writes
one file in FOLDER/results, replaced by every run. They hold the same counts that
the parts print when run by hand: no sender, subject or text. So a session can
read them, and only them, to see how the sorter does.

With ``--check``, it only tries the Gmail sign-in and says whether that works.
"""
from __future__ import annotations

import argparse
import os
import sys
import traceback
from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from personal_assistant_agent.mail.gmail import Gmail, GmailError
from personal_assistant_agent.mail.local_model import LocalModel, LocalModelError
from personal_assistant_agent.mail.room import Room
from personal_assistant_agent.mail.run import SIGN_IN_FILE, SetupError, check_data_folder, run_once
from personal_assistant_agent.mail.side_by_side import compare_once
from personal_assistant_agent.mail.survey import survey_once

RESULTS = "results"


def guarded(work: Callable[[], list[str]]) -> list[str]:
    """The counts, or why there are none. Never what an unexpected error says."""
    try:
        return work()
    except (SetupError, GmailError, LocalModelError) as exc:
        return [f"stopped: {exc}"]
    except Exception as exc:
        # Nobody sees this run fail, so the file has to say so. An error's own words
        # can quote mail, so it names only the kind of error and the place.
        last = traceback.extract_tb(exc.__traceback__)[-1]
        place = f"{Path(last.filename).name}:{last.lineno}"
        return [f"stopped by a fault in the program: {type(exc).__name__} at {place}"]


def publish(folder: Path, name: str, lines: Sequence[str], now: datetime) -> None:
    """Replace a result in one step, so that nobody reads half of one."""
    folder.mkdir(exist_ok=True)
    unfinished = folder / f"{name}.part"
    text = "\n".join([f"run: {now:%Y-%m-%d %H:%M} UTC", *lines])
    unfinished.write_text(f"{text}\n", encoding="utf-8")
    os.replace(unfinished, folder / f"{name}.txt")


def run_all(data: Path, name: str, gmail: Gmail, model: LocalModel, room: Room) -> None:
    """The short parts first. A part that fails doesn't hold up the next one."""

    def busy(lines: list[str]) -> list[str]:
        return [*lines, *([f"stopped early: {room.why_not}"] if room.why_not else [])]

    parts: dict[str, Callable[[], list[str]]] = {
        "sorter": lambda: busy(run_once(data, gmail, model, datetime.now(UTC), room)),
        "comparison": lambda: compare_once(data, gmail),
        "survey": lambda: busy(survey_once(data, name, has_room=room)),
    }
    for part, work in parts.items():
        room.why_not = None
        now = datetime.now(UTC)
        publish(data / RESULTS, part, guarded(work), now)
    # Leave the graphics card free now, not after Ollama's usual wait.
    with suppress(LocalModelError):
        if model.loaded() is not None:
            model.unload()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One unattended run. Changes nothing in Gmail.")
    parser.add_argument("--data", required=True, type=Path, help="the sorter's private folder")
    parser.add_argument("--model", required=True, help="Ollama model name, as `ollama list` has it")
    parser.add_argument("--check", action="store_true", help="only try the Gmail sign-in")
    args = parser.parse_args(argv)
    gmail = Gmail(args.data / SIGN_IN_FILE)
    try:
        check_data_folder(args.data)
        if args.check:
            gmail.labels()
            print("the Gmail sign-in works")
            return 0
        model = LocalModel(args.model)
    except (SetupError, GmailError, LocalModelError) as exc:
        if args.check:
            print(f"stopped: {exc}")
        elif args.data.is_dir():
            # The scheduled task has no window, so printing would reach nobody.
            publish(args.data / RESULTS, "sorter", [f"stopped: {exc}"], datetime.now(UTC))
        return 1
    run_all(args.data, args.model, gmail, model, Room(model))
    return 0


if __name__ == "__main__":
    sys.exit(main())
