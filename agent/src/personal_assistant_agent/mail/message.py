"""Turn one raw email into the few fields the sorter needs.

Everything in a message is written by its sender, so nothing here trusts it
further than Gmail's own checks do. Two questions get a strict answer:

- ``authenticated``: did Gmail confirm that the From domain really sent this?
- ``unsubscribe``: does it offer the standard one-click unsubscribe (RFC 8058),
  with those headers covered by a signature that Gmail verified?

Both read only the first ``Authentication-Results`` header, and only when
Gmail's name is on it. Receivers add headers at the top, so a copy that the
sender put into the message sits below the real one.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from email import policy
from email.errors import HeaderParseError
from email.header import decode_header, make_header
from email.message import Message
from email.parser import BytesParser
from email.utils import getaddresses
from enum import Enum
from html.parser import HTMLParser
from urllib.parse import urlsplit

GMAIL_AUTHSERV_ID = "mx.google.com"
# About 1,500 tokens. Enough to sort by, and it keeps one long newsletter from
# filling the model's context.
MAX_TEXT_CHARS = 6000
MAX_SUBJECT_CHARS = 300
# HTML is parsed only up to here, so a huge message can't stall the sorter.
_MAX_HTML_CHARS = 200_000

# Gmail's own header is far shorter. The cap keeps comment removal cheap.
_MAX_AUTH_CHARS = 8000

_ONE_CLICK_VALUE = "list-unsubscribe=one-click"
_ONE_CLICK_HEADERS = frozenset({"list-unsubscribe", "list-unsubscribe-post"})
# Some senders put the source of their web page into the plain part.
_HTML_SOURCE = re.compile(
    r"(?:<\?xml[^>]*>\s*)?<(?:!doctype\s+html|html|head|body)\b", re.IGNORECASE
)
# A link, split around its host. Tracking links run to hundreds of characters.
_LINK = re.compile(
    r"(https?://)([^\s/?#<>\"'()\[\]]+)[^\s<>\"'()\[\]]*", re.IGNORECASE
)
_MAX_LINK_CHARS = 60
_MAX_HOST_CHARS = 100
# "Your mail program can't show this message" is a plain part that says nothing.
_THIN_FACTOR = 5
_FULL_HTML_CHARS = 500
# Zero-width and direction-changing characters, used to hide or reorder text.
_INVISIBLE = re.compile("[\u00ad\u034f\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
_COMMENT = re.compile(r"\([^()]*\)")
_PRIVATE_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".home.arpa")


class UnsubscribeKind(str, Enum):  # noqa: UP042 (same choice as models.Action)
    """How a message can be unsubscribed from."""

    one_click = "one_click"  # RFC 8058, verified: one POST, no page to open
    by_hand = "by_hand"  # a mailto or a web page: the user's own step
    none = "none"


@dataclass(frozen=True)
class MailMessage:
    """What the sorter knows about one message.

    ``subject``, ``text`` and ``unsubscribe_url`` are private and left out of
    ``repr``, so a message can't reach a log or a traceback by accident.
    """

    message_id: str
    sender: str  # bare lower-case address, "" when From is missing or ambiguous
    authenticated: bool
    unsubscribe: UnsubscribeKind
    subject: str = field(repr=False)
    text: str = field(repr=False)
    unsubscribe_url: str | None = field(default=None, repr=False)

    @property
    def sender_domain(self) -> str:
        return self.sender.rpartition("@")[2]


def parse_message(
    message_id: str, raw: bytes, authserv_id: str = GMAIL_AUTHSERV_ID
) -> MailMessage:
    """Parse one raw RFC 5322 message. Malformed mail yields empty fields, not errors.

    ``message_id`` is the mailbox's own id for the message, not the sender's
    ``Message-ID`` header, which anyone can repeat.
    """
    msg = BytesParser(policy=policy.compat32).parsebytes(raw)
    sender = _sender(msg)
    results = _auth_results(msg, authserv_id)
    kind, url = _unsubscribe(msg, results)
    return MailMessage(
        message_id=message_id,
        sender=sender,
        authenticated=bool(sender) and _domain_confirmed(results, sender.rpartition("@")[2]),
        unsubscribe=kind,
        subject=_squash(_header(msg, "Subject"))[:MAX_SUBJECT_CHARS],
        text=_body_text(msg)[:MAX_TEXT_CHARS],
        unsubscribe_url=url,
    )


# --- headers ---------------------------------------------------------------


def _header(msg: Message, name: str) -> str:
    """One header as text, with encoded words decoded where they can be."""
    return _decode(str(msg.get(name, "")))


def _decode(value: str) -> str:
    try:
        return str(make_header(decode_header(value)))
    except (HeaderParseError, LookupError, ValueError):
        # A made-up charset or broken encoding. The raw form is still usable.
        return value


def _sender(msg: Message) -> str:
    """The From address, or "" unless there is exactly one.

    Two From headers, or two addresses in one, let the address that is checked
    differ from the one that is shown.
    """
    headers = msg.get_all("From", [])
    if len(headers) != 1:
        return ""
    # Parsed before decoding: an encoded display name may decode to "a@b.com, x".
    addresses = [address for _, address in getaddresses([str(headers[0])]) if address]
    if len(addresses) != 1:
        return ""
    local, at, domain = addresses[0].strip().lower().rpartition("@")
    if not (local and at and domain) or re.search(r"\s", addresses[0]):
        return ""
    return f"{local}@{domain}"


@dataclass(frozen=True)
class _AuthResult:
    """One check the receiver made, such as ``dkim=pass header.i=@a.example``."""

    method: str
    outcome: str
    properties: dict[str, str]


def _auth_results(msg: Message, authserv_id: str) -> list[_AuthResult]:
    """The receiver's own check results, or none when its name isn't on them."""
    headers = msg.get_all("Authentication-Results", [])
    if not headers:
        return []
    value = _unfold(str(headers[0])[:_MAX_AUTH_CHARS])
    # Comments go first, innermost out: they can hold anything, semicolons included.
    while (stripped := _COMMENT.sub(" ", value)) != value:
        value = stripped
    name, *parts = value.split(";")
    if name.lower().split()[:1] != [authserv_id]:
        return []
    results = []
    for part in parts:
        words = [word.partition("=") for word in part.split()]
        if words:
            method, _, outcome = words[0]
            properties = {key.lower(): value for key, _, value in words[1:]}
            results.append(_AuthResult(method.lower(), outcome.lower(), properties))
    return results


def _domain_confirmed(results: list[_AuthResult], domain: str) -> bool:
    """DMARC passed for this From domain, or it has none and a signature matches it."""
    dmarc = [result for result in results if result.method == "dmarc"]
    if dmarc:
        return any(
            r.outcome == "pass" and r.properties.get("header.from", "").lower() == domain
            for r in dmarc
        )
    signers = {signer for signer, _ in _verified_signatures(results)}
    return any(_is_within(domain, signer) for signer in signers)


def _is_within(domain: str, parent: str) -> bool:
    """Whether a domain is ``parent`` or a subdomain of it.

    A signature may name a subdomain of the domain that signed it.
    """
    return bool(parent) and (domain == parent or domain.endswith(f".{parent}"))


def _verified_signatures(results: list[_AuthResult]) -> set[tuple[str, str]]:
    """Domain, and first characters of the signature, for each one that passed."""
    verified = set()
    for result in results:
        if result.method == "dkim" and result.outcome == "pass":
            props = result.properties
            identity = props.get("header.d") or props.get("header.i", "")
            if signer := identity.rpartition("@")[2].lower():
                verified.add((signer, props.get("header.b", "")))
    return verified


def _unsubscribe(msg: Message, results: list[_AuthResult]) -> tuple[UnsubscribeKind, str | None]:
    headers = msg.get_all("List-Unsubscribe", [])
    if not headers:
        return UnsubscribeKind.none, None
    url = _one_click_url(msg, results)
    return (UnsubscribeKind.one_click, url) if url else (UnsubscribeKind.by_hand, None)


def _one_click_url(msg: Message, results: list[_AuthResult]) -> str | None:
    """The URL to POST to, or None unless every RFC 8058 condition holds."""
    lists = msg.get_all("List-Unsubscribe", [])
    posts = msg.get_all("List-Unsubscribe-Post", [])
    if len(lists) != 1 or len(posts) != 1:
        return None
    if "".join(_unfold(str(posts[0])).split()).lower() != _ONE_CLICK_VALUE:
        return None
    if not _headers_signed(msg, _verified_signatures(results)):
        return None
    links = [link.strip() for link in re.findall(r"<([^<>]*)>", _unfold(str(lists[0])))]
    https = [link for link in links if link.lower().startswith("https:")]
    return https[0] if len(https) == 1 and is_public_https(https[0]) else None


def _headers_signed(msg: Message, verified: set[tuple[str, str]]) -> bool:
    """Whether a signature that the receiver verified covers both unsubscribe headers.

    A message can carry a real signature and a made-up one for the same domain.
    The receiver says which one passed by quoting how it starts. A forger can
    copy that start too, so two signatures that share it count as none.
    """
    signatures = [_dkim_tags(str(value)) for value in msg.get_all("DKIM-Signature", [])]
    for domain, start in verified:
        matches = [
            tags
            for tags in signatures
            if _is_within(domain, tags.get("d", "").lower())
            and tags.get("b", "").startswith(start)
        ]
        if start and len(matches) == 1:
            covered = set(matches[0].get("h", "").lower().split(":"))
            if covered >= _ONE_CLICK_HEADERS:
                return True
    return False


def _dkim_tags(signature: str) -> dict[str, str]:
    tags = {}
    for tag in _unfold(signature).split(";"):
        key, _, value = tag.partition("=")
        tags[key.strip().lower()] = "".join(value.split())
    return tags


def is_public_https(url: str) -> bool:
    """Whether a sender's URL is safe to consider contacting from the PC.

    Keeps a message from pointing the PC at itself, the router or another
    device at home. Whoever sends the request must also check the address the
    name resolves to, and must not follow redirects.
    """
    if re.search(r"[\s\\\x00-\x1f\x7f]", url):
        return False
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or not host or port not in (None, 443):
        return False
    if parts.username is not None or parts.password is not None:
        return False
    host = host.rstrip(".")
    try:
        ipaddress.ip_address(host)
        return False  # no real mailing list uses a bare address
    except ValueError:
        pass
    # The last label can't be a number in a real name, and "127.1" is an address.
    label = host.rpartition(".")[2]
    return "." in host and not label[:1].isdigit() and not host.endswith(_PRIVATE_SUFFIXES)


# --- body ------------------------------------------------------------------


def _body_text(msg: Message) -> str:
    """The readable text: the plain part when it holds the message, else the HTML."""
    plain, html = body_parts(msg)
    seen = html_text(html)
    return seen if not plain or leaves_most_out(plain, seen) else plain


def leaves_most_out(plain: str, seen: str) -> bool:
    """Whether the plain part says far less than a reader sees in the HTML.

    Some senders write the message in the HTML only, and a footer in the plain part.
    """
    return len(seen) >= _FULL_HTML_CHARS and len(plain) * _THIN_FACTOR < len(seen)


def body_parts(msg: Message) -> tuple[str, str]:
    """The readable plain text, and the HTML as it was sent. Attachments are left out."""
    plain: list[str] = []
    html: list[str] = []
    for part in msg.walk():
        if part.is_multipart() or part.get_filename():
            continue
        if part.get_content_disposition() == "attachment":
            continue
        kind = part.get_content_type()
        if kind == "text/plain":
            plain.append(_part_text(part))
        elif kind == "text/html":
            html.append(_part_text(part))
    return _plain_text("\n".join(plain)), "\n".join(html)


def _plain_text(text: str) -> str:
    """The plain part as a reader needs it: no page source, and no long links."""
    text = _squash(text)
    if _HTML_SOURCE.match(text):
        text = html_text(text) or text
    return _LINK.sub(_short_link, text)


def _short_link(link: re.Match[str]) -> str:
    """A long link cut to its host, which still says where it leads."""
    if len(link[0]) <= _MAX_LINK_CHARS:
        return link[0]
    scheme, host = link[1], link[2]
    # The end of a host says whose it is, so a long one loses its start.
    if len(host) > _MAX_HOST_CHARS:
        host = f"...{host[-_MAX_HOST_CHARS:]}"
    return f"{scheme}{host}/..."


def html_text(html: str) -> str:
    """What a reader would see of the HTML."""
    return _squash(_strip_html(html))


def _part_text(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except (LookupError, ValueError):  # a made-up name, or a codec that isn't for text
        return payload.decode("utf-8", errors="replace")


class _TextExtractor(HTMLParser):
    """Collect visible text. Links and images are dropped with their tags."""

    _SKIP = frozenset({"head", "script", "style", "title", "template"})
    _BREAK = frozenset({"br", "div", "h1", "h2", "h3", "h4", "li", "p", "table", "td", "tr"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skipping.append(tag)
        elif tag == "body":
            # An unclosed <head> must not hide the whole message.
            self._skipping.clear()
        elif tag in self._BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._skipping:
            del self._skipping[self._skipping.index(tag) :]
        elif tag in self._BREAK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def _strip_html(html: str) -> str:
    html = html[:_MAX_HTML_CHARS]
    extractor = _TextExtractor()
    try:
        extractor.feed(html)
        extractor.close()
    except AssertionError:
        # The standard parser gives up this way on some broken "<![" sections.
        return re.sub(r"<[^>]*>", " ", html)
    return "".join(extractor.parts)


def _unfold(value: str) -> str:
    return re.sub(r"\r?\n[ \t]+", " ", value)


def _squash(text: str) -> str:
    """Drop invisible characters, runs of spaces and blank lines."""
    lines = (" ".join(line.split()) for line in _INVISIBLE.sub("", text).splitlines())
    return "\n".join(line for line in lines if line)
