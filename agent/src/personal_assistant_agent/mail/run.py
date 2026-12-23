"""Sort new mail once, without changing the mailbox.

    uv run --project agent python -m personal_assistant_agent.mail.run --data FOLDER --model NAME

FOLDER is private and outside the repo. It holds the read-only Gmail sign-in,
the approved rules and the record of decisions. The output is counts only, with
no sender, subject or text, so it may be shared.
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml
from pydantic import TypeAdapter, ValidationError

from personal_assistant_agent.mail.gmail import Gmail, GmailError, GoneError, SignInError
from personal_assistant_agent.mail.local_model import LocalModel, LocalModelError
from personal_assistant_agent.mail.message import MailMessage, parse_message
from personal_assistant_agent.mail.rules import Rule, RuleBook, RuleConflictError, Source
from personal_assistant_agent.mail.sorter import Reader, SortResult, sort_mail
from personal_assistant_agent.mail.store import KEEP, DecisionStore

SIGN_IN_FILE = "gmail_sign_in.json"
RULES_FILE = "rules.yaml"
DECISIONS_FILE = "decisions.sqlite"
# How far back the first run looks.
FIRST_LOOK = timedelta(days=2)
# Later runs start before the last one, for mail that Gmail listed late.
OVERLAP = timedelta(days=1)
# Months of ordinary mail. Reaching it means that older mail was missed.
MAX_FOUND = 5000
MAX_PER_RUN = 50
# One message may be unreadable. A second failure means Gmail is.
_MAX_FAILURES = 2


class SetupError(Exception):
    """The data folder isn't usable. The message names a file, never its content."""


@dataclass
class _Fetched:
    """New mail, fetched one message at a time so that only one is in memory."""

    gmail: Gmail
    ids: Sequence[str]
    problem: str | None = None
    failed: list[str] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)

    def __iter__(self) -> Iterator[MailMessage]:
        for message_id in self.ids:
            try:
                raw = self.gmail.raw(message_id)
            except GoneError:
                self.gone.append(message_id)
                continue
            except GmailError as exc:
                # Never raised on: what was sorted so far still has to be saved.
                self.problem = str(exc)
                self.failed.append(message_id)
                if len(self.failed) >= _MAX_FAILURES or isinstance(exc, SignInError):
                    return
                continue
            yield parse_message(message_id, raw)


def load_rules(path: Path) -> RuleBook:
    """The approved rules, or none when the file isn't there yet."""
    if not path.exists():
        return RuleBook()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return RuleBook(TypeAdapter(list[Rule]).validate_python(data or []))
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValidationError, RuleConflictError):
        # The original error would quote the rules, and they name senders.
        raise SetupError(f"{path.name} isn't a valid list of rules") from None


def run_once(
    data: Path,
    gmail: Gmail,
    reader: Reader,
    now: datetime,
    has_room: Callable[[], bool] = lambda: True,
) -> list[str]:
    """Find new mail, then sort what is waiting. Returns counts, one per line.

    Found mail is written down before it is sorted. So a late run, a long
    backlog or a model that is down only delays mail. What can't be sorted for
    a long time is given up on, and the output says so.
    """
    rules = load_rules(data / RULES_FILE)
    with DecisionStore(data / DECISIONS_FILE) as store:
        last = store.last_look()
        ids = gmail.new_ids(last - OVERLAP if last else now - FIRST_LOOK, limit=MAX_FOUND)
        store.enqueue(reversed(ids), now)  # Gmail lists the newest first
        store.record_look(now)
        fetched = _Fetched(gmail, store.waiting()[:MAX_PER_RUN])
        result = sort_mail(fetched, rules, reader, has_room)
        store.add(result.decisions, now)
        store.drop(fetched.gone)
        store.record_failure([*fetched.failed, *(result.waiting if result.problem else ())])
        given_up = store.forget_old(now)
        problems = [
            f"gave up on {given_up} messages that couldn't be sorted for {KEEP.days} days"
            if given_up
            else None,
            f"more than {MAX_FOUND} new messages, so the oldest were missed"
            if len(ids) >= MAX_FOUND
            else None,
            result.problem,
            fetched.problem,
        ]
        return _summary(result, len(store.waiting()), [p for p in problems if p])


def _summary(result: SortResult, left: int, problems: Sequence[str]) -> list[str]:
    verdicts = [d.verdict for d in result.decisions]
    by_rule = sum(v.source is Source.rule for v in verdicts)
    categories = Counter(v.category.value if v.category else "unsure" for v in verdicts)
    return [
        f"sorted: {len(verdicts)} ({by_rule} by rules, {len(verdicts) - by_rule} by the model)",
        *(f"  {name}: {count}" for name, count in sorted(categories.items())),
        f"from a sender Gmail confirmed: {sum(d.authenticated for d in result.decisions)}",
        f"left for the next run: {left}",
        *(f"problem: {text}" for text in problems),
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sort new mail once. Changes nothing in Gmail.")
    parser.add_argument("--data", required=True, type=Path, help="private folder outside the repo")
    parser.add_argument("--model", required=True, help="Ollama model name, as `ollama list` has it")
    args = parser.parse_args(argv)
    try:
        if not args.data.is_dir():
            raise SetupError("the data folder doesn't exist")
        if _in_a_repo(args.data):
            raise SetupError("the data folder must be outside any git repo")
        model = LocalModel(args.model)
        model.check_local()
        gmail = Gmail(args.data / SIGN_IN_FILE)
        print("\n".join(run_once(args.data, gmail, model, datetime.now(UTC))))
    except (SetupError, GmailError, LocalModelError) as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return 1
    return 0


def _in_a_repo(folder: Path) -> bool:
    resolved = folder.resolve()
    return any((parent / ".git").exists() for parent in (resolved, *resolved.parents))


if __name__ == "__main__":
    sys.exit(main())
