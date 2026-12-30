"""What each profile watched, read from the media servers.

- Plex first (Jellyfin and Emby later). The "Read watch history" timer reads
  the Plex server's play history (/status/sessions/history/all) with the
  admin's saved Plex sign-in, newest first, back to where it stopped last
  time, and what's playing right now (/status/sessions), for how far into a
  movie or an episode people are.
- Plays belong to the server's accounts. A shared user's account number
  there is their plex.tv id, the one a profile is linked to (MediaLink). The
  server owner's plays are account 1 on their own server: they go to the
  profile linked to the plex.tv account that connected Plex, which owns the
  server. Accounts linked to no profile are skipped, and Settings lists them
  so an admin can link them.
- Kept per profile: each movie and episode watched, or partway with how far
  in, keyed by TMDB for movies and TVDB for shows (the numbers requests use;
  TMDB when Plex has no TVDB number for a show). Admins see it in Settings;
  "No longer needed" and "Watch as you go" go by it.
- Off in Settings: nothing is read, and what was kept is forgotten.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import KIND_MOVIE, KIND_TV, MEDIA_PLEX, MediaLink, Setting, User, Watch, utcnow
from . import library, media
from .media import MediaError
from .words import say

log = logging.getLogger(__name__)

ON_KEY = "watch_history"
CURSOR_KEY = "watch_plex_cursor"
LAST_KEY = "watch_plex_last"
# The server owner's account number on their own Plex server.
OWNER_ACCOUNT = "1"
PAGE = 200
# A first read stops here, however long the history is.
MOST_PLAYS = 50_000


def on(db: Session) -> bool:
    """Whether watch history is read (on unless an admin turned it off)."""
    row = db.get(Setting, ON_KEY)
    return row is None or row.value != "0"


def set_on(db: Session, value: bool) -> None:
    """Turn reading on or off. Off forgets everything kept."""
    row = db.get(Setting, ON_KEY)
    text = "1" if value else "0"
    if row is None:
        db.add(Setting(key=ON_KEY, value=text))
    else:
        row.value = text
    if not value:
        forget(db)
    db.commit()


def forget(db: Session) -> None:
    """Forget every play kept, and where reading stopped."""
    db.execute(delete(Watch))
    for key in (CURSOR_KEY, LAST_KEY):
        row = db.get(Setting, key)
        if row is not None:
            db.delete(row)
    db.commit()


# --- reading Plex ---------------------------------------------------------------------


def _get(http: httpx.Client, path: str, params: dict | None = None) -> dict:
    try:
        r = http.get(path, params=params)
    except httpx.HTTPError as e:
        raise MediaError(say("The Plex server stopped answering while its watch history was read.")) from e
    if r.status_code in (401, 403):
        raise MediaError(say("The Plex server no longer accepts the saved sign-in. Connect Plex again."), 409)
    if r.status_code != 200:
        raise MediaError(
            say("The Plex server said no ({status}) when its watch history was read.", status=r.status_code)
        )
    try:
        box = r.json().get("MediaContainer")
    except (ValueError, AttributeError) as e:
        raise MediaError(say("The Plex server sent back something unexpected.")) from e
    return box if isinstance(box, dict) else {}


def _accounts(db: Session) -> dict[str, int]:
    """{the server's account number: profile id} for linked Plex accounts.
    The owner's account 1 goes with the plex.tv account that connected Plex."""
    links = {
        link.ref: link.user_id for link in db.scalars(select(MediaLink).where(MediaLink.kind == MEDIA_PLEX))
    }
    owner_ref = media.get(db, MEDIA_PLEX).get("account_ref")
    if owner_ref and owner_ref in links:
        links[OWNER_ACCOUNT] = links[owner_ref]
    return links


def _server_names(http: httpx.Client) -> dict[str, str]:
    """{account number: name} as the Plex server knows them (only to name
    the accounts no profile is linked to)."""
    try:
        box = _get(http, "/accounts")
    except MediaError:
        return {}
    out = {}
    for a in box.get("Account") or []:
        if isinstance(a, dict) and a.get("id") is not None:
            out[str(a["id"])] = str(a.get("name") or "")
    return out


def _rating_key(path) -> str | None:
    """ "123" from "/library/metadata/123"."""
    text = str(path or "").rstrip("/")
    tail = text.rsplit("/", 1)[-1]
    return tail if tail.isdigit() else None


class _Titles:
    """The TMDB and TVDB numbers of the movies and shows in plays: from the
    library read last, else asked of the server once per run."""

    def __init__(self, http: httpx.Client):
        self.http = http
        self.known = library.plex_numbers()
        self.asked: dict[str, dict[str, str]] = {}

    def ids(self, media_kind: str, ref: str) -> dict[str, str]:
        found = self.known.get(media_kind, {}).get(ref)
        if found:
            return found
        if ref not in self.asked:
            try:
                box = _get(self.http, f"/library/metadata/{ref}", {"includeGuids": 1})
            except MediaError:
                box = {}
            items = box.get("Metadata") or [{}]
            item = items[0] if isinstance(items[0], dict) else {}
            guids = [item.get("guid")] + [g.get("id") for g in item.get("Guid") or [] if isinstance(g, dict)]
            self.asked[ref] = library.plex_ids(guids)
        return self.asked[ref]


def _number(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _what(item: dict, titles: _Titles) -> dict | None:
    """The movie or episode a play or session is of: its keys, or None when
    it isn't one (music, a home video, something no longer there)."""
    kind = item.get("type")
    if kind == "movie":
        ref = _rating_key(item.get("key")) or _number(item.get("ratingKey"))
        ids = titles.ids(KIND_MOVIE, str(ref)) if ref else {}
        tmdb = _number(ids.get("tmdb"))
        if tmdb is None:
            return None
        return {
            "media_kind": KIND_MOVIE,
            "item": f"tmdb:{tmdb}",
            "tmdb_id": tmdb,
            "tvdb_id": None,
            "season": 0,
            "episode": 0,
            "title": str(item.get("title") or ""),
        }
    if kind == "episode":
        ref = _rating_key(item.get("grandparentKey")) or item.get("grandparentRatingKey")
        ids = titles.ids(KIND_TV, str(ref)) if ref else {}
        tvdb, tmdb = _number(ids.get("tvdb")), _number(ids.get("tmdb"))
        season, episode = _number(item.get("parentIndex")), _number(item.get("index"))
        if (tvdb is None and tmdb is None) or season is None or episode is None:
            return None
        return {
            "media_kind": KIND_TV,
            "item": f"tvdb:{tvdb}" if tvdb is not None else f"tmdb:{tmdb}",
            "tmdb_id": tmdb,
            "tvdb_id": tvdb,
            "season": season,
            "episode": episode,
            "title": str(item.get("grandparentTitle") or item.get("title") or ""),
        }
    return None


def _keep(db: Session, user_id: int, what: dict, at: datetime, *, finished: bool, progress: int) -> None:
    row = db.scalar(
        select(Watch).where(
            Watch.user_id == user_id,
            Watch.item == what["item"],
            Watch.season == what["season"],
            Watch.episode == what["episode"],
        )
    )
    if row is None:
        row = Watch(user_id=user_id, source=MEDIA_PLEX, watched_at=at, **what)
        db.add(row)
        row.finished, row.progress = finished, 100 if finished else progress
        db.flush()
        return
    if finished:
        row.finished, row.progress = True, 100
    elif not row.finished:
        row.progress = progress
    if at > row.watched_at:
        row.watched_at = at
    row.tmdb_id = row.tmdb_id or what["tmdb_id"]
    row.tvdb_id = row.tvdb_id or what["tvdb_id"]
    row.title = what["title"] or row.title


def _cursor(db: Session) -> int:
    row = db.get(Setting, CURSOR_KEY)
    if row is None:
        return 0
    return _number(row.value) or 0


def _save(db: Session, key: str, value: str) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


def read_plex(db: Session) -> dict:
    """Read the Plex server's plays since last time, and what's playing.
    Returns what the Settings card shows. Raises MediaError."""
    url, token, _machine = library.plex_server(db)
    accounts = _accounts(db)
    since = _cursor(db)
    newest, plays, skipped = since, 0, set()
    with library._plex_http(url, token, media.TIMEOUT) as http:
        titles = _Titles(http)
        start, done = 0, False
        while not done and start < MOST_PLAYS:
            box = _get(
                http,
                "/status/sessions/history/all",
                {"sort": "viewedAt:desc", "X-Plex-Container-Start": start, "X-Plex-Container-Size": PAGE},
            )
            items = [i for i in box.get("Metadata") or [] if isinstance(i, dict)]
            for item in items:
                at = _number(item.get("viewedAt")) or 0
                if at < since:
                    done = True
                    break
                newest = max(newest, at)
                account = str(item.get("accountID") or "")
                user_id = accounts.get(account)
                if user_id is None:
                    skipped.add(account)
                    continue
                what = _what(item, titles)
                if what is None:
                    continue
                _keep(db, user_id, what, datetime.fromtimestamp(at, UTC), finished=True, progress=100)
                plays += 1
            total = _number(box.get("totalSize"))
            start += len(items)
            if len(items) < PAGE or (total is not None and start >= total):
                done = True
        playing = 0
        for item in _get(http, "/status/sessions").get("Metadata") or []:
            if not isinstance(item, dict):
                continue
            account = str((item.get("User") or {}).get("id") or "")
            user_id = accounts.get(account)
            if user_id is None:
                skipped.add(account)
                continue
            what = _what(item, titles)
            duration = _number(item.get("duration")) or 0
            if what is None or duration <= 0:
                continue
            pct = max(1, min(99, round(100 * (_number(item.get("viewOffset")) or 0) / duration)))
            _keep(db, user_id, what, utcnow(), finished=False, progress=pct)
            playing += 1
        names = _server_names(http)
    skipped.discard("")
    cfg = media.get(db, MEDIA_PLEX)
    owner_name = names.get(OWNER_ACCOUNT)
    if owner_name and cfg.get("account") and owner_name != cfg.get("account"):
        log.warning(
            "Plex account 1 isn't the account that connected Plex; the owner's plays may go unmatched"
        )
    last = {
        "at": time.time(),
        "plays": plays,
        "playing": playing,
        "unmatched": sorted(names.get(a) or f"Plex account {a}" for a in skipped),
        "owner": owner_name or cfg.get("account"),
    }
    _save(db, CURSOR_KEY, str(newest))
    _save(db, LAST_KEY, json.dumps(last))
    db.commit()
    if plays or playing:
        log.info("Plex watch history read: %s new plays, %s playing now", plays, playing)
    return last


def read_now() -> int:
    """The timer: read what was watched, when it's on and Plex is set up.
    Returns how many plays were new."""
    with SessionLocal() as db:
        if not on(db) or not media.ready(MEDIA_PLEX, media.get(db, MEDIA_PLEX)):
            return 0
        return read_plex(db)["plays"]


# --- what was watched -----------------------------------------------------------------


def watched_by(db: Session, media_kind: str, *, tmdb_id=None, tvdb_id=None) -> dict[int, dict]:
    """Who watched a movie or show: {profile id: {"finished": n, "partway": n,
    "last": when, "episodes": {(season, episode): finished}}}. A show is
    matched by TVDB, or TMDB when Plex had no TVDB number."""
    keys = []
    if media_kind == KIND_MOVIE and tmdb_id:
        keys.append(f"tmdb:{int(tmdb_id)}")
    if media_kind == KIND_TV:
        if tvdb_id:
            keys.append(f"tvdb:{int(tvdb_id)}")
        if tmdb_id:
            keys.append(f"tmdb:{int(tmdb_id)}")
    if not keys:
        return {}
    rows = db.scalars(select(Watch).where(Watch.media_kind == media_kind, Watch.item.in_(keys)))
    out: dict[int, dict] = {}
    for row in rows:
        mine = out.setdefault(
            row.user_id, {"finished": 0, "partway": 0, "last": row.watched_at, "episodes": {}}
        )
        mine["finished" if row.finished else "partway"] += 1
        mine["last"] = max(mine["last"], row.watched_at)
        mine["episodes"][(row.season, row.episode)] = row.finished
    return out


def status(db: Session) -> dict:
    """The Settings card: on or off, the last read, and what's kept."""
    row = db.get(Setting, LAST_KEY)
    try:
        last = json.loads(row.value) if row else {}
    except ValueError:
        last = {}
    counts = db.execute(
        select(User.id, User.display_name, User.username, func.count(Watch.id))
        .join(Watch, Watch.user_id == User.id)
        .group_by(User.id)
        .order_by(func.count(Watch.id).desc())
    ).all()
    owner = _accounts(db).get(OWNER_ACCOUNT)
    owner_user = db.get(User, owner) if owner else None
    return {
        "on": on(db),
        "plex": media.ready(MEDIA_PLEX, media.get(db, MEDIA_PLEX)),
        "read_at": last.get("at"),
        "plays": last.get("plays"),
        "playing": last.get("playing"),
        "unmatched": last.get("unmatched") or [],
        "owner": {
            "account": last.get("owner") or media.get(db, MEDIA_PLEX).get("account"),
            "profile": (owner_user.display_name or owner_user.username) if owner_user else None,
        },
        "profiles": [{"id": uid, "name": shown or name, "watched": n} for uid, shown, name, n in counts],
    }
