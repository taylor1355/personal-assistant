"""Count how often the sorter agrees with the service that labels mail today.

    uv run --project agent python -m personal_assistant_agent.mail.side_by_side --data FOLDER

Reads which mail carries which Gmail label, and changes nothing. The output is
counts only, so it may be shared. The disagreements themselves name senders, so
they go to a file in the private data folder.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Literal

import yaml
from pydantic import TypeAdapter, ValidationError

from personal_assistant_agent.mail.compare import Comparison, compare
from personal_assistant_agent.mail.gmail import Gmail, GmailError
from personal_assistant_agent.mail.proposals import Decision
from personal_assistant_agent.mail.rules import Category
from personal_assistant_agent.mail.run import (
    DECISIONS_FILE,
    FIRST_LOOK,
    MAX_FOUND,
    SIGN_IN_FILE,
    SetupError,
    check_data_folder,
)
from personal_assistant_agent.mail.store import DecisionStore

LABELS_FILE = "labels.yaml"
DISAGREEMENTS_FILE = "disagreements.txt"
NEEDS_REPLY: Literal["needs_reply"] = "needs_reply"
# The first run sorted mail from before it, and Gmail can date mail earlier still.
_BEFORE_FIRST = FIRST_LOOK + timedelta(days=1)

Meaning = Category | Literal["needs_reply"] | None
# Names that people also use for labels of their own.
_NOT_GUESSED = frozenset({Category.personal, Category.other})
_LABELS: TypeAdapter[dict[str, Meaning]] = TypeAdapter(dict[str, Meaning])


def guess(label: str) -> Meaning:
    """What a label stands for, when its name already says it."""
    name = label.rpartition("/")[2].strip().lower().replace(" ", "_").replace("-", "_")
    if name in ("to_reply", NEEDS_REPLY):
        return NEEDS_REPLY
    singular = name.removesuffix("s")
    return next(
        (c for c in Category if c.value in (name, singular) and c not in _NOT_GUESSED), None
    )


def write_labels(path: Path, labels: Iterable[str]) -> None:
    """A file the user can correct. Label names are private, so none is printed."""
    meanings = {name: guess(name) for name in sorted(labels)}
    text = yaml.safe_dump(
        {n: m.value if isinstance(m, Category) else m for n, m in meanings.items()},
        allow_unicode=True,
        sort_keys=False,
    )
    choices = ", ".join([*(c.value for c in Category), NEEDS_REPLY])
    path.write_text(
        f"# Beside each label that your current sorter uses, put one of:\n# {choices}\n"
        f"# Leave the others as null.\n{text}",
        encoding="utf-8",
    )


def load_labels(path: Path) -> dict[str, Meaning]:
    try:
        meanings = _LABELS.validate_python(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValidationError):
        # The original error would quote the labels.
        raise SetupError(f"{path.name} isn't a valid list of labels") from None
    return meanings


def label_meanings(path: Path, labels: Iterable[str]) -> dict[str, Meaning]:
    """What each label stands for: by its name, until the user corrects the file."""
    if not path.exists():
        write_labels(path, labels)
    return load_labels(path)


def compare_once(data: Path, gmail: Gmail) -> list[str]:
    """Compare everything in the record. Returns counts, one per line."""
    if not (data / DECISIONS_FILE).exists():
        raise SetupError("the sorter hasn't sorted any mail yet")
    with DecisionStore(data / DECISIONS_FILE) as store:
        first, ours = store.first_sorted(), {d.message_id: d for d in store.decisions()}
    if first is None:
        raise SetupError("the sorter hasn't sorted any mail yet")

    ids = gmail.labels()
    meanings = {n: m for n, m in label_meanings(data / LABELS_FILE, ids).items() if m}
    if not meanings:
        raise SetupError(f"{LABELS_FILE} doesn't say yet what any label stands for")

    found: dict[str, set[Category]] = {}
    to_reply: set[str] = set()
    cut_short = 0
    for name, meaning in meanings.items():
        if name not in ids:
            continue
        labelled = gmail.labelled_ids(ids[name], first - _BEFORE_FIRST, limit=MAX_FOUND)
        if len(labelled) >= MAX_FOUND:
            cut_short += 1
        if isinstance(meaning, Category):
            for message_id in labelled:
                found.setdefault(message_id, set()).add(meaning)
        else:
            to_reply.update(labelled)

    # Mail with two categories there can neither agree nor disagree.
    theirs = {m: next(iter(c)) for m, c in found.items() if len(c) == 1 and m in ours}
    several = sum(len(c) > 1 for m, c in found.items() if m in ours)
    replies = [ours[m] for m in to_reply & ours.keys()]
    missed = {d.message_id for d in replies if not d.verdict.needs_reply}
    # Unsure mail is kept in view, so it isn't missed. But it isn't a right answer either.
    unsure = sum(d.verdict.category is None for d in replies)
    _write_disagreements(data / DISAGREEMENTS_FILE, ours, theirs, missed)

    missing = len(meanings.keys() - ids.keys())
    used = sorted({m.value if isinstance(m, Category) else m for m in meanings.values()})
    return [
        f"labels stand for: {', '.join(used)}",
        *_summary(compare({m: d.verdict for m, d in ours.items()}, theirs), several),
        f"needs a reply there: {len(replies)}, of which not here: {len(missed)}, unsure: {unsure}",
        *([f"problem: {missing} labels in {LABELS_FILE} aren't in Gmail"] if missing else []),
        *(
            [f"problem: {cut_short} labels have too much mail to read it all, so counts are off"]
            if cut_short
            else []
        ),
    ]


def _summary(result: Comparison, several: int) -> list[str]:
    both = result.agreed + sum(d.count for d in result.disagreements)
    share = "" if result.agreement is None else f" ({result.agreement:.0%})"
    return [
        f"given a category by both: {both}",
        f"agreed: {result.agreed}{share}",
        *(
            f"  {d.ours.value} here, {d.theirs.value} there: {d.count}"
            for d in result.disagreements
        ),
        f"unsure here: {result.unsure}",
        f"no category there: {result.not_compared - several}",
        f"more than one category there: {several}",
    ]


def _write_disagreements(
    path: Path,
    ours: Mapping[str, Decision],
    theirs: Mapping[str, Category],
    missed: set[str],
) -> None:
    """Every one of them, with a link, so that the user can judge who was right."""
    lines = ["The links open the first Google account that the browser is signed in to.\n"]
    for message_id, decision in ours.items():
        mine, other = decision.verdict.category, theirs.get(message_id)
        notes = []
        if mine and other and mine is not other:
            notes.append(f"{mine.value} here, {other.value} there")
        if message_id in missed:
            notes.append("needs a reply there, not here")
        if notes:
            link = f"https://mail.google.com/mail/u/0/#all/{message_id}"
            lines.append(f"{'; '.join(notes)}\t{decision.sender}\t{link}\n")
    path.write_text("".join(lines), encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare with the labels in Gmail.")
    parser.add_argument("--data", required=True, type=Path, help="the sorter's private folder")
    args = parser.parse_args(argv)
    try:
        check_data_folder(args.data)
        print("\n".join(compare_once(args.data, Gmail(args.data / SIGN_IN_FILE))))
    except (SetupError, GmailError) as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
