"""Albums and tracks from MusicBrainz, for artists and albums Lidarr doesn't
have yet.

Lidarr lists the albums of an artist in its library, but has no way to list
them for an artist it hasn't added. MusicBrainz is the open music database
Lidarr itself is built on: its release groups are Lidarr's albums, with the
same ids. So an artist's page asks MusicBrainz for the albums, and an
album's page for its tracks, until Lidarr has them.

- Only MusicBrainz ids are sent, never anyone's name.
- MusicBrainz asks every client for one call a second at most, and to say
  what it is (the User-Agent). Calls wait their turn.
- Answers are kept for a day. When MusicBrainz can't be reached it rests
  for 10 minutes, and pages show what Lidarr has meanwhile.
- Covers come from the Cover Art Archive (run by MusicBrainz), by release
  group id.
- An admin can turn it all off (Settings, the Lidarr card): artist pages
  then list only what Lidarr's own album search finds.
"""

from __future__ import annotations

import logging
import threading
import time

import httpx
from sqlalchemy.orm import Session

from .. import __version__
from ..models import Setting
from .words import Words, now, say

log = logging.getLogger(__name__)

BASE = "https://musicbrainz.org/ws/2"
COVER = "https://coverartarchive.org/release-group/{id}/front-250"
# MusicBrainz blocks clients that don't say who they are. A web address,
# never an email or the owner's name.
HEADERS = {"User-Agent": f"Requestarr/{__version__} ( https://requestarr.app )", "Accept": "application/json"}
_ON_KEY = "musicbrainz"
# A server without internet gives up fast, so pages aren't held up.
TIMEOUT = httpx.Timeout(10.0, connect=4.0)
PACE = 1.1  # seconds between calls (MusicBrainz: 1 a second)
KEEP_FOR = 24 * 3600.0
REST_FOR = 600.0
PAGE = 100
MAX_PAGES = 5  # 500 release groups is more than any artist page shows
MAX_KEPT = 300

# Tests swap in a fake MusicBrainz here.
TRANSPORT: httpx.BaseTransport | None = None

_lock = threading.Lock()
_turn = threading.Lock()
_last_call = 0.0
_kept: dict[tuple, tuple[float, object]] = {}
# One fetch per answer: a second page asking for the same artist waits for it.
_fetching: dict[tuple, threading.Lock] = {}
_resting_until = 0.0


class MusicBrainzError(Exception):
    """MusicBrainz didn't answer, or not with something usable."""

    def __init__(self, message: Words | str):
        super().__init__(now(message))
        self.words = message

    def __str__(self) -> str:
        return now(self.words)


def cover(release_group_id: str) -> str:
    return COVER.format(id=release_group_id)


def is_on(db: Session) -> bool:
    """Whether MusicBrainz may be asked (on unless an admin turned it off)."""
    row = db.get(Setting, _ON_KEY)
    return row is None or row.value != "0"


def set_on(db: Session, on: bool) -> None:
    row = db.get(Setting, _ON_KEY)
    value = "1" if on else "0"
    if row is None:
        db.add(Setting(key=_ON_KEY, value=value))
    else:
        row.value = value
    db.commit()


def forget() -> None:
    """Tests: start with nothing kept and nobody resting."""
    global _resting_until, _last_call
    with _lock:
        _kept.clear()
        _fetching.clear()
        _resting_until = 0.0
        _last_call = 0.0


def _get(path: str, params: dict) -> dict:
    global _last_call, _resting_until
    if time.monotonic() < _resting_until:
        raise MusicBrainzError(say("MusicBrainz is resting."))
    with _turn:
        # It may have started resting while this call waited its turn.
        if time.monotonic() < _resting_until:
            raise MusicBrainzError(say("MusicBrainz is resting."))
        wait = _last_call + PACE - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            with httpx.Client(
                headers=HEADERS, timeout=TIMEOUT, transport=TRANSPORT, follow_redirects=True
            ) as http:
                r = http.get(f"{BASE}{path}", params=params | {"fmt": "json"})
        except httpx.HTTPError as e:
            _resting_until = time.monotonic() + REST_FOR
            log.warning(
                "Can't reach MusicBrainz (%s); resting for %d minutes", e.__class__.__name__, REST_FOR // 60
            )
            raise MusicBrainzError(say("Can't reach MusicBrainz.")) from e
        finally:
            _last_call = time.monotonic()
    if r.status_code in (429, 503):
        # Its "too many calls" answer: rest as long as it asks (at least a
        # minute, at most the usual 10).
        try:
            after = float(r.headers.get("Retry-After") or 0)
        except ValueError:
            after = 0.0
        _resting_until = time.monotonic() + min(max(60.0, after), REST_FOR)
        log.warning("MusicBrainz asked to slow down (%d); resting", r.status_code)
        raise MusicBrainzError(say("MusicBrainz asked to slow down."))
    # A web page instead of JSON (a 2xx or a 403) is its browser check:
    # rest, as for "slow down", rather than ask again at once. Not worked
    # around.
    page = "json" not in r.headers.get("content-type", "").lower() or r.content.lstrip()[:1] == b"<"
    if r.status_code == 404:
        return {}
    if r.status_code >= 400 and not (r.status_code == 403 and page):
        raise MusicBrainzError(say("MusicBrainz answered {status}.", status=r.status_code))
    if page:
        _resting_until = time.monotonic() + REST_FOR
        log.warning("MusicBrainz asked for a browser check; resting for %d minutes", REST_FOR // 60)
        raise MusicBrainzError(say("MusicBrainz asked for a browser check, so it's resting."))
    try:
        data = r.json()
    except ValueError as e:
        raise MusicBrainzError(say("MusicBrainz sent something that isn't JSON.")) from e
    return data if isinstance(data, dict) else {}


def _kept_or(key: tuple, fetch):
    def hit():
        with _lock:
            found = _kept.get(key)
            return found if found and time.monotonic() - found[0] < KEEP_FOR else None

    if found := hit():
        return found[1]
    with _lock:
        mine = _fetching.setdefault(key, threading.Lock())
    with mine:
        # Someone else may have fetched it while this waited.
        if found := hit():
            return found[1]
        try:
            value = fetch()
        finally:
            with _lock:
                _fetching.pop(key, None)
        with _lock:
            if len(_kept) >= MAX_KEPT:
                _kept.pop(min(_kept, key=lambda k: _kept[k][0]))
            _kept[key] = (time.monotonic(), value)
    return value


def _year(date: str | None) -> int | None:
    text = (date or "")[:4]
    return int(text) if text.isdigit() else None


def release_groups(artist_id: str) -> list[dict]:
    """An artist's albums (release groups), oldest first:
    [{"id", "title", "type", "secondary", "date", "year", "cover"}]."""

    def fetch() -> list[dict]:
        out: list[dict] = []
        for page in range(MAX_PAGES):
            data = _get("/release-group", {"artist": artist_id, "limit": PAGE, "offset": page * PAGE})
            groups = [g for g in data.get("release-groups") or [] if isinstance(g, dict) and g.get("id")]
            for g in groups:
                date = g.get("first-release-date") or None
                out.append(
                    {
                        "id": g["id"],
                        "title": str(g.get("title") or ""),
                        "type": g.get("primary-type") or "Other",
                        "secondary": [str(s) for s in g.get("secondary-types") or []],
                        "date": date,
                        "year": _year(date),
                        "cover": cover(g["id"]),
                    }
                )
            if len(groups) < PAGE or len(out) >= int(data.get("release-group-count") or 0):
                break
        out.sort(key=lambda a: (a["date"] or "9999", a["title"].lower()))
        return out

    return _kept_or(("groups", artist_id), fetch)


def _pick_release(releases: list[dict]) -> dict | None:
    """The release whose tracks stand for the album: an official one, the
    earliest, with the most tracks when they tie."""
    usable = [r for r in releases if isinstance(r, dict) and r.get("media")]
    if not usable:
        return None
    official = [r for r in usable if (r.get("status") or "").lower() == "official"] or usable

    def tracks(r: dict) -> int:
        return sum(int(m.get("track-count") or len(m.get("tracks") or [])) for m in r.get("media") or [])

    return min(official, key=lambda r: (r.get("date") or "9999", -tracks(r)))


def tracks(release_group_id: str) -> list[dict]:
    """An album's tracks, from one of its releases:
    [{"disc", "number", "title", "length"}] (length in seconds, or None)."""

    def fetch() -> list[dict]:
        data = _get("/release", {"release-group": release_group_id, "inc": "recordings+media", "limit": 25})
        release = _pick_release(data.get("releases") or [])
        out = []
        for disc, medium in enumerate((release or {}).get("media") or [], start=1):
            for t in medium.get("tracks") or []:
                ms = t.get("length") or (t.get("recording") or {}).get("length")
                out.append(
                    {
                        "disc": int(medium.get("position") or disc),
                        "number": int(t.get("position") or len(out) + 1),
                        "title": str(t.get("title") or (t.get("recording") or {}).get("title") or ""),
                        "length": round(ms / 1000) if isinstance(ms, int | float) and ms > 0 else None,
                    }
                )
        return out

    return _kept_or(("tracks", release_group_id), fetch)
