"""The form of made-up mail."""
from __future__ import annotations

import pytest

from personal_assistant_agent.mail.message import MAX_TEXT_CHARS, parse_message
from personal_assistant_agent.mail.shape import (
    Language,
    Length,
    Shape,
    language_of,
    length_of,
    shape_of,
)

ENGLISH = "This is for you and the others, with all that we have."


def shape(raw: str) -> Shape:
    data = raw.encode()
    return shape_of(data, parse_message("1", data))


def multipart(*parts: str, kind: str = "alternative") -> str:
    body = "".join(f"--b\n{part}\n" for part in parts)
    return f"From: a@x.example\nContent-Type: multipart/{kind}; boundary=b\n\n{body}--b--\n"


def test_plain_mail_from_a_person():
    found = shape(f"From: a@x.example\nSubject: Re: Hi\nIn-Reply-To: <1@x>\n\n{ENGLISH}")
    assert found.length is Length.short
    assert found.language is Language.english
    assert (found.plain_part, found.html_part, found.thin_plain) == (True, False, False)
    assert found.in_conversation
    assert not (found.automated or found.calendar_file or found.attachment or found.one_click)


def test_a_plain_part_that_leaves_the_message_out():
    plain = "Content-Type: text/plain\n\nView this in your browser."
    html = f"Content-Type: text/html\n\n<p>{ENGLISH * 20}</p>"
    assert shape(multipart(plain, html)).thin_plain
    assert not shape(multipart(html)).thin_plain, "without a plain part, the HTML is read"
    assert not shape(multipart(plain, "Content-Type: text/html\n\n<p>Short</p>")).thin_plain


def test_calendar_files_and_attachments_are_told_apart():
    invite = shape(multipart("Content-Type: text/calendar; method=REQUEST\n\nBEGIN:VCALENDAR"))
    assert (invite.calendar_file, invite.attachment) == (True, False)
    pdf = 'Content-Type: application/pdf\nContent-Disposition: attachment; filename="a.pdf"\n\nx'
    logo = 'Content-Type: image/png\nContent-Disposition: inline; filename="a.png"\n\nx'
    assert shape(multipart(pdf, kind="mixed")).attachment
    assert not shape(multipart(logo, kind="mixed")).attachment


@pytest.mark.parametrize(
    "header",
    [
        "List-Id: <a.x.example>",
        "List-Unsubscribe: <mailto:a@x.example>",
        "Precedence: Bulk",
        "Auto-Submitted: auto-generated",
    ],
)
def test_automated_by_header(header: str):
    assert shape(f"From: a@x.example\n{header}\n\nHi").automated


@pytest.mark.parametrize(
    ("sender", "automated"),
    [
        ("no-reply@x.example", True),
        ("do_not_reply@x.example", True),
        ("notifications@x.example", True),
        ("norma@x.example", False),
        ("sam@noreply.example", False),
    ],
)
def test_automated_by_address(sender: str, automated: bool):
    assert shape(f"From: {sender}\nAuto-Submitted: no\n\nHi").automated is automated


@pytest.mark.parametrize(
    ("chars", "length"),
    [
        (0, Length.none),
        (499, Length.short),
        (500, Length.medium),
        (2000, Length.long),
        (MAX_TEXT_CHARS, Length.cut),
    ],
)
def test_length(chars: int, length: Length):
    assert length_of("x" * chars) is length


@pytest.mark.parametrize(
    ("text", "language"),
    [
        (ENGLISH, Language.english),
        ("Mi madre pregunta si vienes a comer con los niños para que las vea.", Language.another),
        ("Wir sind nicht da und das ist die Adresse.", Language.another),
        ("Привет, как дела?", Language.another),
        ("Code: 123456", Language.unclear),
        ("", Language.unclear),
    ],
)
def test_language(text: str, language: Language):
    assert language_of(text) is language
