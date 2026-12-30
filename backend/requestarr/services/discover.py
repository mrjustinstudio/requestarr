"""The Discover page: TMDB's Trending and Popular movies and TV, and Open
Library's trending books, minus what's already on the server.

- Movies with a file in Radarr are left out. Ones Radarr is still looking
  for, or that someone has asked for, show as requested.
- Shows are matched to Sonarr by their TVDB number (TMDB lists them by its
  own number, so each show's TVDB number is looked up once and remembered).
  Shows Sonarr has complete are left out; others can still have seasons
  requested.
- Everything Discover reads from elsewhere is saved in the database
  (saved_lists), so it survives a restart and a page never waits on it:
  TMDB's Trending lists for 6 hours, Popular for a day, Open Library's for
  6 hours, each show's TVDB number for good.
- Reading Sonarr's whole library can take seconds or, when Sonarr is busy,
  minutes. So the saved copy of each library is shown while a new one is
  read in the background: every REFRESH_MINUTES, and when Radarr or Sonarr
  sends a webhook (a download finished). A page asks for a read itself
  only if that has fallen behind (LIBRARY_TTL). Only the very first read, with
  no saved copy at all, makes the page wait, for COLD_WAIT seconds at
  most; then the row says the library is on its way.
- Books: Open Library's trending lists (today's for Trending, this week's
  for Popular; no key). Bindarr says in one call which of them it already
  has; ones on the server are left out.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import (
    KIND_BOOK,
    KIND_MOVIE,
    KIND_MUSIC,
    KIND_TV,
    OPEN_STATUSES,
    MediaRequest,
    SavedList,
    utcnow,
)
from . import anime, catalog, config, library, listenbrainz, music, progress, regional, search_cache, tmdb
from .arr import ArrError, book_result, series_result
from .words import keep, say, tr

log = logging.getLogger(__name__)

ROWS = (
    ("trending", KIND_MOVIE, keep("Trending movies")),
    ("popular", KIND_MOVIE, keep("Popular movies")),
    ("anime", KIND_MOVIE, keep("Popular anime movies")),
    ("trending", KIND_TV, keep("Trending TV")),
    ("popular", KIND_TV, keep("Popular TV")),
    ("anime", KIND_TV, keep("Popular anime")),
)
SERVICE = {KIND_MOVIE: "radarr", KIND_TV: "sonarr"}
PER_ROW = 20
PAGES = {KIND_MOVIE: 2, KIND_TV: 1}
ROW_TTL = {"trending": 6 * 3600, "popular": 24 * 3600, "anime": 24 * 3600}  # TMDB's lists, by row
REFRESH_MINUTES = 15  # the background refresh (main.py) runs this often
# The refresh reads each library every REFRESH_MINUTES. A page asks for a
# new read only when the copy is older than LIBRARY_TTL (the refresh has
# fallen behind or is off)...
LIBRARY_TTL = 2 * REFRESH_MINUTES * 60
LIBRARY_KEEP = 7 * 24 * 3600  # ...but show the saved copy meanwhile, up to a week old
COLD_WAIT = 15.0  # a first read waits this long before the row says "on its way"
TVDB_MAX = 5000
SYNC = False  # tests: read libraries in the request instead of a thread

OPEN_LIBRARY = "https://openlibrary.org"
# (id, Open Library's period, row title)
BOOK_ROWS = (("trending", "daily", keep("Trending books")), ("popular", "weekly", keep("Popular books")))
ALBUM_TITLE = keep("Popular albums")
BOOK_TTL = 6 * 3600  # pull the lists again after six hours
# A page uses a saved list until it's PAGE_SLACK times its age limit; the
# background refresh renews it at the limit, so pages don't wait on it.
PAGE_SLACK = 2
BOOK_FETCH = 60  # more than a row shows: some are on the server already
BOOK_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
USER_AGENT = "Requestarr (self-hosted request app)"

_lock = threading.Lock()
# (key fingerprint, which, kind) -> (saved at, TMDB results)
_rows: dict[tuple[str, str, str], tuple[float, list[dict]]] = {}
# TMDB show number -> TVDB number (None when TMDB has none)
_tvdb: dict[int, int | None] = {}
_tvdb_loaded = False
# (service, address) -> (saved at, library)
_library: dict[tuple[str, str], tuple[float, dict]] = {}
# (service, address) -> set when the read under way ends
_loading: dict[tuple[str, str], threading.Event] = {}
# (service, address) whose library changed during a read: read it once more
_again: set[tuple[str, str]] = set()
# (service, address) -> why the last read failed
_failed: dict[tuple[str, str], ArrError] = {}
# Open Library period -> (saved at, books)
_books: dict[str, tuple[float, list[dict]]] = {}
# Times above are wall-clock seconds (time.time()), so saved copies keep
# their age across a restart.


class BookListProblem(Exception):
    pass


def clear_caches(tmdb_rows_only: bool = False) -> None:
    """Forget the saved lists, here and in the database. A new TMDB key only
    needs TMDB's rows forgotten (tmdb_rows_only): the libraries, the book
    lists and the shows' TVDB numbers don't depend on it."""
    global _tvdb_loaded
    with _lock:
        _rows.clear()
        if not tmdb_rows_only:
            _books.clear()
            _tvdb.clear()
            _tvdb_loaded = False
            _library.clear()
            _failed.clear()
            _again.clear()
    if not tmdb_rows_only:
        # Its saved list goes with the others below.
        listenbrainz.forget()
        music.forget_held()
    try:
        with SessionLocal() as db:
            q = delete(SavedList)
            if tmdb_rows_only:
                q = q.where(SavedList.key.like("row:%"))
            db.execute(q)
            db.commit()
    except Exception:
        log.exception("Discover: couldn't clear the saved lists")


# --- saved copies in the database ---------------------------------------------------


def _save(key: str, data) -> None:
    """Keep a list in the database. A failure only costs a slower page after
    a restart, so it's logged, not raised."""
    try:
        text = json.dumps(data, separators=(",", ":"))
        with SessionLocal() as db:
            row = db.get(SavedList, key)
            if row is None:
                db.add(SavedList(key=key, saved_at=utcnow(), data=text))
            else:
                row.saved_at, row.data = utcnow(), text
            db.commit()
    except Exception:
        log.exception("Discover: couldn't save %s", key)


def _load(key: str) -> tuple[float, object] | None:
    """(saved at, data) for a list kept by _save, or None."""
    try:
        with SessionLocal() as db:
            row = db.get(SavedList, key)
            if row is None:
                return None
            saved = row.saved_at if row.saved_at.tzinfo else row.saved_at.replace(tzinfo=UTC)
            return saved.timestamp(), json.loads(row.data)
    except Exception:
        log.exception("Discover: couldn't read the saved %s", key)
        return None


def _int_keys(data: dict) -> dict:
    """JSON turns number keys into strings; this turns them back."""
    return {int(k): v for k, v in data.items()}


def _library_key(key: tuple[str, str]) -> str:
    return f"library:{key[0]}:{_fingerprint(key[1])}"


def _row_key(key: tuple[str, str, str]) -> str:
    return "row:" + ":".join(key)


def _fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def _year(date: str | None) -> int | None:
    return int(date[:4]) if date and date[:4].isdigit() else None


def _tmdb_row(tm: tmdb.Tmdb, fp: str, which: str, kind: str, slack: float = PAGE_SLACK) -> list[dict]:
    """TMDB's list for a row, in the client's language and country: the
    saved one while it's younger than slack times its age limit, else a new
    one. If TMDB doesn't answer, the saved one is used while there is one."""
    place = regional.Place(tm.language, tm.region or regional.DEFAULT_REGION)
    # US English rows keep the key they had before languages came in.
    key = (fp, which, kind) if place.is_default else (fp, which, kind, place.tag)
    now = time.time()
    with _lock:
        hit = _rows.get(key)
    if hit is None:
        hit = _load(_row_key(key))
        if hit is not None:
            with _lock:
                _rows.setdefault(key, hit)
    if hit and now - hit[0] < ROW_TTL[which] * slack:
        return hit[1]
    try:
        items = [i for i in tm.row(kind, which, PAGES[kind]) if i.get("id") and not i.get("adult")]
    except tmdb.TmdbError:
        if hit:
            return hit[1]
        raise
    with _lock:
        _rows[key] = (now, items)
    _save(_row_key(key), items)
    return items


def _read_library(key: tuple[str, str], cfg: dict, load, changed: bool = False) -> threading.Event:
    """Start reading a library, unless a read is already under way. The
    event is set when it ends. changed: the library changed (a webhook), so
    a read already under way may have missed it; read once more after it."""
    service = key[0]
    with _lock:
        running = _loading.get(key)
        if running is not None:
            if changed:
                _again.add(key)
            return running
        done = _loading[key] = threading.Event()

    def read_once() -> None:
        began = time.monotonic()
        try:
            with config.client(service, cfg["url"], cfg["api_key"]) as arr:
                data = load(arr)
            with _lock:
                _library[key] = (time.time(), data)
                _failed.pop(key, None)
            _save(_library_key(key), data)
            took = time.monotonic() - began
            if took > COLD_WAIT:
                log.info("Discover: reading %s's library took %.0f s", service.title(), took)
        except ArrError as e:
            log.info("Discover: couldn't read %s's library: %s", service.title(), e)
            with _lock:
                _failed[key] = e
        except Exception:
            log.exception("Discover: reading %s's library failed", service.title())
            with _lock:
                _failed[key] = ArrError(say("Couldn't read {service}'s library.", service=service.title()))

    def work() -> None:
        try:
            while True:
                read_once()
                with _lock:
                    if key not in _again:
                        break
                    _again.discard(key)
        finally:
            with _lock:
                _loading.pop(key, None)
            done.set()

    if SYNC:
        work()
    else:
        threading.Thread(target=work, name=f"discover-{service}", daemon=True).start()
    return done


def _saved_library(key: tuple[str, str]) -> tuple[float, dict] | None:
    """The library as last read: from memory, or saved before a restart."""
    with _lock:
        hit = _library.get(key)
    if hit is None:
        saved = _load(_library_key(key))
        if saved is not None:
            hit = (saved[0], _int_keys(saved[1]))
            with _lock:
                hit = _library.setdefault(key, hit)
    return hit


def _cached_library(service: str, cfg: dict, load) -> dict:
    key = (service, cfg["url"])
    now = time.time()
    hit = _saved_library(key)
    if hit and now - hit[0] < LIBRARY_KEEP:
        if now - hit[0] >= LIBRARY_TTL:
            _read_library(key, cfg, load)  # in the background; this view uses the last copy
        return hit[1]
    if not _read_library(key, cfg, load).wait(COLD_WAIT):
        raise ArrError(
            tr(
                "Still reading {service}'s library: it's slow to answer right now. Try again in a minute.",
                service=service.title(),
            )
        )
    with _lock:
        hit = _library.get(key)
        failed = _failed.get(key)
    if hit is None:
        raise failed or ArrError(tr("Couldn't read {service}'s library.", service=service.title()))
    return hit[1]


def _load_movies(radarr) -> dict[int, dict]:
    return {tmdb_id: _movie_have(m) for tmdb_id, m in radarr.library().items()}


def _movie_have(m: dict) -> dict:
    have = {"has_file": bool(m.get("hasFile")), "monitored": bool(m.get("monitored"))}
    if have["monitored"] and not have["has_file"]:
        # Not out yet, or being looked for (the badge says which).
        have["waiting"] = progress.movie_waiting(m)
    return have


def _load_shows(sonarr) -> dict[int, dict]:
    return {tvdb_id: _show_have(s) for tvdb_id, s in sonarr.library().items()}


def _show_have(s: dict) -> dict:
    # Only the seasons (and what Sonarr is still waiting for): that's all
    # the pages look at, and it keeps the saved copy small.
    r = series_result(s)
    have = {"seasons": r["seasons"]}
    if r["waiting"]:
        have["waiting"] = r["waiting"]
    return have


LOADERS = {"radarr": _load_movies, "sonarr": _load_shows}


def _better_movie(a: dict, b: dict) -> dict:
    """Of two servers' copies of a movie: the one with the file, or the
    one looking for it."""
    rank = lambda m: (m.get("has_file", False), m.get("monitored", False))  # noqa: E731
    return b if rank(b) > rank(a) else a


def _better_show(a: dict, b: dict) -> dict:
    """Two servers' copies of a show, season by season: the most episodes
    of each."""
    seasons: dict[int, dict] = {s["number"]: s for s in a.get("seasons") or []}
    for s in b.get("seasons") or []:
        mine = seasons.get(s["number"])
        if mine is None:
            seasons[s["number"]] = s
            continue
        best = (
            s if (s.get("complete"), s.get("have", 0)) > (mine.get("complete"), mine.get("have", 0)) else mine
        )
        seasons[s["number"]] = best | {"monitored": bool(mine.get("monitored") or s.get("monitored"))}
    out = {"seasons": [seasons[n] for n in sorted(seasons)]}
    waiting = a.get("waiting") or b.get("waiting")
    if waiting:
        out["waiting"] = waiting
    return out


MERGE = {"radarr": _better_movie, "sonarr": _better_show}


def _on_servers(db: Session, service: str, four_k: bool = False) -> dict[int, dict]:
    """What the service's servers have (its 4K ones with ``four_k``), read
    together: a title on any of them is on the server. A server that can't
    be read is left out while another can be."""
    merged: dict[int, dict] = {}
    problem: ArrError | None = None
    read = 0
    for cfg in config.servers(db, service, four_k, ready=True):
        try:
            library = _cached_library(service, cfg, LOADERS[service])
        except ArrError as e:
            log.info("Discover: %s (%s) can't be read: %s", cfg["name"], service, e)
            problem = problem or e
            continue
        read += 1
        for ident, have in library.items():
            merged[ident] = MERGE[service](merged[ident], have) if ident in merged else have
    if problem and not read:
        raise problem
    return merged


def server_with(db: Session, service: str, ident: int | None) -> dict:
    """The Radarr or Sonarr (not 4K) that has this movie or show, the one
    with its files first; the default one when none has it, or when only
    one is connected."""
    default = config.get_config(db, service)
    cfgs = config.servers(db, service, False, ready=True)
    if ident is None or len(cfgs) < 2:
        return default
    best, best_rank = None, None
    for cfg in cfgs:
        try:
            have = _cached_library(service, cfg, LOADERS[service]).get(ident)
        except ArrError:
            continue
        if not have:
            continue
        if service == "radarr":
            rank = (bool(have.get("has_file")), bool(have.get("monitored")))
        else:
            seasons = have.get("seasons") or []
            rank = (sum(s.get("have", 0) for s in seasons), any(s.get("monitored") for s in seasons))
        if best_rank is None or rank > best_rank:
            best, best_rank = cfg, rank
    return best or default


def _movies_on_server(db: Session) -> dict[int, dict]:
    return _on_servers(db, "radarr")


def _shows_on_server(db: Session) -> dict[int, dict]:
    return _on_servers(db, "sonarr")


def movies_in_4k(db: Session) -> dict[int, dict]:
    """What the 4K Radarr servers have."""
    return _on_servers(db, "radarr", True)


def shows_in_4k(db: Session) -> dict[int, dict]:
    return _on_servers(db, "sonarr", True)


def movies_available(db: Session) -> dict[int, dict]:
    """What the pages count as on the server: Radarr's (not 4K) servers,
    and movies Plex, Jellyfin or Emby has even when Radarr doesn't
    (``media``: which one)."""
    out = dict(_movies_on_server(db))
    for tmdb_id, kind in library.movies_on_media().items():
        have = out.get(tmdb_id)
        if not (have and have.get("has_file")):
            out[tmdb_id] = (have or {"monitored": False}) | {"has_file": True, "media": kind}
    return out


def shows_available(db: Session) -> dict[int, dict]:
    """Sonarr's (not 4K) servers, and the seasons Plex, Jellyfin or Emby
    has episodes of. A show only a library has says ``media_only``: its
    seasons are only the ones there, so it can't be called complete."""
    out = dict(_shows_on_server(db))
    for tvdb_id, seasons in library.shows_on_media().items():
        have = out.get(tvdb_id)
        merged = library.add_media_seasons((have or {}).get("seasons") or [], seasons, add_new=True)
        out[tvdb_id] = (have or {"media_only": True}) | {"seasons": merged}
    return out


def library_changed(service: str) -> None:
    """A webhook from Radarr or Sonarr (a download finished, say): read those
    libraries again in the background, so Discover stops offering what just
    arrived. Only once Discover has a copy to refresh."""
    if service not in LOADERS:
        return
    # Searches kept from before it arrived would still say it's coming.
    search_cache.forget({"radarr": KIND_MOVIE, "sonarr": KIND_TV}[service])
    with SessionLocal() as db:
        cfgs = config.servers(db, service, ready=True)
    for cfg in cfgs:
        key = (service, cfg["url"])
        if _saved_library(key) is None:
            continue
        _read_library(key, cfg, LOADERS[service], changed=True)


def servers_changed(service: str) -> None:
    """A Radarr, Sonarr or Lidarr was added, changed or removed: searches
    kept from before ask the servers there are now, and Popular albums ask
    Lidarr again."""
    if service in LOADERS:
        search_cache.forget({"radarr": KIND_MOVIE, "sonarr": KIND_TV}[service])
    if service == "lidarr":
        music.forget_held()


def _asked(db: Session, kind: str) -> set[int]:
    col = MediaRequest.tmdb_id if kind == KIND_MOVIE else MediaRequest.tvdb_id
    stmt = select(col).where(
        MediaRequest.kind == kind, MediaRequest.status.in_(OPEN_STATUSES), MediaRequest.redo.is_(False)
    )
    return {v for v in db.scalars(stmt) if v}


def _movie_items(db: Session, raw: list[dict]) -> list[dict]:
    library = movies_available(db)
    asked = _asked(db, KIND_MOVIE)
    items = []
    for m in raw:
        tid = m["id"]
        have = library.get(tid)
        if have and have["has_file"]:
            continue
        items.append(
            {
                "kind": KIND_MOVIE,
                "tmdb_id": tid,
                "title": m.get("title") or m.get("original_title") or "",
                "year": _year(m.get("release_date")),
                "poster": tmdb.poster(m.get("poster_path")),
                "overview": (m.get("overview") or "")[:600],
                "state": "requested" if tid in asked or (have and have["monitored"]) else "none",
                "waiting": (have or {}).get("waiting"),
            }
        )
    return items


def _tvdb_ids(tm: tmdb.Tmdb, tmdb_ids: list[int]) -> dict[int, int | None]:
    """Each show's TVDB number. Looked up once and kept for good (a show's
    number doesn't change), in the database too."""
    global _tvdb_loaded
    if not _tvdb_loaded:
        saved = _load("tvdb")
        with _lock:
            if saved is not None:
                for t, tvdb in _int_keys(saved[1]).items():
                    _tvdb.setdefault(t, tvdb)
            _tvdb_loaded = True
    with _lock:
        missing = [t for t in tmdb_ids if t not in _tvdb]
    if missing:

        def one(t: int) -> tuple[int, int | None, bool]:
            try:
                return t, tm.tvdb_id(t), True
            except tmdb.TmdbError as e:
                log.info("TMDB show %s: %s", t, e)
                return t, None, False

        with ThreadPoolExecutor(max_workers=8) as pool:
            found = list(pool.map(one, missing))
        with _lock:
            if len(_tvdb) > TVDB_MAX:
                _tvdb.clear()
            for t, tvdb, ok in found:
                if ok:
                    _tvdb[t] = tvdb
            keep = dict(_tvdb)
        if any(ok for _, _, ok in found):
            _save("tvdb", keep)
    with _lock:
        return {t: _tvdb.get(t) for t in tmdb_ids}


def _tv_items(db: Session, tm: tmdb.Tmdb, raw: list[dict]) -> list[dict]:
    tvdb = _tvdb_ids(tm, [t["id"] for t in raw])
    library = shows_available(db)
    asked = _asked(db, KIND_TV)
    items = []
    for t in raw:
        tvdb_id = tvdb.get(t["id"])
        if not tvdb_id:
            continue
        show = library.get(tvdb_id)
        seasons = (show or {}).get("seasons") or []
        if seasons and all(s["complete"] for s in seasons) and not show.get("media_only"):
            continue
        busy = bool(seasons) and all(s["complete"] or s["monitored"] for s in seasons)
        items.append(
            {
                "kind": KIND_TV,
                "tmdb_id": t["id"],
                "tvdb_id": tvdb_id,
                "title": t.get("name") or t.get("original_name") or "",
                "year": _year(t.get("first_air_date")),
                "poster": tmdb.poster(t.get("poster_path")),
                "overview": (t.get("overview") or "")[:600],
                # Some seasons may be on the server already; the season
                # picker shows which.
                "in_library": show is not None,
                "state": "requested" if tvdb_id in asked or busy else "none",
                "waiting": (show or {}).get("waiting"),
            }
        )
    return items


# --- books ------------------------------------------------------------------------


def _open_library(period: str, slack: float = PAGE_SLACK) -> list[dict]:
    """Open Library's trending books for ``period``, as Bindarr search
    results. Saved like TMDB's lists; if Open Library doesn't answer, the
    saved list is used while there is one."""
    now = time.time()
    with _lock:
        hit = _books.get(period)
    if hit is None:
        hit = _load(f"books:{period}")
        if hit is not None:
            with _lock:
                hit = _books.setdefault(period, hit)
    if hit and now - hit[0] < BOOK_TTL * slack:
        return hit[1]
    try:
        with httpx.Client(
            base_url=OPEN_LIBRARY,
            timeout=BOOK_TIMEOUT,
            transport=config.TRANSPORT,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            follow_redirects=True,
        ) as http:
            r = http.get(f"/trending/{period}.json", params={"limit": BOOK_FETCH})
            r.raise_for_status()
            works = r.json().get("works") or []
    except (httpx.HTTPError, ValueError, AttributeError) as e:
        log.info("Discover: Open Library's %s list: %s", period, e)
        if hit:
            return hit[1]
        raise BookListProblem(
            tr("Open Library didn't answer. Pull down to try again in a few minutes.")
        ) from e
    books, seen = [], set()
    for w in works:
        work = str(w.get("key") or "").rsplit("/", 1)[-1]
        if not work.startswith("OL") or work in seen or not w.get("title"):
            continue
        seen.add(work)
        cover = w.get("cover_i")
        year = w.get("first_publish_year")
        books.append(
            {
                "provider": "open_library",
                "foreign_id": work,
                "title": str(w["title"])[:512],
                "authors": [str(a) for a in (w.get("author_name") or [])[:3]],
                "cover_url": f"https://covers.openlibrary.org/b/id/{cover}-M.jpg" if cover else None,
                "published_date": str(year) if year else None,
            }
        )
    # Ones with a cover first, so the row looks like the others.
    books.sort(key=lambda b: b["cover_url"] is None)
    with _lock:
        _books[period] = (now, books)
    _save(f"books:{period}", books)
    return books


def _book_items(db: Session, books: list[dict], skip: set[str]) -> list[dict]:
    books = [b for b in books if b["foreign_id"] not in skip]
    try:
        with config.client_for(db, "bindarr") as bindarr:
            libraries = bindarr.match(
                [
                    {
                        "provider": b["provider"],
                        "foreign_id": b["foreign_id"],
                        "title": b["title"],
                        "author": (b["authors"] or [None])[0],
                    }
                    for b in books
                ]
            )
    except ArrError as e:
        # Requesting still checks with Bindarr; the row just can't hide
        # what's there.
        log.info("Discover: couldn't ask Bindarr which books it has: %s", e)
        libraries = [None] * len(books)
    items = []
    for b, held in zip(books, libraries, strict=False):
        catalog.remember_book(b)
        item = catalog.book_states(db, book_result(b | {"library": held}))
        if item["state"] != "available":
            items.append(item)
    return items


def _book_rows(db: Session, which_row: str | None = None) -> dict:
    if not config.is_ready(config.get_config(db, "bindarr")):
        return {"ready": False, "rows": []}
    out, shown = [], set()
    for which, period, title in BOOK_ROWS:
        row = {
            "id": f"{which}-{KIND_BOOK}",
            "kind": KIND_BOOK,
            "title": tr(title),
            "items": [],
            "error": None,
        }
        try:
            row["items"] = _book_items(db, _open_library(period), shown)[:PER_ROW]
            # A book in both lists shows once, in the first.
            shown |= {i["foreign_id"] for i in row["items"]}
        except BookListProblem as e:
            row["error"] = str(e)
        if which_row in (None, which):
            out.append(row)
        if which == which_row:
            break
    return {"ready": True, "rows": out}


def _album_rows(db: Session, which_row: str | None = None) -> dict:
    """Music has one row, Popular albums, from ListenBrainz. Off (an admin's
    switch): "off", and no row. No list yet (ListenBrainz hasn't answered
    once): no row."""
    if not config.is_ready(config.get_config(db, "lidarr")):
        return {"ready": False, "rows": []}
    if which_row not in (None, "popular"):
        return {"ready": True, "rows": []}
    if not listenbrainz.is_on(db):
        return {"ready": True, "off": True, "rows": []}
    albums = listenbrainz.popular(db)
    if not albums:
        return {"ready": True, "rows": []}
    row = {
        "id": f"popular-{KIND_MUSIC}",
        "kind": KIND_MUSIC,
        "title": tr(ALBUM_TITLE),
        "items": music.popular_rows(db, albums, PER_ROW),
        "error": None,
    }
    return {"ready": True, "rows": [row]}


def _shows(db: Session, which: str, service: str) -> bool:
    """Whether a TMDB row shows: its app is connected, and for Popular
    anime, any ready server of it (not a 4K one) does something of its
    own with anime (a folder and profile, or tags), since a rule may send
    anime there."""
    if not config.is_ready(config.get_config(db, service)):
        return False
    return which != "anime" or any(
        anime.has_settings(c) for c in config.servers(db, service, False, ready=True)
    )


def rows(
    db: Session, kind: str | None = None, which_row: str | None = None, place: regional.Place | None = None
) -> dict:
    """Every row of ``kind`` (movies and TV when not given) whose app is
    connected, or only the Trending or Popular one (which_row), so a page
    can show its first row before the others are ready. A row that can't
    be loaded says why instead of failing the page. Titles come in the
    place's language and Popular follows its country (the server's place
    when not given)."""
    if kind == KIND_BOOK:
        return _book_rows(db, which_row)
    if kind == KIND_MUSIC:
        return _album_rows(db, which_row)
    key = tmdb.get_key(db)
    if not key:
        return {"ready": False, "rows": []}
    place = place or regional.server_place(db)
    fp = _fingerprint(key)
    out = []
    with tmdb.Tmdb(key, transport=config.TRANSPORT, language=place.language, region=place.region) as tm:
        for which, row_kind, title in ROWS:
            if kind and row_kind != kind or which_row and which != which_row:
                continue
            if not _shows(db, which, SERVICE[row_kind]):
                continue
            row = {
                "id": f"{which}-{row_kind}",
                "kind": row_kind,
                "title": tr(title),
                "items": [],
                "error": None,
            }
            try:
                raw = _tmdb_row(tm, fp, which, row_kind)
                items = _movie_items(db, raw) if row_kind == KIND_MOVIE else _tv_items(db, tm, raw)
                row["items"] = items[:PER_ROW]
            except (tmdb.TmdbError, ArrError) as e:
                log.info("Discover %s: %s", title, e)
                row["error"] = str(e)
            out.append(row)
    return {"ready": True, "rows": out}


def refresh() -> None:
    """Run every REFRESH_MINUTES (main.py): read Radarr's and Sonarr's
    libraries again and renew each list that has reached its age limit, so
    pages find them ready instead of waiting."""
    with SessionLocal() as db:
        shown = {(which, kind) for which, kind, _ in ROWS if _shows(db, which, SERVICE[kind])}
        every = [(service, c) for service in LOADERS for c in config.servers(db, service, ready=True)]
        key = tmdb.get_key(db)
        books = config.is_ready(config.get_config(db, "bindarr"))
        albums = config.is_ready(config.get_config(db, "lidarr")) and listenbrainz.is_on(db)
        # The server's language and country, and the ones people picked.
        places = regional.in_use(db)
    for service, cfg in every:
        _read_library((service, cfg["url"]), cfg, LOADERS[service])
    if key:
        fp = _fingerprint(key)
        for place in places:
            with tmdb.Tmdb(
                key, transport=config.TRANSPORT, language=place.language, region=place.region
            ) as tm:
                for which, kind, title in ROWS:
                    if (which, kind) not in shown:
                        continue
                    try:
                        raw = _tmdb_row(tm, fp, which, kind, slack=1)
                        if kind == KIND_TV:
                            _tvdb_ids(tm, [t["id"] for t in raw])
                    except tmdb.TmdbError as e:
                        log.info("Discover refresh, %s (%s): %s", title, place.tag, e)
    if books:
        for _, period, title in BOOK_ROWS:
            try:
                _open_library(period, slack=1)
            except BookListProblem as e:
                log.info("Discover refresh, %s: %s", title, e)
    if albums:
        # Once a day (the list's own age limit); a failure keeps the old list.
        # Then Lidarr is asked about its albums, so pages find that ready.
        with SessionLocal() as db:
            found = listenbrainz.popular(db, slack=1)
            if found:
                try:
                    music.popular_rows(db, found, PER_ROW, wait=True)
                except ArrError as e:
                    log.info("Discover refresh, Popular albums: %s", e)
