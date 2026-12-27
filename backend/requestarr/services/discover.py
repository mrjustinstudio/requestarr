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
from ..models import KIND_BOOK, KIND_MOVIE, KIND_TV, OPEN_STATUSES, MediaRequest, SavedList, utcnow
from . import catalog, config, tmdb
from .arr import ArrError, book_result, series_result

log = logging.getLogger(__name__)

ROWS = (
    ("trending", KIND_MOVIE, "Trending movies"),
    ("popular", KIND_MOVIE, "Popular movies"),
    ("trending", KIND_TV, "Trending TV"),
    ("popular", KIND_TV, "Popular TV"),
)
SERVICE = {KIND_MOVIE: "radarr", KIND_TV: "sonarr"}
PER_ROW = 20
PAGES = {KIND_MOVIE: 2, KIND_TV: 1}
ROW_TTL = {"trending": 6 * 3600, "popular": 24 * 3600}  # TMDB's lists, by row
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
BOOK_ROWS = (("trending", "daily", "Trending books"), ("popular", "weekly", "Popular books"))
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
    """TMDB's list for a row: the saved one while it's younger than slack
    times its age limit, else a new one. If TMDB doesn't answer, the saved
    one is used while there is one."""
    key = (fp, which, kind)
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
                _failed[key] = ArrError(f"Couldn't read {service.title()}'s library.")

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
            f"Still reading {service.title()}'s library: it's slow to answer right now. "
            "Try again in a minute."
        )
    with _lock:
        hit = _library.get(key)
        failed = _failed.get(key)
    if hit is None:
        raise failed or ArrError(f"Couldn't read {service.title()}'s library.")
    return hit[1]


def _load_movies(radarr) -> dict[int, dict]:
    return {
        tmdb_id: {"has_file": bool(m.get("hasFile")), "monitored": bool(m.get("monitored"))}
        for tmdb_id, m in radarr.library().items()
    }


def _load_shows(sonarr) -> dict[int, dict]:
    # Only the seasons: that's all Discover looks at, and it keeps the
    # saved copy small.
    return {tvdb_id: {"seasons": series_result(s)["seasons"]} for tvdb_id, s in sonarr.library().items()}


LOADERS = {"radarr": _load_movies, "sonarr": _load_shows}


def _movies_on_server(db: Session) -> dict[int, dict]:
    return _cached_library("radarr", config.get_config(db, "radarr"), _load_movies)


def _shows_on_server(db: Session) -> dict[int, dict]:
    return _cached_library("sonarr", config.get_config(db, "sonarr"), _load_shows)


def library_changed(service: str) -> None:
    """A webhook from Radarr or Sonarr (a download finished, say): read that
    library again in the background, so Discover stops offering what just
    arrived. Only once Discover has a copy to refresh."""
    if service not in LOADERS:
        return
    with SessionLocal() as db:
        cfg = config.get_config(db, service)
    if not config.is_ready(cfg):
        return
    key = (service, cfg["url"])
    if _saved_library(key) is None:
        return
    _read_library(key, cfg, LOADERS[service], changed=True)


def _asked(db: Session, kind: str) -> set[int]:
    col = MediaRequest.tmdb_id if kind == KIND_MOVIE else MediaRequest.tvdb_id
    stmt = select(col).where(MediaRequest.kind == kind, MediaRequest.status.in_(OPEN_STATUSES))
    return {v for v in db.scalars(stmt) if v}


def _movie_items(db: Session, raw: list[dict]) -> list[dict]:
    library = _movies_on_server(db)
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
    library = _shows_on_server(db)
    asked = _asked(db, KIND_TV)
    items = []
    for t in raw:
        tvdb_id = tvdb.get(t["id"])
        if not tvdb_id:
            continue
        show = library.get(tvdb_id)
        seasons = (show or {}).get("seasons") or []
        if seasons and all(s["complete"] for s in seasons):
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
        raise BookListProblem("Open Library didn't answer. Pull down to try again in a few minutes.") from e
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
    for b, library in zip(books, libraries, strict=False):
        catalog.remember_book(b)
        item = catalog.book_states(db, book_result(b | {"library": library}))
        if item["state"] != "available":
            items.append(item)
    return items


def _book_rows(db: Session, which_row: str | None = None) -> dict:
    if not config.is_ready(config.get_config(db, "bindarr")):
        return {"ready": False, "rows": []}
    out, shown = [], set()
    for which, period, title in BOOK_ROWS:
        row = {"id": f"{which}-{KIND_BOOK}", "kind": KIND_BOOK, "title": title, "items": [], "error": None}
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


def rows(db: Session, kind: str | None = None, which_row: str | None = None) -> dict:
    """Every row of ``kind`` (movies and TV when not given) whose app is
    connected, or only the Trending or Popular one (which_row), so a page
    can show its first row before the others are ready. A row that can't
    be loaded says why instead of failing the page."""
    if kind == KIND_BOOK:
        return _book_rows(db, which_row)
    key = tmdb.get_key(db)
    if not key:
        return {"ready": False, "rows": []}
    fp = _fingerprint(key)
    out = []
    with tmdb.Tmdb(key, transport=config.TRANSPORT) as tm:
        for which, row_kind, title in ROWS:
            if kind and row_kind != kind or which_row and which != which_row:
                continue
            if not config.is_ready(config.get_config(db, SERVICE[row_kind])):
                continue
            row = {"id": f"{which}-{row_kind}", "kind": row_kind, "title": title, "items": [], "error": None}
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
        cfgs = {service: config.get_config(db, service) for service in LOADERS}
        key = tmdb.get_key(db)
        books = config.is_ready(config.get_config(db, "bindarr"))
    for service, cfg in cfgs.items():
        if config.is_ready(cfg):
            _read_library((service, cfg["url"]), cfg, LOADERS[service])
    if key:
        fp = _fingerprint(key)
        with tmdb.Tmdb(key, transport=config.TRANSPORT) as tm:
            for which, kind, title in ROWS:
                if not config.is_ready(cfgs[SERVICE[kind]]):
                    continue
                try:
                    raw = _tmdb_row(tm, fp, which, kind, slack=1)
                    if kind == KIND_TV:
                        _tvdb_ids(tm, [t["id"] for t in raw])
                except tmdb.TmdbError as e:
                    log.info("Discover refresh, %s: %s", title, e)
    if books:
        for _, period, title in BOOK_ROWS:
            try:
                _open_library(period, slack=1)
            except BookListProblem as e:
                log.info("Discover refresh, %s: %s", title, e)
