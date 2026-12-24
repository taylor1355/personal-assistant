"""Try a local model on made-up mail, before it sees any real mail.

    uv run --project agent python -m personal_assistant_agent.mail.check_model --model NAME

Every email comes from ``samples.yaml`` and is invented, so the whole output
may be shared. It answers three questions: does the model keep to the format,
how often is it right, and is it ever sure and wrong? The last one matters
most, because sure answers turn into rule proposals.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Annotated

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from personal_assistant_agent.mail.kinds import Kind
from personal_assistant_agent.mail.local_model import DEFAULT_URL, LocalModel, LocalModelError
from personal_assistant_agent.mail.message import MailMessage, UnsubscribeKind
from personal_assistant_agent.mail.rules import Category, Confidence, Verdict

SAMPLES_PATH = Path(__file__).with_name("samples.yaml")


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    sender: str
    subject: str
    text: str
    category: Category
    needs_reply: bool
    # Only the survey uses it, to show which kinds have no made-up email.
    kind: Kind | None = None

    def as_message(self) -> MailMessage:
        return MailMessage(
            message_id=self.name,
            sender=self.sender,
            authenticated=True,
            unsubscribe=UnsubscribeKind.none,
            subject=self.subject,
            text=self.text,
        )


def load_samples(path: Path = SAMPLES_PATH) -> list[Sample]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return TypeAdapter(Annotated[list[Sample], Field(min_length=1)]).validate_python(data)


def report(
    samples: Sequence[Sample],
    read: Callable[[MailMessage], Verdict],
    clock: Callable[[], float] = time.perf_counter,
) -> list[str]:
    """Run every sample and describe the result, one line each."""
    right = replies_right = unsure = 0
    misses: list[str] = []
    reply_misses: list[str] = []
    sure_and_wrong = 0
    seconds: list[float] = []
    for sample in samples:
        start = clock()
        verdict = read(sample.as_message())
        seconds.append(clock() - start)
        if verdict.category is None:
            unsure += 1
            continue
        if verdict.needs_reply is sample.needs_reply:
            replies_right += 1
        else:
            # Missing one is worse than a false alarm, so say which it was.
            kind = "missed" if sample.needs_reply else "not needed"
            reply_misses.append(f"  {sample.name}: {kind}")
        if verdict.category is sample.category:
            right += 1
        else:
            sure = verdict.confidence is Confidence.high
            sure_and_wrong += sure
            misses.append(
                f"  {sample.name}: {verdict.category.value} instead of {sample.category.value}"
                f" ({verdict.confidence.value} confidence)"
            )
    total = len(samples)
    return [
        f"category right: {right} of {total}",
        f"needs a reply right: {replies_right} of {total - unsure} answers",
        f"sure and wrong: {sure_and_wrong}",
        f"not in the format: {unsure}",
        f"seconds per email: first {seconds[0]:.1f}, slowest after that"
        f" {max(seconds[1:], default=0.0):.1f}",
        *(["wrong category:", *misses] if misses else []),
        *(["wrong about a reply:", *reply_misses] if reply_misses else []),
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Try a local model on made-up mail.")
    parser.add_argument("--model", required=True, help="Ollama model name, as `ollama list` has it")
    parser.add_argument("--url", default=DEFAULT_URL, help="Ollama's address on this PC")
    args = parser.parse_args(argv)
    try:
        model = LocalModel(args.model, args.url)
        model.check_local()
        print(f"{args.model} runs on this PC")
        print("\n".join(report(load_samples(), model.read)))
    except LocalModelError as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
