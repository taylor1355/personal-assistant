"""The survey's result, as lines that may leave the PC.

Two rules decide what is printed:

- Numbers that describe the mail are rounded to 5, and 1 to 4 becomes "under 5".
  Properties are only crossed with the sorter's category, never with each other,
  because a cell like "personal mail in another language" can come down to one person.
- Numbers that grade a sorter are exact, and so is how much mail it was graded
  on. They name only the sorter's own categories and kinds, the same for everyone.
"""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from enum import Enum
from statistics import median

from personal_assistant_agent.mail.check_model import Sample, load_samples
from personal_assistant_agent.mail.compare import compare
from personal_assistant_agent.mail.kinds import Kind
from personal_assistant_agent.mail.rules import RULE_CATEGORIES, Category, Confidence, Verdict
from personal_assistant_agent.mail.shape import Language, Length, language_of, length_of
from personal_assistant_agent.mail.survey_store import Judgment, Plan, Reading, SurveyStore

UNSURE_NAME = "unsure"
_ROUND_TO = 5
_TOP_SENDERS = 10
# A sender seen this often shows whether the sorter is steady about them.
_REGULAR = 3
# 95% of a bell curve lies within this many standard deviations.
_Z = 1.96
# Where a wrong answer hides mail: rules, unsubscribes and spam marks act on these.
_PUT_ASIDE = RULE_CATEGORIES | {Category.cold_email}


def survey_lines(store: SurveyStore, plan: Plan, model: str) -> list[str]:
    readings = store.readings(model)
    drawn = [readings[m] for m in plan.drawn if m in readings]
    answered = [readings[m] for m in plan.answered if m in readings]
    if not drawn:
        return ["nothing has been read yet"]
    lines = [
        f"model: {model}",
        f"received: {'about' if plan.all_listed else 'more than'} {about(plan.received)} messages",
        f"read: {len(drawn)} of them, picked at random",
        f"counts about the mail are rounded to {_ROUND_TO}",
        "",
        *_categories(drawn),
        *_answers(drawn, answered),
        *_service_lines(plan, drawn),
    ]
    if model == plan.model:
        lines += ["", *_kinds(drawn), "", *_form(drawn), "", *_senders(drawn)]
    groups = {m: r.verdict.category for m, r in store.readings(plan.model).items()}
    group_sizes = Counter(groups[m] for m in plan.drawn if m in groups)
    judged = judged_lines(store.judgments(), readings, group_sizes, by_group=model == plan.model)
    return [*lines, "", *judged]


# --- what the mail is like ---------------------------------------------------


def _rounded(count: int) -> int:
    """To the nearest 5, and 0 for anything below 5."""
    return 0 if count < _ROUND_TO else _ROUND_TO * ((count + _ROUND_TO // 2) // _ROUND_TO)


def about(count: int) -> str:
    if count == 0:
        return "none"
    return f"{_rounded(count):,}" if _rounded(count) else f"under {_ROUND_TO}"


def _share(count: int, total: int) -> str:
    """A rounded count with its share. The share is of the rounded count, so it tells no more."""
    rounded = _rounded(count)
    if not rounded:
        return about(count)
    return f"{rounded:,} ({min(rounded / total, 1):.0%})"


def _name(value: Enum | None, missing: str) -> str:
    return missing if value is None else str(value.value)


def _table(
    title: str, found: Iterable[Enum | None], test: Iterable[Enum | None], missing: str
) -> list[str]:
    """Most frequent first, with how many made-up emails there are of each."""
    mail = Counter(_name(value, missing) for value in found)
    made_up = Counter(_name(value, missing) for value in test)
    total = mail.total()
    # Sorted by the printed number, so that the order tells no more than that either.
    names = sorted(mail, key=lambda name: (-_rounded(mail[name]), name))
    unseen = sorted(made_up.keys() - mail.keys())
    return [
        f"{title} (your mail | made-up test):",
        *(f"  {name}: {_share(mail[name], total)} | {made_up[name]}" for name in names),
        *(f"  {name}: none | {made_up[name]}" for name in unseen),
    ]


def _categories(drawn: Sequence[Reading]) -> list[str]:
    test = [sample.category for sample in load_samples()]
    return _table("category", (r.verdict.category for r in drawn), test, UNSURE_NAME)


def _kinds(drawn: Sequence[Reading]) -> list[str]:
    test = [sample.kind for sample in load_samples()]
    seen = {r.kind for r in drawn} | set(test)
    neither = [kind.value for kind in Kind if kind not in seen]
    return [
        *_table("kind", (r.kind for r in drawn), test, "no answer"),
        *([f"  in neither: {', '.join(neither)}"] if neither else []),
    ]


def _form(drawn: Sequence[Reading]) -> list[str]:
    samples: list[Sample] = load_samples()
    shapes = [r.shape for r in drawn]
    total = len(shapes)
    lengths: list[Length] = [length_of(s.text) for s in samples]
    languages: list[Language] = [language_of(s.text) for s in samples]
    traits = {
        "HTML only": sum(s.html_part and not s.plain_part for s in shapes),
        "plain text that leaves most of the HTML out": sum(s.thin_plain for s in shapes),
        "part of a conversation": sum(s.in_conversation for s in shapes),
        "sent to a list or by a machine": sum(s.automated for s in shapes),
        "with a calendar file": sum(s.calendar_file for s in shapes),
        "with an attachment": sum(s.attachment for s in shapes),
        "from a sender Gmail confirmed": sum(s.authenticated for s in shapes),
        "with a one-click unsubscribe": sum(s.one_click for s in shapes),
    }
    calendar = [r for r in drawn if r.shape.calendar_file]
    as_calendar = sum(r.verdict.category is Category.calendar for r in calendar)
    return [
        *_table("length", (s.length for s in shapes), lengths, ""),
        *_table("language", (s.language for s in shapes), languages, ""),
        "form (the made-up test skips the parser, so it covers none of this):",
        *(f"  {name}: {_share(count, total)}" for name, count in traits.items()),
        *(
            [f"  of the mail with a calendar file, sorted as calendar: {about(as_calendar)}"]
            if len(calendar) >= _ROUND_TO
            else []
        ),
    ]


def _senders(drawn: Sequence[Reading]) -> list[str]:
    known = [r for r in drawn if r.sender]
    seen = Counter(r.sender for r in known)
    top = sum(count for _, count in seen.most_common(_TOP_SENDERS))
    regular = {sender for sender, count in seen.items() if count >= _REGULAR}
    given: dict[str, set[Category | None]] = {}
    for reading in known:
        given.setdefault(reading.sender, set()).add(reading.verdict.category)
    unsteady = sum(len(given[sender]) > 1 for sender in regular)
    return [
        "senders:",
        f"  mail from the {_TOP_SENDERS} most frequent: {_share(top, len(drawn))}",
        "  mail from senders seen once:"
        f" {_share(sum(n == 1 for n in seen.values()), len(drawn))}",
        f"  seen {_REGULAR} times or more: {about(len(regular))},"
        f" of which given more than one category: {about(unsteady)}",
    ]


# --- how the sorter does without the user's judgment -------------------------


def _answers(drawn: Sequence[Reading], answered: Sequence[Reading]) -> list[str]:
    sure = Counter(r.verdict.confidence for r in drawn if r.verdict.category)
    seconds = [r.seconds for r in drawn]
    needed = sum(r.verdict.needs_reply for r in answered)
    aside = sum(_hides(r.verdict) for r in answered)
    return [
        "confidence: " + ", ".join(f"{c.value} {about(sure[c])}" for c in Confidence),
        f"said to need a reply: {_share(sum(r.verdict.needs_reply for r in drawn), len(drawn))}",
        f"mail you answered: {len(answered)} read, {needed} of them said to need a reply,"
        f" {aside} put aside",
        f"seconds per email: typical {median(seconds):.1f}, slowest {max(seconds):.1f}",
    ]


def _hides(verdict: Verdict) -> bool:
    return verdict.category in _PUT_ASIDE and not verdict.needs_reply


def _service_lines(plan: Plan, drawn: Sequence[Reading]) -> list[str]:
    if not plan.labels:
        return ["", "your current service: none of its labels says what it stands for"]
    given = Counter({category.value: n for category, n in plan.service.items()})
    none = plan.received - given.total() - plan.service_several
    counts = [*given.most_common(), ("several", plan.service_several), ("no category", none)]
    theirs = {r.message_id: c for r in drawn if (c := r.service_category)}
    result = compare({r.message_id: r.verdict for r in drawn}, theirs)
    both = result.agreed + sum(d.count for d in result.disagreements)
    rarer = sum(d.count for d in result.disagreements if d.count < _ROUND_TO)
    return [
        "",
        "your current service, over all mail received:",
        *(f"  {name}: {_share(count, plan.received)}" for name, count in counts),
        f"it agrees with this model on {result.agreed} of {both}",
        # Rounded like the mail itself, because it says two things about one message.
        *(
            f"  {d.ours.value} here, {d.theirs.value} there: {about(d.count)}"
            for d in result.disagreements
            if d.count >= _ROUND_TO
        ),
        *([f"  in rarer ways: {about(rarer)}"] if rarer else []),
    ]


# --- how the sorter does by the user's judgment ------------------------------


def likely_range(right: int, total: int) -> tuple[float, float]:
    """Where the true share probably lies, 19 times out of 20 (Wilson's interval)."""
    share, z2 = right / total, _Z * _Z
    middle = (share + z2 / (2 * total)) / (1 + z2 / total)
    spread = math.sqrt(share * (1 - share) / total + z2 / (4 * total * total))
    spread *= _Z / (1 + z2 / total)
    return max(middle - spread, 0.0), min(middle + spread, 1.0)


def overall(
    right: Mapping[Category | None, tuple[int, int]], sizes: Mapping[Category | None, int]
) -> tuple[float, float, float]:
    """The share right over all mail, and where it probably lies.

    As many messages are judged from a rare category as from a frequent one. So
    each category counts by its size in the random sample, not by how many of
    its messages were judged. ``right`` holds right and judged for each one.
    """
    total = sum(sizes[group] for group in right)
    share = variance = 0.0
    for group, (hits, judged) in right.items():
        weight = sizes[group] / total
        share += weight * hits / judged
        # One made-up hit and miss each: ten out of ten doesn't mean never wrong.
        smoothed = (hits + 1) / (judged + 2)
        variance += weight * weight * smoothed * (1 - smoothed) / judged
    spread = _Z * math.sqrt(variance)
    return share, max(share - spread, 0.0), min(share + spread, 1.0)


def judged_lines(
    judgments: Mapping[str, Judgment],
    readings: Mapping[str, Reading],
    group_sizes: Mapping[Category | None, int],
    by_group: bool,
) -> list[str]:
    pairs = [
        (judgment, readings[m])
        for m, judgment in judgments.items()
        if judgment.category and m in readings
    ]
    if not pairs:
        return ["by your judgment: nothing judged yet"]
    passed = sum(judgment.category is None for judgment in judgments.values())
    right: dict[Category | None, tuple[int, int]] = {}
    for judgment, reading in pairs:
        hits, judged = right.get(judgment.group, (0, 0))
        hit = judgment.allows(reading.verdict.category)
        right[judgment.group] = (hits + hit, judged + 1)
    share, low, high = overall(right, group_sizes)
    missing = [group for group, size in group_sizes.items() if size and group not in right]
    over = "the categories judged so far" if missing else "all mail"
    return [
        f"by your judgment: {len(pairs)} judged, {passed} passed",
        f"  right over {over}: about {share:.0%}, likely {low:.0%} to {high:.0%}",
        *(_group_lines(right) if by_group else []),
        *([f"  not judged yet: {_names(missing)}"] if missing else []),
        *_wrong(pairs),
        *_both_fit(judgment for judgment, _ in pairs),
        *_costs(pairs),
        *_service_right(pairs),
    ]


def _names(groups: Collection[Category | None]) -> str:
    return ", ".join(sorted(_name(group, UNSURE_NAME) for group in groups))


def _group_lines(right: Mapping[Category | None, tuple[int, int]]) -> list[str]:
    lines = []
    for group, (hits, judged) in sorted(right.items(), key=lambda i: _name(i[0], UNSURE_NAME)):
        if group is None:
            continue  # "unsure" is never the right category
        low, high = likely_range(hits, judged)
        lines.append(
            f"  sorted as {group.value}: {hits} of {judged} right, likely {low:.0%} to {high:.0%}"
        )
    return lines


def _wrong(pairs: Sequence[tuple[Judgment, Reading]]) -> list[str]:
    wrong = [(j, r) for j, r in pairs if not j.allows(r.verdict.category)]
    sure = sum(r.verdict.category is not None and _is_sure(r) for _, r in wrong)
    mixed = Counter(
        f"{_name(r.verdict.category, UNSURE_NAME)} instead of {_name(j.category, '')}"
        for j, r in wrong
    )
    kinds = Counter(r.kind.value for _, r in wrong if r.kind)
    return [
        f"  wrong: {len(wrong)}, of which sure: {sure}",
        *(f"    {what}: {count}" for what, count in mixed.most_common()),
        *(
            ["  kinds it got wrong: " + ", ".join(f"{k} {n}" for k, n in kinds.most_common())]
            if kinds
            else []
        ),
    ]


def _is_sure(reading: Reading) -> bool:
    return reading.verdict.confidence is Confidence.high


def _both_fit(judgments: Iterable[Judgment]) -> list[str]:
    """Pairs of categories whose descriptions overlap, whichever one was picked."""
    overlaps = Counter(
        " and ".join(sorted((j.category.value, j.also.value)))
        for j in judgments
        if j.category and j.also
    )
    return [f"  both fit: {pair}: {count}" for pair, count in overlaps.most_common()]


def _costs(pairs: Sequence[tuple[Judgment, Reading]]) -> list[str]:
    reply = [(j, r) for j, r in pairs if j.needs_reply]
    missed = sum(not r.verdict.needs_reply for _, r in reply)
    needless = sum(r.verdict.needs_reply for j, r in pairs if not j.needs_reply)
    action = [(j, r) for j, r in pairs if j.needs_action]
    hidden = sum(
        _hides(r.verdict) and (j.needs_reply or j.needs_action or j.category is Category.personal)
        for j, r in pairs
    )
    return [
        f"  needs a reply: {len(reply)}, of which missed: {missed}; said so needlessly: {needless}",
        f"  needs something done: {len(action)}",
        f"  mail that matters, put aside: {hidden}",
    ]


def _service_right(pairs: Sequence[tuple[Judgment, Reading]]) -> list[str]:
    """Both sorters on the same mail, so that neither had the easier part."""
    both = [(j, r, theirs) for j, r in pairs if (theirs := r.service_category)]
    if not both:
        return []
    ours = sum(j.allows(r.verdict.category) for j, r, _ in both)
    other = sum(j.allows(theirs) for j, _, theirs in both)
    return [
        f"  where your current service gave one category: it was right on {other} of {len(both)},"
        f" this model on {ours}"
    ]
