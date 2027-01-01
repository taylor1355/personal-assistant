"""Parsing one raw email, with made-up mail. Names and domains are invented."""
from __future__ import annotations

import pytest

from personal_assistant_agent.mail.message import (
    MAX_TEXT_CHARS,
    MailMessage,
    UnsubscribeKind,
    is_public_https,
    parse_message,
)

URL = "https://lists.shop.example/u/abc123"
AUTH = (
    "Authentication-Results: mx.google.com;\r\n"
    "       dkim=pass header.i=@shop.example header.s=k1 header.b=AbCd1234;\r\n"
    "       spf=pass (google.com: domain of x@shop.example; ok) smtp.mailfrom=shop.example;\r\n"
    "       dmarc=pass (p=NONE sp=NONE dis=NONE) header.from=shop.example\r\n"
)
SIGNED = (
    "DKIM-Signature: v=1; a=rsa-sha256; d=shop.example; s=k1;\r\n"
    "       h=from:subject:list-unsubscribe:\r\n        list-unsubscribe-post;\r\n"
    "       b=AbCd1234\r\n        ZZZZ\r\n"
)
ONE_CLICK = (
    f"List-Unsubscribe: <mailto:stop@shop.example>, <{URL}>\r\n"
    "List-Unsubscribe-Post: List-Unsubscribe=One-Click\r\n"
)
FROM = "From: The Shop <News@Shop.example>\r\n"


def parse(
    *headers: str, body: str | bytes = "Hello", kind: str = "text/plain; charset=utf-8"
) -> MailMessage:
    head = "".join(headers) + f"Content-Type: {kind}\r\n\r\n"
    raw = body if isinstance(body, bytes) else body.encode()
    return parse_message("m1", head.encode() + raw)


# --- sender and authentication ---


def test_parse_reads_sender_lowercased_and_authenticated():
    msg = parse(AUTH, FROM)
    assert (msg.sender, msg.sender_domain, msg.authenticated) == (
        "news@shop.example",
        "shop.example",
        True,
    )


@pytest.mark.parametrize(
    "header",
    [
        "",
        "From: a@shop.example, b@evil.example\r\n",
        "From: a@shop.example\r\nFrom: b@evil.example\r\n",
        "From: not an address\r\n",
        "From: @shop.example\r\n",
    ],
)
def test_parse_gives_no_sender_when_from_is_missing_or_ambiguous(header: str):
    msg = parse(AUTH, header)
    assert msg.sender == ""
    assert not msg.authenticated


def test_encoded_display_name_cannot_add_an_address():
    # The encoded name decodes to: ceo@shop.example,
    msg = parse("From: =?utf-8?b?Y2VvQHNob3AuZXhhbXBsZSw=?= <x@evil.example>\r\n")
    assert msg.sender == "x@evil.example"


@pytest.mark.parametrize(
    "auth",
    [
        "",
        # Another server's name on it: the sender wrote this one.
        AUTH.replace("mx.google.com", "mx.evil.example"),
        AUTH.replace("mx.google.com;", "mx.google.com.evil.example;"),
        AUTH.replace("dmarc=pass", "dmarc=fail"),
        # Passed, but for a different domain.
        AUTH.replace("header.from=shop.example", "header.from=evil.example"),
        # The pass is only inside a comment, nested or not.
        "Authentication-Results: mx.google.com; spf=none"
        " (x; dmarc=pass header.from=shop.example)\r\n",
        "Authentication-Results: mx.google.com; spf=none"
        " (x (y); dmarc=pass header.from=shop.example; z)\r\n",
    ],
)
def test_parse_is_not_authenticated_without_gmails_own_pass(auth: str):
    assert not parse(auth, FROM).authenticated


def test_forged_results_below_gmails_own_are_ignored():
    real = "Authentication-Results: mx.google.com; dmarc=fail header.from=shop.example\r\n"
    assert not parse(real, AUTH, FROM).authenticated


@pytest.mark.parametrize(
    ("signer", "expected"),
    [("shop.example", True), ("news.shop.example", False), ("workshop.example", False)],
)
def test_domain_without_dmarc_needs_a_matching_signature(signer: str, expected: bool):
    auth = f"Authentication-Results: mx.google.com; dkim=pass header.i=@{signer}\r\n"
    assert parse(auth, FROM).authenticated is expected


def test_subdomain_sender_matches_parent_signature():
    auth = "Authentication-Results: mx.google.com; dkim=pass header.d=shop.example\r\n"
    assert parse(auth, "From: a@mail.shop.example\r\n").authenticated


# --- unsubscribe ---


def test_one_click_needs_header_signature_and_https():
    msg = parse(AUTH, SIGNED, FROM, ONE_CLICK)
    assert msg.unsubscribe is UnsubscribeKind.one_click
    assert msg.unsubscribe_url == URL


@pytest.mark.parametrize(
    "headers",
    [
        # Not signed, signed by someone unverified, or without the Post header signed.
        (AUTH, FROM, ONE_CLICK),
        (AUTH, SIGNED.replace("d=shop.example", "d=evil.example"), FROM, ONE_CLICK),
        (AUTH, SIGNED.replace("list-unsubscribe-post", "date"), FROM, ONE_CLICK),
        (AUTH.replace("dkim=pass", "dkim=fail"), SIGNED, FROM, ONE_CLICK),
        # Gmail doesn't say which signature passed, or names another one.
        (AUTH.replace("header.b=AbCd1234", ""), SIGNED, FROM, ONE_CLICK),
        (AUTH.replace("AbCd1234", "abcd1234"), SIGNED, FROM, ONE_CLICK),
        # No Post header, a wrong one, or two of either.
        (AUTH, SIGNED, FROM, ONE_CLICK.split("\r\n")[0] + "\r\n"),
        (AUTH, SIGNED, FROM, ONE_CLICK.replace("=One-Click", "=Yes")),
        (AUTH, SIGNED, FROM, ONE_CLICK, "List-Unsubscribe: <https://evil.example/>\r\n"),
        (AUTH, SIGNED, FROM, ONE_CLICK, "List-Unsubscribe-Post: x\r\n"),
        # Nothing to POST to, or more than one place.
        (AUTH, SIGNED, FROM, ONE_CLICK.replace("https", "http")),
        (AUTH, SIGNED, FROM, ONE_CLICK.replace("mailto:stop@", "https://")),
        (AUTH, SIGNED, FROM, ONE_CLICK.replace("lists.shop.example", "192.168.1.1")),
    ],
)
def test_unsubscribe_is_by_hand_when_any_condition_fails(headers: tuple[str, ...]):
    msg = parse(*headers)
    assert msg.unsubscribe is UnsubscribeKind.by_hand
    assert msg.unsubscribe_url is None


def test_one_click_accepts_a_signature_that_names_a_subdomain():
    auth = AUTH.replace("header.i=@shop.example", "header.i=@news.shop.example")
    assert parse(auth, SIGNED, FROM, ONE_CLICK).unsubscribe is UnsubscribeKind.one_click


@pytest.mark.parametrize("forged_start", ["FAKE0000", "AbCd1234"])
def test_forged_second_signature_cannot_vouch_for_an_added_link(forged_start: str):
    """A real message, replayed with a link and a signature that never verified."""
    real = "DKIM-Signature: v=1; d=shop.example; h=from:subject; b=AbCd1234YYYY\r\n"
    forged = SIGNED.replace("AbCd1234", forged_start)
    link = ONE_CLICK.replace("lists.shop.example", "evil.example")
    auth = AUTH.replace(
        "       spf=pass",
        f"       dkim=fail header.i=@shop.example header.b={forged_start};\r\n       spf=pass",
    )
    for signatures in (real + forged, forged + real):
        msg = parse(auth, signatures, FROM, link)
        assert msg.authenticated
        assert msg.unsubscribe is UnsubscribeKind.by_hand


def test_unsubscribe_none_without_header():
    assert parse(AUTH, SIGNED, FROM).unsubscribe is UnsubscribeKind.none


@pytest.mark.parametrize(
    "url",
    [
        "http://shop.example/u",
        "https://localhost/u",
        "https://router/u",
        "https://nas.local/u",
        "https://nas.local./u",
        "https://printer.home.arpa/u",
        "https://127.0.0.1/u",
        "https://127.1/u",
        "https://2130706433/u",
        "https://1.0x7f/u",
        "https://[::1]/u",
        "https://[broken/u",
        "https://shop.example:8443/u",
        "https://shop.example:99999/u",
        "https://user@shop.example/u",
        "https://shop.example\\@router.lan/u",
        "https://shop.example/a b",
        "https:///u",
    ],
)
def test_url_that_could_reach_the_home_network_is_refused(url: str):
    assert not is_public_https(url)


@pytest.mark.parametrize("url", [URL, "https://shop.example:443/u?t=1", "https://SHOP.example./"])
def test_ordinary_https_url_is_accepted(url: str):
    assert is_public_https(url)


# --- subject and text ---


def test_subject_is_decoded_and_survives_a_made_up_charset():
    assert parse("Subject: =?utf-8?q?Caf=C3=A9?=\r\n").subject == "Café"
    assert "abc" in parse("Subject: =?nonsense?q?abc?=\r\n").subject


def test_text_prefers_plain_and_drops_invisible_characters():
    body = (
        "--b\r\nContent-Type: text/html\r\n\r\n<p>rich</p>\r\n"
        "--b\r\nContent-Type: text/plain; charset=utf-8\r\n\r\npl\u200bain   text"
        "\r\n\r\n\r\nend\r\n"
        "--b\r\nContent-Type: text/plain\r\nContent-Disposition: attachment\r\n\r\nattached\r\n"
        '--b\r\nContent-Type: text/plain; name="notes.txt"\r\n\r\nnamed\r\n--b--\r\n'
    )
    assert parse(body=body, kind="multipart/mixed; boundary=b").text == "plain text\nend"


def test_html_only_mail_keeps_visible_text_without_scripts_or_links():
    html = (
        "<html><head><title>t</title><style>p{color:red}</style></head><body><p>Hi&nbsp;there</p>"
        '<script>steal()</script><a href="https://evil.example/x">Click</a></body></html>'
    )
    assert parse(body=html, kind="text/html").text == "Hi there\nClick"


STYLES = "<style>" + ".row { margin: 0; padding: 0; }" * 300 + "</style>"


@pytest.mark.parametrize(
    "start", ["<!doctype html><html>", "<HTML lang='en'>", "<?xml version='1'?>\n<html>"]
)
def test_page_source_in_the_plain_part_is_read_as_a_page(start: str):
    page = f"{start}<head>{STYLES}</head><body><p>Your summary is ready.</p></body></html>"
    assert parse(body=page).text == "Your summary is ready."


def test_plain_mail_about_html_is_left_alone():
    text = "Use <b>bold</b> here. <html> goes at the top."
    assert parse(body=text).text == text
    assert parse(body="<html>").text == "<html>", "better than nothing"


def text_of_both(plain: str, html: str) -> str:
    body = (
        f"--b\r\nContent-Type: text/plain\r\n\r\n{plain}\r\n"
        f"--b\r\nContent-Type: text/html\r\n\r\n{html}\r\n--b--\r\n"
    )
    return parse(body=body, kind="multipart/alternative; boundary=b").text


def test_html_is_read_when_the_plain_part_leaves_the_message_out():
    offer = "Standing desks from $199 this week. " * 20
    links = " ".join(f"https://click.desknook.example/{i}?u={'x' * 400}" for i in range(2))
    for plain in ("Leave this list | Policy", f"Leave this list {links}"):
        assert text_of_both(plain, offer).startswith("Standing desks"), plain
    assert text_of_both("See you at 6", "<p>See you at <b>6</b>!</p>") == "See you at 6"


def test_long_links_are_cut_to_their_host():
    long = f"https://click.shop.example/ls?upn={'x' * 900}"
    body = "\r\n".join([f"Look ({long})"] * 10 + ["The point. https://shop.example/help"])
    text = parse(body=body).text
    assert text.count("Look (https://click.shop.example/...)") == 10
    assert text.endswith("The point. https://shop.example/help")
    hidden = f"https://bank.example@evil.example/{'x' * 90}"
    assert parse(body=hidden).text == "https://bank.example@evil.example/..."
    padded = parse(body=f"https://accounts.bank.example.{'a' * 300}.evil.example/login").text
    assert padded.endswith("a.evil.example/...") and "bank.example" not in padded


def test_unclosed_head_does_not_hide_the_message():
    assert parse(body="<head><body>Hello", kind="text/html").text == "Hello"


def test_broken_html_still_gives_text():
    assert "Hello" in parse(body="<![bogus[ <p>Hello</p>", kind="text/html").text


def test_text_is_capped():
    assert len(parse(body="word " * 5000).text) == MAX_TEXT_CHARS


@pytest.mark.parametrize("charset", ["nonsense", "idna", '"x\x00"'])
def test_text_with_an_unusable_charset_is_read_as_utf8(charset: str):
    assert parse(body=b"caf\xc3\xa9", kind=f"text/plain; charset={charset}").text == "café"


def test_empty_and_binary_input_do_not_raise():
    assert parse_message("m", b"").text == ""
    assert parse_message("m", bytes(range(256)) * 4).sender == ""


def test_repr_leaks_no_private_text():
    shown = repr(parse(AUTH, SIGNED, FROM, ONE_CLICK, "Subject: secret-s\r\n", body="secret-b"))
    assert "secret" not in shown
    assert "abc123" not in shown
