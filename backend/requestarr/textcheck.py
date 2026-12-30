"""Spot JSON with a broken character, so it gets 422 and not a 500.

JSON can carry half of a character pair on its own: as an escape such as
"\\ud800" with no partner, or as raw bytes, since the JSON reader decodes
with "surrogatepass" (UTF-8's \\xed\\xa0\\x80) and also reads UTF-16 and
UTF-32. Python keeps it, but it can't be written as UTF-8, so the database
(or an outside service) refuses it with a UnicodeEncodeError, and the
request ended in a 500. So the body is decoded the way the JSON reader does
it, then checked for both.

The middleware only notes it (request.state.broken_text) and lets the
request go on: a route still says 401 to someone signed out before it reads
the text, and text that is never written anywhere does no harm. The error
handler in main.py answers 422 for a UnicodeEncodeError from a noted
request; any other one is still a 500, a fault to look at.

Only JSON bodies of main.MAX_BODY or less are looked at: one that says a
bigger size (Content-Length) is passed on unread, and one sent in pieces
with no size (chunked) is read only until it passes the limit, then passed
on, the pieces read so far first. So each route still decides on a big
body: most refuse it (413), but the webhooks take one of any size
(api/hooks.py). Holding the pieces here enforces no limit of its own.
"""

from __future__ import annotations

import json
import re

# A \uXXXX escape for one half of a pair, with the backslashes before it
# (an odd number of them means the escape is real, not "\\" then text).
_HALF = re.compile(r"(\\+)u([dD][89aAbB][0-9a-fA-F]{2}|[dD][c-fC-F][0-9a-fA-F]{2})")
# A half of a pair that came as itself, not as an escape. A whole pair in
# UTF-8 or UTF-16 decodes to one character, so any half left is broken.
_RAW_HALF = re.compile("[\ud800-\udfff]")


def broken(body: bytes) -> bool:
    """True when `body` holds a half of a character pair on its own."""
    try:
        text = body.decode(json.detect_encoding(body), "surrogatepass")
    except (UnicodeDecodeError, LookupError):
        return False  # not text at all: the JSON reader refuses it itself (400)
    if _RAW_HALF.search(text):
        return True
    if "\\u" not in text:
        return False
    pending_high = -1  # end offset of a high half waiting for its low half
    for m in _HALF.finditer(text):
        if len(m.group(1)) % 2 == 0:
            continue  # "\\" followed by the letters u, d, 8...: plain text
        high = m.group(2)[1:2].lower() in "89ab"
        if pending_high >= 0:
            # The low half's own backslash must come right after the high
            # half. In \ud83d, then an escaped backslash, then \ude00, the
            # run of backslashes starts there but the escape doesn't.
            if high or m.end(1) - 1 != pending_high:
                return True  # the high half had no low half right after it
            pending_high = -1
            continue
        if not high:
            return True  # a low half with no high half before it
        pending_high = m.end()
    return pending_high >= 0


class BrokenText:
    """Notes a JSON body with a broken character on request.state."""

    def __init__(self, app, limit: int):
        self.app = app
        self.limit = limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        try:
            size = int(headers.get(b"content-length", b""))
        except ValueError:
            size = None  # no size given (chunked), or one that can't be read
        if b"json" not in headers.get(b"content-type", b"").lower():
            return await self.app(scope, receive, send)
        if size is not None and not 0 < size <= self.limit:
            return await self.app(scope, receive, send)

        held: list[dict] = []
        body = b""
        more = True
        # Up to the size it said, or with no size until it passes the limit:
        # what goes on past that is passed on unread, and the route decides.
        cap = size if size is not None else self.limit + 1
        while more and len(body) < cap:
            message = await receive()
            held.append(message)
            if message["type"] != "http.request":
                break
            body += message.get("body", b"")
            more = message.get("more_body", False)

        if not more and len(body) <= self.limit and broken(body):
            scope.setdefault("state", {})["broken_text"] = True

        async def replay():
            if held:
                return held.pop(0)
            return await receive()

        await self.app(scope, replay, send)
