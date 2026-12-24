"""Find out why mail about a delivery gets the wrong category.

    uv run --project agent python -m personal_assistant_agent.mail.check_delivery --model NAME

``check_model`` showed a parcel notice sorted as a notification with high
confidence. Either the model misread it, or the category descriptions leave it
open. So this sorts a whole order's messages, with look-alikes that must not
become receipts, under the sorter's own descriptions and under more explicit
ones. The samples of ``check_model`` run too, to show what else would change.

All the mail is invented, so the whole output may be shared.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from personal_assistant_agent.mail.check_model import Sample, load_samples
from personal_assistant_agent.mail.local_model import (
    CATEGORY_MEANINGS,
    DEFAULT_URL,
    LocalModel,
    LocalModelError,
)
from personal_assistant_agent.mail.message import MailMessage
from personal_assistant_agent.mail.rules import Category, Verdict

DELIVERY_PATH = Path(__file__).with_name("delivery_samples.yaml")

# Says where the line runs between the two, without naming parcels or couriers.
EXPLICIT_MEANINGS: Mapping[Category, str] = {
    **CATEGORY_MEANINGS,
    Category.receipt: "about something the reader ordered, paid for or booked: a confirmation,"
    " an invoice, or news of its progress",
    Category.notification: "an automatic message from an account, app or service that isn't"
    " about an order, a payment or a booking",
}
WORDINGS = {"the sorter's wording": CATEGORY_MEANINGS, "explicit wording": EXPLICIT_MEANINGS}


def answers(samples: Sequence[Sample], read: Callable[[MailMessage], Verdict]) -> list[str]:
    """One line for the count, then one for each wrong or unsure answer."""
    lines = []
    for sample in samples:
        verdict = read(sample.as_message())
        if verdict.category is not sample.category:
            got = verdict.category.value if verdict.category else "unsure"
            lines.append(
                f"    {sample.name}: {got} instead of {sample.category.value}"
                f" ({verdict.confidence.value} confidence)"
            )
    return [f"{len(samples) - len(lines)} of {len(samples)}", *lines]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="See how a local model sorts delivery mail.")
    parser.add_argument("--model", required=True, help="Ollama model name, as `ollama list` has it")
    parser.add_argument("--url", default=DEFAULT_URL, help="Ollama's address on this PC")
    args = parser.parse_args(argv)
    sets = {"delivery mail": load_samples(DELIVERY_PATH), "the usual samples": load_samples()}
    try:
        for wording, meanings in WORDINGS.items():
            model = LocalModel(args.model, args.url, meanings=meanings)
            print(f"{args.model}, {wording}")
            for name, samples in sets.items():
                print(f"  {name}: " + "\n".join(answers(samples, model.read)), flush=True)
    except LocalModelError as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
