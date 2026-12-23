"""How often the sorter agrees with another one, as counts only.

Used while the sorter runs beside the paid service. The result carries no
sender, subject or message id, so it is the part that may leave the PC.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict

from personal_assistant_agent.mail.rules import Category, Verdict


class Disagreement(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ours: Category
    theirs: Category
    count: int


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    agreed: int
    unsure: int
    not_compared: int  # sorted by only one of the two
    disagreements: tuple[Disagreement, ...]  # most frequent first

    @property
    def agreement(self) -> float | None:
        """Share agreed, among mail that both gave a category. None with none."""
        both = self.agreed + sum(d.count for d in self.disagreements)
        return self.agreed / both if both else None


def compare(ours: Mapping[str, Verdict], theirs: Mapping[str, Category]) -> Comparison:
    """Compare two sorters by message id."""
    agreed = unsure = 0
    differ: Counter[tuple[Category, Category]] = Counter()
    for message_id in ours.keys() & theirs.keys():
        mine, other = ours[message_id].category, theirs[message_id]
        if mine is None:
            unsure += 1
        elif mine is other:
            agreed += 1
        else:
            differ[mine, other] += 1
    ranked = sorted(differ.items(), key=lambda item: (-item[1], item[0][0].value, item[0][1].value))
    return Comparison(
        agreed=agreed,
        unsure=unsure,
        not_compared=len(ours.keys() ^ theirs.keys()),
        disagreements=tuple(Disagreement(ours=a, theirs=b, count=n) for (a, b), n in ranked),
    )
