"""Read new mail from Gmail with a key that can only read.

Small on purpose: two fixed hosts, GET requests only apart from the exchange of
the saved sign-in for a short-lived key, no redirects and no proxies. A key
that could do more than read is refused, so a wrong sign-in can't quietly give
the sorter the power to change or send mail.
"""
from __future__ import annotations

import base64
import binascii
import http.client
import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from pydantic import BaseModel, ConfigDict, ValidationError

READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
_TOKEN_HOST = "oauth2.googleapis.com"
_API_HOST = "gmail.googleapis.com"
_API_ROOT = "/gmail/v1/users/me"
_TIMEOUT = 60.0
# Gmail accepts mail up to 50 MB, and base64 adds a third.
_MAX_RESPONSE_BYTES = 80_000_000
# Sent mail to look through for answers. Far more than a person writes in the time looked at.
_MAX_SENT = 2000
_ID_RE = re.compile(r"^[0-9a-f]{1,32}$")

# Received mail. Gmail leaves out spam and trash unless asked.
_QUERY = "-in:sent -in:drafts -in:chats after:{after}"


class GmailError(Exception):
    """Gmail can't be read now. Never quotes mail, a key or a response."""


class SignInError(GmailError):
    """The user has to sign in again. Trying again won't help."""


class GoneError(GmailError):
    """The message was deleted since it was found."""


class _SignIn(BaseModel):
    """The file that ``scripts/google_oauth_setup.py gmail`` writes."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    client_id: str
    client_secret: str
    refresh_token: str


# host, method, path, headers, body -> status, body
Transport = Callable[[str, str, str, dict[str, str], bytes | None], tuple[int, bytes]]


def https(
    host: str, method: str, path: str, headers: dict[str, str], body: bytes | None
) -> tuple[int, bytes]:
    connection = http.client.HTTPSConnection(host, timeout=_TIMEOUT)
    try:
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        return response.status, response.read(_MAX_RESPONSE_BYTES + 1)
    except (OSError, http.client.HTTPException) as exc:
        raise GmailError(f"no answer from {host}: {type(exc).__name__}") from None
    finally:
        connection.close()


class Gmail:
    """A mailbox, read-only."""

    def __init__(self, sign_in_path: Path, transport: Transport = https) -> None:
        self._sign_in_path = sign_in_path
        self._send = transport
        self._key: str | None = None

    def new_ids(self, after: datetime, limit: int) -> list[str]:
        """Ids of received mail since ``after``, newest first, at most ``limit``."""
        return self._list({"q": _QUERY.format(after=int(after.timestamp()))}, limit)

    def labels(self) -> dict[str, str]:
        """The user's own labels: name to id. Gmail's built-in ones are left out."""
        found: dict[str, str] = {}
        for entry in self._get("/labels").get("labels") or []:
            if isinstance(entry, dict) and entry.get("type") == "user":
                name, label_id = entry.get("name"), entry.get("id")
                if not isinstance(name, str) or not isinstance(label_id, str):
                    raise GmailError("Gmail sent a label the sorter can't use")
                found[name] = label_id
        return found

    def labelled_ids(self, label_id: str, after: datetime, limit: int) -> list[str]:
        """Ids of received mail with this label since ``after``, at most ``limit``."""
        query = _QUERY.format(after=int(after.timestamp()))
        return self._list({"q": query, "labelIds": label_id}, limit)

    def answered_ids(self, after: datetime, limit: int) -> list[str]:
        """Received mail since ``after`` that the user answered, at most ``limit``.

        An answered message is the last one received before something the user
        sent in the same conversation. Asks Google for ids, times and labels
        only, so no text of a conversation is fetched.
        """
        sent = f"in:sent -in:chats after:{int(after.timestamp())}"
        threads = self._list({"q": sent}, _MAX_SENT, key="threadId")
        answered: dict[str, None] = {}
        for thread_id in dict.fromkeys(threads):
            try:
                found = self._answered_in(thread_id, after)
            except GoneError:
                continue
            answered.update(dict.fromkeys(found))
            if len(answered) >= limit:
                break
        return list(answered)[:limit]

    def _answered_in(self, thread_id: str, after: datetime) -> list[str]:
        fields = quote("messages(id,internalDate,labelIds)")
        thread = self._get(f"/threads/{thread_id}?format=minimal&fields={fields}")
        messages = []
        for entry in thread.get("messages") or []:
            labels = _label_ids(entry)
            if not labels & {"DRAFT", "TRASH", "SPAM"}:
                sent_at = _sent_at(entry)
                messages.append((sent_at, _message_id(entry.get("id")), "SENT" in labels))
        answered: list[str] = []
        latest: str | None = None
        for sent_at, message_id, by_user in sorted(messages):
            if not by_user:
                latest = message_id if sent_at >= after.timestamp() else None
            elif latest is not None:
                answered.append(latest)
                latest = None
        return answered

    def _list(self, query: dict[str, str], limit: int, key: str = "id") -> list[str]:
        ids: list[str] = []
        page: str | None = None
        while len(ids) < limit:
            params = {**query, "maxResults": str(min(limit - len(ids), 500))}
            if page is not None:
                params["pageToken"] = page
            answer = self._get(f"/messages?{urlencode(params)}")
            for entry in answer.get("messages") or []:
                ids.append(_message_id(entry.get(key) if isinstance(entry, dict) else None))
            page = answer.get("nextPageToken")
            if not page:
                break
        return ids[:limit]

    def raw(self, message_id: str) -> bytes:
        """One message as its sender and Gmail wrote it, headers included."""
        return self.raw_and_labels(message_id)[0]

    def raw_and_labels(self, message_id: str) -> tuple[bytes, frozenset[str]]:
        """One message, and the ids of the labels it has in Gmail."""
        answer = self._get(f"/messages/{_message_id(message_id)}?format=raw")
        try:
            return base64.urlsafe_b64decode(answer["raw"] + "==="), _label_ids(answer)
        except (KeyError, TypeError, binascii.Error):
            raise GmailError("Gmail sent a message in a form the sorter can't read") from None

    def _get(self, path: str) -> dict[str, Any]:
        if self._key is None:
            self._key = self._new_key()
        status, data = self._request_get(path)
        if status == 401:  # keys last about an hour
            self._key = self._new_key()
            status, data = self._request_get(path)
        if status == 404 and path.startswith(("/messages/", "/threads/")):
            raise GoneError("a message no longer exists")
        if status != 200:
            raise GmailError(f"Gmail answered with status {status}")
        return _json_object(data)

    def _request_get(self, path: str) -> tuple[int, bytes]:
        headers = {"Authorization": f"Bearer {self._key}"}
        return self._send(_API_HOST, "GET", _API_ROOT + path, headers, None)

    def _new_key(self) -> str:
        """Exchange the saved sign-in for a short-lived key, and check what it may do."""
        try:
            saved = _SignIn.model_validate_json(self._sign_in_path.read_bytes())
        except OSError:
            raise SignInError("no Gmail sign-in is saved on this PC") from None
        except ValidationError:  # its message would show the file's content
            raise SignInError("the saved Gmail sign-in can't be read") from None
        body = urlencode({**saved.model_dump(), "grant_type": "refresh_token"}).encode()
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        status, data = self._send(_TOKEN_HOST, "POST", "/token", headers, body)
        if status in (400, 401):
            raise SignInError("the Gmail sign-in has expired or was withdrawn")
        if status != 200:
            raise GmailError(f"Google's sign-in service answered with status {status}")
        answer = _json_object(data)
        if answer.get("scope") != READONLY_SCOPE:
            raise SignInError("the Gmail sign-in isn't limited to reading mail")
        key = answer.get("access_token")
        if not isinstance(key, str) or not key:
            raise GmailError("Google's sign-in service sent no key")
        return key


def _message_id(value: object) -> str:
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise GmailError("Gmail sent a message id the sorter can't use")
    return value


def _label_ids(entry: object) -> frozenset[str]:
    """Gmail leaves the field out when a message has no labels."""
    labels = entry.get("labelIds", []) if isinstance(entry, dict) else None
    if not isinstance(labels, list) or not all(isinstance(label, str) for label in labels):
        raise GmailError("Gmail sent labels the sorter can't use")
    return frozenset(labels)


def _sent_at(entry: dict[str, Any]) -> float:
    try:
        return int(entry["internalDate"]) / 1000
    except (KeyError, TypeError, ValueError):
        raise GmailError("Gmail sent a time the sorter can't use") from None


def _json_object(data: bytes) -> dict[str, Any]:
    if len(data) > _MAX_RESPONSE_BYTES:
        raise GmailError("Google's answer is too long")
    try:
        parsed = json.loads(data)
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        raise GmailError("Google's answer isn't a JSON object") from None
    return parsed
