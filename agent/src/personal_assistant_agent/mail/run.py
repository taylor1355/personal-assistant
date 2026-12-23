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
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml
from pydantic import TypeAdapter, ValidationError

from personal_assistant_agent.mail.gmail import Gmail, GmailError, SignInError
from personal_assistant_agent.mail.local_model import LocalModel, LocalModelError
from personal_assistant_agent.mail.message import MailMessage, parse_message
from personal_assistant_agent.mail.rules import Rule, RuleBook, RuleConflictError, Source
from personal_assistant_agent.mail.sorter import Reader, SortResult, sort_mail
from personal_assistant_agent.mail.store import DecisionStore

SIGN_IN_FILE = "gmail_sign_in.json"
RULES_FILE = "rules.yaml"
DECISIONS_FILE = "decisions.sqlite"
LOOK_BACK = timedelta(days=2)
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

    def __iter__(self) -> Iterator[MailMessage]:
        failures = 0
        for message_id in self.ids:
            try:
                raw = self.gmail.raw(message_id)
            except GmailError as exc:
                # Never raised on: what was sorted so far still has to be saved.
                self.problem = str(exc)
                failures += 1
                if failures >= _MAX_FAILURES or isinstance(exc, SignInError):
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
    """Sort mail that arrived lately and wasn't sorted yet. Returns counts, one per line."""
    rules = load_rules(data / RULES_FILE)
    with DecisionStore(data / DECISIONS_FILE) as store:
        ids = gmail.new_ids(now - LOOK_BACK, limit=500)
        known = store.known(ids)
        # Oldest first, so that the record keeps the order in which mail came.
        new = [message_id for message_id in reversed(ids) if message_id not in known]
        fetched = _Fetched(gmail, new[:MAX_PER_RUN])
        result = sort_mail(fetched, rules, reader, has_room)
        store.add(result.decisions, now)
        store.forget_old(now)
    return _summary(result, left=len(new) - len(result.decisions), problem=fetched.problem)


def _summary(result: SortResult, left: int, problem: str | None) -> list[str]:
    verdicts = [d.verdict for d in result.decisions]
    by_rule = sum(v.source is Source.rule for v in verdicts)
    categories = Counter(v.category.value if v.category else "unsure" for v in verdicts)
    return [
        f"sorted: {len(verdicts)} ({by_rule} by rules, {len(verdicts) - by_rule} by the model)",
        *(f"  {name}: {count}" for name, count in sorted(categories.items())),
        f"from a sender Gmail confirmed: {sum(d.authenticated for d in result.decisions)}",
        f"left for the next run: {left}",
        *(f"problem: {text}" for text in (result.problem, problem) if text),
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
