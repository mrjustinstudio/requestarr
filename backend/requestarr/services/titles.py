"""Title pages: one movie or show from TMDB (overview, year, runtime or
seasons, genres, rating, a trailer, the cast with who they play, directors
and writers, or a show's creators), and where it stands on the server.

TMDB's part is kept for a day, in memory and in the database (saved_lists),
so a page opens fast and survives a restart; if TMDB doesn't answer, the
saved copy is used however old it is. Where the title stands is worked out
fresh on every visit from the saved Radarr and Sonarr libraries (see
discover.py) and the open requests.

People pages (people.py) are kept the same way, through kept().
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import KIND_MOVIE, KIND_TV, OPEN_STATUSES, MediaRequest, SavedList, User, utcnow
from . import config, discover, library, photos, regional, tmdb
from .arr import ArrError
from .words import tr

log = logging.getLogger(__name__)

TITLE_TTL = 24 * 3600
SAVED_DAYS = 30  # saved titles nobody opened for this long are dropped
CAST_MAX = 20
KEEP_MAX = 500  # titles kept in memory; the database keeps the rest
# TMDB's writing credits for a movie, in the order a page lists them.
WRITER_JOBS = ("Screenplay", "Writer", "Story", "Novel", "Characters", "Teleplay", "Book")
YOUTUBE = "https://www.youtube.com/watch?v="

_lock = threading.Lock()
_titles: dict[str, tuple[float, dict]] = {}  # title and person pages, by key
# Saved-list keys these pages use.
# Rules (services/routing.py) keep "facts:" and "genres:" the same way.
PREFIXES = ("title:", "person:", "facts:", "genres:")


def _ours():
    return or_(*(SavedList.key.like(p + "%") for p in PREFIXES))


class TitleProblem(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def clear_caches() -> None:
    """Forget every kept title and person (tests, and a new TMDB key)."""
    with _lock:
        _titles.clear()
    try:
        with SessionLocal() as db:
            db.execute(delete(SavedList).where(_ours()))
            db.commit()
    except Exception:
        log.exception("Titles: couldn't clear the saved titles")


def prune() -> None:
    """Drop saved titles and people older than SAVED_DAYS (run by the
    regular refresh)."""
    try:
        with SessionLocal() as db:
            cutoff = utcnow() - timedelta(days=SAVED_DAYS)
            db.execute(delete(SavedList).where(_ours(), SavedList.saved_at < cutoff))
            db.commit()
    except Exception:
        log.exception("Titles: couldn't drop old saved titles")


def _key(fp: str, kind: str, tmdb_id: int, language: str = regional.DEFAULT_LANGUAGE) -> str:
    # US English pages keep the key they had before languages came in.
    own = "" if language == regional.DEFAULT_LANGUAGE else f":{language}"
    return f"title:{fp}:{kind}:{tmdb_id}{own}"


def _year(date: str | None) -> int | None:
    return int(date[:4]) if date and date[:4].isdigit() else None


def _trailer(raw: dict) -> str | None:
    """The best YouTube trailer: an official trailer, then any trailer, then
    a teaser."""
    videos = [
        v
        for v in (raw.get("videos") or {}).get("results") or []
        if v.get("site") == "YouTube" and v.get("key")
    ]

    def rank(v: dict) -> tuple:
        kind = {"Trailer": 0, "Teaser": 1}.get(v.get("type"), 9)
        return (kind, 0 if v.get("official") else 1)

    videos = [v for v in videos if v.get("type") in ("Trailer", "Teaser")]
    return YOUTUBE + min(videos, key=rank)["key"] if videos else None


def _us_rating_movie(raw: dict) -> str | None:
    for country in (raw.get("release_dates") or {}).get("results") or []:
        if country.get("iso_3166_1") != "US":
            continue
        # Theatrical first, then any other release that has one.
        dates = sorted(country.get("release_dates") or [], key=lambda d: 0 if d.get("type") == 3 else 1)
        for d in dates:
            if d.get("certification"):
                return d["certification"]
    return None


def _us_rating_tv(raw: dict) -> str | None:
    for r in (raw.get("content_ratings") or {}).get("results") or []:
        if r.get("iso_3166_1") == "US" and r.get("rating"):
            return r["rating"]
    return None


def _person(p: dict) -> dict:
    return {"id": p.get("id"), "name": p.get("name") or "", "photo": tmdb.photo(p.get("profile_path"))}


def _movie_cast(raw: dict) -> list[dict]:
    cast = sorted((raw.get("credits") or {}).get("cast") or [], key=lambda c: c.get("order", 999))
    return [{**_person(c), "character": c.get("character") or ""} for c in cast[:CAST_MAX] if c.get("id")]


def _movie_crew(raw: dict) -> list[dict]:
    """Directors, then writers; one entry per person with all their jobs."""
    crew: dict[int, dict] = {}
    wanted = ("Director", *WRITER_JOBS)
    for c in (raw.get("credits") or {}).get("crew") or []:
        job = c.get("job")
        if job not in wanted or not c.get("id"):
            continue
        entry = crew.setdefault(c["id"], {**_person(c), "jobs": []})
        if job not in entry["jobs"]:
            entry["jobs"].append(job)
    out = list(crew.values())
    for e in out:
        e["jobs"].sort(key=wanted.index)
    return sorted(out, key=lambda e: wanted.index(e["jobs"][0]))


def _tv_cast(raw: dict) -> list[dict]:
    cast = sorted((raw.get("aggregate_credits") or {}).get("cast") or [], key=lambda c: c.get("order", 999))
    out = []
    for c in cast[:CAST_MAX]:
        if not c.get("id"):
            continue
        roles = c.get("roles") or []
        out.append(
            {
                **_person(c),
                "character": " / ".join(r["character"] for r in roles if r.get("character")),
                "episodes": c.get("total_episode_count"),
            }
        )
    return out


def _tv_crew(raw: dict) -> list[dict]:
    return [{**_person(c), "jobs": ["Creator"]} for c in raw.get("created_by") or [] if c.get("id")]


# TMDB's ways to watch (from JustWatch), and the words this page uses.
WAYS = (("flatrate", "stream"), ("free", "free"), ("ads", "ads"), ("rent", "rent"), ("buy", "buy"))
WATCH_LINK = "https://www.themoviedb.org/"
WAY_MAX = 12


def _watch(raw: dict) -> dict:
    """Where to watch it in each country, small enough to keep: the
    services' ids for each way to watch, and each service's name and logo
    once."""
    results = (raw.get("watch/providers") or {}).get("results") or {}
    providers: dict[str, list] = {}
    countries: dict[str, dict] = {}
    if not isinstance(results, dict):
        return {"providers": providers, "countries": countries}
    for country, entry in results.items():
        if country not in regional.REGIONS or not isinstance(entry, dict):
            continue
        ways: dict = {}
        for theirs, ours in WAYS:
            ids = []
            listed = [p for p in entry.get(theirs) or [] if isinstance(p, dict)]
            for p in sorted(listed, key=lambda p: p.get("display_priority") or 999):
                pid, name = p.get("provider_id"), p.get("provider_name")
                if not isinstance(pid, int) or not name or pid in ids:
                    continue
                providers.setdefault(str(pid), [str(name)[:80], p.get("logo_path")])
                ids.append(pid)
            if ids:
                ways[ours] = ids[:WAY_MAX]
        if ways:
            link = entry.get("link")
            ways["link"] = link if isinstance(link, str) and link.startswith(WATCH_LINK) else None
            countries[country] = ways
    return {"providers": providers, "countries": countries}


def where_to_watch(item: dict, region: str) -> dict | None:
    """This country's part of the kept watch list, for the page: None when
    TMDB lists nowhere to watch it there."""
    kept = item.pop("watch", None) or {}
    here = (kept.get("countries") or {}).get(region)
    if not here:
        return None
    names = kept.get("providers") or {}

    def service(pid: int) -> dict:
        name, path = names.get(str(pid)) or ["", None]
        return {"id": pid, "name": name, "logo": tmdb.logo(path)}

    out: dict = {"region": region, "link": here.get("link")}
    for _, ours in WAYS:
        out[ours] = [service(pid) for pid in here.get(ours) or [] if str(pid) in names]
    return out


def _shape(kind: str, raw: dict) -> dict:
    """What a title page shows from TMDB, without where it stands."""
    movie = kind == KIND_MOVIE
    date = raw.get("release_date") if movie else raw.get("first_air_date")
    votes = raw.get("vote_count") or 0
    out = {
        "kind": kind,
        "tmdb_id": raw.get("id"),
        "title": (raw.get("title") if movie else raw.get("name")) or "",
        "original_title": (raw.get("original_title") if movie else raw.get("original_name")) or None,
        "year": _year(date),
        "date": date or None,
        "tagline": raw.get("tagline") or None,
        "overview": raw.get("overview") or "",
        "poster": tmdb.poster(raw.get("poster_path")),
        "backdrop": tmdb.backdrop(raw.get("backdrop_path")),
        "genres": [g["name"] for g in raw.get("genres") or [] if g.get("name")],
        "rating": round(float(raw.get("vote_average") or 0), 1) if votes else None,
        "votes": votes,
        "tmdb_status": raw.get("status") or None,
        "trailer": _trailer(raw),
        "watch": _watch(raw),
    }
    if out["original_title"] == out["title"]:
        out["original_title"] = None
    if movie:
        out.update(
            imdb_id=raw.get("imdb_id") or None,
            runtime=raw.get("runtime") or None,
            certification=_us_rating_movie(raw),
            cast=_movie_cast(raw),
            crew=_movie_crew(raw),
        )
    else:
        ids = raw.get("external_ids") or {}
        runtimes = [r for r in raw.get("episode_run_time") or [] if r]
        out.update(
            tvdb_id=ids.get("tvdb_id") or None,
            imdb_id=ids.get("imdb_id") or None,
            runtime=runtimes[0] if runtimes else None,
            season_count=raw.get("number_of_seasons") or 0,
            episode_count=raw.get("number_of_episodes") or 0,
            last_year=_year(raw.get("last_air_date")),
            certification=_us_rating_tv(raw),
            # Specials (season 0) aren't requested.
            tmdb_seasons=[
                {
                    "number": s["season_number"],
                    "name": s.get("name") or f"Season {s['season_number']}",
                    "episodes": s.get("episode_count"),
                    "year": _year(s.get("air_date")),
                }
                for s in raw.get("seasons") or []
                if s.get("season_number")
            ],
            cast=_tv_cast(raw),
            crew=_tv_crew(raw),
        )
    return out


def _details(tm: tmdb.Tmdb, fp: str, kind: str, tmdb_id: int) -> dict:
    """TMDB's part of a title page, in the client's language: kept for a
    day; the saved copy when TMDB doesn't answer."""

    def fetch() -> dict:
        raw = tm.movie(tmdb_id) if kind == KIND_MOVIE else tm.tv(tmdb_id)
        if raw.get("adult"):
            raise tmdb.TmdbNotFound("TMDB doesn't know that one.")
        return _shape(kind, raw)

    return kept(_key(fp, kind, tmdb_id, tm.language), fetch)


def kept(key: str, fetch: Callable[[], dict]) -> dict:
    """What fetch() gives, kept for TITLE_TTL in memory and in the database.
    If fetch fails, the saved copy is used however old it is; "not found"
    is never covered up."""
    now = time.time()
    with _lock:
        hit = _titles.get(key)
    if hit is None:
        hit = discover._load(key)
    if hit and now - hit[0] < TITLE_TTL:
        with _lock:
            _titles[key] = hit
        return hit[1]
    try:
        data = fetch()
    except tmdb.TmdbNotFound:
        raise
    except tmdb.TmdbError:
        if hit:
            return hit[1]
        raise
    with _lock:
        if len(_titles) >= KEEP_MAX:
            _titles.clear()
        _titles[key] = (now, data)
    discover._save(key, data)
    return data


def _asked(db: Session, kind: str, ident: int, four_k: bool = False) -> list[MediaRequest]:
    col = MediaRequest.tmdb_id if kind == KIND_MOVIE else MediaRequest.tvdb_id
    stmt = select(MediaRequest).where(
        MediaRequest.kind == kind,
        col == ident,
        MediaRequest.status.in_(OPEN_STATUSES),
        MediaRequest.is_4k.is_(four_k),
    )
    return list(db.scalars(stmt))


def add_4k(db: Session, user: User, kind: str, item: dict) -> dict:
    """Where the title stands in 4K, for profiles that can ask for 4K once
    a 4K Radarr or Sonarr is connected: ``four_k`` is {state, mine} (and its
    seasons for a show), with the same states as the title's own."""
    service = config.SERVICE_OF.get(kind)
    if not service or not user.can("four_k") or kind not in user.kinds or not config.has_4k(db, service):
        return item
    ident = item.get("tmdb_id") if kind == KIND_MOVIE else item.get("tvdb_id")
    if not ident:
        return item
    asked = [r for r in _asked(db, kind, ident, True) if not r.redo]
    out: dict = {"state": "none", "mine": any(r.user_id == user.id for r in asked)}
    try:
        have = (discover.movies_in_4k if kind == KIND_MOVIE else discover.shows_in_4k)(db).get(ident)
    except ArrError as e:
        out["note"] = str(e)
        have = None
    if kind == KIND_MOVIE:
        if have and have.get("has_file"):
            out["state"] = "available"
        elif asked or (have and have.get("monitored")):
            out["state"] = "requested"
        item["four_k"] = out
        return item
    on = {s["number"]: s for s in (have or {}).get("seasons") or []}
    wanted = {n for r in asked for n in r.full_seasons}
    seasons = []
    for s in item.get("seasons") or []:
        mine = on.get(s["number"]) or {}
        state = (
            "available"
            if mine.get("complete")
            else "requested"
            if mine.get("monitored") or s["number"] in wanted
            else "none"
        )
        seasons.append({"number": s["number"], "state": state})
    states = {s["state"] for s in seasons}
    if seasons and states == {"available"}:
        out["state"] = "available"
    elif "available" in states:
        out["state"] = "partial"
    elif "requested" in states:
        out["state"] = "requested"
    out["seasons"] = seasons
    item["four_k"] = out
    return item


def _movie_state(db: Session, item: dict) -> None:
    """available (has a file, in Radarr or a Plex, Jellyfin or Emby
    library), requested (asked for, or Radarr is looking), or none.
    server_note says when Radarr couldn't be asked. ``on_media_only``: only
    a media server has it, so Radarr can't change it (no better copy, not
    freed up)."""
    item["state"] = "requested" if _asked(db, KIND_MOVIE, item["tmdb_id"]) else "none"
    item["requestable"] = config.is_ready(config.get_config(db, "radarr"))
    on_media = library.have_movie(tmdb_id=item["tmdb_id"], imdb_id=item.get("imdb_id"))
    if not item["requestable"]:
        item["server_note"] = tr("Radarr isn't connected, so movies can't be requested yet.")
        if on_media:
            item["state"], item["on_media_only"] = "available", True
        return
    try:
        have = discover._movies_on_server(db).get(item["tmdb_id"])
    except ArrError as e:
        item["server_note"] = str(e)
        have = None
    if have and have["has_file"]:
        item["state"] = "available"
    elif on_media:
        item["state"], item["on_media_only"] = "available", True
    elif have and have["monitored"]:
        item["state"] = "requested"
        item["waiting"] = have.get("waiting")


def _tv_state(db: Session, item: dict) -> None:
    """Each season: on the server (complete), being looked for (monitored)
    or not; the show: available (every season), partial, requested or none."""
    library_seasons: dict[int, dict] = {}
    ready = config.is_ready(config.get_config(db, "sonarr"))
    if not ready:
        item["server_note"] = tr("Sonarr isn't connected, so shows can't be requested yet.")
    show = None
    if item.get("tvdb_id") and ready:
        try:
            show = discover._shows_on_server(db).get(item["tvdb_id"])
        except ArrError as e:
            item["server_note"] = str(e)
        item["waiting"] = (show or {}).get("waiting")
    library_seasons = {s["number"]: s for s in (show or {}).get("seasons") or []}
    # Seasons a Plex, Jellyfin or Emby library has episodes of: on the
    # server once it has as many as TMDB lists (or Sonarr, when it counts).
    on_media = library.show_seasons(
        tvdb_id=item.get("tvdb_id"), tmdb_id=item.get("tmdb_id"), imdb_id=item.get("imdb_id")
    )
    if on_media:
        totals = {s["number"]: s.get("episodes") for s in item.get("tmdb_seasons") or []}
        known = [
            s | {"episodes": s.get("episodes") or totals.get(s["number"])} for s in library_seasons.values()
        ] + [
            {"number": n, "monitored": False, "have": 0, "complete": False, "episodes": totals.get(n)}
            for n in on_media
            if n not in library_seasons
        ]
        library_seasons = {s["number"]: s for s in library.add_media_seasons(known, on_media)}
    asked = (
        {n for r in _asked(db, KIND_TV, item["tvdb_id"]) if not r.redo for n in r.full_seasons}
        if item.get("tvdb_id")
        else set()
    )
    seasons = []
    for s in item.pop("tmdb_seasons", []):
        have = library_seasons.get(s["number"]) or {}
        seasons.append(
            {
                **s,
                "complete": bool(have.get("complete")),
                "monitored": bool(have.get("monitored")),
                # Episode files on the server (some may be, before it's complete).
                "have": have.get("have", 0),
                "requested": s["number"] in asked,
                # Only a Plex, Jellyfin or Emby library has it.
                "media": bool(have.get("media")),
            }
        )
        # The same words as search's seasons, for the season picker.
        last = seasons[-1]
        last["state"] = (
            "available"
            if last["complete"]
            else "requested"
            if last["monitored"] or last["requested"]
            else "none"
        )
    item["seasons"] = seasons
    if any(s["complete"] for s in seasons) and all(s["media"] for s in seasons if s["complete"]):
        item["on_media_only"] = True
    if seasons and all(s["complete"] for s in seasons):
        item["state"] = "available"
    elif any(s["complete"] for s in seasons):
        item["state"] = "partial"
    elif any(s["monitored"] or s["requested"] for s in seasons):
        item["state"] = "requested"
    else:
        item["state"] = "none"
    # Without a TVDB number Sonarr can't take the show.
    item["requestable"] = bool(item.get("tvdb_id")) and ready


def _tmdb_for_tvdb(tm: tmdb.Tmdb, tvdb_id: int) -> int | None:
    """A show's TMDB number from its TVDB number: from the numbers Discover
    keeps, else asked of TMDB (and kept with them)."""
    discover._tvdb_ids(tm, [])  # loads the saved numbers
    with discover._lock:
        for t, v in discover._tvdb.items():
            if v == tvdb_id:
                return t
    found = tm.tv_by_tvdb(tvdb_id)
    if not found:
        return None
    with discover._lock:
        discover._tvdb[found[0]] = tvdb_id
        keep = dict(discover._tvdb)
    discover._save("tvdb", keep)
    return found[0]


def title_by_tvdb(db: Session, tvdb_id: int, place: regional.Place | None = None) -> dict:
    """A show's title page by its TVDB number (what requests keep)."""
    key = tmdb.get_key(db)
    if not key:
        raise TitleProblem(tr("Title pages need a TMDB key. An admin adds it in Settings."), 409)
    try:
        with tmdb.Tmdb(key, transport=config.TRANSPORT) as tm:
            tmdb_id = _tmdb_for_tvdb(tm, tvdb_id)
    except tmdb.TmdbError as e:
        raise TitleProblem(str(e), 502) from e
    if not tmdb_id:
        raise TitleProblem(tr("TMDB doesn't know that show."), 404)
    return title(db, KIND_TV, tmdb_id, place)


def tmdb_facts(db: Session, kind: str, tmdb_id: int) -> dict:
    """TMDB's part of a title page (kept for a day), in the server's
    language: its title, year, poster and other ids. TitleProblem when
    there's no key or TMDB doesn't know it."""
    key = tmdb.get_key(db)
    if not key:
        raise TitleProblem(tr("Title pages need a TMDB key. An admin adds it in Settings."), 409)
    place = regional.server_place(db)
    try:
        with tmdb.Tmdb(key, transport=config.TRANSPORT, language=place.language) as tm:
            return _details(tm, discover._fingerprint(key), kind, tmdb_id)
    except tmdb.TmdbNotFound as e:
        raise TitleProblem(tr("TMDB doesn't know that title."), 404) from e
    except tmdb.TmdbError as e:
        raise TitleProblem(str(e), 502) from e


def title(db: Session, kind: str, tmdb_id: int, place: regional.Place | None = None) -> dict:
    """A title page for a movie or show by its TMDB number, in the place's
    language, with where to watch it in its country (place: the server's
    when not given)."""
    place = place or regional.server_place(db)
    if kind not in (KIND_MOVIE, KIND_TV):
        raise TitleProblem(tr("Title pages are for movies and shows."), 404)
    key = tmdb.get_key(db)
    if not key:
        raise TitleProblem(tr("Title pages need a TMDB key. An admin adds it in Settings."), 409)
    try:
        with tmdb.Tmdb(key, transport=config.TRANSPORT, language=place.language) as tm:
            item = dict(_details(tm, discover._fingerprint(key), kind, tmdb_id))
    except tmdb.TmdbNotFound as e:
        raise TitleProblem(tr("TMDB doesn't know that title."), 404) from e
    except tmdb.TmdbError as e:
        raise TitleProblem(str(e), 502) from e
    # Lists are copied so the kept copy isn't changed by the state below.
    item["tmdb_seasons"] = [dict(s) for s in item.get("tmdb_seasons") or []]
    item["cast"] = [dict(c) for c in item.get("cast") or []]
    item["where_to_watch"] = where_to_watch(item, place.region)
    if kind == KIND_MOVIE:
        _movie_state(db, item)
    else:
        _tv_state(db, item)
    photos.fill_cast(db, item)
    return item
