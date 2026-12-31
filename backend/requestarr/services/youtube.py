"""YouTube channels, by hand: Requestarr never sends anything to Pinchflat
and fetches nothing from YouTube.

- Someone asks by the channel's address, its name, or both. An address is
  checked to be a YouTube channel's (youtube.com/@handle, /channel/UC…,
  /c/…, /user/…) and kept tidied as https://www.youtube.com/<that part>; a
  name alone is kept as typed, for an admin to find.
- Approving sends nothing: a person adds the channel by hand (in Pinchflat
  or another tool), then presses Mark done, and whoever asked hears it's
  ready. Auto-approve only skips the approval: someone still adds it, and
  admins are told so.
- The same channel (by its address, or by its name when only that was
  given) joins the request someone already made.
- Offered only while an admin has turned on "Take requests for YouTube
  channels" (Settings, Connections), off unless turned on. Pinchflat's
  address there is optional: it only gives approved requests an "Open
  Pinchflat" link. Turning it off keeps the requests already made.
"""

from __future__ import annotations

import json
import re
import unicodedata
from urllib.parse import quote, unquote, urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import KIND_YOUTUBE, OPEN_STATUSES, STATUS_APPROVED, MediaRequest, Setting
from ..saving import put_setting
from .catalog import AlreadyAsked, CatalogProblem
from .magazines import key as name_key
from .words import tr

PROVIDER = "youtube"
NAME_MAX = 120
# MediaRequest.foreign_id's size.
ID_MAX = 128
# A channel's address, after youtube.com/. Handles are 3 to 30 letters and
# digits of any script (with their accents), dots, dashes, underscores and
# middle dots; c/ names the same, 1 to 100. Browsers copy the ones in other
# alphabets percent-encoded: they're decoded once. Channel ids are UC and
# 22 more; user/ names are the old ASCII ones.
_HANDLE_LEN = (3, 30)
_NAMED_LEN = (1, 100)
_PUNCT = set("._-\u00b7")
# Invisible letters and marks (Unicode's default-ignorable ones that aren't
# format characters, which are refused anyway): variation selectors, the
# grapheme joiner, Hangul fillers, Mongolian and Khmer ones.
_INVISIBLE = {
    0x034F,
    0x115F,
    0x1160,
    0x17B4,
    0x17B5,
    0x180B,
    0x180C,
    0x180D,
    0x180F,
    0x3164,
    0xFFA0,
    *range(0xFE00, 0xFE10),
    *range(0xE0100, 0xE01F0),
}
# A link as pasted, before decoding: room for a 100-letter c/ name in a
# four-byte script, encoded, plus a tab and a ?si= tail.
LINK_MAX = 2048
_CHANNEL = re.compile(r"channel/UC[A-Za-z0-9_-]{22}")
_USER = re.compile(r"user/[A-Za-z0-9._-]{1,100}")
_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
# A tab of the channel's page after its address (…/@name/videos).
_TABS = {"", "featured", "videos", "shorts", "streams", "playlists", "community", "about", "podcasts"}


def tidy(name) -> str:
    """A name as it's kept: trimmed, spaces squashed, at most NAME_MAX."""
    return " ".join(str(name or "").split())[:NAME_MAX].strip() if isinstance(name, str) else ""


def _decoded(segment: str) -> str | None:
    """A path segment percent-decoded once (UTF-8), or None if it isn't."""
    try:
        return unquote(segment, encoding="utf-8", errors="strict")
    except UnicodeDecodeError:
        return None


def _name_part(text: str | None, size: tuple[int, int]) -> str | None:
    """A handle's or c/ name's letters, NFC. None for anything but letters,
    digits and their accents (any script) and . _ - and the middle dot: no
    slash, @, %, spaces, control or direction characters."""
    if text is None:
        return None
    text = unicodedata.normalize("NFC", text)
    low, high = size
    if not low <= len(text) <= high:
        return None
    letters = 0
    after_letter = False
    for c in text:
        kind = unicodedata.category(c)
        if ord(c) in _INVISIBLE:
            return None
        if kind[0] == "L" or kind == "Nd":
            letters += 1
            after_letter = True
        elif kind[0] == "M":
            # An accent belongs on a letter or digit (or after another).
            if not after_letter:
                return None
        elif c in _PUNCT:
            after_letter = False
        else:
            return None
    return text if letters else None


def _same(text: str) -> str:
    """How a handle or name is compared: any capitals the same."""
    return unicodedata.normalize("NFC", text.casefold())


def _parse(link) -> tuple[str, str] | None:
    """A YouTube channel's address as (how it's compared, as written), each
    "@name", "channel/UC…", "c/name" or "user/name", decoded; or None if it
    isn't one."""
    if not isinstance(link, str):
        return None
    text = link.strip()
    if not text or len(text) > LINK_MAX or any(c.isspace() for c in text):
        return None
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or (parts.hostname or "") not in _HOSTS:
        return None
    if parts.username or parts.password or port not in (None, 80, 443):
        return None
    bits = [b for b in parts.path.split("/")]
    bits = bits[1:] if bits and bits[0] == "" else bits
    if bits and bits[-1] == "":
        bits = bits[:-1]
    if not bits:
        return None
    first = _decoded(bits[0])
    if first is not None and first.startswith("@"):
        shown = _name_part(first[1:], _HANDLE_LEN)
        shown, rest = (f"@{shown}" if shown else None), bits[1:]
        key = _same(shown) if shown else None
    elif len(bits) >= 2 and _CHANNEL.fullmatch(f"{bits[0]}/{bits[1]}"):
        # Channel ids are never the same in other capitals.
        shown = key = f"channel/{bits[1]}"
        rest = bits[2:]
    elif len(bits) >= 2 and bits[0] == "c":
        shown = _name_part(_decoded(bits[1]), _NAMED_LEN)
        shown, rest = (f"c/{shown}" if shown else None), bits[2:]
        key = _same(shown) if shown else None
    elif len(bits) >= 2 and _USER.fullmatch(f"{bits[0]}/{bits[1]}"):
        shown, key, rest = f"user/{bits[1]}", f"user/{bits[1].lower()}", bits[2:]
    else:
        return None
    if shown is None or key is None or len(key) > ID_MAX:
        return None
    if len(rest) > 1 or (rest and rest[0].lower() not in _TABS):
        return None
    return key, shown


def channel(link) -> str | None:
    """How a YouTube channel's address is compared ("@name", "channel/UC…",
    "c/name" or "user/name", decoded, NFC; handles and names in any
    capitals the same), or None if it isn't one."""
    found = _parse(link)
    return found[0] if found else None


def shown(link) -> str | None:
    """The channel part of the address as written (decoded, NFC), or None."""
    found = _parse(link)
    return found[1] if found else None


def address(found: str) -> str:
    """The channel's address, percent-encoded as a browser would."""
    return "https://www.youtube.com/" + quote(found, safe="@/")


def _name_id(name: str) -> str:
    return f"name:{name_key(name)}"[:ID_MAX]


def request_fields(db: Session, link, name) -> dict:
    """What a new request for a channel saves. Someone else's open request
    for the same channel is joined instead (AlreadyAsked)."""
    name = tidy(name)
    found = written = None
    if isinstance(link, str) and link.strip():
        parsed = _parse(link)
        found, written = parsed if parsed else (None, None)
        if found is None:
            raise CatalogProblem(
                tr(
                    "That isn't a YouTube channel's address. Copy it from the channel's page, "
                    "like https://www.youtube.com/@name."
                ),
                422,
            )
    if found is None and not name_key(name):
        raise CatalogProblem(tr("Paste the channel's address, or type its name."), 422)
    foreign_id = found or _name_id(name)
    title = name or (written.split("/", 1)[-1] if written else "")
    stmt = select(MediaRequest).where(
        MediaRequest.kind == KIND_YOUTUBE,
        MediaRequest.foreign_id == foreign_id,
        MediaRequest.status.in_(OPEN_STATUSES),
    )
    open_reqs = list(db.scalars(stmt.order_by(MediaRequest.id)))
    if open_reqs:
        title = open_reqs[0].title
        raise AlreadyAsked(
            tr("{title} has already been requested.", title=title),
            open_reqs[0],
            open_reqs,
            yours=tr("{title} is already requested. It's on your My requests.", title=title),
        )
    return {
        "kind": KIND_YOUTUBE,
        "title": title,
        "provider": PROVIDER,
        "foreign_id": foreign_id,
        "details": json.dumps({"link": address(written) if written else None, "name": name or None}),
    }


def details(req: MediaRequest) -> dict:
    try:
        info = json.loads(req.details or "{}")
    except ValueError:
        return {}
    return info if isinstance(info, dict) else {}


def link_of(req: MediaRequest) -> str | None:
    """The channel's address as it was asked for, checked again."""
    written = shown(details(req).get("link"))
    return address(written) if written else None


# Settings, Connections, YouTube channels.
ON_KEY = "youtube_requests_on"
PINCHFLAT_KEY = "youtube_pinchflat_url"


def is_on(db: Session) -> bool:
    """Whether YouTube channels can be asked for: off unless turned on."""
    row = db.get(Setting, ON_KEY)
    return row is not None and row.value == "1"


def pinchflat(db: Session) -> str | None:
    """Pinchflat's address, if an admin saved one (optional)."""
    row = db.get(Setting, PINCHFLAT_KEY)
    return row.value if row and row.value else None


def ready(db: Session) -> bool:
    return is_on(db)


def settings(db: Session) -> dict:
    return {"on": is_on(db), "pinchflat": pinchflat(db) or ""}


def save_settings(db: Session, on: bool, address: str) -> dict:
    """``address``: already checked (blank: no Open Pinchflat link)."""
    put_setting(db, ON_KEY, "1" if on else "0")
    put_setting(db, PINCHFLAT_KEY, address)
    db.commit()
    return settings(db)


def to_add(req: MediaRequest) -> bool:
    """Approved, and waiting for an admin to add it in Pinchflat."""
    return req.kind == KIND_YOUTUBE and req.status == STATUS_APPROVED


def note(req: MediaRequest) -> str | None:
    """A line under a channel's request: "YouTube channel"."""
    if req.kind != KIND_YOUTUBE:
        return None
    return tr("YouTube channel")
