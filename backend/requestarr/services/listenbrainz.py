"""Popular albums, for Discover's Music tab: the albums people listened to
most last week on ListenBrainz (listenbrainz.org, the open listening
statistics site of the MetaBrainz Foundation, which also runs MusicBrainz).

- Once a day the server asks for ListenBrainz's sitewide list of albums
  (release groups) for last week (range=week), with no account and no key. Nothing about
  the server or its people is sent; the User-Agent says only "Requestarr",
  its version and its website address (requestarr.app), as MusicBrainz
  gets it: never an email or the server's own address. The background
  refresh asks (discover.refresh), so pages don't wait; only a server that
  has never had a list asks from a page.
- The list is saved in the database (saved_lists), so a restart doesn't ask
  again. When ListenBrainz doesn't answer, the last list stays (yesterday's,
  or older, up to two weeks) and it isn't asked again for six hours; with no
  list at all, Discover's Music tab says so.
- An answer that isn't JSON (a web page: ListenBrainz's browser check) is
  its own case, found before anything is read. It isn't worked around: no
  other address, no browser-like User-Agent, no quick retry. The six-hour
  rest holds, and the ListenBrainz card (Settings > Connections) says so.
- An album that's in the list twice shows once (by its release group).
- An admin can turn it off (Settings > Connections, the ListenBrainz card).
  Off, ListenBrainz is never asked and the row isn't there.
- Discover shows each album with Lidarr's copy where it has one, and leaves
  out the ones already on the server (music.popular_rows).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import UTC, datetime

import httpx
from sqlalchemy.orm import Session

from .. import __version__
from ..db import SessionLocal
from ..models import SavedList, Setting, utcnow

log = logging.getLogger(__name__)

URL = "https://api.listenbrainz.org/1/stats/sitewide/release-groups"
# Who's asking: the program's name, version and website, as MusicBrainz gets
# it. ListenBrainz asks for a way to reach the maintainers; the owner chose
# the website. Never an email or the server's own address.
USER_AGENT = f"Requestarr/{__version__} ( https://requestarr.app )"
HEADERS = {"User-Agent": USER_AGENT, "Accept": "application/json"}
TIMEOUT = httpx.Timeout(15.0, connect=5.0)
EVERY = 24 * 3600.0  # ask once a day
PAGE_SLACK = 2  # a page uses a list up to two days old; the refresh renews it at one
# After no answer, wait six hours before asking again: at most four tries a
# day while it's down (the saved list stays meanwhile).
REST_FOR = 6 * 3600.0
# A saved list older than this isn't shown: the row hides until a new one.
MAX_AGE = 14 * 24 * 3600.0
# How many ListenBrainz sends, more than a row shows: some are on the server
# already. Nothing past this many is kept, and a bigger answer is refused.
COUNT = 100
MAX_BYTES = 1_000_000
SAVED = "albums:popular"
_ON_KEY = "listenbrainz"
MBID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# Tests swap in a fake ListenBrainz here.
TRANSPORT: httpx.BaseTransport | None = None

# What went wrong the last time it was asked, for the ListenBrainz card.
BROWSER_CHECK = "browser_check"
NO_ANSWER = "no_answer"


class BrowserCheck(ValueError):
    """ListenBrainz sent a web page (its browser check), not the list."""


_lock = threading.Lock()
_ask = threading.Lock()
# (saved at, albums), wall-clock seconds so the age survives a restart
_kept: tuple[float, list[dict]] | None = None
_resting_until = 0.0
# (when, BROWSER_CHECK or NO_ANSWER) of the last ask that brought no list
_problem: tuple[float, str] | None = None
# Both are saved too (wall-clock seconds), so a restart keeps the rest and
# the card's reason: read once, on the first look after a start.
_REST_KEY = "listenbrainz.rest"
_rest_read = False
_rest_lock = threading.Lock()  # a page that comes meanwhile waits for it


def is_on(db: Session) -> bool:
    """Whether ListenBrainz may be asked (on unless an admin turned it off)."""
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
    """Tests: memory emptied, as after a restart (a saved list or rest stays)."""
    global _kept, _resting_until, _problem, _rest_read
    with _lock:
        _kept = None
        _resting_until = 0.0
        _problem = None
        _rest_read = False


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).isoformat()


def _read_rest() -> None:
    """The rest and the reason saved before a restart, once."""
    global _rest_read
    if _rest_read:
        return
    with _rest_lock:
        if not _rest_read:
            _load_rest()
            _rest_read = True


def _load_rest() -> None:
    global _resting_until, _problem
    try:
        with SessionLocal() as db:
            row = db.get(Setting, _REST_KEY)
            saved = json.loads(row.value) if row and row.value else None
        if not isinstance(saved, dict) or saved.get("what") not in (BROWSER_CHECK, NO_ANSWER):
            return
        at, until = float(saved["at"]), float(saved["until"])
    except Exception:
        log.exception("ListenBrainz: couldn't read the saved rest")
        return
    left = min(until - time.time(), REST_FOR)
    with _lock:
        if _problem is None:
            _problem = (at, saved["what"])
            if left > 0:
                _resting_until = max(_resting_until, time.monotonic() + left)


def _note(what: str | None) -> None:
    """The last ask brought no list (``what`` says why: rest REST_FOR),
    or brought one (None). Kept in memory and saved."""
    global _resting_until, _problem
    now = time.time()
    with _lock:
        if what:
            _resting_until = time.monotonic() + REST_FOR
            _problem = (now, what)
        else:
            _problem = None
    value = json.dumps({"what": what, "at": now, "until": now + REST_FOR}) if what else ""
    try:
        with SessionLocal() as db:
            row = db.get(Setting, _REST_KEY)
            if row is None:
                if what:
                    db.add(Setting(key=_REST_KEY, value=value))
            else:
                row.value = value
            db.commit()
    except Exception:
        log.exception("ListenBrainz: couldn't save the rest")


def state(db: Session) -> dict:
    """For the ListenBrainz card: on or off, the last list (when, how many
    albums, whether it's young enough to show), and why the last ask
    brought none, with when it's asked again."""
    _read_rest()
    hit = _saved()
    with _lock:
        problem = _problem
        resting = _resting_until - time.monotonic()
    return {
        "on": is_on(db),
        "list": {"at": _iso(hit[0]), "albums": len(hit[1]), "shown": _young(hit) is not None}
        if hit
        else None,
        "problem": {
            "what": problem[1],
            "at": _iso(problem[0]),
            "again_at": _iso(time.time() + resting) if resting > 0 else None,
        }
        if problem
        else None,
    }


def _saved() -> tuple[float, list[dict]] | None:
    """The last list: from memory, or saved before a restart."""
    global _kept
    with _lock:
        if _kept is not None:
            return _kept
    try:
        with SessionLocal() as db:
            row = db.get(SavedList, SAVED)
            if row is None:
                return None
            saved = row.saved_at if row.saved_at.tzinfo else row.saved_at.replace(tzinfo=UTC)
            hit = (saved.timestamp(), json.loads(row.data))
    except Exception:
        log.exception("ListenBrainz: couldn't read the saved list")
        return None
    with _lock:
        _kept = _kept or hit
        return _kept


def _save(albums: list[dict]) -> None:
    """Keep the list. A failure only means asking again after a restart."""
    global _kept
    with _lock:
        _kept = (time.time(), albums)
    try:
        text = json.dumps(albums, separators=(",", ":"))
        with SessionLocal() as db:
            row = db.get(SavedList, SAVED)
            if row is None:
                db.add(SavedList(key=SAVED, saved_at=utcnow(), data=text))
            else:
                row.saved_at, row.data = utcnow(), text
            db.commit()
    except Exception:
        log.exception("ListenBrainz: couldn't save the list")


def _young(hit: tuple[float, list[dict]] | None) -> list[dict] | None:
    """A saved list while it's under MAX_AGE."""
    if hit and time.time() - hit[0] < MAX_AGE:
        return hit[1]
    return None


def _is_id(value: str) -> bool:
    return bool(MBID.match(value))


def albums_of(payload: dict) -> list[dict]:
    """ListenBrainz's release groups, each once, in its order: the parts of
    an album row Discover needs."""
    out, seen = [], set()
    for item in payload.get("release_groups") or []:
        if len(out) >= COUNT:
            break
        if not isinstance(item, dict):
            continue
        mbid = str(item.get("release_group_mbid") or "").strip().lower()
        name = str(item.get("release_group_name") or "").strip()
        if not _is_id(mbid) or not name or mbid in seen:
            continue
        seen.add(mbid)
        artists = [a for a in (str(x).strip().lower() for x in item.get("artist_mbids") or []) if _is_id(a)]
        out.append(
            {
                "foreign_id": mbid,
                "title": name[:512],
                "artist": str(item.get("artist_name") or "").strip()[:512],
                "artist_id": artists[0] if artists else None,
            }
        )
    return out


def _fetch() -> list[dict]:
    with httpx.Client(timeout=TIMEOUT, transport=TRANSPORT, headers=HEADERS, follow_redirects=False) as http:
        r = http.get(URL, params={"range": "week", "count": COUNT})
    if r.status_code == 204:
        raise ValueError("last week's list isn't worked out yet")
    # A web page instead of JSON (a 2xx or a 403) is its browser check:
    # known before parsing.
    page = "json" not in r.headers.get("content-type", "").lower() or r.content.lstrip()[:1] == b"<"
    if r.status_code == 403 and page:
        raise BrowserCheck("a web page, not the list")
    r.raise_for_status()
    if len(r.content) > MAX_BYTES:
        raise ValueError("an answer too big to be the list")
    if page:
        raise BrowserCheck("a web page, not the list")
    body = r.json()
    payload = body.get("payload") if isinstance(body, dict) else None
    if not isinstance(payload, dict):
        raise ValueError("an answer without a payload")
    return albums_of(payload)


def popular(db: Session, slack: float = PAGE_SLACK) -> list[dict] | None:
    """Last week's popular albums (ListenBrainz's range=week). ListenBrainz
    is asked when the saved list is ``slack`` days old, or there's none;
    when it doesn't answer, the saved list stays while it's under MAX_AGE.
    None: turned off, or no list young enough."""
    if not is_on(db):
        return None
    _read_rest()
    hit = _saved()
    if hit and time.time() - hit[0] < EVERY * slack:
        return hit[1]
    # One question at a time: a page that waited uses the first one's answer.
    with _ask:
        again = _saved()
        if again and time.time() - again[0] < EVERY * slack:
            return again[1]
        with _lock:
            resting = time.monotonic() < _resting_until
        if resting:
            return _young(again)
        try:
            albums = _fetch()
            if not albums:
                raise ValueError("an empty list")
        except BrowserCheck:
            log.warning("ListenBrainz asked for a browser check, so there's no list this time")
            _note(BROWSER_CHECK)
            return _young(again)
        except (httpx.HTTPError, ValueError, TypeError, AttributeError, RecursionError) as e:
            log.info("ListenBrainz's popular albums: %s", e)
            _note(NO_ANSWER)
            return _young(again)
        if _problem is not None:
            _note(None)
        _save(albums)
        return albums
