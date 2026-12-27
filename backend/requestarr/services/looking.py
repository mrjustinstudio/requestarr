"""Books Bindarr is still looking for.

Bindarr searches for a wanted book again by itself, more and more seldom, up
to once a day. It says, per format that isn't there yet, when it last looked,
how many searches in a row found nothing and whether it will look again.
Requestarr only passes that on: it never searches by itself, and it promises
another look only when Bindarr says there will be one. An older Bindarr says
nothing, and then neither does Requestarr.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from ..config import settings
from ..models import KIND_BOOK, STATUS_APPROVED, STATUS_DOWNLOADING, MediaRequest, utcnow
from .arr import BOOK_FORMATS

# What Bindarr said is left out once it's older than this, or than three
# regular checks, whichever is longer.
GOOD_FOR = timedelta(minutes=30)


def _time(value) -> str | None:
    """A time Bindarr gave, in UTC, or None. One without a zone is left out
    rather than shown hours off."""
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    return at.astimezone(UTC).isoformat() if at.tzinfo else None


def read(answer: dict | None) -> list[dict]:
    """The formats Bindarr will search for again, from one of its books."""
    searches = (answer or {}).get("searches")
    out = []
    for s in searches if isinstance(searches, list) else []:
        if not isinstance(s, dict) or s.get("format") not in BOOK_FORMATS or s.get("looking") is not True:
            continue
        misses = s.get("misses")
        out.append(
            {
                "format": s["format"],
                "last_searched_at": _time(s.get("last_searched_at")),
                "misses": misses if isinstance(misses, int) and misses > 0 else 0,
            }
        )
    return sorted(out, key=lambda s: BOOK_FORMATS.index(s["format"]))


def keep(req: MediaRequest, answer: dict | None) -> None:
    """Save it on the request, for the formats that were asked for."""
    asked = req.format_list or ["ebook"]
    found = [s for s in read(answer) if s["format"] in asked]
    req.searches = json.dumps(found) if found else None


def of(req: MediaRequest) -> list[dict]:
    """What to show for a request: empty unless it's a book on its way and
    Bindarr said so lately."""
    if req.kind != KIND_BOOK or not req.searches or req.status not in (STATUS_APPROVED, STATUS_DOWNLOADING):
        return []
    lately = max(GOOD_FOR, timedelta(minutes=3 * settings.check_minutes))
    if req.checked_at is None or utcnow() - req.checked_at > lately:
        return []
    return json.loads(req.searches)
