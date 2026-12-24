"""The form of a message, apart from what it says: length, parts, language.

The made-up test is short plain text. Real mail often isn't, and the parser and
the model may do worse on it. Nothing here keeps any text.
"""
from __future__ import annotations

import re
from email import policy
from email.message import Message
from email.parser import BytesParser
from enum import Enum

from pydantic import BaseModel, ConfigDict

from personal_assistant_agent.mail.message import (
    MAX_TEXT_CHARS,
    MailMessage,
    UnsubscribeKind,
    body_parts,
    html_text,
)

# "Your mail program can't show this message" is a plain part that says nothing.
_THIN_FACTOR = 5
_FULL_HTML_CHARS = 500

_BULK_PRECEDENCE = frozenset({"bulk", "junk", "list"})
_MACHINE_ADDRESS = re.compile(r"no[-_.]?reply|do[-_.]?not[-_.]?reply|notifications?|mailer")

# Enough common words to tell English from the rest. Fewer matches than this say nothing.
_MIN_COMMON_WORDS = 3
_ENGLISH = frozenset("the and you your for with this that are have from our will not can".split())
_ELSEWHERE = frozenset(
    "que los las una por para con del está und der die das ist nicht mit les des est vous pour"
    " dans une avec il di che per non sono het een van niet não uma você och att det".split()
)


class Length(str, Enum):  # noqa: UP042 (same choice as models.Action)
    none = "no text"
    short = "under 500 characters"
    medium = "500 to 2,000"
    long = "2,000 or more"
    cut = "cut off by the sorter"


class Language(str, Enum):  # noqa: UP042
    english = "English"
    another = "another language"
    unclear = "too short to tell"


class Shape(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    length: Length
    language: Language
    plain_part: bool
    html_part: bool
    thin_plain: bool  # the sorter read a plain part that says far less than the HTML
    in_conversation: bool
    automated: bool
    calendar_file: bool
    attachment: bool
    authenticated: bool
    one_click: bool


def shape_of(raw: bytes, message: MailMessage) -> Shape:
    msg = BytesParser(policy=policy.compat32).parsebytes(raw)
    plain, html = body_parts(msg)
    seen = html_text(html)
    names = [(p.get_content_type(), (p.get_filename() or "").lower()) for p in msg.walk()]
    calendar = [kind == "text/calendar" or name.endswith(".ics") for kind, name in names]
    return Shape(
        length=length_of(message.text),
        language=language_of(message.text),
        plain_part=bool(plain),
        html_part=bool(seen),
        thin_plain=0 < len(plain) * _THIN_FACTOR < len(seen) and len(seen) >= _FULL_HTML_CHARS,
        in_conversation="In-Reply-To" in msg or "References" in msg,
        automated=_is_automated(msg, message.sender),
        calendar_file=any(calendar),
        attachment=any(
            name and not is_calendar and not kind.startswith("image/")
            for (kind, name), is_calendar in zip(names, calendar, strict=True)
        ),
        authenticated=message.authenticated,
        one_click=message.unsubscribe is UnsubscribeKind.one_click,
    )


def length_of(text: str) -> Length:
    if not text:
        return Length.none
    if len(text) >= MAX_TEXT_CHARS:
        return Length.cut
    if len(text) >= 2000:
        return Length.long
    return Length.medium if len(text) >= 500 else Length.short


def language_of(text: str) -> Language:
    letters = [c for c in text if c.isalpha()]
    if sum(c > "\u024f" for c in letters) * 2 > len(letters):
        return Language.another  # not written in Latin letters
    words = re.findall(r"[^\W\d_]+", text.lower())
    english = sum(w in _ENGLISH for w in words)
    elsewhere = sum(w in _ELSEWHERE for w in words)
    if max(english, elsewhere) < _MIN_COMMON_WORDS:
        return Language.unclear
    return Language.english if english >= elsewhere else Language.another


def _is_automated(msg: Message, sender: str) -> bool:
    """Sent to a list or by a machine, going by the headers that such mail carries."""
    if "List-Id" in msg or "List-Unsubscribe" in msg:
        return True
    if str(msg.get("Precedence", "")).strip().lower() in _BULK_PRECEDENCE:
        return True
    if str(msg.get("Auto-Submitted", "no")).strip().lower() != "no":
        return True
    return bool(_MACHINE_ADDRESS.search(sender.partition("@")[0]))
