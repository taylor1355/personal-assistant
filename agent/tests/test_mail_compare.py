"""Comparing two sorters, as counts."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from personal_assistant_agent.mail.compare import Comparison, compare
from personal_assistant_agent.mail.rules import UNSURE, Category, Confidence, Source, Verdict


def verdict(category: Category = Category.newsletter) -> Verdict:
    return Verdict(
        category=category,
        needs_reply=False,
        confidence=Confidence.high,
        source=Source.model,
    )


def test_compare_reports_counts_without_ids():
    ours = {
        "a": verdict(Category.newsletter),
        "b": verdict(Category.marketing),
        "c": verdict(Category.marketing),
        "d": UNSURE,
        "only-ours": verdict(),
    }
    theirs = {
        "a": Category.newsletter,
        "b": Category.newsletter,
        "c": Category.newsletter,
        "d": Category.receipt,
        "only-theirs": Category.other,
    }
    result = compare(ours, theirs)
    assert (result.agreed, result.unsure, result.not_compared) == (1, 1, 2)
    assert [d.model_dump(mode="json") for d in result.disagreements] == [
        {"ours": "marketing", "theirs": "newsletter", "count": 2}
    ]
    # The part that may leave the PC names no message.
    assert "only-" not in result.model_dump_json()
    assert result.agreement == pytest.approx(1 / 3)


def test_compare_nothing_in_common_has_no_agreement():
    assert compare({}, {"a": Category.other}).agreement is None


def test_comparison_rejects_unknown_fields():
    """This is what may leave the PC, so nothing extra can ride along."""
    with pytest.raises(ValidationError):
        Comparison.model_validate({**compare({}, {}).model_dump(), "senders": ["x"]})
